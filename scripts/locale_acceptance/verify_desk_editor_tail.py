"""Exact template output, including field-to-value spacing and untouched form routes."""
from jinja2 import Environment
from types import SimpleNamespace as N
from verify_optional_metadata import records
def group():
    a=records('desk-editor-tail.tsv');w=records('desk-editor-tail-witness.tsv');assert len(a)==302 and len(w)==321
    assert {(r['context'],r['source']) for r in a}=={(r['context'],r['source']) for r in w}
    assert {r['source'] for r in a if r['russian'].endswith('\xa0')}=={'Salary Structure:','Assignment Date:','Income Tax Slab:'}
    return a
def run(apps,tr):
    template=Environment(autoescape=True).from_string((apps/'hrms/hrms/payroll/report/employee_ctc_break_up/employee_profile_card.html').read_text())
    for lang in ('en','ru'):
        translate=lambda s:tr(s,lang=lang)
        ctx=dict(_=translate,frappe=N(utils=N(get_abbr=lambda _:'JD')),employee_name='TEST',assignment_date='13.12.2030',salary_structure='A&B',per_cycle='Monthly')
        for slab in ('','B < C'):
            page=template.render(income_tax_slab=slab,**ctx)
            for k,v in [('Salary Structure: ','A&amp;B'),('Assignment Date: ','13.12.2030'),('Income Tax Slab: ','B &lt; C')]:
                label=translate(k);assert (label+v in page)==(bool(slab) if k.startswith('Income') else True)
                if lang=='ru':assert label.endswith('\xa0')
