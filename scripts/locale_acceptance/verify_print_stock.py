"""Exercise original Version payload composition in memory; never insert a real Version."""
from pathlib import Path
from types import SimpleNamespace as N
import json
from verify_optional_metadata import records
from verify_rebuilt_education import original
def group():
    a=records('print-stock.tsv');e=records('print-stock-existing.tsv');w=records('print-stock-witness.tsv')
    assert len(a)==1034 and len(e)==2 and len(w)==1094
    assert {(x['context'],x['source']) for x in a+e}=={(x['context'],x['source']) for x in w}
    assert {x['source'] for x in e}=={'{0} used','BOM {0} not found'} and not any((not r['context'] and r['source'] in {'Applied','Chromium','Print Designer'}) for r in a)
    return a,e
def run(apps,trans):
    c=apps/'frappe/frappe/printing/doctype/print_format/print_format.py'
    for lang in ('ru','en'):
        for lab,kind in [('Sample <tag>','Manual'),(None,'Save & Apply')]:
            captured={}
            def fake(doc):captured.update(doc);return N(insert=lambda **kwargs:None)
            from html import escape
            f=original(c,['_record_version'],{'_':lambda k:trans(k,lang=lang),'VERSION_KEY':'print_format_version','frappe':N(get_doc=fake,as_json=json.dumps,bold=lambda x:'<b>'+escape(x)+'</b>')})['_record_version']
            fields={'layout':{'columns':['value_key']},'raw_status':'Applied'};f(N(doctype='Print Format',name='PRINT-ABC'),kind,fields,lab)
            assert captured['doctype']=='Version' and captured['ref_doctype']=='Print Format' and captured['docname']=='PRINT-ABC'
            box=json.loads(captured['data']);assert box['print_format_version']=={'type':kind,'label':lab,'fields':fields}
            if lab:assert box['comment']==(('сохранена версия «<b>Sample &lt;tag&gt;</b>»' if lang=='ru' else 'saved version <b>Sample &lt;tag&gt;</b>'))
            else:assert box['comment']==('применён черновик из редактора' if lang=='ru' else 'applied the editor draft')
