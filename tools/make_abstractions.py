#!/usr/bin/env python3
"""Make Light's c.* abstractions and their help files (abstractions/*.pd).

The .pd files in abstractions/ are written by this script: change the script, not the files,
then run

    python3 tools/make_abstractions.py            # write abstractions/*.pd
    python3 tools/make_abstractions.py --check    # exit 1 if a file on disk differs

tests/unit/test_abstractions.py fails when the files and this script disagree.

Every box inside an abstraction is on both of plugdata's Compiled-mode (Heavy) lists (ALLOWED
below), and the boxes are laid out with plugdata's own box sizes (light.pdgeom) so that none
overlap; geometry() reports overlaps, cords that cross and cords that run through a box.
"""

from __future__ import annotations

import argparse
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from light import pdfile, pdgeom  # noqa: E402

OUT_DIR = os.path.join(REPO, 'abstractions')

# Objects a c.* box may contain: the ones on both of plugdata's Compiled-mode lists (Heavy).
# Message boxes and comments are allowed too. Not allowed: array, value, makefilename, list,
# text, ELSE/cyclone objects and data structures. send/receive appear only in the string
# boxes (c.svar, c.sget, c.sset): Pd has no named storage for symbols but [s]/[r] into a
# [symbol], and they keep the patch itself free of [s]/[r].
ALLOWED = frozenset('''
    t trigger f float i int + - * / % div mod max min abs expr until sel select moses spigot
    route pack unpack print table tabread tabwrite inlet outlet loadbang change swap bang b
    symbol == != < > <= >= && || & | << >> clip wrap sqrt pow log exp delay del metro
    s send r receive
'''.split())

# The boxes' inlets and outlets, numbered left to right (Pd numbers an abstraction's
# [inlet]s and [outlet]s by their x position).
IOLETS = {
    'c.var': (['value (a bang: no initializer)'], []),
    'c.get': (['bang'], ['value']),
    'c.set': (['value'], []),
    'c.if': (['condition'], ['then', 'else']),
    'c.assert': (['condition'], ['passed', 'failed']),
    'c.while': (['run', 'condition'], ['body', 'condition request']),
    'c.dowhile': (['run', 'condition'], ['body', 'condition request']),
    'c.for': (['run', 'condition'], ['body', 'init', 'step', 'condition request']),
    'c.printf': (['message'], []),
    'c.exit': (['return value'], []),
    'c.return': (['value'], ['value']),
    'c.sizeof': (['bang'], ['size']),
    'c.typedef': ([], []),
    'c.svar': (['string (a bang: no initializer)'], []),
    'c.sget': (['bang'], ['string']),
    'c.sset': (['string'], []),
}

DEFAULT_LOOP_LIMIT = 100000  # settings.DEFAULTS['loop_limit']

ROW = 40  # px from one row of boxes to the next


# ---- geometry (plugdata's box sizes, from light.pdgeom)

_BINARY = {'+', '-', '*', '/', '%', 'div', 'mod', 'max', 'min', 'pow', '==', '!=', '<', '>',
           '<=', '>=', '&&', '||', '&', '|', '<<', '>>', 'f', 'float', 'i', 'int', 'until',
           'spigot', 'symbol', 'delay', 'del', 'metro', 'tabread4'}


def iolet_counts(box: pdfile.Box) -> tuple[int, int]:
    """(inlets, outlets) of a box as Pd makes it (only the classes Light uses need be exact)."""
    if box.kind == 'msg':
        return 1, 1
    if box.kind != 'obj' or not box.args:
        return 0, 0
    name, args = box.words[0], box.words[1:]
    if name in IOLETS:
        ins, outs = IOLETS[name]
        return len(ins), len(outs)
    if name == 'inlet':
        return 0, 1
    if name == 'outlet':
        return 1, 0
    if name in ('t', 'trigger'):
        return 1, max(len(args), 1)
    if name in ('sel', 'select', 'route'):
        n = max(len(args), 1)
        return (2, 2) if n == 1 else (1, n + 1)
    if name in ('moses', 'swap'):
        return 2, 2
    if name in _BINARY:
        return 2, 1
    if name == 'clip':
        return 3, 1
    if name == 'print':
        return 1, 0
    if name == 'loadbang':
        return 0, 1
    if name == 'table':
        return 0, 0
    if name == 'tabwrite':
        return 2, 0
    if name == 'pack':
        return max(len(args), 2), 1
    if name == 'unpack':
        return 1, max(len(args), 2)
    if name == 'expr':
        found = [int(n) for n in re.findall(r'\$[fis](\d+)', ' '.join(args))]
        return max(found + [1]), 1
    return 1, 1


def display_text(box: pdfile.Box) -> str:
    """The box's text as Pd shows it: no space before ',' and ';', a line break after ';'."""
    out = ''
    for w in box.words:
        if w in (',', ';'):
            out = out.rstrip(' ') + w + ('\n' if w == ';' else ' ')
        else:
            out += w + ' '
    return out.rstrip()


def bounds(box: pdfile.Box) -> tuple[int, int, int, int]:
    """(x, y, w, h) of a box in plugdata (pdgeom for objects; MessageObject.h and
    CommentObject.h for messages and comments)."""
    text = display_text(box)
    if box.kind == 'obj':
        nin, nout = iolet_counts(box)
        return pdgeom.text_bounds(box.x, box.y, text, nin, nout)
    lines = [ln.strip() for ln in text.split('\n')] or ['']
    if box.kind == 'msg':
        w = max(round(pdgeom.inter_width(ln)) + 13 for ln in lines)
        return box.x, box.y, min(max(w, 14), 420), max(pdgeom.TEXT_H, 17 * len(lines) + 5)
    w = max(round(pdgeom.inter_width(ln, 14.5)) + 2 for ln in lines)  # a comment
    return box.x, box.y, min(max(w, 14), 420), max(pdgeom.TEXT_H, 17 * len(lines) + 4)


def iolet_xy(box: pdfile.Box, index: int, inlet: bool) -> tuple[int, int]:
    nin, nout = iolet_counts(box)
    b = bounds(box)
    x, _ = pdgeom.iolet_centre(b, index, inlet, nin, nout)
    return x, (b[1] if inlet else b[1] + b[3])


def _cross(o, a, b) -> int:
    v = (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    return (v > 0) - (v < 0)


def segments_cross(p1, p2, q1, q2) -> bool:
    """Do the two segments cross? Touching at a shared end point does not count."""
    if p1 in (q1, q2) or p2 in (q1, q2):
        return False
    d1, d2 = _cross(q1, q2, p1), _cross(q1, q2, p2)
    d3, d4 = _cross(p1, p2, q1), _cross(p1, p2, q2)
    if d1 != d2 and d3 != d4 and 0 not in (d1, d2, d3, d4):
        return True
    return False


def segment_hits_rect(p, q, rect, inset=2) -> bool:
    """Does the segment p-q pass through the rectangle (x, y, w, h), shrunk by inset?"""
    x0, y0 = rect[0] + inset, rect[1] + inset
    x1, y1 = rect[0] + rect[2] - inset, rect[1] + rect[3] - inset
    if x1 <= x0 or y1 <= y0:
        return False
    # Liang-Barsky clipping
    t0, t1 = 0.0, 1.0
    dx, dy = q[0] - p[0], q[1] - p[1]
    for pk, qk in ((-dx, p[0] - x0), (dx, x1 - p[0]), (-dy, p[1] - y0), (dy, y1 - p[1])):
        if pk == 0:
            if qk < 0:
                return False
        else:
            t = qk / pk
            if pk < 0:
                t0 = max(t0, t)
            else:
                t1 = min(t1, t)
            if t0 > t1:
                return False
    return True


def rects_overlap(a, b, gap=0) -> bool:
    return not (a[0] + a[2] + gap <= b[0] or b[0] + b[2] + gap <= a[0] or
                a[1] + a[3] + gap <= b[1] or b[1] + b[3] + gap <= a[1])


def geometry(canvas: pdfile.Canvas) -> dict[str, list]:
    """Layout problems of one canvas: 'overlaps' (pairs of box indices), 'crossings' (pairs of
    connect indices) and 'through' ((connect index, box index): a cord over a box)."""
    rects = [bounds(b) for b in canvas.boxes]
    cords = []
    for c in canvas.connects:
        p = iolet_xy(canvas.boxes[c.src], c.outlet, False)
        q = iolet_xy(canvas.boxes[c.dst], c.inlet, True)
        cords.append((p, q))
    overlaps = [(i, j) for i in range(len(rects)) for j in range(i + 1, len(rects))
                if rects_overlap(rects[i], rects[j], gap=2)]
    crossings = [(i, j) for i in range(len(cords)) for j in range(i + 1, len(cords))
                 if segments_cross(*cords[i], *cords[j])]
    through = [(k, i) for k, (c, (p, q)) in enumerate(zip(canvas.connects, cords))
               for i, r in enumerate(rects)
               if i not in (c.src, c.dst) and segment_hits_rect(p, q, r)]
    return {'overlaps': overlaps, 'crossings': crossings, 'through': through}


# ---- building


class Patch:
    """A canvas being laid out. Boxes are placed by hand; under() places a box so that the
    cord into it from a given outlet is vertical."""

    def __init__(self, title: str | None = None):
        self.c = pdfile.Canvas()
        if title:
            self.c.comment(20, 14, title)

    @property
    def boxes(self):
        return self.c.boxes

    def obj(self, x, y, text) -> int:
        return self.c.obj(x, y, text)

    def msg(self, x, y, text) -> int:
        return self.c.msg(x, y, text)

    def text(self, x, y, text) -> int:
        # Pd draws a ';' in a comment as a line break: use the look-alike U+037E instead
        return self.c.comment(x, y, text.replace(';', '\u037e'))

    def wire(self, src, outlet, dst, inlet=0):
        self.c.connect(src, outlet, dst, inlet)

    def x_under(self, src, outlet, kind, text, inlet=0) -> int:
        """The x at which a new box's inlet sits right under src's outlet."""
        sx, _ = iolet_xy(self.boxes[src], outlet, False)
        probe = pdfile.Box(kind, 0, 0, pdfile.text_atoms(text))
        ix, _ = iolet_xy(probe, inlet, True)
        return sx - ix

    def under(self, src, outlet, kind, text, dy=ROW, inlet=0, dx=0) -> int:
        """Add a box dy below src, its inlet under src's outlet (shifted dx), and wire it."""
        x = self.x_under(src, outlet, kind, text, inlet) + dx
        i = self.c.add(kind, x, self.boxes[src].y + dy, text)
        self.wire(src, outlet, i, inlet)
        return i

    def right_of(self, box, text_or_gap=12) -> int:
        """x just right of a box (for a label comment)."""
        b = bounds(self.boxes[box])
        return b[0] + b[2] + text_or_gap

    def canvas(self) -> pdfile.Canvas:
        """The finished canvas, its window sized to fit the boxes."""
        right = max((b[0] + b[2] for b in map(bounds, self.boxes)), default=200)
        bottom = max((b[1] + b[3] for b in map(bounds, self.boxes)), default=100)
        self.c.header = pdfile.root_header(0, 50, max(right + 30, 200), max(bottom + 30, 100), 12)
        return self.c


# ---- the abstractions


def c_var():
    p = Patch('c.var T name: declares a variable (C: int x = 5)')
    i = p.obj(20, 60, 'inlet')
    p.text(p.right_of(i), 60, 'a number: its first value. a bang: none')
    r = p.under(i, 0, 'obj', 'route bang')
    p.under(r, 1, 'obj', 'tabwrite $2')
    t = p.obj(20, 180, 'table $2 1')
    p.text(p.right_of(t), 180, 'the storage: a table of one number')
    return p.canvas()


def c_get():
    p = Patch('c.get name: reads a variable (C: x)')
    i = p.obj(20, 60, 'inlet')
    p.text(p.right_of(i), 60, 'bang')
    m = p.under(i, 0, 'msg', '0')
    r = p.under(m, 0, 'obj', 'tabread $1')
    p.text(p.right_of(r), 140, 'index 0 of the storage')
    o = p.under(r, 0, 'obj', 'outlet')
    p.text(p.right_of(o), 180, 'the value')
    return p.canvas()


def c_set():
    p = Patch('c.set name: writes a variable (C: x = 5)')
    i = p.obj(20, 60, 'inlet')
    p.text(p.right_of(i), 60, 'the new value')
    p.under(i, 0, 'obj', 'tabwrite $1')
    return p.canvas()


def c_svar():
    p = Patch('c.svar char* name: declares a string variable (C: char *s = "hi")')
    i = p.obj(20, 60, 'inlet')
    p.text(p.right_of(i), 60, 'a symbol: its first value. a bang: none')
    r = p.under(i, 0, 'obj', 'route bang')
    snd = p.under(r, 1, 'obj', 's $2')
    p.text(p.right_of(snd), 140, 'to every [c.sget $2]: Pd keeps symbols by name only in [s]/[r]')
    return p.canvas()


def c_sget():
    p = Patch('c.sget name: reads a string variable (C: s)')
    i = p.obj(20, 60, 'inlet')
    p.text(p.right_of(i), 60, 'bang')
    rcv = p.obj(120, 100, 'r $1')
    p.text(p.right_of(rcv), 100, 'each new value, from [c.sset $1] or [c.svar]')
    sym = p.obj(20, 140, 'symbol')
    p.wire(i, 0, sym, 0)
    p.wire(rcv, 0, sym, 1)
    o = p.under(sym, 0, 'obj', 'outlet')
    p.text(p.right_of(o), 180, 'the string, as a symbol')
    return p.canvas()


def c_sset():
    p = Patch('c.sset name: writes a string variable (C: s = "hi")')
    i = p.obj(20, 60, 'inlet')
    p.text(p.right_of(i), 60, 'the new string (a symbol)')
    p.under(i, 0, 'obj', 's $1')
    return p.canvas()


def _branch(title, left, right):
    """c.if and c.assert: one number in; left outlet bangs when it isn't 0, right when it is."""
    p = Patch(title)
    i = p.obj(20, 60, 'inlet')
    p.text(p.right_of(i), 60, 'a number')
    ne = p.under(i, 0, 'obj', '!= 0')
    s = p.under(ne, 0, 'obj', 'sel 1 0')
    p.text(p.right_of(s), 140, '1: not 0, 0: zero')
    o0 = p.under(s, 0, 'obj', 'outlet')
    o1 = p.under(s, 1, 'obj', 'outlet', dx=60)
    p.text(20, 220, left)
    p.text(p.boxes[o1].x, 220, right)
    return p.canvas()


def c_if():
    return _branch('c.if: an if statement (C: if (x) ... else ...)', 'then', 'else')


def c_assert():
    return _branch('c.assert: a test check (C: assert_int(x, ==, 5))', 'passed', 'failed')


def c_printf():
    p = Patch('c.printf: prints one line (C: printf)')
    i = p.obj(20, 60, 'inlet')
    p.text(p.right_of(i), 60, 'the line to print')
    pr = p.under(i, 0, 'obj', 'print stdout')
    p.text(p.right_of(pr), 100, 'prints stdout: ...')
    return p.canvas()


def c_exit():
    p = Patch("c.exit: the value main returns, printed as 'exit: N'")
    i = p.obj(20, 60, 'inlet')
    p.text(p.right_of(i), 60, 'what main returns')
    pr = p.under(i, 0, 'obj', 'print exit')
    p.text(p.right_of(pr), 100, 'prints exit: N')
    return p.canvas()


def c_return():
    p = Patch('c.return T: the value a function gives back (C: return x)')
    i = p.obj(20, 60, 'inlet')
    p.text(p.right_of(i), 60, 'the value')
    o = p.under(i, 0, 'obj', 'outlet')
    p.text(p.right_of(o), 100, 'passed on unchanged: T is only a label')
    return p.canvas()


def c_sizeof():
    p = Patch('c.sizeof T N: the size of type T, N bytes (C: sizeof)')
    i = p.obj(20, 60, 'inlet')
    p.text(p.right_of(i), 60, 'bang')
    f = p.under(i, 0, 'obj', 'f $2')
    p.text(p.right_of(f), 100, 'N: the size Light got from the compiler')
    o = p.under(f, 0, 'obj', 'outlet')
    p.text(p.right_of(o), 140, 'N')
    return p.canvas()


def c_typedef():
    p = Patch('c.typedef name: marks a typedef (C: typedef ... name)')
    p.text(20, 60, 'a marker only: no inlets, no outlets, nothing runs')
    return p.canvas()


# ---- loops
#
# All three loops run on [until] with a count, so a loop whose condition never becomes 0
# stops after the limit ($1, or DEFAULT_LOOP_LIMIT without it) instead of hanging Pd. A flag
# [f] says whether the condition stopped the loop: the run trigger sets it to 0, a 0 from the
# condition sets it to 1 (and stops [until]), and after [until] returns the trigger's last
# outlet reads it: still 0 means the limit stopped the loop, and that is printed.


def _limit(p, src, outlet, x, y):
    """[f $1] -> [sel 0] -> [100000( (no argument) or the number itself -> [until] at (x, y +
    3 rows). Returns [until]'s index."""
    cap = p.obj(x, y, 'f $1')
    p.wire(src, outlet, cap)
    cs = p.under(cap, 0, 'obj', 'sel 0')
    p.text(p.right_of(cap), y, 'loop limit: $1')
    u = p.under(cs, 1, 'obj', 'until', dy=2 * ROW)
    cm = p.msg(p.boxes[cs].x - 40, y + 2 * ROW, str(DEFAULT_LOOP_LIMIT))
    p.wire(cs, 0, cm)
    p.wire(cm, 0, u)
    return u


def _flag(p, x, y, check_src, check_outlet):
    """The flag and its check: [f] -> [sel 0] -> [loop limit reached( -> [print light-error].
    Returns the flag's index (set it through its right inlet)."""
    f = p.obj(x, y, 'f')
    p.wire(check_src, check_outlet, f)
    p.text(p.right_of(f, 30), y, 'flag: 1 if the condition stopped the loop')
    fs = p.under(f, 0, 'obj', 'sel 0')
    em = p.under(fs, 0, 'msg', 'loop limit reached')
    p.under(em, 0, 'obj', 'print light-error')
    return f


def c_while():
    p = Patch('c.while N: a C while loop. N: the loop limit (100000 if none)')
    run = p.obj(20, 60, 'inlet')
    p.text(p.right_of(run), 60, 'run')
    t = p.under(run, 0, 'obj', 't b b b')
    m0 = p.msg(38, 160, '0')
    p.wire(t, 2, m0)
    u = _limit(p, t, 1, 100, 140)
    cond = p.obj(340, 60, 'inlet')
    p.text(p.right_of(cond), 60, 'condition value')
    ne = p.under(cond, 0, 'obj', '!= 0')
    s = p.under(ne, 0, 'obj', 'sel 1 0')
    body = p.obj(170, 300, 'outlet')
    p.text(p.right_of(body), 300, 'body')
    p.wire(s, 0, body)
    stop = p.under(s, 1, 'obj', 't b b', dy=60)
    p.wire(stop, 0, u, 1)
    m1 = p.under(stop, 1, 'msg', '1', dy=140)
    req = p.obj(250, 380, 'outlet')
    p.text(p.right_of(req), 380, 'condition request')
    p.wire(u, 0, req)
    f = _flag(p, 20, 460, t, 0)
    p.wire(m0, 0, f, 1)
    p.wire(m1, 0, f, 1)
    return p.canvas()


def c_dowhile():
    p = Patch('c.dowhile N: a C do-while loop. N: the loop limit (100000 if none)')
    run = p.obj(20, 60, 'inlet')
    p.text(p.right_of(run), 60, 'run')
    t = p.under(run, 0, 'obj', 't b b b')
    m0 = p.msg(38, 160, '0')
    p.wire(t, 2, m0)
    u = _limit(p, t, 1, 100, 140)
    it = p.under(u, 0, 'obj', 't b b')
    body = p.obj(150, 380, 'outlet')
    p.text(p.right_of(body), 380, 'body (first)')
    p.wire(it, 1, body)
    req = p.obj(250, 460, 'outlet')
    p.text(p.right_of(req), 460, 'condition request (then)')
    p.wire(it, 0, req)
    cond = p.obj(340, 60, 'inlet')
    p.text(p.right_of(cond), 60, 'condition value')
    s = p.under(cond, 0, 'obj', 'sel 0')
    stop = p.under(s, 0, 'obj', 't b b')
    p.wire(stop, 0, u, 1)
    m1 = p.under(stop, 1, 'msg', '1', dy=240)
    f = _flag(p, 20, 540, t, 0)
    p.wire(m0, 0, f, 1)
    p.wire(m1, 0, f, 1)
    return p.canvas()


def c_for():
    p = Patch('c.for N: a C for loop. N: the loop limit (100000 if none)')
    run = p.obj(20, 60, 'inlet')
    p.text(p.right_of(run), 60, 'run')
    t = p.under(run, 0, 'obj', 't b b b b')
    m0 = p.msg(38, 180, '0')
    p.wire(t, 2, m0)
    init = p.obj(240, 140, 'outlet')
    p.text(p.right_of(init), 140, 'init (once)')
    p.wire(t, 3, init)
    u = _limit(p, t, 1, 130, 180)
    cond = p.obj(420, 60, 'inlet')
    p.text(p.right_of(cond), 60, 'condition value')
    ne = p.under(cond, 0, 'obj', '!= 0')
    s = p.under(ne, 0, 'obj', 'sel 0 1')
    stop = p.under(s, 0, 'obj', 't b b', dy=80)
    p.wire(stop, 0, u, 1)
    tb = p.under(s, 1, 'obj', 't b b', dy=160, dx=40)
    step = p.obj(300, 420, 'outlet')
    p.text(p.right_of(step), 420, 'step')
    p.wire(tb, 0, step)
    body = p.obj(150, 420, 'outlet')
    p.text(p.right_of(body), 420, 'body')
    p.wire(tb, 1, body)
    req = p.obj(420, 500, 'outlet')
    p.text(p.right_of(req), 500, 'condition request')
    p.wire(u, 0, req)
    m1 = p.under(stop, 1, 'msg', '1', dy=200)
    f = _flag(p, 20, 580, t, 0)
    p.wire(m0, 0, f, 1)
    p.wire(m1, 0, f, 1)
    return p.canvas()


# ---- help files: what the box stands for in C, and an example you can click


def _help(name, lines, build=None):
    """A help patch: a title, the C it stands for (comment lines), then an example below."""
    p = Patch('[%s]  (Light: C as Pd boxes)' % name)
    y = 60
    for line in lines:
        p.text(20, y, line)
        y += 24 * -(-len(line) // 60) + 8   # Pd wraps a comment at 60 characters
    if build:
        build(p, y + 20)
    return p.canvas()


def _counter_var(p, x, y, name, init):
    """[init( -> [c.var int $0-name], so the example's variable exists with a value."""
    lb = p.obj(x, y, 'loadbang')
    m = p.under(lb, 0, 'msg', str(init))
    p.under(m, 0, 'obj', 'c.var int $0-%s' % name)


def h_var(p, y):
    _counter_var(p, 20, y, 'x', 5)
    p.text(200, y + 80, 'C: int x = 5')
    b = p.msg(20, y + 140, 'bang')
    g = p.under(b, 0, 'obj', 'c.get $0-x')
    p.under(g, 0, 'obj', 'print x')
    p.text(200, y + 180, 'click: prints x: 5')


def h_set(p, y):
    _counter_var(p, 20, y, 'x', 5)
    m = p.msg(20, y + 140, '7')
    p.under(m, 0, 'obj', 'c.set $0-x')
    p.text(200, y + 180, 'C: x = 7 (click [7( then [bang( below)')
    b = p.msg(20, y + 240, 'bang')
    g = p.under(b, 0, 'obj', 'c.get $0-x')
    p.under(g, 0, 'obj', 'print x')


def _branch_help(box, yes, no):
    def build(p, y):
        a = p.msg(20, y, '1')
        b = p.msg(70, y, '0')
        c = p.obj(20, y + 40, box)
        p.wire(a, 0, c)
        p.wire(b, 0, c)
        m1 = p.under(c, 0, 'msg', yes, dy=40)
        m2 = p.under(c, 1, 'msg', no, dy=80)
        pr = p.obj(20, y + 160, 'print ' + box)
        p.wire(m1, 0, pr)
        p.wire(m2, 0, pr)
    return build


def h_while(p, y):
    _counter_var(p, 20, y, 'n', 3)
    p.text(220, y, 'C: int n = 3; while (n > 0) { printf("%d", n); n--; }')
    run = p.msg(20, y + 140, 'bang')
    w = p.under(run, 0, 'obj', 'c.while')
    g = p.under(w, 1, 'obj', 'c.get $0-n', dy=40, dx=60)
    e = p.under(g, 0, 'obj', 'expr $i1 > 0')
    p.wire(e, 0, w, 1)
    t = p.under(w, 0, 'obj', 't b b', dy=120)
    g2 = p.under(t, 1, 'obj', 'c.get $0-n')
    p.under(g2, 0, 'obj', 'print n')
    g3 = p.under(t, 0, 'obj', 'c.get $0-n', dy=120)
    e3 = p.under(g3, 0, 'obj', 'expr $i1 - 1')
    p.under(e3, 0, 'obj', 'c.set $0-n')
    p.text(220, y + 300, 'prints n: 3, n: 2, n: 1')


def h_dowhile(p, y):
    _counter_var(p, 20, y, 'n', 0)
    p.text(220, y, 'C: int n = 0; do { printf("%d", n); } while (n > 0);')
    run = p.msg(20, y + 140, 'bang')
    w = p.under(run, 0, 'obj', 'c.dowhile')
    g = p.under(w, 1, 'obj', 'c.get $0-n', dy=40, dx=60)
    e = p.under(g, 0, 'obj', 'expr $i1 > 0')
    p.wire(e, 0, w, 1)
    g2 = p.under(w, 0, 'obj', 'c.get $0-n', dy=120)
    p.under(g2, 0, 'obj', 'print n')
    p.text(220, y + 260, 'prints n: 0 once: the body runs before the check')


def h_for(p, y):
    p.text(20, y, 'C: for (int i = 0; i < 3; i++) printf("%d", i);')
    run = p.msg(20, y + 60, 'bang')
    f = p.under(run, 0, 'obj', 'c.for', dy=40)
    m0 = p.under(f, 1, 'msg', '0', dy=40, dx=40)
    p.under(m0, 0, 'obj', 'c.var int $0-i')
    g = p.under(f, 2, 'obj', 'c.get $0-i', dy=40, dx=140)
    e = p.under(g, 0, 'obj', 'expr $i1 + 1')
    p.under(e, 0, 'obj', 'c.set $0-i')
    g2 = p.under(f, 3, 'obj', 'c.get $0-i', dy=40, dx=260)
    e2 = p.under(g2, 0, 'obj', 'expr $i1 < 3')
    p.wire(e2, 0, f, 1)
    gb = p.under(f, 0, 'obj', 'c.get $0-i', dy=200)
    p.under(gb, 0, 'obj', 'print i')
    p.text(20, y + 400, 'outlets: body, init (once), step, condition request; prints i: 0, i: 1, i: 2')


def h_printf(p, y):
    a = p.msg(20, y, 'hello world')
    b = p.msg(150, y, '42')
    m = p.under(b, 0, 'msg', 'x is $1')
    pr = p.obj(20, y + 120, 'c.printf')
    p.wire(a, 0, pr)
    p.wire(m, 0, pr)
    p.text(20, y + 160, 'C: printf("hello world\\n") and printf("x is %d\\n", 42)')


def h_exit(p, y):
    a = p.msg(20, y, '0')
    p.under(a, 0, 'obj', 'c.exit')
    p.text(120, y + 40, 'C: return 0 at the end of main: prints exit: 0')


def h_return(p, y):
    a = p.msg(20, y, '12')
    r = p.under(a, 0, 'obj', 'c.return int')
    p.under(r, 0, 'obj', 'print returned')
    p.text(160, y + 40, 'C: return 12 (inside a function, it feeds the [outlet])')


def h_sizeof(p, y):
    a = p.msg(20, y, 'bang')
    s = p.under(a, 0, 'obj', 'c.sizeof int 4')
    p.under(s, 0, 'obj', 'print sizeof')
    p.text(180, y + 40, 'C: sizeof(int), 4 bytes in the 32-bit lessons: Light asks the compiler')


HELP = {
    'c.var': (['declares a C variable: int x = 5', '$1 is the type (a label), $2 the name, e.g. $0-x',
               'a number in sets the first value; a bang declares it with none'], h_var),
    'c.get': (['reads a C variable: x', 'bang in, its value out'], h_var),
    'c.set': (['writes a C variable: x = 7', 'a number in becomes the new value'], h_set),
    'c.if': (["C's if: if (cond) { then } else { else }", 'a number in: not 0 bangs the left outlet, 0 the right'],
             _branch_help('c.if', 'then', 'else')),
    'c.assert': (["a lesson test's check: assert_int(a, ==, b)", 'not 0: left outlet (passed), 0: right (failed)'],
                 _branch_help('c.assert', 'PASS', 'FAIL')),
    'c.while': (["C's while loop", 'each round: outlet 1 asks for the condition; send it back into inlet 1',
                 'not 0: outlet 0 bangs (the body); 0: the loop stops',
                 'a loop that never stops is cut after N rounds ($1, or 100000): light-error'], h_while),
    'c.dowhile': (["C's do-while loop", 'each round: outlet 0 (the body) first, then outlet 1 asks for the condition',
                   'a 0 sent back into inlet 1 stops the loop'], h_dowhile),
    'c.for': (["C's for loop: for (init; cond; step) body", 'on run: outlet 1 (init) once, then each round:',
               'outlet 3 asks for the condition (send it into inlet 1); not 0: outlet 0 (body), then outlet 2 (step)'],
              h_for),
    'c.printf': (["C's printf: prints one line", 'Light writes the format as a message: %d becomes $1'], h_printf),
    'c.exit': (["main's return value", "printed as 'exit: N', like the program's exit status"], h_exit),
    'c.return': (["a function's return value", 'passed on to the [outlet]; T is the return type'], h_return),
    'c.sizeof': (["C's sizeof: the size of a type in bytes", 'N is worked out when Light translates the C'], h_sizeof),
    'c.typedef': (["marks a typedef: typedef struct ... name", 'used inside the struct.T.pd files Light writes'], None),
    'c.svar': (['declares a C string variable: char *s = "hi"', 'a symbol in sets the first value; a bang declares it with none'], None),
    'c.sget': (['reads a C string variable: s', 'bang in, the string out as a symbol'], None),
    'c.sset': (['writes a C string variable: s = "hi"', 'a symbol in becomes the new value'], None),
}


BUILDERS = {
    'c.var': c_var, 'c.get': c_get, 'c.set': c_set, 'c.if': c_if, 'c.assert': c_assert,
    'c.while': c_while, 'c.dowhile': c_dowhile, 'c.for': c_for,
    'c.printf': c_printf, 'c.exit': c_exit, 'c.return': c_return, 'c.sizeof': c_sizeof,
    'c.typedef': c_typedef, 'c.svar': c_svar, 'c.sget': c_sget, 'c.sset': c_sset,
}


def build_all() -> dict[str, pdfile.Canvas]:
    """file name -> canvas, for every abstraction and help file."""
    out = {}
    for name, build in BUILDERS.items():
        out[name + '.pd'] = build()
        lines, example = HELP[name]
        out[name + '-help.pd'] = _help(name, lines, example)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--check', action='store_true', help='exit 1 if a file on disk differs')
    args = ap.parse_args(argv)
    os.makedirs(OUT_DIR, exist_ok=True)
    differ = []
    for name, cv in build_all().items():
        text = pdfile.render(cv)
        path = os.path.join(OUT_DIR, name)
        old = open(path).read() if os.path.exists(path) else None
        if old != text:
            differ.append(name)
            if not args.check:
                with open(path, 'w') as f:
                    f.write(text)
    if args.check:
        for name in differ:
            print('out of date: abstractions/' + name)
        return 1 if differ else 0
    print('wrote %d files to abstractions/' % len(differ) if differ else 'abstractions/ already up to date')
    return 0


if __name__ == '__main__':
    sys.exit(main())
