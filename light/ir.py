"""Light's intermediate representation (IR): a program in a shape both sides understand.

C -> IR (cfront.py, libclang) -> Pd (c2pd.py), and Pd -> IR (pd2c.py) -> C (cprint.py).
The IR knows nothing about boxes or C syntax; vocab.py maps IR nodes to boxes.

Every expression carries its C type (after typedefs are resolved where it matters), so the
Pd side can pick $i (int) or $f (float) inlets and printf conversions, and every statement
carries its source line, which becomes the comment beside its boxes.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# ---- types


@dataclass(frozen=True)
class Prim:
    name: str  # 'int' 'unsigned int' 'char' 'float' 'double' 'bool' 'size_t' 'void' 'long' ...


@dataclass(frozen=True)
class Ptr:
    to: 'CType'  # v0: char* (string literals) only


@dataclass(frozen=True)
class Array:
    """int a[5]: a table of n numbers in Pd. n None: a parameter (int a[] or int *a), which
    names the caller's array."""
    of: 'CType'
    n: int | None


@dataclass(frozen=True)
class StructT:
    tag: str  # struct Coordinate -> StructT('Coordinate'); an anonymous struct gets its typedef name


@dataclass(frozen=True)
class Named:
    name: str     # a typedef name as written, e.g. 'coordinate_t'
    of: 'CType'   # what it stands for


CType = Prim | Ptr | StructT | Named

INT_NAMES = {'char', 'signed char', 'unsigned char', 'short', 'unsigned short', 'int', 'unsigned int',
             'long', 'unsigned long', 'long long', 'unsigned long long', 'bool', '_Bool', 'size_t'}
FLOAT_NAMES = {'float', 'double', 'long double'}


def resolve(t: CType) -> CType:
    """Strip typedef names: Named('coordinate_t', StructT('Coordinate')) -> StructT('Coordinate')."""
    while isinstance(t, Named):
        t = t.of
    return t


def is_int(t: CType | None) -> bool:
    t = resolve(t) if t is not None else None
    return isinstance(t, Prim) and t.name in INT_NAMES


def is_float(t: CType | None) -> bool:
    t = resolve(t) if t is not None else None
    return isinstance(t, Prim) and t.name in FLOAT_NAMES


def is_struct(t: CType | None) -> bool:
    return t is not None and isinstance(resolve(t), StructT)


def is_array(t: CType | None) -> bool:
    return t is not None and isinstance(resolve(t), Array)


def is_str(t: CType | None) -> bool:
    """char * (a C string): a symbol in Pd."""
    if t is None:
        return False
    r = resolve(t)
    return isinstance(r, Ptr) and resolve(r.to) == Prim('char')


def c_name(t: CType) -> str:
    """The type as C writes it: 'int', 'char *', 'struct Coordinate', 'coordinate_t'."""
    if isinstance(t, Prim):
        return t.name
    if isinstance(t, Ptr):
        return c_name(t.to) + ' *'
    if isinstance(t, Array):
        return c_name(t.of) + ('[%d]' % t.n if t.n is not None else '[]')
    if isinstance(t, StructT):
        return 'struct ' + t.tag
    return t.name


def pd_name(t: CType) -> str:
    """The type as one Pd atom, for box arguments: 'int', 'char*', 'struct.Coordinate', 'coordinate_t'."""
    if isinstance(t, Prim):
        return t.name.replace(' ', '_')
    if isinstance(t, Ptr):
        return pd_name(t.to) + '*'
    if isinstance(t, Array):
        return pd_name(t.of) + ('[%d]' % t.n if t.n is not None else '[]')
    if isinstance(t, StructT):
        return 'struct.' + t.tag
    return t.name


# ---- where things came from


@dataclass(frozen=True)
class Src:
    file: str   # path as given to Light
    line: int   # 1-based
    text: str   # that source line, stripped (the comment Light puts beside the boxes)


class Unsupported(Exception):
    """C that Light v0 can't translate. problems: (file, line, message) for every one found."""

    def __init__(self, problems: list[tuple[str, int, str]]):
        self.problems = problems
        super().__init__('\n'.join('%s:%d: %s' % p for p in problems))


# ---- structs


@dataclass
class Field:
    name: str
    type: CType
    offset: int  # bytes, from libclang with -m32 (the lessons build 32-bit)


@dataclass
class StructDef:
    tag: str
    fields: list[Field]
    size: int                     # sizeof, -m32
    align: int
    typedef: str | None = None    # 'coordinate_t' if 'typedef struct ... coordinate_t;'
    src: Src | None = None


# ---- expressions


@dataclass(kw_only=True)
class Expr:
    type: CType | None = None


@dataclass
class Lit(Expr):
    value: int | float | str  # str is a string literal; a char literal is an int of type char


@dataclass
class Var(Expr):
    name: str


@dataclass
class Member(Expr):
    base: Expr  # s.f -> Member(Var('s'), 'f'); nested: Member(Member(Var('a'), 'b'), 'c')
    name: str


@dataclass
class Unary(Expr):
    op: str  # '-' '+' '!' '~'
    arg: Expr


@dataclass
class Binary(Expr):
    op: str  # '+' '-' '*' '/' '%' '<' '>' '<=' '>=' '==' '!=' '&&' '||' '&' '|' '^' '<<' '>>'
    left: Expr
    right: Expr


@dataclass
class Call(Expr):
    func: str
    args: list[Expr]


@dataclass
class Index(Expr):
    """a[i]"""
    base: Expr
    index: Expr


@dataclass
class AddrOf(Expr):
    """&x of a number variable: the name of the one-cell table x lives in (type Array(T, None))."""
    arg: Expr


@dataclass
class ArrayInit(Expr):
    """{1, 2, 3} for an array: the values in order; the elements after them are 0."""
    values: list[Expr]


@dataclass
class Format(Expr):
    """The text printf(fmt, args...) would print, as one string (Light's own: it keeps a
    line that printfs without a final \\n are still writing)."""
    fmt: str
    args: list[Expr]


@dataclass
class Cond(Expr):
    """c ? a : b (only the chosen side is worked out, as in C)."""
    cond: Expr
    a: Expr
    b: Expr


@dataclass
class Cast(Expr):
    to: CType
    arg: Expr
    implicit: bool = False  # libclang's ImplicitCastExpr; only value-changing ones are kept


@dataclass
class SizeOf(Expr):
    of: CType
    value: int  # computed with -m32


@dataclass
class InitList(Expr):
    """A struct initializer: {1, 2} or {.x = 1, .y = 2} or {0}; a compound literal
    (struct T){...} is an InitList whose type is the struct. items: (field name or None
    for positional, value); missing fields are zero."""
    items: list[tuple[str | None, Expr]]


# ---- statements


@dataclass(kw_only=True)
class Stmt:
    src: Src | None = None


@dataclass
class Decl(Stmt):
    name: str
    type: CType
    init: Expr | None = None


@dataclass
class Assign(Stmt):
    target: Var | Member
    op: str                  # '=' '+=' '-=' '*=' '/=' '%=' '++' '--'
    value: Expr | None = None  # None for ++ and --


@dataclass
class ExprStmt(Stmt):
    expr: Expr  # a call whose result is dropped


@dataclass
class Printf(Stmt):
    fmt: str           # the format as C has it, escapes decoded ('%d\n')
    args: list[Expr]


@dataclass
class Assert(Stmt):
    """A lesson test's assert (munit, through Light's stand-in munit.h).
    kind 'cond': cond is the whole check, e.g. Binary('==', c.x, 1).
    kind 'near': cond is a Binary('==') of two floats compared to 'precision' digits.
    kind 'str' / 'str_ne': cond is a Binary('==') of two strings."""
    cond: Expr
    what: str           # the check as written: 'c.x == 1'
    message: str = ''   # the assert's message: 'should set x'
    kind: str = 'cond'
    precision: int | None = None


@dataclass
class If(Stmt):
    cond: Expr
    then: list[Stmt]
    els: list[Stmt] = field(default_factory=list)


@dataclass
class While(Stmt):
    cond: Expr
    body: list[Stmt]
    do: bool = False  # do { body } while (cond);


@dataclass
class For(Stmt):
    init: Stmt | None
    cond: Expr | None
    step: Stmt | None
    body: list[Stmt]


@dataclass
class Return(Stmt):
    value: Expr | None = None


@dataclass
class Comment(Stmt):
    text: str  # a C comment, kept so Pd -> C can put it back


# ---- program


@dataclass
class Param:
    name: str
    type: CType


@dataclass
class Function:
    name: str
    ret: CType
    params: list[Param]
    body: list[Stmt]
    src: Src | None = None
    test: str | None = None   # 'RUN' or 'SUBMIT' for a lesson test (munit_case)
    call_sites: int = 0       # filled in by passes.py


@dataclass
class Program:
    structs: list[StructDef] = field(default_factory=list)
    functions: list[Function] = field(default_factory=list)
    includes: list[str] = field(default_factory=list)       # '<stdio.h>', '"coord.h"'
    typedefs: dict[str, CType] = field(default_factory=dict)
    tests: list[str] = field(default_factory=list)          # test function names, in run order
    files: list[str] = field(default_factory=list)
    globals: list['Decl'] = field(default_factory=list)     # globals and statics, set when the program starts

    def function(self, name: str) -> Function | None:
        return next((f for f in self.functions if f.name == name), None)

    def struct(self, tag: str) -> StructDef | None:
        return next((s for s in self.structs if s.tag == tag), None)
