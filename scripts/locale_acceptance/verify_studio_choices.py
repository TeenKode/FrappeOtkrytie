"""Check selector serialization and native JS without running any Automation action."""
import ast,json,subprocess,tempfile
from pathlib import Path
from types import SimpleNamespace as S
from verify_optional_metadata import records
from verify_rebuilt_education import ROOT
def group(apps,now):
    a=records('native-studio.tsv');w=records('native-studio-witness.tsv');assert len(a)==223 and len(w)==251
    assert {r['source'] for r in a}|{'At least one recipient is required','Invalid cron expression: {0}'}=={r['source'] for r in w}
    act=apps/'frappe/frappe/automation_engine/actions';src=ast.parse((act/'core.py').read_text())
    native=next(n.value.elts for n in src.body if isinstance(n,ast.Assign) and any(getattr(k,'id','')=='CORE_ACTIONS' for k in n.targets))
    serializer=next(n for c in ast.parse((act/'base.py').read_text()).body if isinstance(c,ast.ClassDef) and c.name=='AutomationAction' for n in c.body if isinstance(n,ast.FunctionDef) and n.name=='as_dict')
    e={'_app_title':lambda a:'DEMO APP'};exec(compile(ast.Module([serializer],[]),'original-as_dict','exec'),e)
    options=[]
    for n in native:
        cl=next(c for c in src.body if isinstance(c,ast.ClassDef) and c.name==n.id)
        values={t.id:s.value.value for s in cl.body if isinstance(s,ast.Assign) and isinstance(s.value,ast.Constant) for t in s.targets if isinstance(t,ast.Name)}
        obj=S(label=values['label'],action_type=values['action_type'],app='frappe',description='',applicable_doctypes=None,requires_document=False,transactional=False,supported_trigger_types=None,params_schema=[],output_schema={})
        options.append(e['as_dict'](obj))
    expected={r['source']:r['russian'] for r in a if r['kind']=='action'};assert {o['label'] for o in options}==expected.keys()
    assert len({o['action_type'] for o in options})==7 and all(now[k]==v for k,v in expected.items())
    with tempfile.TemporaryDirectory() as td:
        ff=Path(td)/'in.json';ff.write_text(json.dumps({'D':expected,'options':options},ensure_ascii=False))
        out=json.loads(subprocess.check_output(['node',ROOT/'scripts/locale_acceptance/native_action_choices.cjs',apps,ff],text=True));assert out=={'desk_states':2,'assertions':40,'executed_actions':0,'requests':0}
    return a
