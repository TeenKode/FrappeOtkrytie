"""Verify frozen Flow/display vocabulary and pure UI expressions on four pinned source trees."""
import ast,json,re,sys,html
from pathlib import Path
from types import SimpleNamespace as S
from verify_optional_metadata import records
def batch():
    a=records('flow-navigation.tsv');b=records('flow-navigation-witness.tsv');er=records('core-import-errata.tsv')
    assert len(a)==421 and len(b)==487 and len(er)==2
    assert {r['source'] for r in a}|{'Unsupported File'}=={r['source'] for r in b}
    assert not any(r['source'] in {'Compact','Flow','MCP','frappectl'} for r in a)
    assert len({r['source'] for r in b if r['group']=='flow'})==275
    return a,er
def run(apps,tr):
    r=apps/'frappe/frappe';icon=r/'core/doctype/custom_icon/custom_icon.py';guard=next(n for n in ast.parse(icon.read_text()).body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='ICON_NAME' for t in n.targets))
    env={'re':re};exec(compile(ast.Module([guard],[]),str(icon),'exec'),env)
    assert env['ICON_NAME'].fullmatch('School_A-7') and not env['ICON_NAME'].fullmatch('Школа-7') and not env['ICON_NAME'].fullmatch('А１２')
    p=r/'core/doctype/user_invitation/user_invitation.py';expire=next(n for n in ast.parse(p.read_text()).body if isinstance(n,ast.FunctionDef) and n.name=='mark_expired_invitations')
    filters=next(n for n in ast.walk(expire) if isinstance(n,ast.Dict) and "'creation'" in ast.unparse(n))
    assert dict(zip([t.value for t in filters.keys],map(ast.unparse,filters.values)))=={'status':"'Pending'",'creation':"['<', frappe.utils.add_days(frappe.utils.now(), -days)]"}
    src=r/'flow/api/api.py';notify=next(n for n in ast.parse(src.read_text()).body if isinstance(n,ast.FunctionDef) and n.name=='_notify_share')
    call=next(n for n in notify.body if isinstance(n,ast.Expr) and isinstance(n.value,ast.Call) and getattr(n.value.func,'id',None)=='enqueue_create_notification')
    # Evaluate only the data dictionary. The enqueue call and all external functions are not run.
    mapping=call.value.args[1];assert isinstance(mapping,ast.Dict)
    for lang in ('en','ru'):
        tx=lambda k:tr(k,lang=lang)
        for title in ['Класс 5-Б','']:
            env={'_':tx,'frappe':S(bold=lambda s:'<b>'+s+'</b>',session=S(user='DEMO-USER')),'get_fullname':lambda _: 'Test Sender','doc':S(name='CHAT-7',title=title),'escape_html':html.escape,'get_url':lambda path:path}
            result=eval(compile(ast.Expression(mapping),str(src),'eval'),env)
            assert result['type']=='Share' and result['document_type']=='Flow Session' and result['document_name']=='CHAT-7' and result['link']=='/flow/s/CHAT-7'
            name=title or tx('Untitled chat')
            assert result['subject']==(f'Пользователь <b>Test Sender</b> открыл вам доступ к чату <b>{name}</b>' if lang=='ru' else f'<b>Test Sender</b> shared the chat <b>{name}</b> with you')
