import csv,hashlib,io,json,unittest
from otkrytie import __version__
from pathlib import Path
from babel.messages.pofile import read_po
ROOT=Path(__file__).resolve().parents[1];S=ROOT/'docs/localization/next'
class RebuiltEducationCore(unittest.TestCase):
    def test_dev7_prefix_is_bit_identical_except_version(self):
        p=(ROOT/'otkrytie/locale/ru.po').read_bytes()
        base=p.split(b'\n#. Otkrytie dev8 reconstructed Education and native forms\n',1)[0].replace(('Project-Id-Version: Otkrytie '+__version__).encode(),b'Project-Id-Version: Otkrytie 0.1.0.dev7')
        self.assertEqual(hashlib.sha256(base).hexdigest(),'b28a927fecdf48eff12cd2a2275c090fafce5e2afbbb07df7e5d60e42b863a36')
    def test_pinned_new_rows_and_exceptions(self):
        with (S/'education-core.tsv').open(newline='') as f:pairs={r['source']:r['russian'] for r in csv.DictReader(f,delimiter='\t')}
        with (S/'education-core-witness.tsv').open(newline='') as f:w=list(csv.DictReader(f,delimiter='\t'))
        self.assertEqual(len(pairs),41);self.assertEqual(set(pairs),{r['key'] for r in w})
        self.assertEqual(sum(r['app']=='education' for r in w),42)
        with (ROOT/'otkrytie/locale/ru.po').open('rb') as f:cat=read_po(f,abort_invalid=True)
        for k,s in pairs.items():self.assertEqual(cat.get(k).string,s)
        for k in ('Applied','Term','Nationality'):self.assertNotIn(k,pairs)
        self.assertEqual({r['reference'] for r in w if r['key']=='Condition Examples'},{'fields/html_7/html_options','fields/html_condition/html_options'})
    def test_historical_measurement_and_host_scope_are_explicit(self):
        j=json.loads((S/'education-core-recount.json').read_text())
        self.assertFalse(j['runtime_coverage_known']);self.assertEqual(j['visible_metadata_rows'],21736)
        self.assertEqual(j['static_gates']['visible_missing'],955)
        self.assertEqual(j['apps']['education']['code_candidates']['missing'],2)
