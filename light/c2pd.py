"""C -> Pd: turn a light.ir.Program into plugdata patches made of c.* boxes.

The layout follows the rules agreed for Light:
- statements run top to bottom down a "spine" of [t b b, f 7] boxes: each fires its right
  outlet first (the statement, hanging off to the right) and its left outlet second (down
  to the next statement); the C line sits beside its row as a comment;
- every box sits on a fixed grid of rows, directly under the outlet that feeds it, so
  cords run straight down; a fan ([t b b b] over a row of columns over one join box) is
  widened so its outlets and inlets line up with the columns;
- loops are the only cords that go up, drawn as right-angle segmented cords around the
  side; there are no [s]/[r] and no fan-outs (one outlet, one cord: always a [t]).

Storage: every C variable is a one-cell table named $0-<name> (a struct: one per field,
$0-<name>.<field>), declared with [c.var], read with [c.get], written with [c.set].
A function called from one place is a [pd name] subpatch (its locals get a prefix, since
a subpatch shares its parent's $0); a function called from more places is its own name.pd
file. With functions = inline (light --flat) there is no box around a function at all: its
body is laid out where it is called, and with tests = inline a lesson's tests sit on the
main canvas too, so everything is open in one canvas for Detective to show.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

from . import __version__, ir, pdfile, pdgeom
from .pdfile import Canvas
from .settings import DEFAULTS

REPO = Path(__file__).resolve().parent.parent
ABSTRACTIONS = REPO / 'abstractions'
# objects plugdata finds before a file of the same name (tools/make_pd_names.py writes the list)
PD_NAMES = frozenset(n.strip() for n in (Path(__file__).parent / 'pd_names.txt').read_text().splitlines()
                     if n.strip() and not n.startswith('#'))
BOX_H = pdgeom.TEXT_H
FONT_W = 7          # glist_fontwidth at font size 12: one ', f N' character
SPINE = 't b b'     # the spine trigger, written [t b b, f 7]
SPINE_CHARS = 7


# ---- box geometry (plugdata's TextObject::getTextSize)


def box_width(kind: str, text: str, nin: int, nout: int, chars: int | None = None) -> int:
    ideal = int(round(pdgeom.inter_width(text))) + 13
    if chars is None:
        w = min(max(ideal, FONT_W), FONT_W * 60)
    elif kind == 'msg':
        w = chars * FONT_W + ideal % FONT_W
    elif kind == 'text':
        w = chars * FONT_W
    else:
        w = chars * FONT_W + (ideal - 5) % FONT_W + 5
    if kind == 'obj':
        w = max(w, 18 * max(nin, nout, 1))
    return w


def _void(t: ir.CType) -> bool:
    return isinstance(t, ir.Prim) and t.name == 'void'


def iolet_x(w: int, nin: int, nout: int, idx: int, inlet: bool) -> int:
    """x of an inlet's or outlet's centre, from the box's left edge."""
    return pdgeom.iolet_centre((0, 0, w, BOX_H), idx, inlet, nin, nout)[0]


@dataclass
class Geo:
    kind: str
    text: str
    nin: int
    nout: int
    chars: int | None
    w: int
    min_w: int = 0   # never narrower than this (room for several inlets or outlets)


# ---- fragments: boxes placed relative to each other, before the canvas gets coordinates


class Frag:
    """A group of boxes with positions relative to the group (x in px, y in grid rows).
    entry: (box, inlet) where its bang comes in; out: (box, outlet) where its value leaves."""

    def __init__(self):
        self.items: dict[int, list[int]] = {}   # box -> [x, row]
        self.cords: list[list] = []             # [src, outlet, dst, inlet, route]
        self.entry: tuple[int, int] | None = None
        self.out: tuple[int, int] | None = None
        self.returns: list[int] = []            # [c.return] boxes, joined to the [outlet] later

    def add(self, box: int, x: int, row: int):
        self.items[box] = [int(x), int(row)]

    def place(self, other: 'Frag', dx: int, drow: int):
        for b, (x, r) in other.items.items():
            self.items[b] = [x + dx, r + drow]
        for s, o, d, i, route in other.cords:
            if route is not None:
                route = (route[0], route[1] + dx, route[2] + drow)
            self.cords.append([s, o, d, i, route])
        self.returns += other.returns

    def cord(self, src: int, outlet: int, dst: int, inlet: int, route=None):
        self.cords.append([src, outlet, dst, inlet, route])

    def rows(self) -> int:
        return max((r for _, r in self.items.values()), default=-1) + 1

    def right(self, em: 'Emitter') -> int:
        return max((x + em.geo[b].w for b, (x, _) in self.items.items()), default=0)

    def left(self) -> int:
        return min((x for x, _ in self.items.values()), default=0)

    def x_of(self, box: int) -> int:
        return self.items[box][0]

    def normalise(self):
        dx = self.left()
        if dx:
            for v in self.items.values():
                v[0] -= dx
            for c in self.cords:
                if c[4] is not None:
                    c[4] = (c[4][0], c[4][1] - dx, c[4][2])


# ---- statements and expressions only the generator makes


class Announce(ir.Stmt):
    """Print a line through [print test] (a lesson test's 'RUN name')."""

    def __init__(self, text: str):
        super().__init__(src=None)
        self.text = text


class GlobalInit(ir.Stmt):
    """Set a global when the program starts."""

    def __init__(self, decl: ir.Decl):
        super().__init__(src=decl.src)
        self.decl = decl


class Max(ir.Expr):
    """max(a, b) inside [expr] (for the near-equality asserts' scale)."""

    def __init__(self, left: ir.Expr, right: ir.Expr):
        super().__init__(type=ir.Prim('double'))
        self.left, self.right = left, right


class Abs(ir.Expr):
    """C's fabs() inside [expr], for near-equality asserts: Pd's expr calls it abs(), which
    keeps the fraction (expr has no fabs())."""

    def __init__(self, arg: ir.Expr):
        super().__init__(type=ir.Prim('double'))
        self.arg = arg


# ---- message text


_TRUTH_OPS = {'==', '!=', '<', '>', '<=', '>=', '&&', '||'}


def truth(e: ir.Expr) -> ir.Expr:
    """e as C sees it in an if or a loop: 1 when non-zero, else 0. A comparison already is."""
    if (isinstance(e, ir.Binary) and e.op in _TRUTH_OPS) or (isinstance(e, ir.Unary) and e.op == '!'):
        return e
    return ir.Binary('!=', e, ir.Lit(0, type=ir.Prim('int')), type=ir.Prim('int'))


def _names_in(e: ir.Expr, out: set) -> bool:
    """Collect the variables e reads into out. False for anything but plain variables,
    fields, literals and arithmetic (a call, an array element, ?:, a pointer): those can
    change behind the loop's back."""
    if isinstance(e, ir.Lit):
        return True
    if isinstance(e, ir.Var):
        out.add(e.name)
        return True
    if isinstance(e, ir.Member):
        return _names_in(e.base, out)
    if isinstance(e, (ir.Unary, ir.Cast)):
        return _names_in(e.arg, out)
    if isinstance(e, ir.Binary):
        return _names_in(e.left, out) & _names_in(e.right, out)
    return False


def _calls_in(stmts) -> bool:
    from .passes import _walk_exprs
    return any(isinstance(e, ir.Call) and e.func != 'strlen' for e in _walk_exprs(stmts or []))


def _written(stmts, out: set):
    """The variables the statements assign or declare, nested blocks included."""
    for s in stmts or []:
        if isinstance(s, ir.Assign):
            root = s.target
            while isinstance(root, (ir.Member, ir.Index)):
                root = root.base
            if isinstance(root, ir.Var):
                out.add(root.name)
        elif isinstance(s, ir.Decl):
            out.add(s.name)
        elif isinstance(s, ir.If):
            _written(s.then, out)
            _written(s.els, out)
        elif isinstance(s, ir.While):
            _written(s.body, out)
        elif isinstance(s, ir.For):
            _written([x for x in (s.init, s.step) if x is not None], out)
            _written(s.body, out)


def counted_loop(s: ir.For, unsafe: set = frozenset()):
    """for (int i = a; i < b; i++) (or <=, ++i, i += 1) whose body never writes i or anything
    b reads, and whose b calls nothing: (i, a, count) for a counter idiom, else None. Then b
    is the same every round, so counting b - a rounds up front is what C does too."""
    init, cond, step = s.init, s.cond, s.step
    if not (isinstance(init, ir.Decl) and init.init is not None and ir.is_int(init.type)):
        return None
    i = init.name
    if not (isinstance(cond, ir.Binary) and cond.op in ('<', '<=') and isinstance(cond.left, ir.Var)
            and cond.left.name == i and ir.is_int(cond.right.type)):
        return None
    one = isinstance(step, ir.Assign) and isinstance(step.target, ir.Var) and step.target.name == i and (
        step.op == '++' or (step.op == '+=' and literal_value(step.value) == 1))
    if not one:
        return None
    reads = set()
    if not _names_in(cond.right, reads) or not _names_in(init.init, set()) or i in reads:
        return None
    written = set()
    _written(s.body, written)
    # a call may change a global or an array; a variable whose address is taken (or a global)
    # may change through a pointer: then the bound isn't fixed, so not a counted loop
    if i in written or reads & written or _calls_in(s.body) or ({i} | reads) & unsafe:
        return None
    I = ir.Prim('int')
    a, b = init.init, cond.right
    n = b if literal_value(a) == 0 else ir.Binary('-', b, a, type=I)
    if cond.op == '<=':
        n = ir.Binary('+', n, ir.Lit(1, type=I), type=I)
    return i, a, n


def by_name(t: ir.CType) -> bool:
    """Kept as a symbol by name: a string, or an array parameter (its caller's table's name)."""
    return ir.is_str(t) or (ir.is_array(t) and ir.resolve(t).n is None)


def literal_atoms(text: str) -> list[str]:
    """Message-box atoms that print text as it is: ',' and ';' become plain characters
    (written '\\\\\\,' in the file, which Pd 0.51+ reads as a literal comma) instead of
    message separators; '$1'-style dollars stay dollar arguments. A backslash is doubled
    before Pd's own escaping: a message box unescapes once more when it sends, so a single
    one would be lost ('\\0' printed as '0')."""
    atoms = []
    for word in text.split():
        w = word.replace('\\', '\\\\').replace(',', '\x00C').replace(';', '\x00S')
        w = pdfile.escape(w).replace('\x00C', '\\\\\\,').replace('\x00S', '\\\\\\;')
        atoms.append(w)
    return atoms


def comment_text(text: str) -> str:
    """A C line as a Pd comment: no trailing '{' or ';', and ';' inside it as the look-alike
    U+037E, because Pd draws a real ';' in a comment as the end of a line (binbuf_gettext)."""
    text = re.sub(r'[\s{;]*$', '', text.strip())
    return text.replace(';', ';')


def num(v) -> str:
    if isinstance(v, bool):
        return '1' if v else '0'
    if isinstance(v, int):
        return str(v)
    r = repr(float(v))
    return r if ('.' in r or 'e' in r or 'inf' in r or 'nan' in r) else r + '.0'


# ---- expressions as [expr] text

PREC = {'||': 4, '&&': 5, '|': 6, '^': 7, '&': 8, '==': 9, '!=': 9, '<': 10, '>': 10,
        '<=': 10, '>=': 10, '<<': 11, '>>': 11, '+': 12, '-': 12, '*': 13, '/': 13, '%': 13}


def literal_value(e: ir.Expr):
    """The number a literal (or a negated literal) stands for, else None. A sizeof is not a
    literal here: it gets its own [c.sizeof T N] box, so the patch shows the number."""
    if isinstance(e, ir.Lit) and not isinstance(e.value, str):
        return e.value
    if isinstance(e, ir.Unary) and e.op == '-' and literal_value(e.arg) is not None:
        return -literal_value(e.arg)
    if isinstance(e, ir.Cast) and e.implicit and not ir.is_int(e.to):
        return literal_value(e.arg)
    return None


def member_path(e: ir.Expr) -> str:
    if isinstance(e, ir.Member):
        return member_path(e.base) + '.' + e.name
    if isinstance(e, ir.Var):
        return e.name
    raise ir.Unsupported([('?', 0, 'a field of something that is not a variable')])


def leaf_key(e: ir.Expr):
    """Leaves that only read storage share one column ($i1 used twice)."""
    if isinstance(e, ir.Var):
        return ('var', e.name)
    if isinstance(e, ir.Member):
        return ('member', member_path(e))
    if isinstance(e, ir.SizeOf):
        return ('sizeof', ir.pd_name(e.of), e.value)
    return None


def is_leaf(e: ir.Expr) -> bool:
    return isinstance(e, (ir.Var, ir.Member, ir.Call, ir.SizeOf, ir.Cond, ir.Index, ir.AddrOf, ir.Format))


def collect_leaves(e: ir.Expr, out: list):
    if literal_value(e) is not None:
        return
    if is_leaf(e):
        out.append(e)
    elif isinstance(e, (ir.Unary, ir.Cast, Abs)):
        collect_leaves(e.arg, out)
    elif isinstance(e, (ir.Binary, Max)):
        collect_leaves(e.left, out)
        collect_leaves(e.right, out)
    else:
        raise ir.Unsupported([('?', 0, "can't use %s inside an expression yet" % type(e).__name__)])


def expr_text(e: ir.Expr, dollar) -> tuple[str, int]:
    """C-like text for Pd's [expr]; dollar(leaf) gives '$i1' / '$f2' for each leaf."""
    lit = literal_value(e)
    if lit is not None:
        # [expr] decides int or float per word of the box, and a word like 3.0 reaches it as
        # the number 3, an int, so 11 / 3.0 would divide as ints. In parentheses it stays text
        # and keeps its .0, whatever is around it.
        if isinstance(lit, float) and lit.is_integer():
            return '(%s)' % num(lit), 100
        return num(lit), 100
    if is_leaf(e):
        return dollar(e), 100
    if isinstance(e, Abs):
        return 'abs(%s)' % expr_text(e.arg, dollar)[0], 100
    if isinstance(e, Max):
        return 'max(%s, %s)' % (expr_text(e.left, dollar)[0], expr_text(e.right, dollar)[0]), 100
    if isinstance(e, ir.Unary):
        t, p = expr_text(e.arg, dollar)
        # [expr] can't read two operators in a row (!!x, - -x): the inner one goes in parentheses
        return e.op + (t if p >= 15 and t[:1] not in '!-+~' else '(%s)' % t), 15
    if isinstance(e, ir.Binary):
        p = PREC[e.op]
        lt, lp = expr_text(e.left, dollar)
        rt, rp = expr_text(e.right, dollar)
        if lp < p:
            lt = '(%s)' % lt
        if rp <= p:
            rt = '(%s)' % rt
        return '%s %s %s' % (lt, e.op, rt), p
    if isinstance(e, ir.Cast):
        t, p = expr_text(e.arg, dollar)
        if ir.is_int(e.to) and not ir.is_int(e.arg.type):
            return 'int(%s)' % t, 100
        if ir.is_float(e.to) and not e.implicit:
            return 'float(%s)' % t, 100
        return t, p
    raise ir.Unsupported([('?', 0, "can't write %s as Pd yet" % type(e).__name__)])


def _where(s) -> tuple[str, int]:
    src = getattr(s, 'src', None)
    return (src.file, src.line) if src is not None else ('?', 0)


# ---- the emitter: one canvas


class Emitter:
    def __init__(self, gen: 'Generator', canvas: Canvas, prefix: str = ''):
        self.gen = gen
        self.cv = canvas
        self.prefix = prefix              # e.g. 't1:' for a subpatch (they share $0)
        self.geo: dict[int, Geo] = {}
        self.names: dict[str, str] = {}   # C name -> storage name (without '$0-')
        self.taken: set[str] = set()
        self.settings = gen.settings
        self.voc = gen.settings['vocabulary']   # 'c', 'vanilla' or 'else'
        self.tabled: set[str] = set(gen.tabled_globals)   # storage names that must be tables: &x is taken

    # -- boxes

    def box(self, kind: str, text: str, nin: int, nout: int, chars: int | None = None,
            atoms: list[str] | None = None) -> int:
        if atoms is not None:
            self.cv.boxes.append(pdfile.Box(kind, 0, 0, atoms, chars, None, nin, nout))
            idx = len(self.cv.boxes) - 1
        else:
            idx = self.cv.add(kind, 0, 0, text, width=chars, nin=nin, nout=nout)
        self.geo[idx] = Geo(kind, text, nin, nout, chars, box_width(kind, text, nin, nout, chars))
        self._roomy(idx)
        return idx

    def subpatch_box(self, name: str, inner: Canvas, nin: int, nout: int) -> int:
        self.cv.boxes.append(pdfile.Box('restore', 0, 0, ['pd'] + pdfile.text_atoms(name), None, inner, nin, nout))
        idx = len(self.cv.boxes) - 1
        self.geo[idx] = Geo('obj', 'pd ' + name, nin, nout, None, box_width('obj', 'pd ' + name, nin, nout))
        self._roomy(idx)
        return idx

    def _roomy(self, idx: int):
        """A box with several inlets or outlets gets room for each (layout.iolet_px apiece)."""
        g = self.geo[idx]
        n = max(g.nin, g.nout)
        if g.kind != 'obj' or n < 2:
            return
        g.min_w = self.settings['layout.iolet_px'] * n
        if g.w < g.min_w:
            for chars in range(1, 400):
                if box_width(g.kind, g.text, g.nin, g.nout, chars) >= g.min_w:
                    self.set_chars(idx, chars)
                    break

    def set_chars(self, idx: int, chars: int | None):
        g = self.geo[idx]
        g.chars = chars
        g.w = box_width(g.kind, g.text, g.nin, g.nout, chars)
        self.cv.boxes[idx].width = chars

    def out_off(self, idx: int, outlet: int) -> int:
        g = self.geo[idx]
        return iolet_x(g.w, g.nin, g.nout, outlet, False)

    def in_off(self, idx: int, inlet: int) -> int:
        g = self.geo[idx]
        return iolet_x(g.w, g.nin, g.nout, inlet, True)

    def widen_until(self, idx: int, ok) -> None:
        """Smallest width (auto, then ', f N') for which ok() is true."""
        g = self.geo[idx]
        natural = max(box_width(g.kind, g.text, g.nin, g.nout, None), g.min_w)
        for chars in [None] + list(range(1, 400)):
            if box_width(g.kind, g.text, g.nin, g.nout, chars) < natural:
                continue
            self.set_chars(idx, chars)
            if ok():
                return

    def fit(self, idx: int, iolets: list[int], targets: list[int], inlet: bool,
            fixed_x: int | None = None) -> int:
        """Pick box idx's width (and x, unless fixed_x) so its iolets line up with targets.
        Returns the box's x."""
        g = self.geo[idx]
        natural = max(box_width(g.kind, g.text, g.nin, g.nout, None), g.min_w)
        best = None
        for chars in [None] + list(range(1, 400)):
            w = box_width(g.kind, g.text, g.nin, g.nout, chars)
            if w < natural:
                continue
            offs = [iolet_x(w, g.nin, g.nout, k, inlet) for k in iolets]
            if fixed_x is None:
                shifts = sorted(t - o for t, o in zip(targets, offs))
                x = shifts[len(shifts) // 2]
            else:
                x = fixed_x
            cost = sum(abs(t - (x + o)) for t, o in zip(targets, offs))
            if best is None or cost < best[0]:
                best = (cost, x, chars)
            if cost <= len(targets) * 2 or (fixed_x is not None and offs[-1] + x > max(targets) + 40):
                break
        _, x, chars = best
        self.set_chars(idx, chars)
        return x

    # -- small fragments

    def single(self, kind: str, text: str, nin: int, nout: int, **kw) -> Frag:
        f = Frag()
        b = self.box(kind, text, nin, nout, **kw)
        f.add(b, 0, 0)
        f.entry = (b, 0) if nin else None
        f.out = (b, 0) if nout else None
        return f

    def under(self, top: Frag, kind: str, text: str, nin: int, nout: int, inlet: int = 0, **kw) -> Frag:
        """top, then one box straight under top.out."""
        b = self.box(kind, text, nin, nout, **kw)
        return self.under_box(top, b, inlet)

    def under_box(self, top: Frag, b: int, inlet: int = 0) -> Frag:
        f = Frag()
        f.place(top, 0, 0)
        sb, so = top.out
        f.add(b, top.x_of(sb) + self.out_off(sb, so) - self.in_off(b, inlet), top.rows())
        f.cord(sb, so, b, inlet)
        f.entry = top.entry
        f.out = (b, 0) if self.geo[b].nout else None
        f.normalise()
        return f

    def hang(self, f: Frag, src: tuple[int, int], child: Frag, row: int) -> int:
        """Place child so its entry is straight under src (a box already in f); returns its x."""
        sb, so = src
        cb, ci = child.entry
        x = f.x_of(sb) + self.out_off(sb, so) - (child.x_of(cb) + self.in_off(cb, ci))
        f.place(child, x, row)
        f.cord(sb, so, cb, ci)
        return x

    # -- names

    def declare(self, cname: str) -> str:
        base = self.prefix + cname
        name, k = base, 2
        while name in self.taken:
            name, k = '%s~%d' % (base, k), k + 1
        self.taken.add(name)
        self.names[cname] = name
        fn = self.gen.current_fn
        if fn is not None and (fn.name, cname) in self.gen.addressed:
            self.tabled.add('$0-' + name)
        return name

    def ref(self, e: ir.Expr) -> str:
        """'$0-x' or '$0-s.f' for a variable or a field."""
        root = e
        while isinstance(root, ir.Member):
            root = root.base
        if not isinstance(root, ir.Var):
            raise ir.Unsupported([('?', 0, 'a field of something that is not a variable')])
        if root.name not in self.names and root.name in self.gen.global_names:
            # a global: no $0, so every canvas and abstraction of the program shares it
            return 'light-' + root.name + member_path(e)[len(root.name):]
        if root.name not in self.names:
            raise ir.Unsupported([('?', 0, "'%s' is used before it is declared" % root.name)])
        return '$0-' + self.names[root.name] + member_path(e)[len(root.name):]

    # -- storage: what a variable is made of, in each box style
    #   c, else: one-cell tables in c.* boxes: [c.var T $0-x] declares (the table lives in it),
    #            [c.get $0-x] reads, [c.set $0-x] writes; a struct uses the struct.T boxes
    #   vanilla: [v $0-x] (Pd's [value]): a float stores, a bang reads; it needs no declaring.
    #            A struct is one [v $0-s.f] per field, [unpack]ed into and [pack]ed out of.

    def then(self, top: Frag, child: Frag) -> Frag:
        """top, then child with its entry straight under top's value."""
        f = Frag()
        f.place(top, 0, 0)
        self.hang(f, top.out, child, top.rows())
        f.entry, f.out = top.entry, child.out
        f.normalise()
        return f

    def spread(self, head_text: str, texts: list[str]) -> Frag:
        """[head] over one box per outlet, side by side: [unpack f f] over [v $0-p.x] [v $0-p.y]."""
        gap = self.settings['layout.gap']
        head = self.box('obj', head_text, 1, len(texts))
        boxes = [self.box('obj', t, 1, 1) for t in texts]
        row, x = Frag(), 0
        for b in boxes:
            row.add(b, x, 0)
            x += self.geo[b].w + gap
        hx = self.fit(head, list(range(len(boxes))), [row.x_of(b) + self.in_off(b, 0) for b in boxes], False)
        f = Frag()
        f.add(head, hx, 0)
        f.place(row, 0, 1)
        for k, b in enumerate(boxes):
            f.cord(head, k, b, 0)
        f.entry = (head, 0)
        f.normalise()
        return f

    def sym_read(self, name: str) -> Frag:
        """Plain Pd's string read: [r name] keeps a [symbol] up to date; a bang reads it."""
        sym = self.box('obj', 'symbol', 2, 1)
        r = self.box('obj', 'r ' + name, 0, 1)
        f = Frag()
        f.add(sym, 0, 1)
        f.add(r, self.in_off(sym, 1) - self.out_off(r, 0), 0)
        f.cord(r, 0, sym, 1)
        f.entry, f.out = (sym, 0), (sym, 0)
        f.normalise()
        return f

    # -- arrays: a table each ([table $0-a N]); a parameter holds the caller's table's name

    def array_decl(self, s: ir.Decl, fixed_name: str | None = None) -> Frag:
        """int a[5] = {1, 2}: [table $0-a 5], filled by a message through [s $0-a] (an object
        box, so $0 is this patch's; in a message box Pd makes $0 a 0): 'const 0' for the
        elements the initializer leaves out, then '0 1 2' (start at index 0)."""
        t = ir.resolve(s.type)
        if t.n is None:
            raise ir.Unsupported([_where(s) + ("an array needs a size or an initializer",)])
        name = fixed_name or '$0-' + self.declare(s.name)
        table = self.box('obj', 'table %s %d' % (name, t.n), 0, 0)
        msgs = []
        if s.init is not None:
            if isinstance(s.init, ir.Lit) and isinstance(s.init.value, str):   # char a[8] = "abc"
                vals = [ord(ch) for ch in s.init.value] + [0]
            elif not isinstance(s.init, ir.ArrayInit):
                raise ir.Unsupported([_where(s) + ("this array initializer isn't supported yet",)])
            else:
                vals = [literal_value(v) for v in s.init.values]
            if any(v is None for v in vals):
                raise ir.Unsupported([_where(s) + ("array initializers have to be numbers written in the code, so far",)])
            if len(vals) < t.n or not any(vals):
                msgs.append('const 0')
            if any(vals):
                msgs.append('0 ' + ' '.join(num(v) for v in vals))
        f = Frag()
        if not msgs:   # nothing to run: the table just exists (C leaves it as it is)
            f.add(table, 0, 0)
            return f
        m = self.box('msg', ', '.join(msgs), 1, 1)
        snd = self.box('obj', 's ' + name, 1, 0)
        f.add(m, 0, 0)
        f.add(snd, self.out_off(m, 0) - self.in_off(snd, 0), 1)
        f.cord(m, 0, snd, 0)
        f.add(table, max(self.geo[m].w, self.geo[snd].w) + self.settings['layout.gap'], 0)
        f.entry = (m, 0)
        return f

    def array_name(self, e: ir.Var) -> Frag:
        """A bang in, the array's table name out (a symbol), to hand to a function."""
        t = ir.resolve(e.type)
        if t.n is None:   # a parameter: the name it was given
            return self.load_frag(e.type, self.ref(e))
        return self.single('obj', 'symbol ' + self.ref(e), 2, 1)

    def array_read(self, e: ir.Index) -> Frag:
        """a[i]: the index into [tabread $0-a]; for a parameter, [set $1( with the caller's
        table's name first, then the index."""
        if ir.is_str(e.base.type):
            # s[i]: the string's characters as numbers, with C's '\\0' after them, kept in
            # [list store]; [get i 1( takes one out
            st = self.box('obj', 'list store', 2, 2)
            chars = self.under(self.under(self.value(e.base), 'obj', 'list fromsymbol', 1, 1),
                               'obj', 'list append 0', 2, 1)
            get = self.under(self.value(self.gen.fit_type(e.index, ir.Prim('int'))), 'msg', 'get $1 1', 1, 1)
            return self.fan(st, [get, chars])
        t = ir.resolve(e.base.type)
        idx = self.value(self.gen.fit_type(e.index, ir.Prim('int')))
        if t.n is not None:
            return self.under(idx, 'obj', 'tabread ' + self.ref(e.base), 1, 1)
        rd = self.box('obj', 'tabread', 1, 1)
        name = self.then(self.load_frag(e.base.type, self.ref(e.base)), self.single('msg', 'set $1', 1, 1))
        return self.fan(rd, [idx, name], inlets=[0, 0])

    def array_write(self, target: ir.Index, value: Frag) -> Frag:
        """a[i] = v: [tabwrite $0-a] (the value left, the index right); for a parameter,
        [set $1( with the caller's table's name first."""
        if ir.is_str(target.base.type):
            raise ir.Unsupported([('?', 0, "changing a character of a string isn't supported yet "
                                            "(a string is a Pd symbol, which can't change)")])
        t = ir.resolve(target.base.type)
        idx = self.value(self.gen.fit_type(target.index, ir.Prim('int')))
        if t.n is not None:
            return self.fan(self.box('obj', 'tabwrite ' + self.ref(target.base), 2, 0), [value, idx])
        tw = self.box('obj', 'tabwrite', 2, 0)
        name = self.then(self.load_frag(target.base.type, self.ref(target.base)), self.single('msg', 'set $1', 1, 1))
        # fired right to left: the index (cold inlet), then [set $1( and last the value, both into
        # the left inlet; with the index rightmost no cord crosses another
        return self.fan(tw, [value, name, idx], inlets=[0, 0, 1])

    def fields(self, t: ir.CType, name: str) -> list[str]:
        return ['%s.%s' % (name, fd.name) for fd in self.gen.struct_def(t).fields]

    def decl_frag(self, t: ir.CType, name: str) -> Frag | None:
        """The declaration of name ('$0-...'); its entry takes the first value, or a bang for
        none. None: nothing to show (a [v] or an [else/var] needs no declaring)."""
        if name in self.tabled:   # &x is taken: a one-cell table, whatever the style
            if self.voc == 'vanilla':
                f = Frag()
                f.add(self.box('obj', 'table %s 1' % name, 0, 0), 0, 0)
                return f   # (boxes only: the table; a first value goes through store_frag)
            return self.single('obj', 'c.var %s %s' % (ir.pd_name(t), name), 1, 0)
        if by_name(t):   # strings are symbols: [c.svar] (vanilla: an [s] needs no declaring)
            return None if self.voc == 'vanilla' else self.single('obj', 'c.svar char* ' + name, 1, 0)
        if self.voc in ('vanilla', 'else'):
            return None
        if ir.is_struct(t):
            return self.single('obj', '%s %s' % (self.gen.struct_box(t), name), 1, 0)
        return self.single('obj', 'c.var %s %s' % (ir.pd_name(t), name), 1, 0)

    def param_frag(self, t: ir.CType, name: str) -> Frag:
        """Where a parameter's value goes when the function is called."""
        d = self.decl_frag(t, name)
        if d is not None and d.entry is not None:
            return d
        s = self.store_frag(t, name)
        if d is not None:   # plain Pd's table for &param: beside the store that fills it
            s.place(d, s.right(self) + self.settings['layout.gap'], 0)
        return s

    def else_var(self, t: ir.CType, name: str) -> Frag:
        """ELSE's [var a b c]: a list in sets the variables in order, a bang sends them out
        as one list, so a whole struct is one box. It shares its variables with [value]."""
        names = self.fields(t, name) if ir.is_struct(t) else [name]
        return self.single('obj', 'else/var ' + ' '.join(names), 1, 1)

    def store_frag(self, t: ir.CType, name: str) -> Frag:
        """Entry: a value (a float, or a struct's list) to store in name."""
        if name in self.tabled:
            return self.single('obj', ('tabwrite ' if self.voc == 'vanilla' else 'c.set ') + name,
                               2 if self.voc == 'vanilla' else 1, 0)
        if by_name(t):   # a symbol, by name: Pd keeps symbols by name only through [s]/[r]
            return self.single('obj', ('s ' if self.voc == 'vanilla' else 'c.sset ') + name, 1, 0)
        if self.voc == 'else':
            return self.else_var(t, name)
        if self.voc == 'vanilla':
            if ir.is_struct(t):
                n = len(self.gen.struct_def(t).fields)
                return self.spread('unpack ' + ' '.join('f' for _ in range(n)), ['v ' + x for x in self.fields(t, name)])
            return self.single('obj', 'v ' + name, 1, 1)
        if ir.is_struct(t):
            return self.single('obj', '%s.set %s' % (self.gen.struct_box(t), name), 1, 0)
        return self.single('obj', 'c.set ' + name, 1, 0)

    def load_frag(self, t: ir.CType, name: str) -> Frag:
        """A bang in, name's value out (a struct: its fields as one list)."""
        if name in self.tabled:
            if self.voc == 'vanilla':
                return self.under(self.single('msg', '0', 1, 1), 'obj', 'tabread ' + name, 1, 1)
            return self.single('obj', 'c.get ' + name, 1, 1)
        if by_name(t):
            return self.sym_read(name) if self.voc == 'vanilla' else self.single('obj', 'c.sget ' + name, 1, 1)
        if self.voc == 'else':
            return self.else_var(t, name)
        if self.voc == 'vanilla':
            if ir.is_struct(t):
                names = self.fields(t, name)
                pack = self.box('obj', 'pack ' + ' '.join('f' for _ in names), len(names), 1)
                return self.fan(pack, [self.single('obj', 'v ' + x, 1, 1) for x in names])
            return self.single('obj', 'v ' + name, 1, 1)
        if ir.is_struct(t):
            return self.single('obj', '%s.get %s' % (self.gen.struct_box(t), name), 1, 1)
        return self.single('obj', 'c.get ' + name, 1, 1)

    # -- fans: [t b b ...] over columns over one join box

    def fan(self, join: int, cols: list[Frag | None], kick: bool = False, inlets=None) -> Frag:
        """cols[k] feeds join's inlet k (or inlets[k]; None: nothing). The trigger fires right
        to left, so inlet 0 (the hot one) is fed last; kick sends a bare bang into inlet 0."""
        gap = self.settings['layout.gap']
        inl = (lambda k: k) if inlets is None else (lambda k: inlets[k])
        feeds = [(k, c) for k, c in enumerate(cols) if c is not None]
        if kick and cols and cols[0] is None:
            feeds = [(0, None)] + feeds
        f = Frag()
        if len(feeds) == 1 and feeds[0][1] is not None:
            k, c = feeds[0]
            f.place(c, 0, 0)
            cb, co = c.out
            f.add(join, c.x_of(cb) + self.out_off(cb, co) - self.in_off(join, inl(k)), c.rows())
            f.cord(cb, co, join, inl(k))
            f.entry = c.entry
            f.out = (join, 0) if self.geo[join].nout else None
            f.normalise()
            return f
        n = len(feeds)
        trig = self.box('obj', 't ' + ' '.join('b' for _ in range(n)), 1, n)
        xs, x = [], 0
        for k, c in feeds:
            xs.append(x)
            x += (c.right(self) if c is not None else 24) + gap

        def outs():
            r = []
            for (k, c), cx in zip(feeds, xs):
                if c is None:
                    r.append(cx + 12)
                else:
                    cb, co = c.out
                    r.append(cx + c.x_of(cb) + self.out_off(cb, co))
            return r

        o = outs()
        # the join never sticks out left of its columns (it would sit over the spine's cord):
        # place it, spread the columns under its inlets, then fit only its width at that place
        jx = max(0, self.fit(join, [inl(k) for k, _ in feeds], o, True))
        for i, (k, c) in enumerate(feeds):   # spread the columns under the join's inlets
            want = jx + self.in_off(join, inl(k))
            if want > o[i]:
                for j in range(i, len(xs)):
                    xs[j] += want - o[i]
                o = outs()
        jx = self.fit(join, [inl(k) for k, _ in feeds], o, True, fixed_x=jx)
        entries = []
        for (k, c), cx in zip(feeds, xs):
            if c is None:
                entries.append(jx + self.in_off(join, 0))
            else:
                eb, ei = c.entry
                entries.append(cx + c.x_of(eb) + self.in_off(eb, ei))
        tx = self.fit(trig, list(range(n)), entries, False)
        f.add(trig, tx, 0)
        deepest = 0
        for (k, c), cx in zip(feeds, xs):
            if c is not None:
                f.place(c, cx, 1)
                deepest = max(deepest, c.rows())
        f.add(join, jx, 1 + deepest)
        fed = set()
        for t_out, ((k, c), cx) in enumerate(zip(feeds, xs)):
            if c is None:
                f.cord(trig, t_out, join, 0)
            else:
                f.cord(trig, t_out, *c.entry)
                # a second column into the same inlet comes down beside its own column and then
                # across just above the join, clear of the first one
                f.cord(*c.out, join, inl(k), ('elbow', 0, 1 + deepest) if inl(k) in fed else None)
                fed.add(inl(k))
        f.entry = (trig, 0)
        f.out = (join, 0) if self.geo[join].nout else None
        f.normalise()
        return f

    # -- values

    def value(self, e: ir.Expr) -> Frag:
        """A fragment that, on a bang, outputs e's value (a number, or a list for a struct)."""
        lit = literal_value(e)
        if lit is not None:
            return self.single('msg', num(lit), 1, 1)
        if isinstance(e, ir.Lit):   # a string literal: a symbol message
            text = e.value
            if text == '':
                return self.single('msg', 'symbol', 1, 1)
            if any(ch in text for ch in '\n\t\r'):
                raise ir.Unsupported([('?', 0, "a string holding a tab or a newline isn't supported yet "
                                                "(a Pd symbol can't hold one)")])
            if re.fullmatch(r'[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?', text):
                # Pd would read "42" as the number 42: build the symbol from its characters
                return self.under(self.single('msg', ' '.join(str(ord(ch)) for ch in text), 1, 1),
                                  'obj', 'list tosymbol', 1, 1)
            atom = pdfile.escape(text.replace('\\', '\\\\'))
            return self.single('msg', 'symbol ' + atom, 1, 1, atoms=['symbol', atom])
        if isinstance(e, ir.Var) and ir.is_struct(e.type):
            return self.load_frag(e.type, self.ref(e))
        if isinstance(e, ir.Var) and ir.is_array(e.type):   # passing an array: its table's name
            return self.array_name(e)
        if isinstance(e, ir.Index):
            return self.array_read(e)
        if isinstance(e, ir.AddrOf):   # &x: the name of x's table, for [tabread]/[tabwrite] to use
            return self.single('obj', 'symbol ' + self.ref(e.arg), 2, 1)
        if isinstance(e, (ir.Var, ir.Member)):
            if ir.is_struct(e.type):
                raise ir.Unsupported([('?', 0, "nested structs aren't supported yet")])
            return self.load_frag(e.type, self.ref(e))
        if isinstance(e, ir.Call):
            return self.call(e)
        if isinstance(e, ir.Cond):
            return self.cond_value(e)
        if isinstance(e, ir.Format):
            return self.printf(e, into=True)
        if isinstance(e, ir.SizeOf):
            if self.voc == 'vanilla':
                return self.single('msg', str(e.value), 1, 1)
            return self.single('obj', 'c.sizeof %s %d' % (ir.pd_name(e.of), e.value), 1, 1)
        if isinstance(e, ir.InitList):
            return self.init_list(e)
        if isinstance(e, ir.Cast) and e.implicit and not (ir.is_int(e.to) and ir.is_float(e.arg.type)):
            return self.value(e.arg)
        return self.compound(e)

    def compound(self, e: ir.Expr) -> Frag:
        leaves: list[ir.Expr] = []
        collect_leaves(e, leaves)
        cols, slot = [], {}
        for leaf in leaves:
            key = leaf_key(leaf) or id(leaf)
            if key not in slot:
                cols.append(leaf)
                slot[key] = len(cols)

        def dollar(leaf):
            k = slot[leaf_key(leaf) or id(leaf)]
            return ('$i%d' if ir.is_int(leaf.type) else '$f%d') % k

        text, _ = expr_text(e, dollar)
        join = self.box('obj', 'expr ' + text, max(1, len(cols)), 1)
        if not cols:
            f = Frag()
            f.add(join, 0, 0)
            f.entry = f.out = (join, 0)
            return f
        return self.fan(join, [self.value(c) for c in cols])

    def cond_value(self, e: ir.Cond) -> Frag:
        """c ? a : b: the test box ([c.if], or plain Pd's [sel 1 0]) runs one side only, as C
        does; a hangs from its left outlet, b from its right, and both meet in one [t a]."""
        gap = self.settings['layout.gap']
        c = self.test_box(e.cond, 'c.if')
        ib = c.out[0]
        f = Frag()
        f.place(c, 0, 0)
        row = c.rows()
        a = self.value(self.gen.fit_type(e.a, e.type))
        b = self.value(self.gen.fit_type(e.b, e.type))
        ax = self.hang(f, (ib, 0), a, row)
        need = ax + a.right(self) + gap
        eb, ei = b.entry
        ix = f.x_of(ib)
        self.widen_until(ib, lambda: ix + self.out_off(ib, 1) - (b.x_of(eb) + self.in_off(eb, ei)) + b.left() >= need)
        self.hang(f, (ib, 1), b, row)
        j = self.box('obj', 't a', 1, 1)
        ob, oo = a.out
        jrow = f.rows()
        f.add(j, f.x_of(ob) + self.out_off(ob, oo) - self.in_off(j, 0), jrow)
        f.cord(ob, oo, j, 0)
        f.cord(*b.out, j, 0, ('elbow', 0, jrow))
        f.entry, f.out = c.entry, (j, 0)
        f.normalise()
        return f

    def init_list(self, e: ir.InitList) -> Frag:
        sd = self.gen.struct_def(e.type)
        given = dict(e.items)
        vals = [given.get(fd.name) for fd in sd.fields]
        if all(v is None or literal_value(v) is not None for v in vals):
            return self.single('msg', ' '.join(num(literal_value(v)) if v is not None else '0' for v in vals), 1, 1)
        args = []
        for v in vals:
            lv = literal_value(v) if v is not None else 0
            args.append('f' if lv is None else num(lv))
        join = self.box('obj', 'pack ' + ' '.join(args), len(vals), 1)
        cols = [self.value(v) if (v is not None and literal_value(v) is None) else None for v in vals]
        return self.fan(join, cols, kick=True)

    def call(self, e: ir.Call) -> Frag:
        if e.func == 'strlen' and self.gen.prog.function('strlen') is None:
            # strlen(s): the string's characters as a list of numbers, then how many
            return self.under(self.under(self.value(e.args[0]), 'obj', 'list fromsymbol', 1, 1),
                              'obj', 'list length', 1, 1)
        fn = self.gen.prog.function(e.func)
        if fn is None:
            raise ir.Unsupported([('?', 0, 'calls %s(), which these files do not define' % e.func)])
        args = [self.gen.fit_type(a, p.type) for a, p in zip(e.args, fn.params)]
        return self.call_frag(fn, [self.value(a) for a in args])

    def call_frag(self, fn: ir.Function, cols: list[Frag]) -> Frag:
        """A call of fn with cols[k] feeding parameter k: a box ([pd name] or [name]) under a
        fan of the arguments or, with functions = inline, fn's body laid out right here."""
        if len(cols) != len(fn.params):
            raise ir.Unsupported([('?', 0, '%s() takes %d arguments, not %d'
                                   % (fn.name, len(fn.params), len(cols)))])
        if self.settings['functions'] == 'inline':
            return self.inline_call(fn, cols)
        nin = max(1, len(fn.params))
        nout = 0 if _void(fn.ret) else 1
        join = self.gen.function_box(self, fn, nin, nout)
        if not cols:
            f = Frag()
            f.add(join, 0, 0)
            f.entry = (join, 0)
            f.out = (join, 0) if nout else None
            return f
        return self.fan(join, cols)

    def scoped(self, fn: ir.Function, prefix: str, build):
        """build() in fn's own naming scope: its parameters and locals get storage names
        that start with prefix (this canvas's $0 is shared, so the prefix keeps them apart)."""
        gen = self.gen
        saved = (self.prefix, self.names, gen.current_fn)
        self.prefix, self.names, gen.current_fn = prefix, {}, fn
        try:
            return build()
        finally:
            self.prefix, self.names, gen.current_fn = saved

    def inline_call(self, fn: ir.Function, cols: list[Frag]) -> Frag:
        """functions = inline: fn's body right here, the k-th copy named fname~k: (the first
        just fname:), like subpatch copies."""
        k = self.gen.copies.get(fn.name, 0) + 1
        self.gen.copies[fn.name] = k
        return self.scoped(fn, fn.name + (':' if k == 1 else '~%d:' % k), lambda: self._inline(fn, cols))

    def _inline(self, fn: ir.Function, cols: list[Frag]) -> Frag:
        """The arguments reach the parameter boxes the way they reach a function's inlets:
        parameter 1 through [t b a] (store it, then run the body), the others straight into
        their boxes, all of them set before parameter 1 arrives (the fan fires right to
        left). The body hangs under [t b a]; several [c.return]s meet in one [t a]."""
        gap = self.settings['layout.gap']
        f = Frag()
        if not fn.params:
            body = self.block(fn.body)
            f.place(body, 0, 0)
            f.entry = body.entry
        else:
            stores = [self.param_frag(p.type, '$0-' + self.declare(p.name)) for p in fn.params]
            t = self.box('obj', 't b a', 1, 2, chars=SPINE_CHARS)
            # [t b a] at x 0; column 0 straight over it; parameter 1's boxes under its right
            # outlet; each other column over its own boxes, left to right, never overlapping

            def entry_x(s: Frag) -> int:
                eb, ei = s.entry
                return s.x_of(eb) + self.in_off(eb, ei)
            ob, oo = cols[0].out
            xs = [self.in_off(t, 0) - (cols[0].x_of(ob) + self.out_off(ob, oo))]
            sxs = [self.out_off(t, 1) - entry_x(stores[0])]
            for k in range(1, len(cols)):
                c, prev, s = cols[k], cols[k - 1], stores[k]
                ob, oo = c.out
                col_out = c.x_of(ob) + self.out_off(ob, oo)
                x = max(xs[-1] + prev.right(self) + gap - c.left(),
                        sxs[-1] + stores[k - 1].right(self) + gap - s.left() + entry_x(s) - col_out)
                xs.append(x)
                sxs.append(x + col_out - entry_x(s))
            if len(cols) == 1:
                f.place(cols[0], xs[0], 0)
                f.entry = cols[0].entry
                trow = cols[0].rows()
            else:
                trig = self.box('obj', 't ' + ' '.join('b' for _ in cols), 1, len(cols))
                entries = []
                for c, x in zip(cols, xs):
                    eb, ei = c.entry
                    entries.append(x + c.x_of(eb) + self.in_off(eb, ei))
                f.add(trig, self.fit(trig, list(range(len(cols))), entries, False), 0)
                for i, (c, x) in enumerate(zip(cols, xs)):
                    f.place(c, x, 1)
                    f.cord(trig, i, *c.entry)
                f.entry = (trig, 0)
                trow = 1 + max(c.rows() for c in cols)
            f.add(t, 0, trow)
            f.cord(*cols[0].out, t, 0)
            for k, s in enumerate(stores):
                f.place(s, sxs[k], trow + 1)
            f.cord(t, 1, *stores[0].entry)
            for k in range(1, len(cols)):
                f.cord(*cols[k].out, *stores[k].entry)
            self.hang(f, (t, 0), self.block(fn.body), trow + 1 + max(s.rows() for s in stores))
        rets, f.returns = f.returns, []   # this function's, not the caller's
        if _void(fn.ret):
            f.out = None
        elif len(rets) == 1:
            f.out = (rets[0], 0)
        else:
            j = self.box('obj', 't a', 1, 1)
            last = rets[-1] if rets else None
            x = f.x_of(last) + self.out_off(last, 0) - self.in_off(j, 0) if last is not None else 0
            jrow = f.rows()
            f.add(j, x, jrow)
            for r in rets:
                f.cord(r, 0, j, 0, None if r == last else ('elbow', 0, jrow))
            f.out = (j, 0)
        f.normalise()
        return f

    # -- statements

    def stmt(self, s: ir.Stmt) -> Frag:
        # a name declared inside a branch, a loop's body or a for's first part is gone after it
        saved = dict(self.names) if isinstance(s, (ir.If, ir.While, ir.For)) else None
        try:
            return self._stmt(s)
        except ir.Unsupported as u:
            # give problems without a place the statement's place
            raise ir.Unsupported([(p[0], p[1], p[2]) if p[1] else (_where(s) + (p[2],)) for p in u.problems])
        finally:
            if saved is not None:
                self.names = saved

    def _stmt(self, s: ir.Stmt) -> Frag:
        if isinstance(s, ir.Decl):
            return self.decl(s)
        if isinstance(s, ir.Assign):
            return self.assign(s)
        if isinstance(s, ir.ExprStmt):
            if not isinstance(s.expr, ir.Call):
                raise ir.Unsupported([_where(s) + ('a statement that is only an expression',)])
            return self.call(s.expr)
        if isinstance(s, ir.Printf):
            return self.printf(s)
        if isinstance(s, ir.Assert):
            return self.check(s)
        if isinstance(s, ir.If):
            return self.if_(s)
        if isinstance(s, ir.While):
            return self.loop_while(s)
        if isinstance(s, ir.For):
            return self.loop_for(s)
        if isinstance(s, ir.Return):
            return self.return_(s)
        if isinstance(s, GlobalInit):
            return self.global_decl(s.decl)
        if isinstance(s, Announce):
            top = self.single('msg', s.text, 1, 1, atoms=literal_atoms(s.text))
            return self.under(top, 'obj', 'print test', 1, 0)
        raise ir.Unsupported([_where(s) + ("can't translate %s yet" % type(s).__name__,)])

    def global_decl(self, s: ir.Decl) -> Frag | None:
        """A global (or static local), set when the program starts: like a declaration, under
        its shared name light-<name>."""
        name = 'light-' + s.name
        if ir.is_array(s.type) and ir.resolve(s.type).n is not None:
            return self.array_decl(s, name)
        box = self.decl_frag(s.type, name)
        if s.init is None:
            return box
        value = self.value(self.gen.fit_type(s.init, s.type))
        if box is not None and box.entry is None:   # a table for &g: beside the store that fills it
            f = self.then(value, self.store_frag(s.type, name))
            f.place(box, f.right(self) + self.settings['layout.gap'], 0)
            return f
        return self.then(value, box or self.store_frag(s.type, name))

    def decl(self, s: ir.Decl) -> Frag | None:
        """None: the declaration makes no boxes (vanilla, without a first value)."""
        if ir.is_array(s.type) and ir.resolve(s.type).n is not None:
            return self.array_decl(s)
        # (a pointer, int *p, holds a table's name: kept by name, like a string)
        if not (ir.is_struct(s.type) or ir.is_int(s.type) or ir.is_float(s.type) or by_name(s.type)):
            raise ir.Unsupported([_where(s) + ("variables of type %s aren't supported yet" % ir.c_name(s.type),)])
        name = '$0-' + self.declare(s.name)
        box = self.decl_frag(s.type, name)
        if s.init is None:
            return box
        value = self.value(self.gen.fit_type(s.init, s.type))
        if box is not None and box.entry is None:   # plain Pd's table for &x: the table beside the store
            f = self.then(value, self.store_frag(s.type, name))
            f.place(box, f.right(self) + self.settings['layout.gap'], 0)
            return f
        return self.then(value, box or self.store_frag(s.type, name))

    def assign(self, s: ir.Assign) -> Frag:
        t = s.target
        if isinstance(t, ir.Index):
            if s.op != '=' and _calls_in([ir.ExprStmt(t.index)]):
                raise ir.Unsupported([_where(s) + ("a[f()] += ... would call f() twice here: "
                                                   "store the index in a variable first",)])
            bt = ir.Prim('double') if s.op not in ('=', '++', '--') and (
                ir.is_float(t.type) or ir.is_float(s.value.type)) else t.type
            value = s.value if s.op == '=' else (
                ir.Binary(s.op[0], t, ir.Lit(1, type=ir.Prim('int')), type=t.type) if s.op in ('++', '--')
                else ir.Binary(s.op[:-1], t, s.value, type=bt))
            return self.array_write(t, self.value(self.gen.fit_type(value, t.type)))
        if ir.is_struct(t.type):
            if s.op != '=':
                raise ir.Unsupported([_where(s) + ('only = works on a whole struct',)])
            return self.then(self.value(s.value), self.store_frag(t.type, self.ref(t)))
        if s.op == '=':
            value = s.value
        elif s.op in ('++', '--'):
            value = ir.Binary(s.op[0], t, ir.Lit(1, type=ir.Prim('int')), type=t.type)
        else:   # x += 0.6 works in floats, then int() stores it into an int, as C does
            bt = ir.Prim('double') if ir.is_float(t.type) or ir.is_float(s.value.type) else t.type
            value = ir.Binary(s.op[:-1], t, s.value, type=bt)
        return self.then(self.value(self.gen.fit_type(value, t.type)), self.store_frag(t.type, self.ref(t)))

    def printf(self, s: ir.Printf | ir.Format, into: bool = False) -> Frag:
        """printf(...) as boxes that print its line; into: a Format, the text as one symbol
        (no [print]), with its spaces kept."""
        fmt = s.fmt[:-1] if s.fmt.endswith('\n') else s.fmt
        # parts: the message box's text ($1 $2 ... for the values); fparts: ELSE's [format] text
        # (C's own conversions for the values, so it formats them the way printf does)
        parts, fparts, args, cols, pos = [], [], list(s.args), [], 0
        kinds = []   # per value: 'f' a number, 's' a string (symbol), 'c' a char to turn into one
        specs = []   # per value: its conversion, without C's size modifiers (%5.2f, %-4s, %x)
        for m in re.finditer(r'%%|%[-+ #0]*\d*(?:\.\d+)?(?:hh|h|ll|l|z|j|t|L)?([diufFeEgGxXcs])', fmt):
            parts.append(fmt[pos:m.start()])
            fparts.append(fmt[pos:m.start()])
            pos = m.end()
            if m.group(0) == '%%':
                parts.append('%')
                fparts.append('%%')
                continue
            if not args:
                raise ir.Unsupported([_where(s) + ('printf has fewer arguments than conversions',)])
            a = args.pop(0)
            # C's size modifiers (%zu, %ld, ...) mean nothing to Pd's floats, and ELSE's
            # [format] doesn't take all of them: keep flags, width, precision, conversion
            spec = re.sub(r'(?:hh|h|ll|l|z|j|t|L)(?=[a-zA-Z]$)', '', m.group(0))
            if isinstance(a, ir.Lit) and isinstance(a.value, str):
                parts.append(spec % a.value)          # formatted now: "%5s" of "ab" is "   ab"
                fparts.append((spec % a.value).replace('%', '%%'))
            elif m.group(1) == 'c' and literal_value(a) is not None:
                parts.append(spec % int(literal_value(a)))
                fparts.append((spec % int(literal_value(a))).replace('%', '%%'))
            elif m.group(1) == 's' and not ir.is_str(a.type):
                raise ir.Unsupported([_where(s) + ("%s of something that isn't a string isn't supported yet",)])
            else:
                kinds.append('s' if m.group(1) == 's' else 'c' if m.group(1) == 'c' else 'f')
                specs.append(spec)
                cols.append(a)
                parts.append('$%d' % len(cols))
                fparts.append(spec)
        parts.append(fmt[pos:])
        fparts.append(fmt[pos:])
        text = ''.join(parts).strip()

        use_format = (not into and self.voc == 'else' and cols and
                      not (self.gen.backslashes and any(k in 'sc' for k in kinds)))

        # Pd prints a number its own way (3.14, never 3.140000), so a value whose conversion
        # isn't a plain %d %i %u %g or %s goes through [makefilename] with that conversion,
        # which formats it as printf does into a symbol; ELSE's [format] does it all itself
        made = [not use_format and (k == 'c' or sp not in ('%d', '%i', '%u', '%g', '%s'))
                for k, sp in zip(kinds, specs)]
        kinds = [('s' if mk else k) for k, mk in zip(kinds, made)] if not use_format else kinds

        def column(a, k):
            v = self.value(a)
            if not made[k]:
                return v
            return self.under(v, 'obj', 'makefilename ' + pdfile.escape(specs[k]), 1, 1,
                              atoms=['makefilename', pdfile.escape(specs[k])])
        if use_format:
            # ELSE's [format]: printf's formatting, one inlet per value; it sends a symbol,
            # which [list trim] turns into the plain line [print] shows
            ftext = ''.join(fparts).strip().replace('\\', '\\\\')   # [format] halves backslashes
            fb = self.box('obj', 'else/format ' + pdfile.escape(ftext), len(cols), 1,
                          atoms=['else/format', pdfile.escape(ftext)])
            top = self.under(self.fan(fb, [column(c, k) for k, c in enumerate(cols)]), 'obj', 'list trim', 1, 1)
            return self.under(top, 'obj', 'c.printf', 1, 0)
        if into:   # one symbol: its spaces escaped, its $1 $2 ... still the values
            atom = pdfile.escape(''.join(parts).replace('\\', '\\\\'))
            msg = self.box('msg', 'symbol ' + atom, 1, 1, atoms=['symbol', atom])
        else:
            msg = self.box('msg', text or 'bang', 1, 1, atoms=literal_atoms(text) or ['bang'])
        if not cols:
            top = Frag()
            top.add(msg, 0, 0)
            top.entry = top.out = (msg, 0)
        elif len(cols) == 1:
            top = self.fan(msg, [column(cols[0], 0)])
        else:
            pack = self.box('obj', 'pack ' + ' '.join('f' if k == 'f' else 's' for k in kinds), len(cols), 1)
            top = self.under_box(self.fan(pack, [column(c, k) for k, c in enumerate(cols)]), msg)
        if into:
            return top
        return self.under(top, 'obj', 'print stdout' if self.voc == 'vanilla' else 'c.printf', 1, 0)

    def check(self, s: ir.Assert) -> Frag:
        cond = s.cond
        if s.kind == 'near':
            p = s.precision if s.precision is not None else 6
            # the native check's rule: |a - b| <= 10^-p times the larger of 1, |a| and |b|
            D = ir.Prim('double')
            a, b = s.cond.left, s.cond.right
            diff = ir.Binary('-', a, b, type=D)
            scale = Max(ir.Lit(1.0, type=D), Max(Abs(a), Abs(b)))
            cond = ir.Binary('<=', Abs(diff), ir.Binary('*', ir.Lit(10.0 ** -p, type=D), scale, type=D),
                             type=ir.Prim('int'))
        tail = ' (%s)' % s.message if s.message else ''
        if s.kind in ('str', 'str_ne'):
            # two strings: [sel] gets the second in its right inlet, then the first: equal -> outlet 0
            want = s.cond.right
            word = want.value if isinstance(want, ir.Lit) and isinstance(want.value, str) else None
            if word and not re.fullmatch(r'[-+.0-9eE]+', word):
                # the usual case, a literal: it is [sel]'s own argument
                c = self.under(self.value(s.cond.left), 'obj', 'sel ' + pdfile.escape(word), 2, 2)
                self.cv.boxes[c.out[0]].args = ['sel', pdfile.escape(word)]
            else:
                sel = self.box('obj', 'sel light-nothing', 2, 2)
                c = self.fan(sel, [self.value(s.cond.left), self.value(want)])
        else:
            c = self.test_box(cond, 'c.assert')
        ab = c.out[0]
        f = Frag()
        f.place(c, 0, 0)
        ok_text, bad_text = 'PASS ' + s.what + tail, 'FAIL ' + s.what + tail
        if s.kind == 'str_ne':   # outlet 0 means equal, which fails a not-equal check
            ok_text, bad_text = bad_text, ok_text
        ok = self.box('msg', ok_text, 1, 1, atoms=literal_atoms(ok_text))
        bad = self.box('msg', bad_text, 1, 1, atoms=literal_atoms(bad_text))
        row, ax = c.rows(), f.x_of(ab)
        okx = ax + self.out_off(ab, 0) - self.in_off(ok, 0)
        need = okx + self.geo[ok].w + self.settings['layout.gap']
        self.widen_until(ab, lambda: ax + self.out_off(ab, 1) - self.in_off(bad, 0) >= need)
        f.add(ok, okx, row)
        f.add(bad, ax + self.out_off(ab, 1) - self.in_off(bad, 0), row)
        pr = self.box('obj', 'print test', 1, 0)
        f.add(pr, okx + self.out_off(ok, 0) - self.in_off(pr, 0), row + 1)
        f.cord(ab, 0, ok, 0)
        f.cord(ab, 1, bad, 0)
        f.cord(ok, 0, pr, 0)
        f.cord(bad, 0, pr, 0)
        f.entry = c.entry
        f.normalise()
        return f

    def return_(self, s: ir.Return) -> Frag:
        fn = self.gen.current_fn
        if fn is None or fn.name == 'main':
            v = s.value if s.value is not None else ir.Lit(0, type=ir.Prim('int'))
            return self.under(self.value(v), 'obj', 'print exit' if self.voc == 'vanilla' else 'c.exit', 1, 0)
        if s.value is None:
            raise ir.Unsupported([_where(s) + ("an early 'return;' in a void function isn't supported yet",)])
        v = self.value(self.gen.fit_type(s.value, fn.ret))
        if self.voc == 'vanilla':
            # no box: the value goes straight to the [outlet] (or on, when laid out inline)
            if v.out[1] != 0:
                v = self.under(v, 'obj', 't a', 1, 1)
            v.returns.append(v.out[0])
            return v
        f = self.under(v, 'obj', 'c.return ' + ir.pd_name(fn.ret), 1, 1)
        f.returns.append(f.out[0])
        return f

    def test_box(self, cond: ir.Expr, c_box: str) -> Frag:
        """The condition's value into a two-way test whose outlet 0 means true and outlet 1
        false: [c.if] / [c.assert], or plain Pd's [sel 1 0] on a 0/1 value (C truth folded
        into the [expr] when the condition isn't a comparison already)."""
        if self.voc == 'vanilla':
            return self.under(self.value(truth(cond)), 'obj', 'sel 1 0', 1, 3)
        return self.under(self.value(cond), 'obj', c_box, 1, 2)

    def if_(self, s: ir.If) -> Frag:
        c = self.test_box(s.cond, 'c.if')
        ib = c.out[0]
        f = Frag()
        f.place(c, 0, 0)
        row = c.rows()
        then = self.block(s.then)
        tx = self.hang(f, (ib, 0), then, row)
        if s.els:
            els = self.block(s.els)
            eb, ei = els.entry
            ix = f.x_of(ib)
            need = tx + then.right(self) + self.settings['layout.gap']
            self.widen_until(ib, lambda: ix + self.out_off(ib, 1) - (els.x_of(eb) + self.in_off(eb, ei)) + els.left() >= need)
            self.hang(f, (ib, 1), els, row)
        f.entry = c.entry
        f.normalise()
        return f

    def until_loop(self, init, cond, body_stmts, step, do: bool = False) -> Frag:
        """Plain Pd's loop. [N( into [until] (N = loop_limit, so a loop bug can't hang Pd;
        here it stops quietly, where the c.* loops print an error). Each round the condition
        goes into [sel 1 0]: 1 runs the body (and then the step, through [t b b]), 0 stops
        [until] through the one upward cord, drawn around the right side. A do-while runs
        the body first and tests after. A for runs its init first, beside an entry [t b b]."""
        gap = self.settings['layout.gap']
        f = Frag()
        cap = self.box('msg', str(self.settings['loop_limit']), 1, 1)
        ini = self.stmt(init) if init is not None else None
        if ini is not None:
            e = self.box('obj', SPINE, 1, 2, chars=SPINE_CHARS)
            f.add(e, 0, 0)
            self.hang(f, (e, 1), ini, 1)
            row = 1 + ini.rows()
            f.add(cap, self.out_off(e, 0) - self.in_off(cap, 0), row)
            f.cord(e, 0, cap, 0)
            f.entry = (e, 0)
        else:
            row = 0
            f.add(cap, 0, 0)
            f.entry = (cap, 0)
        until = self.box('obj', 'until', 2, 1)
        urow = row + 1
        f.add(until, f.x_of(cap) + self.out_off(cap, 0) - self.in_off(until, 0), urow)
        f.cord(cap, 0, until, 0)
        cond_e = truth(cond) if cond is not None else ir.Lit(1, type=ir.Prim('int'))

        def test_under(c: Frag, at_row: int) -> int:
            sel = self.box('obj', 'sel 1 0', 1, 3)
            cb, co = c.out
            f.add(sel, f.x_of(cb) + self.out_off(cb, co) - self.in_off(sel, 0), at_row)
            f.cord(cb, co, sel, 0)
            return sel

        if do:
            t = self.box('obj', SPINE, 1, 2, chars=SPINE_CHARS)
            f.add(t, f.x_of(until) + self.out_off(until, 0) - self.in_off(t, 0), urow + 1)
            f.cord(until, 0, t, 0)
            body = self.block(body_stmts)
            self.hang(f, (t, 1), body, urow + 2)
            c = self.value(cond_e)
            self.hang(f, (t, 0), c, urow + 2 + body.rows())
            sel = test_under(c, urow + 2 + body.rows() + c.rows())
        else:
            c = self.value(cond_e)
            self.hang(f, (until, 0), c, urow + 1)
            srow = urow + 1 + c.rows()
            sel = test_under(c, srow)
            body = self.block(body_stmts)
            st = self.stmt(step) if step is not None else None
            if st is None:
                self.hang(f, (sel, 0), body, srow + 1)
            else:
                t = self.box('obj', SPINE, 1, 2, chars=SPINE_CHARS)
                f.add(t, f.x_of(sel) + self.out_off(sel, 0) - self.in_off(t, 0), srow + 1)
                f.cord(sel, 0, t, 0)
                self.hang(f, (t, 1), body, srow + 2)
                self.hang(f, (t, 0), st, srow + 2 + body.rows())
        # the stop, around everything between [until] and [sel 1 0]
        srow = f.items[sel][1]
        lane = max(x + self.geo[b].w for b, (x, r) in f.items.items() if urow <= r <= srow) + gap
        f.cord(sel, 1, until, 1, ('loop', lane, urow))
        f.normalise()
        return f

    def loop_while(self, s: ir.While) -> Frag:
        if self.voc == 'vanilla':
            return self.until_loop(None, s.cond, s.body, None, do=s.do)
        lb = self.box('obj', ('c.dowhile' if s.do else 'c.while') + self.gen.loop_arg(), 2, 2)
        f = Frag()
        f.add(lb, 0, 0)
        cond = self.value(s.cond)
        cb, ci = cond.entry
        body = self.block(s.body)
        gap = self.settings['layout.gap']
        # the condition hangs from outlet 1, clear of the body's cord from outlet 0
        self.widen_until(lb, lambda: self.out_off(lb, 1) - (cond.x_of(cb) + self.in_off(cb, ci)) + cond.left()
                         >= self.out_off(lb, 0) + gap)
        cx = self.hang(f, (lb, 1), cond, 1)
        self.hang(f, (lb, 0), body, 1 + cond.rows())
        lane = cx + cond.right(self) + gap
        f.cord(*cond.out, lb, 1, ('loop', lane, 0))
        f.entry = (lb, 0)
        f.normalise()
        return f

    def counter_loop(self, s: ir.For, i: str, a: ir.Expr, n: ir.Expr) -> Frag:
        """Plain Pd's counted loop: the count into [until], which bangs an [f] x [+ 1] counter
        that starts at a; each round [t b f f] steps the counter (the upward cord), stores i
        and runs the body. The count is worked out once, before the first round."""
        gap = self.settings['layout.gap']
        f = Frag()
        ncol, acol = self.value(n), self.value(a)
        store = self.store_frag(ir.Prim('int'), '$0-' + self.declare(i))
        e = self.box('obj', 't b b', 1, 2)
        until = self.box('obj', 'until', 2, 1)
        fb = self.box('obj', 'f', 2, 1)
        tb = self.box('obj', 't b f f', 1, 3)
        plus = self.box('obj', '+ 1', 2, 1)
        body = self.block(s.body)
        f.add(e, 0, 0)
        self.hang(f, (e, 0), ncol, 1)
        u = 1 + ncol.rows()
        nb, no = ncol.out
        f.add(until, f.x_of(nb) + self.out_off(nb, no) - self.in_off(until, 0), u)
        # (the start's cord comes down right of everything here: the count's column and [until])
        right = max(x + self.geo[b].w for b, (x, _) in f.items.items() if b != e)
        f.cord(nb, no, until, 0)
        frow = max(u + 1, 1 + acol.rows())
        fx = f.x_of(until) + self.out_off(until, 0) - self.in_off(fb, 0)
        ob, oo = acol.out
        a_out = acol.x_of(ob) + self.out_off(ob, oo) - acol.left()   # from acol's left edge
        # [f] wide enough that its right inlet, straight under the start's column, clears the count's
        self.widen_until(fb, lambda: fx + self.in_off(fb, 1) - a_out >= right + gap)
        ax = fx + self.in_off(fb, 1) - (acol.x_of(ob) + self.out_off(ob, oo))
        f.place(acol, ax, 1)
        eb, ei = acol.entry
        nb2, ni2 = ncol.entry
        f.add(e, self.fit(e, [0, 1], [f.x_of(nb2) + self.in_off(nb2, ni2), f.x_of(eb) + self.in_off(eb, ei)],
                          False, fixed_x=0), 0)
        f.cord(e, 1, eb, ei)            # (e's left outlet already feeds the count: hang above)
        f.add(fb, fx, frow)
        f.cord(until, 0, fb, 0)
        f.cord(ob, oo, fb, 1)
        tx = fx + self.out_off(fb, 0) - self.in_off(tb, 0)
        f.add(tb, tx, frow + 1)
        f.cord(fb, 0, tb, 0)
        # i's box and [+ 1] side by side under [t b f f]'s middle and right outlets; the body
        # under its left outlet, a row lower
        sb, si = store.entry
        sx = tx + self.out_off(tb, 0) + gap
        px = sx + store.right(self) + gap
        self.fit(tb, [1, 2], [sx + store.x_of(sb) + self.in_off(sb, si), px + self.in_off(plus, 0)],
                 False, fixed_x=tx)
        sx = tx + self.out_off(tb, 1) - (store.x_of(sb) + self.in_off(sb, si))
        px = max(tx + self.out_off(tb, 2) - self.in_off(plus, 0), sx + store.right(self) + gap)
        f.place(store, sx, frow + 2)
        f.add(plus, px, frow + 2)
        f.cord(tb, 1, sb, si)
        f.cord(tb, 2, plus, 0)
        self.hang(f, (tb, 0), body, frow + 2 + max(1, store.rows()))
        lane = max(x + self.geo[b].w for b, (x, r) in f.items.items() if frow <= r <= frow + 2) + gap
        f.cord(plus, 0, fb, 1, ('loop', lane, frow))
        f.entry = (e, 0)
        f.normalise()
        return f

    def else_loop(self, s: ir.For, i: str, a: int, n: ir.Expr) -> Frag:
        """ELSE's [loop]: the count in, a..a+count-1 out (its -offset), each through [t b f]
        into i and then the body. No upward cord: [loop] does the counting itself."""
        ncol = self.value(n)
        store = self.store_frag(ir.Prim('int'), '$0-' + self.declare(i))
        lp = self.box('obj', 'else/loop' + (' -offset %d' % a if a else ''), 2, 1)
        tb = self.box('obj', 't b f', 1, 2)
        body = self.block(s.body)
        f = Frag()
        f.place(ncol, 0, 0)
        nb, no = ncol.out
        r = ncol.rows()
        f.add(lp, f.x_of(nb) + self.out_off(nb, no) - self.in_off(lp, 0), r)
        f.cord(nb, no, lp, 0)
        tx = f.x_of(lp) + self.out_off(lp, 0) - self.in_off(tb, 0)
        f.add(tb, tx, r + 1)
        f.cord(lp, 0, tb, 0)
        sb, si = store.entry
        gap = self.settings['layout.gap']
        self.widen_until(tb, lambda: self.out_off(tb, 1) - (store.x_of(sb) + self.in_off(sb, si)) + store.left()
                         >= self.out_off(tb, 0) + gap)
        f.place(store, tx + self.out_off(tb, 1) - (store.x_of(sb) + self.in_off(sb, si)), r + 2)
        f.cord(tb, 1, sb, si)
        self.hang(f, (tb, 0), body, r + 2 + store.rows())
        f.entry = ncol.entry
        f.normalise()
        return f

    def loop_for(self, s: ir.For) -> Frag:
        fn = self.gen.current_fn
        unsafe = {n for f, n in self.gen.addressed if fn is not None and f == fn.name} | self.gen.global_names
        cnt = counted_loop(s, unsafe)
        if cnt is not None and self.voc == 'vanilla':
            return self.counter_loop(s, *cnt)
        if cnt is not None and self.voc == 'else' and literal_value(cnt[1]) is not None \
                and float(literal_value(cnt[1])).is_integer():
            return self.else_loop(s, cnt[0], int(literal_value(cnt[1])), cnt[2])
        if self.voc == 'vanilla':
            return self.until_loop(s.init, s.cond, s.body, s.step)
        lb = self.box('obj', 'c.for' + self.gen.loop_arg(), 2, 4)
        gap = self.settings['layout.gap']
        heads = []
        if s.init is not None:
            heads.append((1, self.stmt(s.init)))
        if s.step is not None:
            heads.append((2, self.stmt(s.step)))
        cond = self.value(s.cond) if s.cond is not None else self.single('msg', '1', 1, 1)
        heads.append((3, cond))
        # header columns side by side, right of the body's cord; [c.for] widened to reach them
        xs, x = [], self.out_off(lb, 0) + gap
        for _, h in heads:
            xs.append(x)
            x += h.right(self) + gap
        entries = []
        for (_, h), hx in zip(heads, xs):
            eb, ei = h.entry
            entries.append(hx + h.x_of(eb) + self.in_off(eb, ei))
        self.fit(lb, [k for k, _ in heads], entries, False, fixed_x=0)
        f = Frag()
        f.add(lb, 0, 0)
        deepest, x_min, hx = 0, self.out_off(lb, 0) + gap, 0
        for k, h in heads:
            # each column under its outlet as far as the width allows, never on its neighbour
            eb, ei = h.entry
            hx = max(x_min, self.out_off(lb, k) - (h.x_of(eb) + self.in_off(eb, ei)))
            f.place(h, hx, 1)
            f.cord(lb, k, eb, ei)
            deepest = max(deepest, h.rows())
            x_min = hx + h.right(self) + gap
        body = self.block(s.body)
        self.hang(f, (lb, 0), body, 1 + deepest)
        lane = hx + cond.right(self) + gap
        f.cord(*cond.out, lb, 1, ('loop', lane, 0))
        f.entry = (lb, 0)
        f.normalise()
        return f

    def block(self, stmts: list[ir.Stmt]) -> Frag:
        """The spine: one [t b b, f 7] per statement, the statement off its right outlet.
        A block is a C scope: names declared in it are gone after it (then vs else too)."""
        saved = dict(self.names)
        try:
            return self._block(stmts)
        finally:
            self.names = saved

    def _block(self, stmts: list[ir.Stmt]) -> Frag:
        f = Frag()
        gap = self.settings['layout.gap']
        row, prev = 0, None
        for s in stmts or [None]:
            t = self.box('obj', SPINE, 1, 2, chars=SPINE_CHARS)
            f.add(t, 0, row)
            if prev is None:
                f.entry = (t, 0)
            else:
                f.cord(prev, 0, t, 0)
            prev = t
            if s is None:
                break
            sf = self.stmt(s)
            if sf is not None and sf.entry is None:   # boxes only (an array's table): no cord
                f.place(sf, self.out_off(t, 1) - 4, row + 1)
            elif sf is not None:   # (None: a statement with nothing to show; its comment still says it)
                self.hang(f, (t, 1), sf, row + 1)
            if self.settings['comments'] and s.src is not None and s.src.text:
                text = comment_text(s.src.text)
                if text:
                    f.add(self.box('text', text, 0, 0), self.geo[t].w + gap, row)
            row += 1 + (sf.rows() if sf is not None else 0)
        return f

    # -- onto the canvas

    def finish(self, frag: Frag):
        R = self.settings['layout.row']
        ox, oy = self.settings['layout.origin_x'], self.settings['layout.origin_y']
        for b, (x, r) in frag.items.items():
            box = self.cv.boxes[b]
            box.x, box.y = ox + x, oy + r * R
        # the window opens big enough for what's in it (within reason)
        right = max((self.cv.boxes[b].x + self.geo[b].w for b in frag.items), default=200)
        bottom = max((self.cv.boxes[b].y + BOX_H for b in frag.items), default=100)
        h = self.cv.header
        if len(h) >= 6:
            h[4], h[5] = str(min(max(right + 40, 300), 1400)), str(min(max(bottom + 40, 200), 900))
        for s, o, d, i, route in frag.cords:
            path = None
            if route is not None:
                kind, lane, top = route
                sb, db = self.cv.boxes[s], self.cv.boxes[d]
                gs, gd = self.geo[s], self.geo[d]
                ocx = sb.x + iolet_x(gs.w, gs.nin, gs.nout, o, False)
                ocy = sb.y + BOX_H
                icx = db.x + iolet_x(gd.w, gd.nin, gd.nout, i, True)
                lx, ty = ox + lane, oy + top * R - 10
                if kind == 'elbow':   # down, across just above the target, down: no diagonal
                    pts = [(ocx, ocy), (ocx, ty), (icx, ty), (icx, db.y)] if ocx != icx and ty > ocy else None
                else:
                    pts = [(ocx, ocy), (ocx, ocy + 10), (lx, ocy + 10), (lx, ty), (icx, ty), (icx, db.y)]
                path = pdgeom.cord_path_from_points(pts, (ocx, ocy)) if pts else None
            self.cv.connect(s, o, d, i, path)


# ---- the generator: every file of one program


class Generator:
    def __init__(self, prog: ir.Program, settings: dict, lesson: bool = False, header: str = ''):
        self.prog = prog
        self.settings = settings
        self.lesson = lesson
        self.header = header
        self.files: dict[str, Canvas | None] = {}
        self.structs_used: set[str] = set()
        self.current_fn: ir.Function | None = None
        self.copies: dict[str, int] = {}   # function -> subpatch copies made so far
        from .passes import _walk_exprs
        self.addressed = {(f.name, e.arg.name) for f in prog.functions for e in _walk_exprs(f.body)
                          if isinstance(e, ir.AddrOf) and isinstance(e.arg, ir.Var)}
        self.global_names = {g.name for g in prog.globals}
        self.tabled_globals = {'light-' + n for _, n in self.addressed if n in self.global_names}
        # ELSE's [format] halves every run of backslashes in what it prints, so a printf whose
        # %s or %c could carry one (some string or char in the program has one) uses a message
        lits = [e for f in prog.functions for e in _walk_exprs(f.body) if isinstance(e, ir.Lit)]
        lits += [e for e in _walk_exprs(prog.globals) if isinstance(e, ir.Lit)]
        self.backslashes = any((isinstance(e.value, str) and '\\' in e.value) or
                               (e.value == 92 and getattr(e.type, 'name', '') == 'char') for e in lits)
        self.library = False               # True while writing a patch of functions to try

    def loop_arg(self) -> str:
        lim = self.settings['loop_limit']
        return '' if lim == DEFAULTS['loop_limit'] else ' %d' % lim

    def fit_type(self, e: ir.Expr, t: ir.CType) -> ir.Expr:
        """C converts a float stored into an int; a table wouldn't, so say int() outright."""
        if ir.is_int(t) and ir.is_float(e.type) and not (isinstance(e, ir.Cast) and ir.is_int(e.to)):
            return ir.Cast(t, e, implicit=True, type=t)
        return e

    # -- structs

    def struct_def(self, t: ir.CType) -> ir.StructDef:
        r = ir.resolve(t)
        if not isinstance(r, ir.StructT):
            raise ir.Unsupported([('?', 0, 'not a struct: %s' % ir.c_name(t))])
        sd = self.prog.struct(r.tag)
        if sd is None:
            raise ir.Unsupported([('?', 0, 'struct %s is not defined' % r.tag)])
        for fd in sd.fields:
            if not (ir.is_int(fd.type) or ir.is_float(fd.type)):
                raise ir.Unsupported([((sd.src.file, sd.src.line) if sd.src else ('?', 0)) + (
                    "struct %s: field %s of type %s isn't supported yet" % (sd.tag, fd.name, ir.c_name(fd.type)),)])
        return sd

    def struct_box(self, t: ir.CType) -> str:
        sd = self.struct_def(t)
        self.structs_used.add(sd.tag)
        return 'struct.' + sd.tag

    def _row_under(self, em: Emitter, f: Frag, src: tuple[int, int], boxes: list[int], row: int):
        """boxes side by side on row, the first straight under src."""
        gap = self.settings['layout.gap']
        sb, so = src
        x = f.x_of(sb) + em.out_off(sb, so) - em.in_off(boxes[0], 0)
        for b in boxes:
            f.add(b, x, row)
            x += em.geo[b].w + gap

    def struct_files(self):
        font = self.settings['layout.font']
        for tag in sorted(self.structs_used):
            sd = self.prog.struct(tag)
            n = len(sd.fields)
            ftypes = ' '.join('f' for _ in sd.fields)
            title = comment_text('struct %s { %s }' % (tag, ' '.join('%s %s;' % (ir.c_name(fd.type), fd.name)
                                                                      for fd in sd.fields)))
            layout = ', '.join('%s at byte %d' % (fd.name, fd.offset) for fd in sd.fields)

            # struct.T $0-s: a bang declares it, a list (in field order) also initialises it
            cv = Canvas(header=pdfile.root_header(font=font))
            em = Emitter(self, cv)
            f = Frag()
            f.add(em.box('text', title, 0, 0), 0, 0)
            inl = em.box('obj', 'inlet', 0, 1)
            rb = em.box('obj', 'route bang', 1, 2)
            up = em.box('obj', 'unpack ' + ftypes, 1, n)
            vars_ = [em.box('obj', 'c.var %s $1.%s' % (ir.pd_name(fd.type), fd.name), 1, 0) for fd in sd.fields]
            f.add(inl, 0, 1)
            f.add(rb, f.x_of(inl) + em.out_off(inl, 0) - em.in_off(rb, 0), 2)
            f.cord(inl, 0, rb, 0)
            row = Frag()
            x = 0
            for v in vars_:
                row.add(v, x, 0)
                x += em.geo[v].w + self.settings['layout.gap']
            targets = [row.x_of(v) + em.in_off(v, 0) for v in vars_]
            upx = em.fit(up, list(range(n)), targets, False)
            shift = f.x_of(rb) + em.out_off(rb, 1) - (upx + em.in_off(up, 0))
            f.add(up, upx + shift, 3)
            f.place(row, shift, 4)
            f.cord(rb, 1, up, 0)
            for k, v in enumerate(vars_):
                f.cord(up, k, v, 0)
            f.add(em.box('text', 'sizeof %d bytes in 32-bit C: %s' % (sd.size, layout), 0, 0), 0, 5)
            if sd.typedef:
                f.add(em.box('obj', 'c.typedef ' + sd.typedef, 0, 0), 0, 6)
            f.normalise()
            em.finish(f)
            self.files['struct.%s.pd' % tag] = cv

            # struct.T.get $0-s: bang -> the struct as a list
            cv = Canvas(header=pdfile.root_header(font=font))
            em = Emitter(self, cv)
            inl = em.box('obj', 'inlet', 0, 1)
            pack = em.box('obj', 'pack ' + ftypes, n, 1)
            body = em.fan(pack, [em.single('obj', 'c.get $1.' + fd.name, 1, 1) for fd in sd.fields])
            f = Frag()
            f.add(inl, 0, 0)
            em.hang(f, (inl, 0), body, 1)
            outl = em.box('obj', 'outlet', 1, 0)
            pb, po = body.out
            f.add(outl, f.x_of(pb) + em.out_off(pb, po) - em.in_off(outl, 0), f.rows())
            f.cord(pb, po, outl, 0)
            f.normalise()
            em.finish(f)
            self.files['struct.%s.get.pd' % tag] = cv

            # struct.T.set $0-s: a list -> every field
            cv = Canvas(header=pdfile.root_header(font=font))
            em = Emitter(self, cv)
            inl = em.box('obj', 'inlet', 0, 1)
            up = em.box('obj', 'unpack ' + ftypes, 1, n)
            sets = [em.box('obj', 'c.set $1.' + fd.name, 1, 0) for fd in sd.fields]
            row = Frag()
            x = 0
            for v in sets:
                row.add(v, x, 0)
                x += em.geo[v].w + self.settings['layout.gap']
            upx = em.fit(up, list(range(n)), [row.x_of(v) + em.in_off(v, 0) for v in sets], False)
            f = Frag()
            f.add(up, upx, 1)
            f.add(inl, upx + em.in_off(up, 0) - em.out_off(inl, 0), 0)
            f.cord(inl, 0, up, 0)
            f.place(row, 0, 2)
            for k, v in enumerate(sets):
                f.cord(up, k, v, 0)
            f.normalise()
            em.finish(f)
            self.files['struct.%s.set.pd' % tag] = cv

    # -- functions

    def file_name(self, fn: ir.Function) -> str:
        """The name of fn's own abstraction, as its box and its file (without .pd). A box
        finds an object before a file, so a name plugdata already has an object for ([swap],
        [max], [f], ELSE's and cyclone's too) gets fn. in front: [fn.swap], fn.swap.pd. A C++
        namespace's :: becomes a dot (Windows file names can't have ':')."""
        name = fn.name.replace('::', '.')
        if name in PD_NAMES or name.startswith(('c.', 'struct.', 'fn.')) or name == 'main':
            name = 'fn.' + name
        return name

    def function_box(self, em: Emitter, fn: ir.Function, nin: int, nout: int) -> int:
        """The box that calls fn. functions = 'auto' (the default): a function called from one
        place is a [pd name] subpatch there, one called from more places is [name] with its
        own name.pd abstraction. 'subpatch' or 'file' force one or the other (subpatch copies
        get their own storage names, since a subpatch shares its parent's $0)."""
        mode = self.settings['functions']
        calls = fn.call_sites + (1 if self.library else 0)   # a library patch calls each one once more
        if mode == 'file' or (mode == 'auto' and calls != 1):
            fname = self.file_name(fn) + '.pd'
            if fname not in self.files:
                self.files[fname] = None   # reserved while it is built
                self.files[fname] = self.function_canvas(fn, pdfile.root_header(font=self.settings['layout.font']), '')
            return em.box('obj', self.file_name(fn), nin, nout)
        k = self.copies.get(fn.name, 0) + 1
        self.copies[fn.name] = k
        inner = self.function_canvas(fn, pdfile.subpatch_header(fn.name), fn.name + (':' if k == 1 else '~%d:' % k))
        return em.subpatch_box(fn.name, inner, nin, nout)

    def function_canvas(self, fn: ir.Function, header: list[str], prefix: str,
                        announce: str | None = None) -> Canvas:
        saved, self.current_fn = self.current_fn, fn
        cv = Canvas(header=header)
        em = Emitter(self, cv, prefix)
        gap = self.settings['layout.gap']
        f = Frag()
        if fn.params:
            stores = [em.param_frag(p.type, '$0-' + em.declare(p.name)) for p in fn.params]
            inlets = [em.box('obj', 'inlet', 0, 1) for _ in fn.params]
            t = em.box('obj', 't b a', 1, 2, chars=SPINE_CHARS)
            # parameter 1 is stored by [t b a]'s right outlet; the others straight under their inlets
            f.add(t, 0, 1)
            f.add(inlets[0], em.in_off(t, 0) - em.out_off(inlets[0], 0), 0)
            f.cord(inlets[0], 0, t, 0)
            eb, ei = stores[0].entry
            x = em.out_off(t, 1) - (stores[0].x_of(eb) + em.in_off(eb, ei))
            f.place(stores[0], x, 2)
            f.cord(t, 1, eb, ei)
            x += stores[0].right(em) + gap
            for k in range(1, len(fn.params)):
                s = stores[k]
                eb, ei = s.entry
                sx = x - s.left()
                f.place(s, sx, 2)
                f.add(inlets[k], sx + s.x_of(eb) + em.in_off(eb, ei) - em.out_off(inlets[k], 0), 0)
                f.cord(inlets[k], 0, eb, ei)
                x = sx + s.right(em) + gap
            start, row = (t, 0), 2 + max(s.rows() for s in stores)
        else:
            inl = em.box('obj', 'inlet', 0, 1)
            f.add(inl, 0, 0)
            start, row = (inl, 0), 1
        stmts = ([Announce(announce)] if announce else []) + list(fn.body)
        em.hang(f, start, em.block(stmts), row)
        if not (isinstance(fn.ret, ir.Prim) and fn.ret.name == 'void'):
            outl = em.box('obj', 'outlet', 1, 0)
            last = f.returns[-1] if f.returns else None
            x = f.x_of(last) + em.out_off(last, 0) - em.in_off(outl, 0) if last is not None else 0
            orow = f.rows()
            f.add(outl, x, orow)
            for r in f.returns:
                f.cord(r, 0, outl, 0, None if r == last else ('elbow', 0, orow))
        if self.settings['comments']:
            sig = '%s %s(%s)' % (ir.c_name(fn.ret), fn.name,
                                 ', '.join('%s %s' % (ir.c_name(p.type), p.name) for p in fn.params) or 'void')
            f.add(em.box('text', sig, 0, 0), f.right(em) + gap, 0)
        f.normalise()
        em.finish(f)
        self.current_fn = saved
        return cv

    # -- whole patches

    def _top(self, em: Emitter, f: Frag, autorun: bool) -> tuple[int, int]:
        """The header comment, the start [bang( and, with autorun, [loadbang] in front of it.
        Returns (start box, first free row)."""
        f.add(em.box('text', self.header, 0, 0), 0, 0)
        # plugdata wraps a comment at 60 characters, about 16 px a line: rows of 40 px it needs
        lines = -(-len(self.header) // 60)
        h = max(1, -(-(lines * 16) // self.settings['layout.row']))
        start = em.box('msg', 'bang', 1, 1)
        if not autorun:
            f.add(start, 0, h)
            return start, h + 1
        lb = em.box('obj', 'loadbang', 0, 1)
        t = em.box('obj', 't b b', 1, 2)
        done = em.box('obj', 'print light-done', 1, 0)
        f.add(lb, 0, h)
        f.add(t, 0, h + 1)
        f.add(done, 0, h + 2)
        f.cord(lb, 0, t, 0)
        f.cord(t, 0, done, 0)
        f.add(start, em.geo[t].w + 40, h + 1)
        f.cord(t, 1, start, 0)
        return start, h + 3

    def main_patch(self, autorun: bool = False):
        main = self.prog.function('main')
        if main is None:
            raise ir.Unsupported([(self.prog.files[0] if self.prog.files else '?', 0, 'there is no main()')])
        self.current_fn = main
        cv = Canvas(header=pdfile.root_header(w=900, h=700, font=self.settings['layout.font']))
        em = Emitter(self, cv)
        f = Frag()
        start, row = self._top(em, f, autorun)
        f.add(em.box('text', 'click to run main()', 0, 0), f.x_of(start) + em.geo[start].w + self.settings['layout.gap'],
              f.items[start][1])
        em.hang(f, (start, 0), em.block([GlobalInit(g) for g in self.prog.globals] + list(main.body)), row)
        f.normalise()
        em.finish(f)
        self.files['main.pd'] = cv
        self.struct_files()

    def lesson_patch(self, autorun: bool = False):
        """The test runner: a [bang( for all tests, then each test with its own [bang(."""
        cv = Canvas(header=pdfile.root_header(w=900, h=700, font=self.settings['layout.font']))
        em = Emitter(self, cv)
        gap = self.settings['layout.gap']
        tests = [t for t in (self.prog.function(n) for n in self.prog.tests) if t is not None]
        if not tests:
            raise ir.Unsupported([(self.prog.files[-1] if self.prog.files else '?', 0, 'no munit tests found')])
        f = Frag()
        allb, row = self._top(em, f, autorun)
        f.add(em.box('text', 'all tests (PASS / FAIL lines go to the console)', 0, 0),
              f.x_of(allb) + em.geo[allb].w + gap, f.items[allb][1])
        inline = self.settings['tests'] == 'inline'
        prev = None
        if self.prog.globals:   # the globals, set once before the tests (one run of the program)
            gt = em.box('obj', SPINE, 1, 2, chars=SPINE_CHARS)
            f.add(gt, f.x_of(allb) + em.out_off(allb, 0) - em.in_off(gt, 0), row)
            f.cord(allb, 0, gt, 0)
            gb = em.block([GlobalInit(g) for g in self.prog.globals])
            em.hang(f, (gt, 1), gb, row + 1)
            f.add(em.box('text', 'the globals, set when the program starts', 0, 0),
                  f.x_of(gt) + em.geo[gt].w + gap, row)
            prev, row = gt, row + 2 + gb.rows()
        for k, fn in enumerate(tests, 1):
            t = em.box('obj', SPINE, 1, 2, chars=SPINE_CHARS)
            if prev is None:
                f.add(t, f.x_of(allb) + em.out_off(allb, 0) - em.in_off(t, 0), row)
                f.cord(allb, 0, t, 0)
            else:
                f.add(t, f.x_of(prev), row)
                f.cord(prev, 0, t, 0)
            note = 'run %s%s' % (fn.name, ' (boot.dev runs this one on Submit)' if fn.test == 'SUBMIT' else '')
            one = em.box('msg', 'bang', 1, 1)
            if inline:
                # the test's own spine hangs off the main one; its [bang( sits beside the top
                stmts = [Announce('RUN ' + fn.name)] + list(fn.body)
                body = em.scoped(fn, 't%d:' % k, lambda: em.block(stmts))
                em.hang(f, (t, 1), body, row + 1)
                eb, ei = body.entry
                f.add(one, f.x_of(eb) + em.geo[eb].w + gap, row)
                f.cord(one, 0, eb, ei)
                f.add(em.box('text', note, 0, 0), f.x_of(one) + em.geo[one].w + gap, row)
                row += 2 + body.rows()
            else:
                inner = self.function_canvas(fn, pdfile.subpatch_header(fn.name), 't%d:' % k,
                                             announce='RUN ' + fn.name)
                sp = em.subpatch_box(fn.name, inner, 1, 0)
                spx = f.x_of(t) + em.out_off(t, 1) - em.in_off(sp, 0)
                f.add(sp, spx, row + 1)
                f.cord(t, 1, sp, 0)
                f.add(one, spx + em.geo[sp].w + gap, row)   # a row up: its cord goes down into the box
                f.cord(one, 0, sp, 0)
                f.add(em.box('text', note, 0, 0), f.x_of(one) + em.geo[one].w + gap, row)
                row += 2
            prev = t
        f.normalise()
        em.finish(f)
        self.files['main.pd'] = cv
        self.struct_files()


class _Library:
    pass


def _example(t: ir.CType, k: int, gen: 'Generator') -> str:
    if ir.is_str(t):
        return 'symbol example'
    if ir.is_struct(t):
        sd = gen.struct_def(t)
        return ' '.join(str(i + 1) for i in range(len(sd.fields)))
    return str(k + 1)


LIBRARY_WRAP = 6000   # px: past this, the next function starts a new row of them (side by side to compare)


def library_patch(gen: 'Generator'):
    """No main and no tests: every function side by side, each with a [bang( that calls it
    with example values (edit the message boxes). What it returns shows in a box under it
    (a struct as its fields, in order) and goes to the console too."""
    cv = Canvas(header=pdfile.root_header(w=900, h=700, font=gen.settings['layout.font']))
    em = Emitter(gen, cv)
    gap = gen.settings['layout.gap']
    f = Frag()
    f.add(em.box('text', gen.header, 0, 0), 0, 0)
    gen.library = True
    fns = [fn for fn in gen.prog.functions if fn.test is None and fn.name != 'main']
    if not fns:
        raise ir.Unsupported([(gen.prog.files[0] if gen.prog.files else '?', 0, 'no functions to translate')])
    lines = -(-len(gen.header) // 60)   # the header's rows, as in Generator._top
    x, row, band = 0, max(1, -(-(lines * 16) // gen.settings['layout.row'])), 0
    if gen.prog.globals:
        # no main() to start the program, so the globals are set when the patch opens
        lb = em.box('obj', 'loadbang', 0, 1)
        f.add(lb, 0, row)
        f.add(em.box('text', 'the globals, set when the patch opens', 0, 0), em.geo[lb].w + gap, row)
        gb = em.block([GlobalInit(g) for g in gen.prog.globals])
        em.hang(f, (lb, 0), gb, row + 1)
        row += 1 + gb.rows() + 1
    # band: the most rows a function has taken in this row of them
    for fn in fns:
        gen.current_fn = None
        sig = '%s %s(%s)' % (ir.c_name(fn.ret), fn.name,
                             ', '.join('%s %s' % (ir.c_name(p.type), p.name) for p in fn.params) or 'void')
        cols = [em.single('msg', _example(p.type, k, gen), 1, 1) for k, p in enumerate(fn.params)]
        call = em.call_frag(fn, cols)
        go = em.box('msg', 'bang', 1, 1)
        block = Frag()
        block.add(go, 0, 0)
        em.hang(block, (go, 0), call, 1)
        if call.out is not None:
            _show_value(em, block, call.out, fn, gap)
        block.normalise()
        head = em.box('text', sig, 0, 0)
        hint = em.box('text', 'click [bang( to call it (change the numbers to try others)', 0, 0)
        w = max(block.right(em), em.geo[head].w, em.geo[hint].w)
        if x and x + w > LIBRARY_WRAP:
            x, row, band = 0, row + band + 3, 0
        f.add(head, x, row)
        f.add(hint, x, row + 1)
        f.place(block, x, row + 2)
        band = max(band, block.rows())
        x += w + 3 * gap
    f.normalise()
    em.finish(f)
    gen.files['main.pd'] = cv
    gen.struct_files()


def _show_value(em: 'Emitter', block: Frag, out: tuple[int, int], fn: ir.Function, gap: int):
    """Under a call's value: [t a a], then [set $1 ..( into a message box that keeps showing
    the value (left), and [print name] for the console (right)."""
    ob, oo = out
    n = len(em.gen.struct_def(fn.ret).fields) if ir.is_struct(fn.ret) else 1
    r = block.rows()
    if em.voc == 'else':
        # ELSE's [display] shows what passes through it and passes it on
        d = em.box('obj', 'else/display -chars %d' % max(8, 4 * n), 1, 1)
        pr = em.box('obj', 'print ' + fn.name, 1, 0)
        dx = block.x_of(ob) + em.out_off(ob, oo) - em.in_off(d, 0)
        block.add(d, dx, r)
        block.add(pr, dx + em.out_off(d, 0) - em.in_off(pr, 0), r + 1)
        block.add(em.box('text', 'what it returned', 0, 0),
                  dx + max(em.geo[d].w, 7 * max(8, 4 * n) + 12) + gap, r)
        block.cord(ob, oo, d, 0)
        block.cord(d, 0, pr, 0)
        return
    tt = em.box('obj', 't a a', 1, 2)
    setm = em.box('msg', 'set ' + ' '.join('$%d' % (i + 1) for i in range(n)), 1, 1)
    pr = em.box('obj', 'print ' + fn.name, 1, 0)
    shown = em.box('msg', '', 1, 1, chars=max(8, 5 * n))
    tx = block.x_of(ob) + em.out_off(ob, oo) - em.in_off(tt, 0)
    sx = tx + em.out_off(tt, 0) - em.in_off(setm, 0)
    em.widen_until(tt, lambda: tx + em.out_off(tt, 1) - em.in_off(pr, 0) >= sx + em.geo[setm].w + gap)
    block.add(tt, tx, r)
    block.add(setm, sx, r + 1)
    block.add(pr, tx + em.out_off(tt, 1) - em.in_off(pr, 0), r + 1)
    block.add(shown, sx + em.in_off(setm, 0) - em.in_off(shown, 0), r + 2)
    block.add(em.box('text', 'what it returned', 0, 0),
              block.x_of(shown) + em.geo[shown].w + gap, r + 2)
    block.cord(ob, oo, tt, 0)
    block.cord(tt, 0, setm, 0)
    block.cord(tt, 1, pr, 0)
    block.cord(setm, 0, shown, 0)


def header_line(prog: ir.Program, settings: dict) -> str:
    changed = {k: v for k, v in settings.items() if k in DEFAULTS and v != DEFAULTS[k]}
    files = ', '.join(Path(f).name for f in prog.files) or 'C'
    extra = (' with ' + ', '.join('%s=%s' % kv for kv in sorted(changed.items()))) if changed else ''
    return 'Made by Light %s from %s%s. Change the C and run Light again.' % (__version__, files, extra)


def kind_of(prog: ir.Program) -> str:
    """'tests' (munit tests: a test runner), 'main' (a program) or 'library' (functions only)."""
    if prog.tests:
        return 'tests'
    if prog.function('main') is not None:
        return 'main'
    return 'library'


def generate(prog: ir.Program, settings: dict, lesson: bool = False, autorun: bool = False) -> dict[str, Canvas]:
    """Every file of the patch; the main one is 'main.pd'. What it holds follows from the
    program: a test runner, main(), or the functions to try (lesson is kept for callers)."""
    gen = Generator(prog, settings, lesson=lesson, header=header_line(prog, settings))
    kind = kind_of(prog)
    if kind == 'tests':
        gen.lesson_patch(autorun=autorun)
    elif kind == 'main':
        gen.main_patch(autorun=autorun)
    else:
        library_patch(gen)
    return {k: v for k, v in gen.files.items() if v is not None}


# ---- writing a folder

STATE = '.light-written.json'


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode('utf-8', 'surrogateescape')).hexdigest()


def used_boxes(files: dict[str, Canvas]) -> set[str]:
    """The c.* box names the patches use, subpatches included."""
    found = set()

    def walk(cv):
        for bx in cv.boxes:
            if bx.kind == 'restore' and bx.canvas is not None:
                walk(bx.canvas)
            elif bx.kind == 'obj' and bx.name.startswith('c.'):
                found.add(bx.name)
    for cv in files.values():
        walk(cv)
    return found


def write_output(out_dir, files: dict[str, Canvas], force: bool = False, main_name: str = 'main.pd') -> list[str]:
    """Write the patches and copy the c.* boxes (with their help files) next to them.
    Light remembers what it wrote, so a file you changed by hand is never overwritten
    silently (FileExistsError; force=True overwrites). Returns the names written."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    state_path = out / STATE
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    texts = {(main_name if name == 'main.pd' else name): pdfile.render(cv) for name, cv in files.items()}
    if ABSTRACTIONS.is_dir():
        for box in sorted(used_boxes(files)):
            for p in (ABSTRACTIONS / (box + '.pd'), ABSTRACTIONS / (box + '-help.pd')):
                if p.is_file():
                    texts[p.name] = p.read_text()
    edited = []
    for name, text in texts.items():
        p = out / name
        if p.exists():
            cur = _sha(p.read_text(errors='surrogateescape'))
            if cur != state.get(name, _sha(text)) and cur != _sha(text):
                edited.append(name)
    if edited and not force:
        raise FileExistsError('changed since Light wrote them (use --force to overwrite): ' + ', '.join(sorted(edited)))
    for name, text in texts.items():
        (out / name).write_text(text)
        state[name] = _sha(text)
    state_path.write_text(json.dumps(state, indent=1, sort_keys=True) + '\n')
    return sorted(texts)
