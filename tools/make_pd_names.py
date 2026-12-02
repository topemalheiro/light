"""Write light/pd_names.txt: the object names a box in plugdata resolves to before it looks
for an abstraction file (vanilla Pd, ELSE, cyclone, pdlua and plugdata's own), taken from
plugdata's object reference (Resources/Documentation/*/*.json, each with its title and
aliases). Light gives a C function whose name is on the list a file name of its own
(fn.swap.pd), since [swap] would make Pd's [swap] instead of the function.
    python3 tools/make_pd_names.py [PLUGDATA_DIR]    default: the plugdata repo Light sits in
Only names that are also C identifiers are kept: the others can't clash."""
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
root = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE.parent.parent
docs = root / 'Resources' / 'Documentation'
names = set()
for lib in ('vanilla', 'ELSE', 'cyclone', 'pdlua', 'plugdata'):
    for f in sorted((docs / lib).glob('*.json')):
        title = json.loads(f.read_text()).get('title') or []
        for t in [title] if isinstance(title, str) else title:
            for n in (t, t.split('/')[-1]):
                if re.fullmatch(r'[A-Za-z_]\w*', n):
                    names.add(n)
# vanilla's classes the reference leaves out (inlet, table, namecanvas, ...): from Pd's source
for c in sorted((root / 'Libraries' / 'pure-data' / 'src').glob('*.c')):
    for m in re.finditer(r'(?:class_new|class_addcreator)\s*\(\s*(?:\([^)]*\)\s*)?(?:\w+\s*,\s*)?'
                         r'gensym\("([^"]+)"\)', c.read_text(errors='replace')):
        if re.fullmatch(r'[A-Za-z_]\w*', m.group(1)):
            names.add(m.group(1))
out = HERE / 'light' / 'pd_names.txt'
out.write_text('# made by tools/make_pd_names.py from plugdata\'s object reference: do not edit\n'
               + '\n'.join(sorted(names)) + '\n')
print('%d names -> %s' % (len(names), out))
