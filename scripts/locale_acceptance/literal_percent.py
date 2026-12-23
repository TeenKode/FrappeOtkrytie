"""Babel recognizes '% o' in '% of' as an octal formatter. These stock UI texts never use Python %. 
Check their exact witness, brace slots and all other Babel checks rather than ignoring failures."""
import csv,re
from pathlib import Path
from string import Formatter
from collections import Counter
def errors(catalog):
    p=Path(__file__).resolve().parents[2]/'docs/localization/next/literal-percent.tsv'
    with p.open(newline='') as f:rows=list(csv.DictReader(f,delimiter='\t'))
    known={(r['context'] or None,r['source']):r for r in rows};assert len(known)==12
    seen=set()
    for m in catalog:
        if not m.id:continue
        k=(m.context,m.id);r=known.get(k)
        if r is not None:
            assert r['russian']==m.string and Path(r['path']).suffix in {'.js','.ts','.vue','.json','.py'},k
            assert not re.search(r'%(?:\([^)]+\))?[#0+\-]*\d*(?:\.\d+)?[diouxXeEfFgGcrsa]',m.id+'\n'+m.string),k
            slots=lambda s:Counter((a,b,c) for _,a,b,c in Formatter().parse(s) if a is not None)
            assert slots(m.id)==slots(m.string),k
            seen.add(k);n=m.clone();n.id=n.id.replace('%','%%');n.string=n.string.replace('%','%%')
        else:n=m
        for err in n.check(catalog):yield (k,err)
    assert seen==set(known)
