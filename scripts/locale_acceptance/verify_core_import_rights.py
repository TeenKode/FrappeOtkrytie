"""Source-grounded display-only checks. No mail, permission change or site."""
import ast,csv,json,subprocess,html
from types import SimpleNamespace as S
from jinja2 import Environment,StrictUndefined
from verify_optional_metadata import records
from verify_rebuilt_education import ROOT
def group(apps):
    rows=records('core-import-rights.tsv');w=records('core-import-rights-witness.tsv')
    assert len(rows)==201 and len(w)==207 and {r['source'] for r in rows}=={r['source'] for r in w}
    assert not {r['source'] for r in rows}&{'-','.csv, .xlsx'}
    for r in w:
        source=(apps/r['app']/r['path']).read_text()
        if r['reference']=='fields/import_log_heading/html_options':
            field=next(x for x in json.loads(source)['fields'] if x['fieldname']=='import_log_heading')
            assert field['fieldtype']=='HTML' and field['options']==r['source']
            continue
        lines=source.splitlines();idx=int(r['reference'].removeprefix('line:'))-1
        # Babel sometimes anchors the array argument at the next line; pinpoint the literal nearby.
        region=' '.join(n.strip() for n in lines[max(0,idx-4):idx+5])
        assert r['source'] in region or json.dumps(r['source'],ensure_ascii=False)[1:-1] in region,(r['path'],r['reference'],r['source'])
    return rows
def run(apps,tr):
    pr=apps/'frappe/frappe';inv=pr/'core/api/user_invitation.py'
    statuses=next(f['options'].splitlines() for f in json.loads((pr/'core/doctype/user_invitation/user_invitation.json').read_text())['fields'] if f['fieldname']=='status');assert set(statuses)=={'Pending','Accepted','Expired','Cancelled'}
    fn=next(n for n in ast.parse(inv.read_text()).body if isinstance(n,ast.FunctionDef) and any(isinstance(s,ast.Constant) and s.value=='Only pending invitations can be resent' for s in ast.walk(n)))
    guard=next(n for n in fn.body if isinstance(n,ast.If) and ast.unparse(n.test)=="invitation.status != 'Pending'")
    assert ast.unparse(fn.body[fn.body.index(guard)+1])=='invitation.send_invitation_mail()'
    mix=pr/'core/doctype/communication/mixins.py';note=next(n for n in ast.walk(ast.parse(mix.read_text())) if isinstance(n,ast.FunctionDef) and n.name=='get_inbound_notification')
    for lang in ('en','ru'):
        tx=lambda s:tr(s,lang=lang)
        for st in statuses:
            errors=[];env={'invitation':S(status=st),'_':tx,'frappe':S(throw=lambda **kw:errors.append(kw['msg']))}
            exec(compile(ast.Module([guard],[]),str(inv),'exec'),env)
            assert errors==([] if st=='Pending' else [tx('Only pending invitations can be resent')])
        env={'_':tx,'escape_html':html.escape,'get_title':lambda t,n:'Пример A','get_title_html':lambda t:'<em>'+t+'</em>','get_url_to_form':lambda t,n:'/desk/communication/'+n}
        captured={}
        tpl=Environment(undefined=StrictUndefined).from_string((pr/'templates/emails/new_email_notification.html').read_text())
        def render(data):captured.update(data);return tpl.render(_=tx,**data)
        env['frappe']=S(get_template=lambda p:S(render=render),bold=lambda s:'<b>'+s+'</b>')
        exec(compile(ast.Module([note],[]),str(mix),'exec'),env)
        obj=S(reference_doctype='DEMO-TYPE',reference_name='DEMO-42',content='UNMODIFIED',get_mail_sender_with_displayname=lambda:'DEMO Sender')
        out=env['get_inbound_notification'](obj)
        assert captured['doc_link']=='/desk/communication/DEMO-42' and captured['content']=='UNMODIFIED'
        assert captured['body_content']==('<b>DEMO Sender</b> sent an email on <b>DEMO-TYPE</b> <em>Пример A</em>' if lang=='en' else 'Письмо от <b>DEMO Sender</b> по документу <b>DEMO-TYPE</b> <em>Пример A</em>')
        assert '<p>'+captured['body_content']+'</p>' in out['content'] and '<blockquote>' in out['content'] and 'UNMODIFIED' in out['content']
        assert 'href="/desk/communication/DEMO-42">'+tx('Open Document')+'</a>' in out['content']
        assert (tx('Replies to this email do not reach {0}. To reply, open the document.').format('DEMO Sender')) in out['content']
