"""Cross-check every saved metadata witness; test canonical field and enum values on the pinned stock source."""
import csv,json,sys
from pathlib import Path
from verify_rebuilt_education import ROOT,APPS,check_sources
def run(apps):
    lock=json.loads((ROOT/'deploy/stack.lock.json').read_text())['apps'];check_sources(apps,{k:lock[k]['commit'] for k in APPS},False)
    B=ROOT/'docs/localization/next'
    with (B/'core-metadata.tsv').open(newline='') as f:pairs={(r['context'],r['source']):r['russian'] for r in csv.DictReader(f,delimiter='\t')}
    with (B/'core-metadata-witness.tsv').open(newline='') as f:rs=list(csv.DictReader(f,delimiter='\t'))
    assert len(rs)==62 and len(pairs)==61
    for r in rs:
        obj=json.loads((apps/r['app']/r['path']).read_text());key=r['reference'].split('/')
        if len(key)==1:val=obj[key[0]]
        elif key[0]=='fields':
            df=next(q for q in obj['fields'] if q['fieldname']==key[1]);val=df[key[2]]
        elif key[0]=='items':
            df=obj['items'][int(key[1])];val=df[key[2]]
        else:raise AssertionError(key)
        assert val==r['source'] and pairs[r['context'],val]==r['russian']
        if r['reference']=='fields/svg/label':assert df['fieldtype']=='Code' and df['options']=='HTML'
        if r['reference'] in ('fields/web_form_values/description','fields/doc_values/description'):
            example=lambda s:json.loads(s.split('<code>')[1].split('</code>')[0]);assert example(val)==example(r['russian'])
        if r['reference']=='label' and obj['doctype']=='Number Card':
            assert obj['function']=='Count' and obj['document_type']=='User';filters=json.loads(obj['filters_json'])
            assert ['User','enabled','=',1] in filters
            assert ['User','user_type','=',{'Total System Users':'System User','Total Website Users':'Website User'}[val]] in filters
    assert ('Page','Frappe UI') not in pairs
    page=json.loads((apps/'frappe/frappe/core/doctype/page/page.json').read_text())
    assert 'Frappe UI' in next(f for f in page['fields'] if f['fieldname']=='type')['options'].splitlines()
    assert ('','Security.txt') not in pairs and pairs['Security Settings','Security.txt']=='Файл security.txt'
    print('62/62 actual stored source descriptions, captions and routes; unchanged raw SVG, Frappe UI, defaults, filter values and two JSON structures.')
if __name__=='__main__':run(Path(sys.argv[1]))
