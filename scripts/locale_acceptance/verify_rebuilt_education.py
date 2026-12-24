"""Offline: original Frappe gettext compiler and lookup, actual source templates and controls."""
import argparse,ast,csv,hashlib,io,json,re,subprocess,sys,tempfile
from pathlib import Path
from string import Formatter
from types import ModuleType,SimpleNamespace as S
from unittest.mock import patch
from babel.messages.catalog import Catalog
from babel.messages.pofile import read_po
from babel.messages.mofile import read_mo,write_mo
from jinja2 import Environment,StrictUndefined
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'scripts'))
from native_locale_audit import APPS,check_sources
def original(path,names,env):
    nodes=[n for n in ast.parse(path.read_text()).body if isinstance(n,ast.FunctionDef) and n.name in names]
    assert {n.name for n in nodes}==set(names);exec(compile(ast.Module(nodes,[]),str(path),'exec'),env);return env
def stock(root,local,out):
    env=dict(Path=Path,Catalog=Catalog,read_po=read_po,write_mo=write_mo,read_mo=read_mo,Formatter=Formatter,re=re,
             get_po_path=lambda a,l:local if a=='otkrytie' else root/a/a/'locale'/f'{l}.po',get_mo_path=lambda a,l:out/l/f'{a}.mo')
    original(root/'frappe/frappe/gettext/translate.py',('_compile_translation','_has_valid_placeholders','_placeholder_fields','write_binary','get_translations_from_mo'),env)
    merged={}
    for app in (*APPS,'otkrytie'):
        rr=root/app/app/'translations/ru.csv' if app!='otkrytie' else ROOT/'otkrytie/translations/ru.csv'
        assert not rr.exists() or not rr.read_text().strip()
        env['_compile_translation'](app,'ru',True);merged.update(env['get_translations_from_mo']('ru',app))
    return merged
def verify(apps,before,present):
    locks=json.loads((ROOT/'deploy/stack.lock.json').read_text())['apps'];check_sources(apps,{k:locks[k]['commit'] for k in APPS},False)
    with (ROOT/'docs/localization/next/education-core.tsv').open(newline='') as f:rs={r['source']:r['russian'] for r in csv.DictReader(f,delimiter='\t')}
    assert len(rs)==41
    with tempfile.TemporaryDirectory() as td:
        old=stock(apps,before,Path(td)/'before');new=stock(apps,present,Path(td)/'new')
        with (ROOT/'docs/localization/next/core-metadata.tsv').open(newline='') as f:
            core_rows=[(r['context'],r['source'],r['russian']) for r in csv.DictReader(f,delimiter='\t')];cf={k+(':'+c if c else ''):v for c,k,v in core_rows}
        assert len(cf)==61 and not cf.keys()&rs.keys();add=rs|cf|{'day':'день'}
        assert len(add)==103
        from verify_optional_metadata import records
        witness=records('optional-metadata-witness.tsv')
        extra={r['source']+(':'+r['context'] if r['context'] else ''):r['russian'] for r in records('optional-metadata.tsv')}
        assert len(extra)==366 and not add.keys()&extra.keys();add|=extra
        from verify_accepted_layers import check
        ac=check(apps)
        accepted={r['source']+(':'+r['context'] if r['context'] else ''):r['russian'] for r in ac}
        assert not (accepted.keys()&add.keys());add|=accepted
        stage=records('desk-primary.tsv')
        assert len(stage)==66
        delta={r['source']:r['russian'] for r in stage}
        # Two previously usable but incorrect placeholder translations plus the
        # unrelated payroll term. ERP's malformed placeholder had no native MO entry.
        changed={'{0} records are retained for {1} days.':'.','Failed to {0} {1} for employees:':'Не удалось обновить статус соискателя','Employee Advance':'Достижения сотрудника'}
        assert old.keys()&delta.keys()==changed.keys() and all(old[k]==v for k,v in changed.items())
        assert 'Overbilling of {} ignored because you have {} role.' not in old
        assert not add.keys()&delta.keys();add|=delta
        from verify_desk_expansion import batch
        previous,expansion=batch()
        flatten=lambda r:r['source']+(':'+r['context'] if r['context'] else '')
        for r in previous:
            k=flatten(r);assert add[k]==r['old_russian'],r;add[k]=r['final_russian']
        for r in expansion:
            k=flatten(r);assert k not in add and k not in old,k;add[k]=r['russian']
        ac=[{**r,'russian':add[flatten(r)]} for r in ac]+expansion
        from verify_print_stock import group
        ps,pe=group()
        for r in pe:assert add[flatten(r)]==r['russian']
        for r in ps:
            k=flatten(r);assert k not in add and k not in old,k;add[k]=r['russian']
        ac+=ps
        from verify_core_import_rights import group as core_group
        ir=core_group(apps)
        for r in ir:
            k=flatten(r);assert k not in add and k not in old,k;add[k]=r['russian']
        ac+=ir
        from verify_flow_navigation import batch as nav_batch
        nav,errata=nav_batch()
        for e in errata:
            k=e['source'];assert add[k]==e['before'] and k not in old;add[k]=e['after']
        ac=[{**r,'russian':add[flatten(r)]} for r in ac]
        for r in nav:
            k=flatten(r);assert k not in add and k not in old,k;add[k]=r['russian']
        ac+=nav
        views=records('lists-kanban.tsv');vw=records('lists-kanban-witness.tsv')
        assert len(views)==217 and len(vw)==235 and {r['source'] for r in views}=={r['source'] for r in vw}
        for r in views:
            k=flatten(r);assert k not in add and k not in old,k;add[k]=r['russian']
        ac+=views
        from verify_studio_choices import group as studio_group
        studio=studio_group(apps,new)
        for r in studio:
            k=flatten(r);assert k not in add and k not in old,k;add[k]=r['russian']
        ac+=studio
        from verify_desk_editor_tail import group as editor_tail_group
        ent=editor_tail_group()
        for r in ent:
            k=flatten(r);assert k not in add and k not in old,k;add[k]=r['russian']
        ac+=ent
        from verify_portal_native import group as portal_group
        por,err=portal_group()
        for e in err:
            k=e['source'];assert add[k]==e['before'] and k not in old;add[k]=e['after']
        ac=[{**r,'russian':add[flatten(r)]} for r in ac]
        for r in por:
            k=flatten(r);assert k not in add and k not in old,k;add[k]=r['russian']
        ac+=por
        subprocess.run(['node',str(ROOT/'scripts/locale_acceptance/portal_native.mjs'),str(apps)],input=json.dumps(new,ensure_ascii=False),text=True,check=True)
        subprocess.run(['node',str(ROOT/'scripts/locale_acceptance/public_editor.mjs'),str(apps)],input=json.dumps(new,ensure_ascii=False),text=True,check=True)
        subprocess.run(['node',str(ROOT/'scripts/locale_acceptance/lists_kanban.mjs'),str(apps)],input=json.dumps(new,ensure_ascii=False),text=True,check=True)
        subprocess.run(['node',str(ROOT/'scripts/locale_acceptance/flow_navigation.mjs'),str(apps)],input=json.dumps(new,ensure_ascii=False),text=True,check=True)
        subprocess.run(['node',str(ROOT/'scripts/locale_acceptance/core_import_rights.mjs'),str(apps)],input=json.dumps(new,ensure_ascii=False),text=True,check=True)
        subprocess.run(['node',str(ROOT/'scripts/locale_acceptance/print_studio.mjs'),str(apps)],input=json.dumps({'new':new},ensure_ascii=False),text=True,check=True)
        assert old.keys()&add.keys()==changed.keys() and new==old|add
        subprocess.run(['node',str(ROOT/'scripts/locale_acceptance/desk_primary.mjs'),str(apps)],input=json.dumps({'new':new,'rows':stage},ensure_ascii=False),text=True,check=True)
        subprocess.run(['node',str(ROOT/'scripts/locale_acceptance/optional_metadata.mjs'),str(apps)],input=json.dumps({'new':new,'witness':witness,'exceptions':records('optional-metadata-exceptions.tsv')},ensure_ascii=False),text=True,check=True)
        blob=(Path(td)/'new/ru/otkrytie.mo').read_bytes();print('app MO:',len(blob),hashlib.sha256(blob).hexdigest())
    fra=ModuleType('frappe');fra.local=S(lang='en');fra.as_unicode=str;sub=ModuleType('frappe.translate');sub.get_all_translations=lambda l:new if l=='ru' else {}
    tr=original(apps/'frappe/frappe/utils/translations.py',['_'],{'frappe':fra})['_']
    # Exercise the actual pure selection code; no database or writes are involved.
    for doctype,field,link,fn,key in [
        ('Topic','topic_content','content','article','get_topics_without_article'),
        ('Course','topics','topic','topic','get_courses_without_topic')]:
        path=apps/f'education/education/education/doctype/{fn}/{fn}.py';tree=ast.parse(path.read_text())
        node=next(v for v in tree.body if isinstance(v,ast.FunctionDef) and v.name==key);node.decorator_list=[]
        for input_,expected in [({},[]),({'ONE':['TEST']},[]),({'ONE':['TEST'],'TWO':[]},['TWO']),({'ONE':['OTHER']},['ONE'])]:
            f=S(db=S(get_all=lambda t:[S(name=k) for k in input_]),get_doc=lambda t,k:S(name=k,**{field:[S(**{link:v}) for v in input_[k]]}))
            e={'frappe':f};exec(compile(ast.Module([node],[]),str(path),'exec'),e);assert e[key]('TEST')==expected
        q=(path.with_suffix('.js')).read_text();assert 'r.message.length' in q
    report=apps/'education/education/education/doctype/student_report_generation_tool/student_report_generation_tool.html'
    env=Environment(undefined=StrictUndefined);tpl=env.from_string(report.read_text())
    billing=(apps/'education/education/education/billing.py').read_text()
    assert '_("Payment for {0} course").format(details["outstanding_amount"])' in billing and 'if not razorpay_key and not razorpay_secret:' in billing
    with patch.dict(sys.modules,{'frappe':fra,'frappe.translate':sub}):
        from verify_desk_primary import verify as verify_desk
        verify_desk(apps,tr)
        from verify_desk_expansion import run as run_expansion
        run_expansion(apps,tr)
        from verify_print_stock import run as run_print
        run_print(apps,tr)
        from verify_core_import_rights import run as run_core
        run_core(apps,tr)
        from verify_flow_navigation import run as run_nav
        run_nav(apps,tr)
        from verify_desk_editor_tail import run as run_ent
        run_ent(apps,tr)
        from verify_portal_native import run as run_portal
        run_portal(apps,tr)
        for lang in ('en','ru'):
            trans=lambda s:tr(s,lang=lang)
            for k,v in rs.items():assert trans(k)==(v if lang=='ru' else k)
            for r in ac:assert tr(r['source'],lang=lang,context=r['context'] or None)==(r['russian'] if lang=='ru' else r['source']),r
            for n in [0,1,2,5,21]:
                doc=S(student_name='PUPIL-DEMO',students=['ROW-01'],program='PROGRAM-ID',student_batch='BATCH-ID',academic_year='2026-27',academic_term='TERM-ID',assessment_group='GROUP-01',show_marks=bool(n%2),attendance=S(present=n,total=35),parents_attendance=n,parents_meeting=35,assessment_terms='EXAMPLE')
                html=tpl.render(_=trans,doc=doc,courses=['COURSE-01'],letterhead='',add_letterhead=False,assessment_result=[S(course='COURSE-01',assessment_group='GROUP-ID-02',details=[S(assessment_criteria='CRIT',score=77,grade='AAA')])],frappe=S(db=S(get_value=lambda doctype,id,field:id)))
                plain=' '.join(re.sub('<[^>]*>',' ',html).split())
                for val in [doc.student_name,*doc.students,doc.program,doc.student_batch,doc.academic_term,doc.assessment_group,'GROUP-ID-02','COURSE-01','CRIT','AAA']:assert val in plain
                assert f'{n} из 35 дн.' in plain and f'{n} из 35 встр.' in plain if lang=='ru' else f'{n} out of 35 days' in plain and f'{n} out of 35 meetings' in plain
                for k in ('Student Report Card','Parents Teacher Meeting Attendance','Assessment Group:','Course:'):assert trans(k) in html
                assert ('> 77 </td>' in html)==bool(n%2)
            assert trans('Payment for {0} course').format('12.40')==('Оплата курса на сумму 12.40' if lang=='ru' else 'Payment for 12.40 course')
    subprocess.run(['node',str(ROOT/'scripts/locale_acceptance/rebuilt_education.mjs'),str(apps)],input=json.dumps({'old':old,'new':new,'pairs':rs,'coreRows':core_rows+[(r['context'],r['source'],r['russian']) for r in ac]},ensure_ascii=False),text=True,check=True)
    print('Original stack MO counts:',len(old),len(new),'three named earlier translations repaired; 41 education/forms RU+EN, ten full school report renders; 61 metadata keys + day; preserved earlier native dictionary.')
if __name__=='__main__':
    a=argparse.ArgumentParser();[a.add_argument(n,type=Path) for n in ('apps','before','present')];q=a.parse_args();verify(q.apps,q.before,q.present)
