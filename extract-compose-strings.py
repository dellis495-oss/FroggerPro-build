#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Move plain Compose Text("literal") strings into the app's res/values/strings.xml.

    extract-compose-strings.py [--apply] <app_dir> <file.kt>...

With --templates, Text("Encrypt ${file.name}") becomes
Text(stringResource(R.string.encrypt_s, file.name)) with "Encrypt %1$s" in strings.xml, for
templates whose expressions contain no quotes or braces.
Each Text("...") whose literal has no $ template or backslash escape becomes
Text(stringResource(R.string.<key>)); identical texts share one key, and existing keys with
the same text are reused. Without --apply it only reports counts. Literals with templates are
left alone (they need format strings, a manual job). Used for the Kaeru apps on 2026-11-27.
"""
import html
import os
import re
import sys

argv = sys.argv[1:]
templates = '--templates' in argv
argv = [a for a in argv if a != '--templates']
apply = bool(argv) and argv[0] == '--apply'
args = argv[1:] if apply else argv
if len(args) < 2:
    sys.exit(__doc__)
app, files = args[0], args[1:]
res = os.path.join(app, 'res/values/strings.xml')
xml = open(res, encoding='utf-8').read()
existing = dict(re.findall(r'<string name="([a-z0-9_]+)"[^>]*>(.*?)</string>', xml, re.S))
by_value = {html.unescape(v.replace("\\'", "'").replace('\\"', '"')): k for k, v in existing.items()}
# R.string fields are Java identifiers, so a key may not be a Java keyword.
JAVA_KEYWORDS = set("""abstract assert boolean break byte case catch char class const continue
default do double else enum extends final finally float for goto if implements import instanceof
int interface long native new package private protected public return short static strictfp
super switch synchronized this throw throws transient try void volatile while true false null
var record yield sealed permits""".split())
PAT = re.compile(r'\bText\(\s*"((?:[^"\\$])+)"(?=\s*[,)])')
new = {}


def key_for(s):
    if s in by_value:
        return by_value[s]
    base = re.sub(r'[^a-z0-9]+', '_', s.lower()).strip('_')[:40].strip('_') or 'text'
    if base[0].isdigit():
        base = 's_' + base
    if base in JAVA_KEYWORDS:
        base += '_label'
    k, n = base, 2
    while k in existing or k in new:
        k, n = f'{base}_{n}', n + 1
    new[k] = s
    by_value[s] = k
    return k


def esc(s):
    s = (s.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
          .replace("'", "\\'").replace('"', '\\"'))
    if s[:1] in ('@', '?'):
        s = '\\' + s
    return s


TPAT = re.compile(r'\bText\(\s*"((?:[^"\\])*\$(?:[^"\\])*)"(?=\s*[,)])')
TOKEN = re.compile(r'\$\{([^{}"]+)\}|\$([A-Za-z_][A-Za-z0-9_]*)')


def template_repl(m):
    lit = m.group(1)
    args_, parts, pos = [], [], 0
    for t in TOKEN.finditer(lit):
        seg = lit[pos:t.start()]
        if '$' in seg:
            return m.group(0)  # a stray $ (price, escaped dollar): not a plain template
        parts.append(seg.replace('%', '%%'))
        args_.append((t.group(1) or t.group(2)).strip())
        parts.append(f'%{len(args_)}$s')
        pos = t.end()
    rest = lit[pos:]
    if '$' in rest or not args_:
        return m.group(0)
    # Pure formatting ("${n}", "$k = $v", "${rssi} dBm") has nothing to translate: leave it.
    if not re.search(r'[A-Za-z]{4,}', ''.join(parts[::2]) + rest):
        return m.group(0)
    parts.append(rest.replace('%', '%%'))
    key = key_for_fmt(''.join(parts))
    return f'Text(stringResource(R.string.{key}, {", ".join(args_)})'


fmt_keys = set()


def key_for_fmt(fmt):
    k = key_for(fmt)
    fmt_keys.add(k)
    return k


total = 0
for f in files:
    src = open(f, encoding='utf-8').read()
    out, n = PAT.subn(lambda m: f'Text(stringResource(R.string.{key_for(m.group(1))})', src)
    if templates:
        before = out
        out = TPAT.sub(template_repl, out)
        n += sum(1 for _ in TPAT.finditer(before)) - sum(1 for _ in TPAT.finditer(out))
    total += n
    if apply and n:
        if 'import androidx.compose.ui.res.stringResource' not in out:
            out = re.sub(r'(\nimport [^\n]+)', r'\nimport androidx.compose.ui.res.stringResource\1', out, count=1)
        open(f, 'w', encoding='utf-8').write(out)
    if n:
        print(f'{f}: {n} literals')
if apply and new:
    lines = ''.join(
        '    <string name="{}"{}>{}</string>\n'.format(
            k, ' formatted="false"' if ('%' in v and k not in fmt_keys) else '', esc(v))
        for k, v in new.items())
    xml = xml.replace('</resources>', lines + '</resources>')
    open(res, 'w', encoding='utf-8').write(xml)
print(f'total {total} replacements, {len(new)} new strings')
