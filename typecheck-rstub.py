#!/usr/bin/env python3
"""Generate a stub R.java (names only) for a package from an Android res/ dir, for type checks."""
import os, re, sys, xml.etree.ElementTree as ET
res, pkg, out = sys.argv[1], sys.argv[2], sys.argv[3]
types = {}
for d in os.listdir(res):
    base = d.split('-')[0]
    p = os.path.join(res, d)
    for f in os.listdir(p):
        if base == 'values':
            for el in ET.parse(os.path.join(p, f)).getroot():
                t = {'string-array': 'array', 'integer-array': 'array', 'plurals': 'plurals'}.get(el.tag, el.tag)
                n = el.get('name')
                if n:
                    types.setdefault(t, set()).add(n.replace('.', '_'))
        else:
            types.setdefault(base, set()).add(f.split('.')[0])
            if base == 'layout':
                types.setdefault('id', set()).update(re.findall(r'"@\+id/(\w+)"', open(os.path.join(p, f)).read()))
os.makedirs(os.path.dirname(out), exist_ok=True)
with open(out, 'w') as o:
    o.write(f'package {pkg};\npublic final class R {{\n')
    i = 0x7f000000
    for t, names in sorted(types.items()):
        o.write(f'  public static final class {t} {{\n')
        for n in sorted(names):
            i += 1
            o.write(f'    public static final int {n} = {i};\n')
        o.write('  }\n')
    o.write('}\n')
