"""Read and write Pd patch files (.pd).

A .pd file is a list of records, each ending in an unescaped ';':

    #N canvas 0 50 450 300 12;
    #X obj 20 20 inlet;
    #X connect 0 0 1 0;

Atoms are kept exactly as written ("raw"), backslashes included, so reading and writing a
file loses nothing. unescape() turns a raw atom into the text Pd means; escape() and
text_atoms() go the other way with Pd's own rules (m_atom.c atom_string, m_binbuf.c
binbuf_write).
"""

from __future__ import annotations

from dataclasses import dataclass, field

_SPACE = ' \t\r\n'


# ---- atoms


def escape(text: str) -> str:
    """One symbol atom as Pd writes it (m_atom.c:89-104): a backslash before ';' ',' '\\'
    and space, and before a '$' that a digit follows ('$0-x' -> '\\$0-x', but '$i1' stays)."""
    out = []
    for i, ch in enumerate(text):
        if ch in ';,\\ ' or (ch == '$' and text[i + 1:i + 2].isdigit()):
            out.append('\\')
        out.append(ch)
    return ''.join(out)


def unescape(atom: str) -> str:
    """The text a raw atom stands for: drops each escaping backslash."""
    out, i = [], 0
    while i < len(atom):
        if atom[i] == '\\' and i + 1 < len(atom):
            i += 1
        out.append(atom[i])
        i += 1
    return ''.join(out)


def text_atoms(text: str) -> list[str]:
    """Words typed into a box or a comment -> raw atoms, the way Pd saves them: split at
    whitespace, every ',' and ';' an atom of its own written '\\,' and '\\;' (Pd saves the
    commas and semicolons inside box text as escaped symbols), everything else escaped by
    escape()."""
    atoms, word = [], []

    def flush():
        if word:
            atoms.append(escape(''.join(word)))
            word.clear()

    for ch in text:
        if ch in _SPACE:
            flush()
        elif ch in ',;':
            flush()
            atoms.append('\\' + ch)
        else:
            word.append(ch)
    flush()
    return atoms


def canonical(atoms: list[str]) -> str:
    """A record as modern Pd writes it (binbuf_write, m_binbuf.c:942-972): atoms joined by
    single spaces, a bare ',' glued to the atom before it, and a final ';'."""
    # (never strip spaces from the text: an atom may end in an escaped space, 'Error:\\ ')
    tokens: list[str] = []
    for a in atoms:
        if a == ',' and tokens:
            tokens[-1] += ','
        else:
            tokens.append(a)
    return ' '.join(tokens) + ';'


# ---- records


@dataclass
class Record:
    """One record. atoms: raw, without the final ';'. lead: the whitespace before it in the
    file. body: its exact text as read, ending in ';' (None for records Light makes)."""
    atoms: list[str]
    lead: str = ''
    body: str | None = None

    @property
    def head(self) -> str:
        return ' '.join(self.atoms[:2])

    def render(self) -> str:
        return self.lead + (self.body if self.body is not None else canonical(self.atoms))


def split_records(text: str) -> tuple[list[Record], str]:
    """Split a .pd file into records. Returns (records, tail): tail is whatever follows the
    last ';' (normally a newline). Raises ValueError on a record with no final ';'."""
    records, i, n = [], 0, len(text)
    while True:
        start = i
        while i < n and text[i] in _SPACE:
            i += 1
        if i == n:
            return records, text[start:]
        j, atoms, word = i, [], []
        while True:
            if i == n:
                raise ValueError('unterminated record at offset %d: %r' % (j, text[j:j + 60]))
            ch = text[i]
            if ch == '\\' and i + 1 < n:
                word.append(text[i:i + 2])
                i += 2
                continue
            if ch in _SPACE or ch in ',;':
                if word:
                    atoms.append(''.join(word))
                    word = []
                i += 1
                if ch == ',':
                    atoms.append(',')
                elif ch == ';':
                    break
                continue
            word.append(ch)
            i += 1
        records.append(Record(atoms, text[start:j], text[j:i]))


# ---- the patch tree

_BOX_KINDS = {'obj', 'msg', 'text', 'floatatom', 'symbolatom', 'listbox', 'scalar', 'array'}
_NO_XY = {'scalar', 'array'}  # '#X array name size float flags', '#X scalar template ...'


@dataclass
class Connect:
    src: int
    outlet: int
    dst: int
    inlet: int
    path: str | None = None  # plugdata's segmented-cord shape (the optional 5th atom)

    def atoms(self) -> list[str]:
        a = ['#X', 'connect', str(self.src), str(self.outlet), str(self.dst), str(self.inlet)]
        return a + [self.path] if self.path else a


@dataclass
class Box:
    """One object on a canvas. kind: obj msg text floatatom symbolatom listbox scalar array,
    or 'restore' for a subpatch or graph (canvas holds its contents). args: raw atoms after
    x y (for a subpatch, after '#X restore x y', e.g. ['pd', 'name']), without ', f N'."""
    kind: str
    x: int
    y: int
    args: list[str]
    width: int | None = None
    canvas: Canvas | None = None
    nin: int | None = None   # inlet/outlet counts, when the writer knows them (layout only)
    nout: int | None = None
    extra: list[Record] = field(default_factory=list)  # records that follow it (e.g. '#A' data)

    @property
    def name(self) -> str:
        """The class name: 'pd' for a subpatch, the first word for an object."""
        return unescape(self.args[0]) if self.args else ''

    @property
    def words(self) -> list[str]:
        return [unescape(a) for a in self.args]

    @property
    def text(self) -> str:
        return ' '.join(self.words)

    def atoms(self) -> list[str]:
        if self.kind == 'restore':
            return ['#X', 'restore', str(self.x), str(self.y)] + self.args
        head = ['#X', self.kind] + ([] if self.kind in _NO_XY else [str(self.x), str(self.y)])
        tail = [',', 'f', str(self.width)] if self.width and self.kind not in _NO_XY else []
        return head + self.args + tail


@dataclass
class Canvas:
    """A canvas: the root patch, an abstraction file or a subpatch. header: the '#N canvas'
    atoms; Pd numbers boxes in the order they appear, which is their index here."""
    header: list[str] = field(default_factory=lambda: ['#N', 'canvas', '0', '50', '450', '300', '12'])
    boxes: list[Box] = field(default_factory=list)
    connects: list[Connect] = field(default_factory=list)
    coords: list[str] | None = None
    preamble: list[Record] = field(default_factory=list)  # unmodelled records before any box
    other: list[Record] = field(default_factory=list)     # unmodelled records after the cords

    # -- building

    def add(self, kind: str, x: int, y: int, text: str = '', width: int | None = None,
            nin: int | None = None, nout: int | None = None) -> int:
        """Add a box whose text is typed as in plugdata ('c.var int $0-x'); returns its index."""
        self.boxes.append(Box(kind, int(x), int(y), text_atoms(text), width, None, nin, nout))
        return len(self.boxes) - 1

    def obj(self, x, y, text, **kw) -> int:
        return self.add('obj', x, y, text, **kw)

    def msg(self, x, y, text, **kw) -> int:
        return self.add('msg', x, y, text, **kw)

    def comment(self, x, y, text, **kw) -> int:
        return self.add('text', x, y, text, **kw)

    def subpatch(self, x: int, y: int, name: str, inner: Canvas, width: int | None = None) -> int:
        self.boxes.append(Box('restore', int(x), int(y), ['pd'] + text_atoms(name), width, inner))
        return len(self.boxes) - 1

    def connect(self, src: int, outlet: int, dst: int, inlet: int, path: str | None = None):
        self.connects.append(Connect(src, outlet, dst, inlet, path))

    # -- reading

    def outgoing(self, index: int, outlet: int | None = None) -> list[Connect]:
        return [c for c in self.connects if c.src == index and (outlet is None or c.outlet == outlet)]

    def incoming(self, index: int, inlet: int | None = None) -> list[Connect]:
        return [c for c in self.connects if c.dst == index and (inlet is None or c.inlet == inlet)]

    # -- writing

    def to_records(self) -> list[Record]:
        recs = [Record(self.header)] + self.preamble
        for b in self.boxes:
            if b.kind == 'restore' and b.canvas is not None:
                recs += b.canvas.to_records()
                recs.append(Record(b.atoms()))
                if b.width:
                    recs.append(Record(['#X', 'f', str(b.width)]))
            else:
                recs.append(Record(b.atoms()))
            recs += b.extra
        recs += [Record(c.atoms()) for c in self.connects]
        if self.coords:
            recs.append(Record(self.coords))
        return recs + self.other


def subpatch_header(name: str, x=0, y=50, w=450, h=300, vis=0) -> list[str]:
    return ['#N', 'canvas', str(x), str(y), str(w), str(h)] + text_atoms(name) + [str(vis)]


def root_header(x=0, y=50, w=450, h=300, font=12) -> list[str]:
    return ['#N', 'canvas', str(x), str(y), str(w), str(h), str(font)]


@dataclass
class Patch:
    records: list[Record]
    tail: str
    root: Canvas

    def write(self) -> str:
        return ''.join(r.render() for r in self.records) + self.tail

    def canonical(self) -> str:
        """The same patch as modern Pd would write it."""
        return ''.join(canonical(r.atoms) + '\n' for r in self.records)


def _width_split(args: list[str]) -> tuple[list[str], int | None]:
    if ',' in args:
        k = args.index(',')
        rest = args[k + 1:]
        if len(rest) == 2 and rest[0] == 'f':
            try:
                return args[:k], int(float(rest[1]))
            except ValueError:
                pass
    return args, None


def build_tree(records: list[Record]) -> Canvas:
    """Rebuild the canvas tree the way Pd's loader does: '#N canvas' opens a canvas,
    '#X restore' closes it and becomes one box of its parent."""
    stack: list[Canvas] = []
    root = None
    for r in records:
        a = r.atoms
        if r.head == '#N canvas':
            c = Canvas(header=a)
            if root is None:
                root = c
            stack.append(c)
            continue
        if not stack:
            raise ValueError('record before the first #N canvas: %s' % canonical(a))
        cur = stack[-1]
        kind = a[1] if a[0] == '#X' and len(a) > 1 else None
        if kind == 'restore':
            inner = stack.pop()
            if not stack:
                raise ValueError('#X restore without an open subpatch')
            stack[-1].boxes.append(Box('restore', int(float(a[2])), int(float(a[3])), a[4:], None, inner))
        elif kind in _BOX_KINDS:
            if kind in _NO_XY:
                cur.boxes.append(Box(kind, 0, 0, a[2:]))
            else:
                args, width = _width_split(a[4:])
                cur.boxes.append(Box(kind, int(float(a[2])), int(float(a[3])), args, width))
        elif kind == 'connect':
            s, o, d, i = (int(float(v)) for v in a[2:6])
            cur.connects.append(Connect(s, o, d, i, a[6] if len(a) == 7 else None))
        elif kind == 'f' and cur.boxes:
            cur.boxes[-1].width = int(float(a[2]))  # '#X f N' sets the last box's width
        elif kind == 'coords':
            cur.coords = a
        elif not cur.boxes:
            cur.preamble.append(r)
        elif cur.connects or cur.coords:
            cur.other.append(r)
        else:
            cur.boxes[-1].extra.append(r)  # '#A' array data and the like stay with their box
    if root is None:
        raise ValueError('no #N canvas record')
    if len(stack) != 1:
        raise ValueError('%d subpatch(es) never restored' % (len(stack) - 1))
    return root


def parse(text: str) -> Patch:
    records, tail = split_records(text)
    return Patch(records, tail, build_tree(records))


def read(path) -> Patch:
    with open(path, encoding='utf-8', errors='surrogateescape') as f:
        return parse(f.read())


def render(root: Canvas) -> str:
    """A canvas tree made by Light -> .pd text, one record per line like modern Pd."""
    return ''.join(canonical(r.atoms) + '\n' for r in root.to_records())


def write(path, root: Canvas):
    with open(path, 'w', encoding='utf-8') as f:
        f.write(render(root))
