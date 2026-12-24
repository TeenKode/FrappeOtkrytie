"""Bind the additive native catalogue to exact accepted providers, immutable origins, and known duplicates."""
import csv,json,hashlib,sys
from pathlib import Path
from verify_optional_metadata import records
from verify_rebuilt_education import ROOT
def check(apps):
    B=ROOT/'docs/localization/next';papers=json.loads((B/'accepted-provenance.json').read_text())
    assert (papers['total_contributions'],papers['distinct_from_packets'],papers['already_in_R03'],papers['added'],papers['witnesses'])==(1530,1524,4,1520,1716)
    manifest=records('accepted-layers.tsv');added={(r['context'],r['source']):r['russian'] for r in manifest};assert len(added)==1520
    duplicate=records('accepted-duplicates.tsv');old={(r['context'],r['source']):r['russian'] for r in duplicate if r['already_in_previous']=='True'}
    assert set(old)=={('','Agents'),('','Editor'),('','Knowledge'),('Appointment Booking Settings','Agents')}
    targets=added|old; e=records('accepted-witness.tsv')
    assert {(r['key_context'],r['source']) for r in e}==set(targets)
    for r in e:
        src=apps/r['app']/r['path'];assert src.exists(),r
        if r['reference'].startswith('line:'):
            n=int(r['reference'].split(':')[1]);assert 0<n<=len(src.read_bytes().splitlines()),r
    assert len(e)==1716 and sum(r['batch']=='FE' for r in e)==1160
    # Babel guesses Python's %o/%c/%i for literal percent signs followed by
    # English prose. Defend the narrow waiver with the pinned actual UI text.
    for rr in records('literal-percent.tsv'):
        ref=rr['reference'];src=apps/rr['app']/rr['path'];text=src.read_text()
        if ref.startswith('line:'):
            n=int(ref.split(':')[1]);near='\n'.join(text.splitlines()[max(0,n-5):n+4])
            assert rr['source'] in near and ('__(' in near.replace(' ','') or src.suffix=='.py' and '_(' in near),rr
        else:
            from verify_optional_metadata import source
            assert source(rr,apps)==rr['source'],rr
    cards=[r for r in e if r['category']=='visible_metadata' and r['reference']=='label' and r['source'].startswith('Number of Employees on Leave (')]
    assert len(cards)==2
    for r in cards:
        d=json.loads((apps/r['app']/r['path']).read_text());assert d['name']==d['label']==r['source'] and d['document_type']=='Leave Application' and d['function']=='Count'
        f=json.loads(d['filters_json']);assert ['Leave Application','status','=','Approved'] in f and ['Leave Application','docstatus','=','1'] in f
        if '(Today)' in r['source']:
            dyna=json.loads(d['dynamic_filters_json']);assert {tuple(row[1:3]) for row in dyna}>={('from_date','<='),('to_date','>=')}
        else:assert ['Leave Application','from_date','Timespan','this month'] in f
    return manifest
if __name__=='__main__':print(len(check(Path(sys.argv[1]))),'new pairs pinned to accepted packets')
