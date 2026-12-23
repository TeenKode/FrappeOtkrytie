"""Test the exact Frappe exception and actual accounting phrase, without a site."""
import ast,json,csv
from pathlib import Path
from collections import Counter
from verify_optional_metadata import records
def verify(apps,trans):
    emp='Employee Advance';rs=records('desk-primary-witness.tsv')
    assert Counter(r['category'] for r in rs if r['source']==emp)=={'internal_id':3,'catalog_candidate':1,'visible_metadata':5}
    doc=json.loads((apps/'hrms/hrms/hr/doctype/employee_advance/employee_advance.json').read_text());fields={f['fieldname']:f for f in doc['fields']}
    assert doc['name']==emp and fields['advance_amount']['fieldtype']=='Currency' and fields['advance_amount']['description']=='Amount of expense'
    assert {'purpose','paid_amount','claimed_amount','return_amount','repay_unclaimed_amount_from_salary'}<=fields.keys()
    p=apps/'erpnext/erpnext/controllers/accounts_controller.py'
    tree=ast.parse(p.read_text());key='Overbilling of {} ignored because you have {} role.'
    node=next(n for n in ast.walk(tree) if isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and n.func.attr=='format' and isinstance(n.func.value,ast.Call) and any(isinstance(a,ast.Constant) and a.value==key for a in n.func.value.args))
    assert [a.id for a in node.args]==['total_overbilled_amt','role_allowed_to_overbill']
    for lang in ['en','ru']:
        s=eval(compile(ast.Expression(node),str(p),'eval'),{'_':lambda x:trans(x,lang=lang),'total_overbilled_amt':'125.75','role_allowed_to_overbill':'ROLE-ID'})
        assert s==('Превышение суммы счёта на 125.75 разрешено вашей ролью «ROLE-ID».' if lang=='ru' else 'Overbilling of 125.75 ignored because you have ROLE-ID role.')
