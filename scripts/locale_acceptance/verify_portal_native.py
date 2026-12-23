"""Render original public email templates with fixed synthetic fields, offline."""
import ast,re
from jinja2 import Environment,StrictUndefined
from verify_optional_metadata import records
def group():
    a=records('portal-auth-print.tsv');b=records('portal-auth-print-witness.tsv');assert len(a)==209 and len(b)==233
    assert {r['source'] for r in a}=={r['source'] for r in b}
    x=records('explorer-and-webform.tsv');xx=records('explorer-and-webform-witness.tsv');assert len(x)==57 and len(xx)==66
    assert {r['source'] for r in x}=={r['source'] for r in xx}
    h=records('hr-telemetry-display.tsv');assert len(h)==2
    return a+x+h,records('desk-widget-erratum.tsv')
def run(apps,tr):
    root=apps/'frappe/frappe';loc=root/'templates/emails'
    seen=[]
    for lang in ('en','ru'):
        tx=lambda s:tr(s,lang=lang)
        ev=Environment(undefined=StrictUndefined)
        for n in [1,2,5,21]:
            demo=dict(_=tx,minutes=n,expiry_days=n,expiry_minutes=n,link='https://example.invalid/app-test/demo-7',app_name='TEST-APP',invite_link='https://example.invalid/accept/demo-9',title='TEST-TEAM',invited_by='DEMO-USER',code='123456',date_and_time='10:35',ip_address='192.0.2.128',site_url='https://example.invalid',first_name='DEMO',user='test@example.invalid')
            for f in ('login_with_email_link','verification_code','user_invitation','password_reset','new_user','administrator_logged_in','user_invitation_cancelled','user_invitation_expired'):
                page=ev.from_string((loc/(f+'.html')).read_text()).render(**demo);seen.append((f,lang,n))
                if f in {'login_with_email_link','password_reset','new_user','user_invitation'}:
                    href=demo['invite_link' if f=='user_invitation' else 'link'];assert 'href="'+href+'"' in page
                if f in {'login_with_email_link','password_reset'}:assert (tx('The link expires in 1 minute.') if n==1 else tx('The link expires in {0} minutes.').format(n)) in page
                if f=='login_with_email_link' and lang=='ru':assert 'Сам по себе запрос не означает' in page and 'ничего не угрожает' not in page
                if f=='verification_code':
                    assert '123456' in page and (tx('It expires in 1 minute.') if n==1 else tx('It expires in {0} minutes.').format(n)) in page
                if f=='user_invitation':
                    assert 'TEST-TEAM' in page and 'DEMO-USER' in page
                    assert (tx('This invitation expires in 1 day.') if n==1 else tx('This invitation expires in {0} days.').format(n)) in page
                if f=='administrator_logged_in':assert '192.0.2.128' in page and '10:35' in page
    assert len(seen)==64
    p=root/'utils/print_format_generator.py';node=next(n for n in ast.walk(ast.parse(p.read_text())) if isinstance(n,ast.If) and any(isinstance(t,ast.Constant) and t.value=='Barcode value must be text under 2000 characters' for t in ast.walk(n)))
    valid=lambda v:not eval(compile(ast.Expression(node.test),str(p),'eval'),{'value':v})
    assert all(valid('A'*n)==(n<=2000) for n in (1999,2000,2001))
