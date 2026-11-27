"""Make what a patch printed in Pd and what the C program printed comparable, line by line.

Pd prints the program's lines through [print stdout] (PdRun.lines has them without the
'stdout: ' prefix) and the lesson tests' lines through [print test] ('test: ...', kept
whole); the native run prints the same lines with printf and light/shim/light_munit.c.
normalise_pd() and normalise_c() put every line through the same steps, so lines that were
equal stay equal:

1. undo the escapes Pd's print adds to symbols (m_atom.c atom_string): '\\,' '\\;' '\\$'
   '\\\\' and '\\ ' become the plain character;
2. runs of spaces (and tabs) become one space, and the line's ends are trimmed;
3. a lone 'bang' is an empty line: [print] prints 'bang' for an empty message;
4. every number is re-rendered the way Pd prints a float, '%g' of the value rounded to a
   32-bit float, so C's 0.200000 and Pd's 0.2 both read 0.2, and 1234567 reads 1.23457e+06
   on both sides. Integers then match exactly. A number counts wherever it stands on its
   own, also inside a word such as 'start=5,' (Pd puts a float into a symbol with the same
   '%g'), but not as part of a name ('test_1', 'x2') or of a dotted run ('1.2.3').

A 'test: ...' line keeps its prefix; steps 1, 2 and 4 apply to the rest of it.
compare() then wants the two normalised lists to be equal and returns a diff when not.
"""

from __future__ import annotations

import difflib
import math
import re
import struct

TEST_PREFIX = 'test:'
_ESCAPED = frozenset(',;$\\ ')
_SPACES = re.compile(r'[ \t]+')
_NUMBER = re.compile(r'(?<![\w.])[-+]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][-+]?\d+)?(?!\w|\.\d)',
                     re.ASCII)


def unescape(text: str) -> str:
    """Drop the backslash Pd's print puts before ',' ';' '$' '\\' and ' '."""
    if '\\' not in text:
        return text
    out, i, n = [], 0, len(text)
    while i < n:
        ch = text[i]
        if ch == '\\' and i + 1 < n and text[i + 1] in _ESCAPED:
            out.append(text[i + 1])
            i += 2
        else:
            out.append(ch)
            i += 1
    return ''.join(out)


def float32(value: float) -> float:
    """value rounded to the nearest 32-bit float, Pd's t_float (inf beyond its range)."""
    try:
        return struct.unpack('<f', struct.pack('<f', value))[0]
    except OverflowError:
        return math.copysign(math.inf, value)


def pd_number(value: float) -> str:
    """A number as Pd prints a float: '%g' of its 32-bit value."""
    return '%g' % float32(value)


def renumber(text: str) -> str:
    """Re-render every number in text with pd_number()."""
    return _NUMBER.sub(lambda m: pd_number(float(m.group())), text)


def _clean(text: str) -> str:
    return renumber(_SPACES.sub(' ', unescape(text)).strip(' '))


def normalise_line(line: str) -> str:
    if line == TEST_PREFIX or line.startswith(TEST_PREFIX + ' '):
        rest = _clean(line[len(TEST_PREFIX):])
        return TEST_PREFIX + ' ' + rest if rest else TEST_PREFIX
    text = _clean(line)
    return '' if text == 'bang' else text


def normalise_c(lines) -> list[str]:
    """The native run's lines (CRun.stdout, or a CRun) in comparable form."""
    if hasattr(lines, 'stdout') and not isinstance(lines, (str, list, tuple)):
        lines = lines.stdout
    return [normalise_line(line) for line in lines]


def normalise_pd(run) -> list[str]:
    """The Pd run's lines in comparable form. run: a PdRun (its .lines, the stdout and test
    lines in order; .stdout for a PdRun without .lines) or a list of such lines."""
    if isinstance(run, (list, tuple)):
        lines = run
    else:
        lines = getattr(run, 'lines', None) or run.stdout
    return [normalise_line(line) for line in lines]


def compare(c_lines, pd_lines) -> tuple[bool, str]:
    """Compare normalised lines (from normalise_c and normalise_pd). Returns (ok, diff):
    diff is a unified diff from C ('-') to Pd ('+'), empty when ok."""
    c_lines, pd_lines = list(c_lines), list(pd_lines)
    if c_lines == pd_lines:
        return True, ''
    diff = difflib.unified_diff(c_lines, pd_lines, fromfile='c', tofile='pd', lineterm='')
    return False, '\n'.join(diff)
