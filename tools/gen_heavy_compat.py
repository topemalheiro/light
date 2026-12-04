#!/usr/bin/env python3
"""Write light/heavy_compat.py: the objects plugdata's Compiled mode (Heavy) accepts.

plugdata only lets a patch into Compiled mode when every box is on the list in its
Source/Heavy/CompatibleObjects.h. Light has to work in two plugdata builds whose lists
differ, so it may only use the names both accept:

    F  the plugdata build this repo sits in (its Libraries folder)
    P  the PgD4S build: --p PATH, or the PGD4S environment variable set to the PgD4S folder

This reads every string literal of every name array in both headers (F declares them as
StackArray<SmallString, N>, P as StringArray; commented-out entries are skipped) and writes
light/heavy_compat.py with ALLOWED (the intersection), F_ONLY and P_ONLY, so Light never
needs the headers at run time.

    python3 tools/gen_heavy_compat.py           regenerate light/heavy_compat.py
    python3 tools/gen_heavy_compat.py --check   exit 1 if light/heavy_compat.py is out of date
    --f PATH / --p PATH                         use other copies of the two headers
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path
from typing import NamedTuple

REPO = Path(__file__).resolve().parent.parent
OUT = REPO / 'light' / 'heavy_compat.py'
DEFAULT_F = (REPO / '..' / '..' / 'Source' / 'Heavy' / 'CompatibleObjects.h').resolve()
_PGD4S = os.environ.get('PGD4S')
DEFAULT_P = Path(_PGD4S, 'Source', 'Heavy', 'CompatibleObjects.h') if _PGD4S else None

# 'TYPE NAME = { ... };' (comments already removed); the arrays that hold string literals
# are the name arrays, whatever their type is called
_ARRAY = re.compile(r'(?P<decl>[^;{}]*?)\b(?P<name>\w+)\s*=\s*\{(?P<body>[^{}]*)\}\s*;')
_STRING = re.compile(r'"((?:[^"\\\n]|\\.)*)"')
_SIZE = re.compile(r'StackArray\s*<[^,>]*,\s*(\d+)\s*>')
_ADDED = re.compile(r'\.\s*(?:add_array|addArray)\s*\(\s*(\w+)\s*\)')


class Header(NamedTuple):
    arrays: dict[str, list[str]]  # array name -> its names, in order
    added: list[str]              # the arrays the header adds to the list it checks against
    sizes: dict[str, int]         # declared sizes (StackArray<SmallString, N>)


def strip_comments(text: str) -> str:
    """C++ source without its // and /* */ comments; string literals are kept as they are
    (a '//' inside quotes is not a comment) and so is every newline."""
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if c in '"\'':
            j = i + 1
            while j < n and text[j] != c and text[j] != '\n':
                j += 2 if text[j] == '\\' else 1
            out.append(text[i:j + 1])
            i = j + 1
        elif text.startswith('//', i):
            j = text.find('\n', i)
            i = n if j < 0 else j
        elif text.startswith('/*', i):
            j = text.find('*/', i + 2)
            end = n if j < 0 else j + 2
            out.append(' ' + '\n' * text.count('\n', i, end))
            i = end
        else:
            out.append(c)
            i += 1
    return ''.join(out)


def parse_header(text: str) -> Header:
    """Read the name arrays of a CompatibleObjects.h. Raises ValueError when an array holds
    something other than string literals (a change this script would have to learn)."""
    code = strip_comments(text)
    arrays, sizes = {}, {}
    for m in _ARRAY.finditer(code):
        name, body = m.group('name'), m.group('body')
        if not _STRING.search(body):
            continue
        leftover = _STRING.sub('', body).replace(',', '').strip()
        if leftover:
            raise ValueError('array %s holds more than string literals: %r' % (name, leftover[:40]))
        arrays[name] = [re.sub(r'\\(.)', r'\1', s) for s in _STRING.findall(body)]
        size = _SIZE.search(m.group('decl'))
        if size:
            sizes[name] = int(size.group(1))
    return Header(arrays, _ADDED.findall(code), sizes)


def header_names(path) -> tuple[set[str], list[str]]:
    """The names one header's isCompatible() accepts, plus notes worth printing. When the
    header adds its arrays one by one (initialiseCompatibleObjects), exactly those count;
    otherwise every array does."""
    h = parse_header(Path(path).read_text(encoding='utf-8'))
    if not h.arrays:
        raise ValueError('%s: no name arrays found' % path)
    missing = [a for a in h.added if a not in h.arrays]
    if missing:
        raise ValueError('%s adds arrays this script could not read: %s' % (path, ', '.join(missing)))
    used = h.added or list(h.arrays)
    notes = [] if h.added else ['no add_array/addArray calls found: every array counts']
    notes += ['array %s is never added to the list, so it does not count' % a
              for a in h.arrays if a not in used]
    notes += ['array %s is declared with %d slots but lists %d names' % (a, n, len(h.arrays[a]))
              for a, n in h.sizes.items() if n != len(h.arrays[a])]
    return {name for a in used for name in h.arrays[a]}, notes


def _frozenset(name: str, values) -> str:
    if not values:
        return '%s = frozenset()\n' % name
    return '%s = frozenset({\n%s})\n' % (name, ''.join('    %r,\n' % v for v in sorted(values)))


def render(f_names: set[str], p_names: set[str]) -> str:
    """The text of light/heavy_compat.py."""
    return (
        '"""plugdata\'s Compiled-mode (Heavy) object names, as a snapshot: Light needs no plugdata\n'
        'source at run time.\n'
        '\n'
        'GENERATED by tools/gen_heavy_compat.py from Source/Heavy/CompatibleObjects.h of two builds:\n'
        '  F: plugdata, the build this repo sits in  (%d names)\n'
        '  P: PgD4S (--p, or the PGD4S environment variable)  (%d names)\n'
        "Don't edit it by hand. When either header changes, regenerate it from the repo folder:\n"
        '  python3 tools/gen_heavy_compat.py\n'
        '(tests/unit/test_compat.py fails while it is out of date.)\n'
        '\n'
        'ALLOWED: the names both builds accept (the intersection), the only ones Light may use.\n'
        'F_ONLY, P_ONLY: names only one build accepts, so Light must not use them.\n'
        '"""\n'
        '\n'
        '%s\n%s\n%s'
    ) % (len(f_names), len(p_names), _frozenset('ALLOWED', f_names & p_names),
         _frozenset('F_ONLY', f_names - p_names), _frozenset('P_ONLY', p_names - f_names))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description='Write light/heavy_compat.py from the two '
                                             'CompatibleObjects.h headers.')
    ap.add_argument('--f', default=str(DEFAULT_F), help='the plugdata CompatibleObjects.h (F)')
    ap.add_argument('--p', default=str(DEFAULT_P) if DEFAULT_P else None,
                    help='the PgD4S CompatibleObjects.h (P); default: from the PGD4S environment variable')
    ap.add_argument('--out', default=str(OUT), help='where to write the snapshot')
    ap.add_argument('--check', action='store_true', help='only say whether the snapshot is up to date')
    args = ap.parse_args(argv)

    if args.p is None:
        print('gen_heavy_compat: give --p PATH, or set PGD4S to the PgD4S folder', file=sys.stderr)
        return 2
    f_path, p_path = Path(args.f).resolve(), Path(args.p).resolve()
    sets = []
    for label, path in (('F', f_path), ('P', p_path)):
        if not path.is_file():
            print('gen_heavy_compat: %s header not found: %s' % (label, path), file=sys.stderr)
            return 2
        names, notes = header_names(path)
        for note in notes:
            print('%s: %s' % (label, note), file=sys.stderr)
        sets.append(names)
    f, p = sets
    text = render(f, p)

    out = Path(args.out)
    if args.check:
        if not out.is_file() or out.read_text(encoding='utf-8') != text:
            print('%s is out of date: run python3 tools/gen_heavy_compat.py' % out, file=sys.stderr)
            return 1
        print('%s is up to date' % out)
        return 0
    out.write_text(text, encoding='utf-8')
    print('wrote %s: %d names allowed; F only: %s; P only: %s'
          % (out, len(f & p), ', '.join(sorted(f - p)) or '-', ', '.join(sorted(p - f)) or '-'))
    return 0


if __name__ == '__main__':
    sys.exit(main())
