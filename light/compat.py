"""Is a patch safe for plugdata's Compiled mode (Heavy)?

    check_patch(path, paths=()) -> list[str]

returns one line per problem, and [] when every box is one that both plugdata builds accept
in Compiled mode (ALLOWED in light/heavy_compat.py, the intersection of their lists). Each
line says where the box is, file and subpatches first:

    main.pd > pd new_point > box 3 [array define x]: not Heavy-compatible
    main.pd > box 5 [no_such_thing]: not found
    main.pd > box 2 [c.for 10] > c.for.pd > box 0 [value i]: not found

Boxes are numbered from 0 in the order the file lists them, as '#X connect' numbers them.

The rules follow plugdata's own check, which looks at every depth (Source/Objects/
ObjectBase.cpp, checkHvccCompatibility and recurseHvccCompatibility):
- '#X obj': fine when its first word is in ALLOWED (without a library prefix such as
  'else/', since plugdata goes by the class name; a number makes a [float]). A subpatch
  ('pd ...') is checked inside. Any other name has to be an abstraction NAME.pd, looked for
  in the folders the file's own '#X declare -path' records add, then next to the file, then
  in Light's abstractions folder, then in `paths`; that file is checked the same way, with
  the arguments the box gives it, so names built from them ([$1], [hv.filters/$1]) are
  checked as Pd would create them. Each file is read once per call, and an abstraction
  that contains itself is a problem.
- '#X msg' and '#X text' (a comment) are fine. '#X floatatom' and '#X symbolatom' are what
  plugdata calls 'floatbox' and 'symbolbox', fine while ALLOWED has them. '#X listbox' and
  anything else are problems.
- Like plugdata, a subpatch whose first word is on the list (a [graph] holding an array) or
  that starts 'pd @hv_obj' is accepted without looking inside.

Where Light is stricter than plugdata: plugdata calls a box that failed to create 'invalid',
and its list accepts that, so an unknown name passes there; here it is 'not found'. The
list's names for kinds of box ('msg', 'comment', 'floatbox', 'canvas', 'graph', ...) don't
count as objects in an object box, and an empty object box is a problem too.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from . import pdfile
from .heavy_compat import ALLOWED, F_ONLY, P_ONLY

REPO = Path(__file__).resolve().parent.parent
ABSTRACTIONS = REPO / 'abstractions'

# Names on plugdata's list that are its words for kinds of box rather than objects: Pd can't
# create any of them from an object box, so there they are 'not found'.
BOX_TYPES = frozenset({'msg', 'message', 'comment', 'floatbox', 'symbolbox', 'invalid', 'gatom',
                       'canvas', 'graph'})
OBJECTS = ALLOWED - BOX_TYPES

_ATOM_TYPES = {'floatatom': 'floatbox', 'symbolatom': 'symbolbox', 'listbox': 'listbox'}
_NUMBER = re.compile(r'-?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?\Z')  # what Pd reads as a float
_DOLLAR = re.compile(r'\$(\d+)')

Atom = tuple[bool, str]  # (is a number, its text)


def check_patch(path, paths=()) -> list[str]:
    """The problems that keep the patch at path out of Compiled mode; [] when there are
    none. paths: more folders to look for abstractions in (like Pd's -path)."""
    if isinstance(paths, (str, os.PathLike)):
        paths = [paths]
    return _Checker(paths).file(Path(path), ())


def _realize(raw: str, args: tuple[Atom, ...]) -> Atom:
    """One atom of an object box as Pd makes it while creating the object (m_binbuf.c,
    binbuf_eval): $1 $2 ... become the arguments of the abstraction instance the box is in.
    A lone $N becomes the argument itself, or the number 0 when there is none; inside a
    symbol, $N becomes the argument's text and stays '$N' when there is none. ($0, the
    instance's number, is taken as 0.)"""
    if _NUMBER.match(raw):
        return True, '%g' % float(raw)
    text = pdfile.unescape(raw)
    if '$' not in text:
        return False, text
    whole = _DOLLAR.fullmatch(text)
    if whole:
        n = int(whole.group(1))
        return args[n - 1] if 0 < n <= len(args) else (True, '0')

    def fill(m):
        n = int(m.group(1))
        return args[n - 1][1] if 0 < n <= len(args) else '0' if n == 0 else m.group(0)
    return False, _DOLLAR.sub(fill, text)


def _uses_args(raw: str) -> bool:
    return any(int(n) > 0 for n in _DOLLAR.findall(pdfile.unescape(raw)))


def _accepted(number: bool, name: str) -> bool:
    """Whether a box Pd makes with this name is fine without looking for a file."""
    cls = name.rsplit('/', 1)[-1] or name  # plugdata checks the class: [else/knob] is 'knob'
    return number or name in OBJECTS or cls in OBJECTS or name == 'pd'  # [pd x]: an empty subpatch


def _declared(patch: pdfile.Patch, folder: Path) -> list[Path]:
    """The folders '[declare -path DIR]' adds for the file (relative ones start at folder).
    Pd saves a [declare] twice, as the box and as a '#X declare' record at the top, and only
    the record counts while the file loads: with the box alone, Pd 0.56 can't find the
    abstractions (tried), so the box alone doesn't count here either."""
    out = []
    for r in patch.records:
        if r.atoms[:2] == ['#X', 'declare']:
            words = [pdfile.unescape(w) for w in r.atoms[2:]]
            out += [folder / value for flag, value in zip(words, words[1:]) if flag == '-path']
    return out


def _label(box: pdfile.Box) -> str:
    """How a box shows up between the brackets of a problem."""
    if box.kind in _ATOM_TYPES:
        return box.kind
    if box.kind in ('array', 'scalar'):
        return ' '.join([box.kind] + box.words)
    return box.text


class _Checker:
    """One check_patch call: the folders to search and what it has found so far."""

    def __init__(self, paths):
        self.extra = [Path(p) for p in paths]
        self.loaded: dict[Path, tuple | str] = {}  # file -> (patch, its search folders) or why not
        self.matter: dict[Path, bool] = {}         # file -> whether its arguments matter
        self.done: dict[tuple, list[str]] = {}     # (file, args) -> problems, starting with its name
        self.open: list[Path] = []                 # the files being checked, outermost first
        self.isfile: dict[Path, bool] = {}

    def load(self, key: Path) -> tuple | str:
        if key not in self.loaded:
            try:
                patch = pdfile.read(key)
            except (OSError, ValueError, IndexError) as e:  # missing, unreadable or malformed
                self.loaded[key] = str(e) or type(e).__name__
            else:
                folders = _declared(patch, key.parent) + [key.parent, ABSTRACTIONS] + self.extra
                folders = list(dict.fromkeys(Path(os.path.abspath(f)) for f in folders))
                self.loaded[key] = (patch, folders)
        return self.loaded[key]

    def args_matter(self, key: Path, seen: tuple = ()) -> bool:
        """Whether a file's problems can depend on the arguments it is given: some object's
        name uses $1 $2 ..., or it passes them on to an abstraction whose problems can.
        Other files are checked once, whatever arguments each box gives them."""
        if key not in self.matter:
            loaded, matter = self.load(key), False
            if not isinstance(loaded, str):
                patch, folders = loaded
                for r in patch.records:
                    a = r.atoms
                    if a[:2] != ['#X', 'obj'] or len(a) < 5:
                        continue
                    if _uses_args(a[4]):
                        matter = True
                        break
                    number, name = _realize(a[4], ())
                    if _accepted(number, name) or not any(map(_uses_args, a[5:])):
                        continue
                    found = self.find(name, folders)
                    inner = found.resolve() if found else None
                    if (inner and inner != key and inner not in seen
                            and self.args_matter(inner, seen + (key,))):
                        matter = True
                        break
            self.matter[key] = matter
        return self.matter[key]

    def file(self, path: Path, args: tuple[Atom, ...]) -> list[str]:
        key = path.resolve()
        loaded = self.load(key)
        if isinstance(loaded, str):
            return ['%s: cannot read it (%s)' % (path.name, loaded)]
        patch, folders = loaded
        done_key = (key, args if self.args_matter(key) else None)
        if done_key not in self.done:
            self.open.append(key)
            try:
                self.done[done_key] = self.canvas(patch.root, path.name, folders, args)
            finally:
                self.open.pop()
        return self.done[done_key]

    def canvas(self, canvas: pdfile.Canvas, where: str, folders, args) -> list[str]:
        problems = []
        for i, box in enumerate(canvas.boxes):
            if box.kind in ('msg', 'text'):
                continue
            here = '%s > box %d [%s]' % (where, i, _label(box))
            if box.kind == 'restore':  # a subpatch or a graph: '#N canvas' ... '#X restore'
                if box.name in ALLOWED or box.words[:2] == ['pd', '@hv_obj']:
                    continue
                if box.canvas is not None:
                    inside = '%s > %s' % (where, box.text or 'pd')
                    problems += self.canvas(box.canvas, inside, folders, args)
            elif box.kind == 'obj':
                problems += self.obj(box, here, folders, args)
            elif _ATOM_TYPES.get(box.kind) not in ALLOWED:  # listbox, and any other record
                problems.append(here + ': not Heavy-compatible')
        return problems

    def obj(self, box: pdfile.Box, here: str, folders, args) -> list[str]:
        if not box.args:
            return [here + ': empty object box']
        number, name = _realize(box.args[0], args)
        if _accepted(number, name):  # (Pd makes a [float] of a number in an object box)
            return []
        made = '' if name == box.name else ' (made as [%s])' % name
        found = self.find(name, folders)
        if found is None:
            cls = name.rsplit('/', 1)[-1] or name
            if cls in F_ONLY or cls in P_ONLY:
                return [here + ': not Heavy-compatible' + made]
            return [here + ': not found' + made]
        key = found.resolve()
        if key in self.open:
            loop = self.open[self.open.index(key):] + [key]
            return [here + ': the abstraction contains itself (%s)' % ' > '.join(p.name for p in loop)]
        inner = tuple(_realize(a, args) for a in box.args[1:])
        return ['%s > %s' % (here, p) for p in self.file(found, inner)]

    def find(self, name: str, folders) -> Path | None:
        """The abstraction file NAME.pd, from the first folder that has it (a name that is a
        path, like 'sub/x' or '/abs/x', is taken from there)."""
        for folder in folders:
            p = folder / (name + '.pd')
            if p not in self.isfile:
                self.isfile[p] = p.is_file()
            if self.isfile[p]:
                return p
        return None
