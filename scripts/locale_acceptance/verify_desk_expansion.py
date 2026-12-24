"""A pure replay of stock activity formatting and an exhaustive, provenance-aware manifest union."""
import json,ast,sys
from pathlib import Path
from types import SimpleNamespace as N
from verify_optional_metadata import records
from verify_rebuilt_education import ROOT,original
def batch():
    present=records('expansion-existing.tsv');extra=records('expansion-new.tsv');w=records('expansion-witness.tsv')
    assert (len(present),len(extra),len(w))==(1526,910,2776)
    index={(r['context'],r['source']) for r in present+extra}
    assert len(index)==2436 and index=={(r['key_context'],r['source']) for r in w}
    ch=[r for r in present if r['old_russian']!=r['final_russian']]
    assert len(ch)==1 and (ch[0]['source'],ch[0]['old_russian'],ch[0]['final_russian'])==('{0} items','элементов: {0}','Элементов: {0}')
    return present,extra
def run(apps,tr):
    here=apps/'frappe/frappe/desk/form/activity.py';src=ast.parse(here.read_text())
    kinds=ast.literal_eval(next(n.value for n in src.body if isinstance(n,ast.Assign) and getattr(n.targets[0],'id',None)=='LONG_TEXT_FIELDTYPES'))
    for lang in ('en','ru'):
        trans=lambda x:tr(x,lang=lang)
        def bad(e):raise ValueError(e)
        f=original(here,['format_version_change','display_value','parse_visible_types'],dict(_=trans,frappe=N(parse_json=json.loads,throw=bad,utils=N(strip_html=str)),LONG_TEXT_FIELDTYPES=kinds,JSONDecodeError=json.JSONDecodeError))
        assert f['parse_visible_types']('["email",{"version":["status"]}]')==({'email','version'},['status'])
        for data in ('broken',13,[1],[{'version':True}]):
            try:f['parse_visible_types'](data)
            except ValueError as e:
                assert ('visible_types' in str(e)),e
                if data==[1]:assert '{type: [fields]}' in str(e)
            else:raise AssertionError('Invalid visible_types accepted')
        cases=[('Text Editor','before','after','updated {0}','phrase'),('Data','before','','cleared {0}','phrase'),('Data','before','after','changed {0}','diff'),('Data','','after','set {0} to','diff')]
        for typ,a,b,k,kind in cases:
            ret=f['format_version_change'](N(label='Demo label',fieldtype=typ),'raw_field',a,b)
            assert ret['fieldname']=='raw_field' and ret['type']==kind and ret.get('text',ret.get('prefix'))==trans(k).format('Demo label'),ret
            if kind=='diff':assert ret['to']==b and (not a or ret['from']==a)
    assert '_("Shortcut")' in (apps/'frappe/frappe/desk/doctype/workspace/workspace.py').read_text()
    assert '_("Shortcut")' in (apps/'erpnext/banking/src/components/features/Settings/KeyboardShortcuts.tsx').read_text()
    # Two native Python UI texts use literal percent rather than interpolation.
    for name,word,nodetype in [('erpnext/erpnext/selling/report/lost_quotations/lost_quotations.py','% of Lost Quotations','Dict'),('erpnext/erpnext/projects/doctype/task/task.py','Progress % for a task must be between 0 and 100.','Call')]:
        tree=ast.parse((apps/name).read_text());parents={kid:node for node in ast.walk(tree) for kid in ast.iter_child_nodes(node)}
        n=next(n for n in ast.walk(tree) if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id=='_' and n.args and isinstance(n.args[0],ast.Constant) and n.args[0].value==word)
        par=parents[n];assert type(par).__name__==nodetype
        if nodetype=='Dict':assert 'Percent' in [x.value for x in par.values if isinstance(x,ast.Constant)]
        else:assert isinstance(par.func,ast.Attribute) and par.func.attr=='throw'
