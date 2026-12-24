"""Independently read pinned upstream metadata, never mutate a site or execute a workflow."""
import csv,json,re,sys
from pathlib import Path
from types import SimpleNamespace as N
from verify_rebuilt_education import ROOT,APPS,check_sources,original
B=ROOT/'docs/localization/next'
def records(p):
    with (B/p).open(newline='') as f:return list(csv.DictReader(f,delimiter='\t'))
def source(r,apps):
    doc=json.loads((apps/r['app']/r['path']).read_text());ref=r['reference'].split('/');s=r['source']
    if len(ref)==1:return doc[ref[0]]
    if ref[0]=='fields':
        field=next(d for d in doc['fields'] if d['fieldname']==ref[1])
        if ref[2]=='option':
            assert field['fieldtype']=='Select' and s in field['options'].splitlines()
            return s
        return field[ref[2]]
    if ref[0]=='content':return json.loads(doc['content'])[int(ref[1])]['data'][ref[2]]
    if ref[0]=='connection':return next(l['group'] for l in doc['links'] if l['link_doctype']==ref[1])
    return doc[ref[0]][int(ref[1])][ref[2]]
def run(apps):
    lock=json.loads((ROOT/'deploy/stack.lock.json').read_text())['apps'];check_sources(apps,{k:lock[k]['commit'] for k in APPS},False)
    X=records('optional-metadata-witness.tsv');exc=records('optional-metadata-exceptions.tsv');assert len(X)==415 and len(exc)==10
    pairs={(r['context'],r['source']):r['russian'] for r in records('optional-metadata.tsv')}
    assert len(pairs)==366 and {(r['catalogue_context'],r['source']) for r in X}==set(pairs)
    for r in X:
        assert source(r,apps)==r['source'] and pairs[r['catalogue_context'],r['source']]==r['russian'],r
        for rx in (r'<code>(.*?)</code>',r'{{.*?}}',r'</?[a-zA-Z][^>]*>'):
            assert re.findall(rx,r['source'])==re.findall(rx,r['russian']),r
    for r in exc:assert source(r,apps)==r['source'] and (r['context'],r['source']) not in pairs and ('',r['source']) not in pairs
    # User rows for Appointment Booking are not bots, although the English caption matches.
    apt=json.loads((apps/'erpnext/erpnext/crm/doctype/appointment_booking_settings/appointment_booking_settings.json').read_text())
    assert next(r['options'] for r in apt['fields'] if r['fieldname']=='agent_list')=='Assignment Rule User'
    assert pairs['Appointment Booking Settings','Agents']=='Сотрудники, ведущие приём' and pairs['','Agents']=='Агенты' and pairs['','Access']=='Доступ'
    assert 'detail or "")[:5000]' in (apps/'frappe/frappe/automation_engine/runner.py').read_text()
    import ast
    dispatch=ast.parse((apps/'frappe/frappe/automation_engine/dispatch.py').read_text())
    mapping=ast.literal_eval(next(x.value for x in dispatch.body if isinstance(x,ast.Assign) and any(getattr(t,'id','')=='METHOD_TRIGGER' for t in x.targets)))
    assert mapping['on_submit']=='Doc Submitted' and mapping['on_cancel']=='Doc Cancelled'
    assert pairs['Automation Flow',mapping['on_submit']]=='Документ проведён'
    def bad(err):raise ValueError(err)
    f=original(apps/'frappe/frappe/automation_engine/api.py',['_branch_overrides'],{'frappe':N(parse_json=json.loads,throw=bad),'cint':int,'_':str})['_branch_overrides'];rule=N(if_step_at=lambda i:i==2)
    for raw in ('If','Else'):
        assert f(rule,json.dumps({'2':raw}))=={'2':raw}
        try:f(rule,{'2':pairs['Automation Action',raw]})
        except ValueError:pass
        else:raise AssertionError('Localized display caption unexpectedly became a stored branch')
    print('415 pinned native source locations, 10 explicit unchanged rows, raw enum and two distinct uses of Agents.')
if __name__=='__main__':run(Path(sys.argv[1]))
