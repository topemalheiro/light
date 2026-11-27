"""C -> IR: read C source with libclang and build a light.ir.Program.

parse_files() parses each .c file as its own translation unit (the way gcc -c does) and
merges what Light needs from them: struct layouts (sizes and offsets as -m32 lays them out),
typedefs, the functions they define and the #includes they write. Anything Light v0 can't
translate (switch, arrays, pointers other than char* strings, '->', globals...) is collected
with its file and line, and all of them are raised together as one ir.Unsupported.

lesson_program() does the same for a boot.dev lesson folder, with Light's stand-in munit.h
(light/shim) first on the include path: each munit_case becomes a plain function tagged RUN
or SUBMIT, each assert a light_assert*() call, and Program.tests lists the tests in the order
the lesson's main() registers them. That main() itself is left out: Light writes its own.

Lines: code inside a macro argument (all of a munit_case body) is reported at the line where
it is written, not the line where the macro starts. That needs clang_getFileLocation, which
the Python bindings don't wrap, so _Clang calls it (and a few others) through ctypes.
"""

from __future__ import annotations

import ctypes
import functools
import os
import re
import shutil
import string
import subprocess

from . import ir

try:
    import clang.cindex as ci
except ImportError:  # the system clang package (python bindings) isn't installed
    ci = None

SHIM_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'shim')
TEST_TAG = 'light.test.'     # munit_case's annotate("light.test.RUN"), see shim/munit.h
TEST_MODES = ('RUN', 'SUBMIT')
ASSERTS = ('light_assert', 'light_assert_near', 'light_assert_str')

# problems, in plain words
ARRAYS = "arrays aren't supported yet"
POINTERS = "pointers other than char* strings aren't supported yet"
ARROW = "'->' (a field through a pointer) isn't supported yet"
ADDRESS = "'&' (taking an address) isn't supported yet"
DEREF = "'*' (following a pointer) isn't supported yet"
GLOBALS = "global variables aren't supported yet: declare it inside a function"
ENUMS = "enums aren't supported yet"
UNIONS = "unions aren't supported yet"
FUNCTION_POINTERS = "function pointers aren't supported"
INC_IN_EXPR = "++ and -- only work as a statement of their own (x++;)"
ASSIGN_IN_EXPR = "an assignment only works as a statement of its own (x = 1;)"

# statements Light v0 can't translate
BAD_STATEMENTS = {
    'SWITCH_STMT': "switch isn't supported yet: use if / else if",
    'CASE_STMT': "switch isn't supported yet: use if / else if",
    'DEFAULT_STMT': "switch isn't supported yet: use if / else if",
    'BREAK_STMT': "break isn't supported yet",
    'CONTINUE_STMT': "continue isn't supported yet",
    'GOTO_STMT': "goto isn't supported",
    'INDIRECT_GOTO_STMT': "goto isn't supported",
    'LABEL_STMT': "labels (name:) aren't supported",
    'ASM_STMT': "inline assembly isn't supported",
    'GCC_ASM_STMT': "inline assembly isn't supported",
    'MS_ASM_STMT': "inline assembly isn't supported",
}

# expressions Light v0 can't translate
BAD_EXPRESSIONS = {
    'CONDITIONAL_OPERATOR': "the ?: operator isn't supported yet: use if / else",
    'ARRAY_SUBSCRIPT_EXPR': ARRAYS,
    'STMT_EXPR': "({ ... }) statement expressions aren't supported",
    'GENERIC_SELECTION_EXPR': "_Generic isn't supported",
    'ADDR_LABEL_EXPR': "goto isn't supported",
    'IMAGINARY_LITERAL': "complex numbers aren't supported",
    'FIXED_POINT_LITERAL': "fixed-point numbers aren't supported",
}

UNARY_OPS = {7: '+', 8: '-', 9: '~', 10: '!'}   # CXUnaryOperatorKind -> IR op
INC_DEC = {1: '++', 2: '--', 3: '++', 4: '--'}  # x++ x-- ++x --x


@functools.cache
def resource_dir() -> str | None:
    """'clang -print-resource-dir': without it libclang can't find stddef.h and friends."""
    exe = shutil.which('clang')
    if not exe:
        return None
    try:
        out = subprocess.run([exe, '-print-resource-dir'], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    d = out.stdout.strip()
    return d if out.returncode == 0 and d and os.path.isdir(d) else None


def clang_args(include_dirs=(), m32=True) -> list[str]:
    args = ['-x', 'c', '-std=gnu17']
    if m32:
        args.append('-m32')
    rd = resource_dir()
    if rd:
        args += ['-resource-dir', rd]
    return args + ['-I' + str(d) for d in include_dirs]


def parse_files(files, include_dirs=(), m32=True) -> ir.Program:
    """C files -> one Program. Raises ir.Unsupported with every problem found."""
    if ci is None:
        raise RuntimeError("Light's C reader needs clang's Python bindings (import clang.cindex failed)")
    return _Reader([str(f) for f in files], [str(d) for d in include_dirs], m32).run()


def lesson_program(lesson_dir) -> ir.Program:
    """A boot.dev lesson folder -> Program: every top-level .c file, with Light's munit.h."""
    lesson_dir = str(lesson_dir)
    try:
        names = sorted(os.listdir(lesson_dir))
    except OSError as e:
        raise ir.Unsupported([(lesson_dir, 0, "can't read this folder (%s)" % e.strerror)]) from None
    files = [os.path.join(lesson_dir, n) for n in names
             if n.endswith('.c') and os.path.isfile(os.path.join(lesson_dir, n))]
    if not files:
        raise ir.Unsupported([(lesson_dir, 0, 'no .c files in this folder')])
    return parse_files(files, include_dirs=[SHIM_DIR, lesson_dir], m32=True)


# ---- string and number literals


_SIMPLE_ESCAPES = {'n': 10, 't': 9, 'r': 13, 'a': 7, 'b': 8, 'f': 12, 'v': 11, 'e': 27, 'E': 27,
                   '\\': 92, "'": 39, '"': 34, '?': 63}
_LITERAL_START = re.compile(r'(u8|u|U|L)?(["\'])')


def decode_c_literal(text: str, quote: str = '"') -> str | None:
    """C string literals as written, one or several in a row: '"a\\tb" "c"' -> 'a<tab>bc'.
    quote="'" reads a character literal instead. None if text isn't one (or is a wide one)."""
    out = bytearray()
    i, n, found = 0, len(text), False
    while i < n:
        if text[i].isspace():
            i += 1
            continue
        m = _LITERAL_START.match(text, i)
        if not m or m.group(2) != quote or m.group(1) in ('u', 'U', 'L'):
            return None
        i, found = m.end(), True
        while True:
            if i >= n:
                return None
            ch = text[i]
            if ch == quote:
                i += 1
                break
            if ch != '\\':
                out += ch.encode('utf-8', 'surrogateescape')
                i += 1
                continue
            i += 1
            if i >= n:
                return None
            e = text[i]
            if e in _SIMPLE_ESCAPES:
                out.append(_SIMPLE_ESCAPES[e])
                i += 1
            elif e in '01234567':
                j = i
                while j < n and j < i + 3 and text[j] in '01234567':
                    j += 1
                out.append(int(text[i:j], 8) & 0xFF)
                i = j
            elif e == 'x':
                j = i + 1
                while j < n and text[j] in string.hexdigits:
                    j += 1
                if j == i + 1:
                    return None
                out.append(int(text[i + 1:j], 16) & 0xFF)
                i = j
            elif e in 'uU':
                size = 4 if e == 'u' else 8
                digits = text[i + 1:i + 1 + size]
                if len(digits) != size or any(c not in string.hexdigits for c in digits):
                    return None
                out += chr(int(digits, 16)).encode('utf-8', 'surrogatepass')
                i += 1 + size
            else:  # an unknown escape stands for the character itself (gcc warns)
                out += e.encode('utf-8', 'surrogateescape')
                i += 1
    if not found:
        return None
    return out.decode('utf-8', errors='replace')


def int_from_token(tok: str) -> int | None:
    s = tok.rstrip('uUlL').replace("'", '')
    try:
        if s[:2] in ('0x', '0X'):
            return int(s[2:], 16)
        if s[:2] in ('0b', '0B'):
            return int(s[2:], 2)
        if len(s) > 1 and s[0] == '0':
            return int(s[1:], 8)
        return int(s)
    except ValueError:
        return None


def float_from_token(tok: str) -> float | None:
    s = tok.replace("'", '')
    if s[:2] in ('0x', '0X'):  # hex floats always have a 'p' exponent, so no hex digit ends one
        s = s.rstrip('fFlL')
        try:
            return float.fromhex(s)
        except ValueError:
            return None
    s = s.rstrip('fFlL')
    try:
        return float(s)
    except ValueError:
        return None


def builtin_type_name(words) -> str | None:
    """A builtin type as written -> its IR name: ['unsigned'] -> 'unsigned int',
    ['long', 'int'] -> 'long', ['_Bool'] -> 'bool'. None if it isn't one."""
    ws = [w for w in words if w not in ('const', 'volatile', 'restrict')]
    if ws in (['_Bool'], ['bool']):
        return 'bool'
    if ws in (['void'], ['float'], ['double']):
        return ws[0]
    if sorted(ws) == ['double', 'long']:
        return 'long double'
    unsigned, signed = 'unsigned' in ws, 'signed' in ws
    rest = [w for w in ws if w not in ('signed', 'unsigned')]
    longs = rest.count('long')
    rest = [w for w in rest if w != 'long']
    if unsigned and signed:
        return None
    if rest == ['char'] and not longs:
        return 'unsigned char' if unsigned else 'signed char' if signed else 'char'
    if 'short' in rest:
        rest.remove('short')
        if rest in ([], ['int']) and not longs:
            return 'unsigned short' if unsigned else 'short'
        return None
    if rest in ([], ['int']) and (rest or longs or unsigned or signed) and longs <= 2:
        base = ('int', 'long', 'long long')[longs]
        return 'unsigned ' + base if unsigned else base
    return None


# ---- libclang calls the Python bindings don't wrap


class _CXString(ctypes.Structure):
    _fields_ = [('data', ctypes.c_void_p), ('flags', ctypes.c_uint)]


class _Clang:
    """clang_getFileLocation, clang_getCursorUnaryOperatorKind and clang_Cursor_Evaluate,
    through our own handle on the libclang the bindings loaded."""

    def __init__(self):
        lib = ctypes.CDLL(ci.conf.lib._name)
        P = ctypes.POINTER

        def fn(name, restype, *argtypes):
            f = getattr(lib, name)
            f.restype, f.argtypes = restype, list(argtypes)
            return f

        self._file_location = fn('clang_getFileLocation', None, ci.SourceLocation, P(ctypes.c_void_p),
                                 P(ctypes.c_uint), P(ctypes.c_uint), P(ctypes.c_uint))
        self._file_name = fn('clang_getFileName', _CXString, ctypes.c_void_p)
        self._cstring = fn('clang_getCString', ctypes.c_char_p, _CXString)
        self._dispose_string = fn('clang_disposeString', None, _CXString)
        self.unary_kind = fn('clang_getCursorUnaryOperatorKind', ctypes.c_int, ci.Cursor)
        self._evaluate = fn('clang_Cursor_Evaluate', ctypes.c_void_p, ci.Cursor)
        self._eval_kind = fn('clang_EvalResult_getKind', ctypes.c_int, ctypes.c_void_p)
        self._eval_is_unsigned = fn('clang_EvalResult_isUnsignedInt', ctypes.c_uint, ctypes.c_void_p)
        self._eval_unsigned = fn('clang_EvalResult_getAsUnsigned', ctypes.c_ulonglong, ctypes.c_void_p)
        self._eval_long = fn('clang_EvalResult_getAsLongLong', ctypes.c_longlong, ctypes.c_void_p)
        self._eval_double = fn('clang_EvalResult_getAsDouble', ctypes.c_double, ctypes.c_void_p)
        self._eval_dispose = fn('clang_EvalResult_dispose', None, ctypes.c_void_p)

    def location(self, loc) -> tuple[str | None, int, int]:
        """(file, line, offset) where the text at loc is written. Inside a macro argument
        that's where the argument is written; inside a macro's own text, where it's used."""
        f, line, col, off = ctypes.c_void_p(), ctypes.c_uint(), ctypes.c_uint(), ctypes.c_uint()
        self._file_location(loc, ctypes.byref(f), ctypes.byref(line), ctypes.byref(col), ctypes.byref(off))
        if not f.value:
            return None, 0, 0
        s = self._file_name(f)
        try:
            name = self._cstring(s)
        finally:
            self._dispose_string(s)
        return (os.fsdecode(name) if name else None), line.value, off.value

    def value(self, cursor) -> int | float | None:
        """The value of a constant expression (a literal, sizeof...), or None."""
        r = self._evaluate(cursor)
        if not r:
            return None
        try:
            kind = self._eval_kind(r)
            if kind == 1:  # CXEval_Int
                return int(self._eval_unsigned(r) if self._eval_is_unsigned(r) else self._eval_long(r))
            if kind == 2:  # CXEval_Float
                return float(self._eval_double(r))
            return None
        finally:
            self._eval_dispose(r)


@functools.cache
def _clang() -> _Clang:
    return _Clang()


@functools.lru_cache(maxsize=4096)
def _real(path: str) -> str:
    return os.path.realpath(path)


@functools.cache
def _kinds():
    """libclang enums -> IR names (built on first use: clang.cindex may be missing)."""
    K, B = ci.TypeKind, ci.BinaryOperator
    prims = {K.VOID: 'void', K.BOOL: 'bool', K.CHAR_S: 'char', K.CHAR_U: 'char', K.SCHAR: 'signed char',
             K.UCHAR: 'unsigned char', K.SHORT: 'short', K.USHORT: 'unsigned short', K.INT: 'int',
             K.UINT: 'unsigned int', K.LONG: 'long', K.ULONG: 'unsigned long', K.LONGLONG: 'long long',
             K.ULONGLONG: 'unsigned long long', K.FLOAT: 'float', K.DOUBLE: 'double',
             K.LONGDOUBLE: 'long double'}
    ints = {K.BOOL, K.CHAR_S, K.CHAR_U, K.SCHAR, K.UCHAR, K.SHORT, K.USHORT, K.INT, K.UINT, K.LONG,
            K.ULONG, K.LONGLONG, K.ULONGLONG, K.INT128, K.UINT128, K.WCHAR, K.CHAR16, K.CHAR32, K.ENUM}
    floats = {K.FLOAT, K.DOUBLE, K.LONGDOUBLE, K.HALF, K.FLOAT128, K.FLOAT16}
    arrays = {K.CONSTANTARRAY, K.INCOMPLETEARRAY, K.VARIABLEARRAY, K.DEPENDENTSIZEDARRAY}
    binops = {B.Mul: '*', B.Div: '/', B.Rem: '%', B.Add: '+', B.Sub: '-', B.Shl: '<<', B.Shr: '>>',
              B.LT: '<', B.GT: '>', B.LE: '<=', B.GE: '>=', B.EQ: '==', B.NE: '!=', B.And: '&',
              B.Xor: '^', B.Or: '|', B.LAnd: '&&', B.LOr: '||'}
    assigns = {B.Assign: '=', B.MulAssign: '*=', B.DivAssign: '/=', B.RemAssign: '%=',
               B.AddAssign: '+=', B.SubAssign: '-=', B.ShlAssign: '<<=', B.ShrAssign: '>>=',
               B.AndAssign: '&=', B.XorAssign: '^=', B.OrAssign: '|='}
    return prims, ints, floats, arrays, binops, assigns


# ---- the reader


def _bad_value() -> ir.Expr:
    """What an expression Light can't read becomes (its problem is already recorded)."""
    return ir.Lit(0, type=ir.Prim('int'))


class _Reader:
    def __init__(self, files: list[str], include_dirs: list[str], m32: bool):
        self.files = files
        self.given = {}  # realpath -> the path as given
        for f in files:
            self.given.setdefault(_real(f), f)
        self.args = clang_args(include_dirs, m32)
        self.x = _clang()
        self.prims, self.int_kinds, self.float_kinds, self.array_kinds, self.binops, self.assigns = _kinds()
        self.shim = _real(SHIM_DIR) + os.sep
        self.problems: list[tuple[str, int, str]] = []
        self.lines: dict[str, list[str]] = {}
        self.shown: dict[str, str] = {}
        self.prog = ir.Program(files=list(files))
        self.structs: dict[str, tuple[ir.StructDef, tuple]] = {}   # tag -> (def, layout)
        self.typedef_of: dict[str, str] = {}                        # struct tag -> first typedef naming it
        self.functions: dict[str, tuple[str, int]] = {}             # name -> where it's defined
        self.registered: list[str] = []                             # tests, in main()'s order

    # -- the whole run

    def run(self) -> ir.Program:
        index = ci.Index.create()
        for f in self.files:
            self.read_file(index, f)
        self.finish()
        if self.problems:
            raise ir.Unsupported(self.sorted_problems())
        return self.prog

    def read_file(self, index, f: str):
        if not os.path.isfile(f):
            self.problems.append((f, 0, 'file not found'))
            return
        try:
            tu = index.parse(os.path.abspath(f), args=self.args,
                             options=ci.TranslationUnit.PARSE_DETAILED_PROCESSING_RECORD)
        except ci.TranslationUnitLoadError:
            self.problems.append((f, 0, "clang couldn't read this file"))
            return
        errors = 0
        for d in tu.diagnostics:
            if d.severity >= ci.Diagnostic.Error:
                path, line, _ = self.x.location(d.location)
                self.problems.append((self.show(path) if path else f, line, 'C error: ' + d.spelling))
                errors += 1
        if errors:  # the tree clang built around an error would only add noise
            return
        main_file = _real(os.path.abspath(f))
        defined = []
        for c in tu.cursor.get_children():
            if c.kind in (ci.CursorKind.MACRO_DEFINITION, ci.CursorKind.MACRO_INSTANTIATION):
                continue
            path, line, _ = self.x.location(c.location)
            if path is None:
                continue
            if c.kind == ci.CursorKind.INCLUSION_DIRECTIVE:
                if _real(path) == main_file:
                    self.include(c, path, line)
                continue
            if c.location.is_in_system_header or self.in_shim(path):
                continue
            self.top_level(c, defined)
        self.functions_of_file(defined)

    def in_shim(self, path: str) -> bool:
        return bool(path) and _real(path).startswith(self.shim)

    def include(self, c, path, line):
        m = re.match(r'\s*#\s*include\s*(<[^>]*>|"[^"]*")', self.line_text(path, line))
        inc = m.group(1) if m else '"%s"' % c.spelling
        if inc not in self.prog.includes:
            self.prog.includes.append(inc)

    def top_level(self, c, defined: list):
        CK = ci.CursorKind
        k = c.kind
        if k == CK.STRUCT_DECL:
            self.struct(c)
        elif k == CK.TYPEDEF_DECL:
            self.typedef(c)
        elif k == CK.FUNCTION_DECL:
            if c.is_definition():
                defined.append(c)
        elif k == CK.VAR_DECL:
            # 'extern int x;' only declares (munit_case ends with one); anything else is a global
            if c.is_definition() or c.storage_class != ci.StorageClass.EXTERN:
                self.problem(c, GLOBALS)
        elif k == CK.UNION_DECL:
            if c.is_definition():
                self.problem(c, UNIONS)
        elif k == CK.ENUM_DECL:
            if c.is_definition():
                self.problem(c, ENUMS)
        elif k == CK.UNEXPOSED_DECL:  # e.g. a file-scope asm() or a lone ';'
            pass
        elif k == CK.STATIC_ASSERT:
            self.problem(c, "_Static_assert isn't supported")
        else:
            self.problem(c, "Light can't read this (%s)" % k.name.lower())

    # -- where things are

    def show(self, path: str) -> str:
        """A file as Light reports it: the path as given for the given files."""
        s = self.shown.get(path)
        if s is None:
            s = self.shown[path] = self.given.get(_real(path), os.path.normpath(path))
        return s

    def line_text(self, path: str, line: int) -> str:
        lines = self.lines.get(path)
        if lines is None:
            try:
                with open(path, encoding='utf-8', errors='replace') as fh:
                    lines = fh.read().split('\n')
            except OSError:
                lines = []
            self.lines[path] = lines
        return lines[line - 1].strip() if 0 < line <= len(lines) else ''

    def where(self, c) -> tuple[str, int, str]:
        """(file as shown, line, file as clang has it). A declaration is where its name is; a
        statement or expression where it starts."""
        loc = c.location if c.kind.is_declaration() or c.kind.is_attribute() else c.extent.start
        path, line, _ = self.x.location(loc)
        if path is None:
            return (self.files[0] if self.files else '?'), 0, ''
        return self.show(path), line, path

    def src(self, c) -> ir.Src:
        shown, line, path = self.where(c)
        return ir.Src(shown, line, self.line_text(path, line) if path else '')

    def problem(self, c, message: str):
        shown, line, _ = self.where(c)
        self.problems.append((shown, line, message))

    def bad(self, c, message: str) -> ir.Expr:
        self.problem(c, message)
        return _bad_value()

    def sorted_problems(self) -> list[tuple[str, int, str]]:
        rank = {f: i for i, f in enumerate(self.files)}
        out, seen = [], set()
        for p in self.problems:
            if p not in seen:
                seen.add(p)
                out.append(p)
        out.sort(key=lambda p: (rank.get(p[0], len(rank)), p[0] if p[0] not in rank else '', p[1]))
        return out

    # -- types

    def type(self, t, at=None) -> ir.CType:
        """A libclang type -> an IR type. What Light can't use (arrays, pointers other than
        char*, enums...) is a problem reported at cursor 'at'; with at=None, nothing is reported
        (a use of something whose declaration was already checked). 'at' can also be a list,
        which collects the messages instead."""
        TK = ci.TypeKind
        k = t.kind
        if k == TK.ELABORATED:  # 'struct Coordinate' as written (clang < 22)
            return self.type(t.get_named_type(), at)
        if k == TK.TYPEDEF:
            name = t.get_typedef_name() or t.spelling.split()[-1]
            if name == 'size_t':
                return ir.Prim('size_t')
            return ir.Named(name, self.type(t.get_canonical(), at))
        if k == TK.POINTER:
            pointee = t.get_pointee()
            if pointee.get_canonical().kind in (TK.FUNCTIONPROTO, TK.FUNCTIONNOPROTO):
                self.type_problem(at, FUNCTION_POINTERS)
                return ir.Ptr(ir.Prim('void'))
            to = self.type(pointee)
            if ir.resolve(to) != ir.Prim('char'):
                self.type_problem(at, POINTERS)
            return ir.Ptr(to)
        if k in self.array_kinds:
            self.type_problem(at, ARRAYS)
            return ir.Ptr(self.type(t.element_type))
        if k == TK.RECORD:
            decl = t.get_declaration()
            if decl.kind == ci.CursorKind.UNION_DECL:
                self.type_problem(at, UNIONS)
            tag = self.struct_tag(decl)
            if tag is None:
                self.type_problem(at, "a struct without a name: give it one (struct Name {...}) or a typedef")
                tag = '?'
            return ir.StructT(tag)
        if k == TK.ENUM:
            self.type_problem(at, ENUMS)
            return ir.Prim('int')
        if k in (TK.FUNCTIONPROTO, TK.FUNCTIONNOPROTO):
            self.type_problem(at, FUNCTION_POINTERS)
            return ir.Prim('void')
        name = self.prims.get(k)
        if name:
            return ir.Prim(name)
        if t.spelling.split()[-1:] in (['__size_t'], ['size_t']):  # clang 22's sizeof type
            return ir.Prim('size_t')
        canon = t.get_canonical()
        if canon.kind != k:
            return self.type(canon, at)
        self.type_problem(at, "Light can't use the type '%s'" % t.spelling)
        return ir.Prim('int')

    def type_problem(self, at, message: str):
        if isinstance(at, list):
            at.append(message)
        elif at is not None:
            self.problem(at, message)

    @staticmethod
    def struct_tag(decl) -> str | None:
        """struct Coordinate -> 'Coordinate'; typedef struct {...} coordinate_t -> 'coordinate_t'."""
        if decl.is_anonymous():  # no tag and no typedef name
            return None
        sp = decl.spelling
        if not sp or not re.fullmatch(r'[A-Za-z_]\w*', sp):  # 'struct (unnamed at f.c:3:1)'
            return None
        return sp

    def is_int(self, t) -> bool:
        return t.get_canonical().kind in self.int_kinds

    def is_float(self, t) -> bool:
        return t.get_canonical().kind in self.float_kinds

    def is_pointer(self, t) -> bool:
        return t.get_canonical().kind == ci.TypeKind.POINTER

    def is_char_pointer(self, t) -> bool:
        c = t.get_canonical()
        return c.kind == ci.TypeKind.POINTER and c.get_pointee().get_canonical().kind in (
            ci.TypeKind.CHAR_S, ci.TypeKind.CHAR_U)

    # -- structs and typedefs

    def struct(self, c):
        if not c.is_definition():
            return
        tag = self.struct_tag(c)
        if tag is None:
            self.problem(c, 'a struct without a name: give it one (struct Name {...}) or a typedef')
            return
        CK = ci.CursorKind
        t = c.type
        fields = []
        for f in c.get_children():
            if f.kind == CK.STRUCT_DECL:  # a struct defined inside this one
                self.struct(f)
            elif f.kind == CK.UNION_DECL and f.is_definition():
                self.problem(f, UNIONS)
            elif f.kind == CK.FIELD_DECL:
                if not f.spelling:
                    self.problem(f, "a struct field without a name isn't supported")
                    continue
                if f.is_bitfield():
                    self.problem(f, "bit-fields (int x : 3) aren't supported")
                fields.append(ir.Field(f.spelling, self.type(f.type, f), t.get_offset(f.spelling) // 8))
        layout = (t.get_size(), t.get_align(), [(fd.name, fd.type, fd.offset) for fd in fields])
        seen = self.structs.get(tag)
        if seen:
            if seen[1] != layout:
                self.problem(c, "two different structs are named '%s'" % tag)
            return
        anon = not t.spelling.startswith('struct ')  # 'coordinate_t', not 'struct Coordinate'
        sd = ir.StructDef(tag, fields, t.get_size(), t.get_align(), typedef=tag if anon else None,
                          src=self.src(c))
        self.structs[tag] = (sd, layout)
        self.prog.structs.append(sd)

    def typedef(self, c):
        CK = ci.CursorKind
        for ch in c.get_children():  # typedef struct {...} name;
            if ch.kind == CK.STRUCT_DECL:
                self.struct(ch)
        name = c.spelling
        under = c.underlying_typedef_type
        if under.kind == ci.TypeKind.ELABORATED:
            under = under.get_named_type()
        if under.kind == ci.TypeKind.RECORD and under.get_declaration().kind == CK.STRUCT_DECL:
            tag = self.struct_tag(under.get_declaration())
            if tag:
                self.typedef_of.setdefault(tag, name)
        # what the name stands for, as Named(name, ...) holds it; a typedef Light can't use is
        # only a problem where it's used
        quiet: list[str] = []
        t = self.type(under.get_canonical(), quiet)
        if not quiet and name not in self.prog.typedefs:
            self.prog.typedefs[name] = t

    # -- functions

    def functions_of_file(self, defined: list):
        tests = {c.spelling: self.test_mode(c) for c in defined}
        has_tests = any(tests.values())
        for c in defined:
            name = c.spelling
            if name == 'main' and (has_tests or self.is_test_runner(c)):
                self.registered += [n for n in self.registration(c) if n not in self.registered]
                continue
            shown, line, _ = self.where(c)
            if name in self.functions:
                if self.functions[name] != (shown, line):
                    self.problem(c, "two functions are named '%s'" % name)
                continue
            self.functions[name] = (shown, line)
            self.prog.functions.append(self.function(c, tests[name]))

    def test_mode(self, c) -> str | None:
        for ch in c.get_children():
            if ch.kind == ci.CursorKind.ANNOTATE_ATTR and ch.spelling.startswith(TEST_TAG):
                mode = ch.spelling[len(TEST_TAG):]
                if mode not in TEST_MODES:
                    self.problem(c, 'munit_case wants RUN or SUBMIT, not %s' % mode)
                    return None
                return mode
        return None

    @staticmethod
    def is_test_runner(c) -> bool:
        """A main() that sets up munit tests (MunitTest tests[] = {...})."""
        for d in c.walk_preorder():
            if d.kind == ci.CursorKind.VAR_DECL and d.type.spelling.startswith('MunitTest'):
                return True
            if d.kind == ci.CursorKind.CALL_EXPR and d.spelling == 'munit_suite_main':
                return True
        return False

    @staticmethod
    def registration(c) -> list[str]:
        """The functions main() lists in 'MunitTest tests[] = { munit_test("/x", test_x), ... }'."""
        CK = ci.CursorKind
        names = []
        for d in c.walk_preorder():
            if d.kind == CK.VAR_DECL and d.type.spelling.startswith('MunitTest'):
                for r in d.walk_preorder():
                    if r.kind == CK.DECL_REF_EXPR:
                        ref = r.referenced
                        if ref is not None and ref.kind == CK.FUNCTION_DECL and ref.spelling not in names:
                            names.append(ref.spelling)
        return names

    def function(self, c, test: str | None) -> ir.Function:
        CK = ci.CursorKind
        ret = self.type(c.result_type, c)
        if c.type.kind == ci.TypeKind.FUNCTIONPROTO and c.type.is_function_variadic():
            self.problem(c, "functions that take '...' aren't supported")
        params = []
        for p in c.get_arguments():
            if not p.spelling:
                self.problem(p, 'every parameter needs a name')
            params.append(ir.Param(p.spelling, self.type(p.type, p)))
        body = []
        for ch in c.get_children():
            if ch.kind == CK.COMPOUND_STMT:
                body = self.block(ch)
        return ir.Function(c.spelling, ret, params, body, src=self.src(c), test=test)

    def finish(self):
        for sd, _ in self.structs.values():
            if sd.typedef is None:
                sd.typedef = self.typedef_of.get(sd.tag)
        defined = [f.name for f in self.prog.functions if f.test]
        order = [n for n in self.registered if n in defined]
        self.prog.tests = order or defined

    # -- statements

    def block(self, c) -> list[ir.Stmt]:
        """A body: a compound statement's statements, or one statement as a list."""
        if c.kind == ci.CursorKind.COMPOUND_STMT:
            out = []
            for ch in c.get_children():
                out += self.stmt(ch)
            return out
        return self.stmt(c)

    def stmt(self, c) -> list[ir.Stmt]:
        CK = ci.CursorKind
        k = c.kind
        if k == CK.COMPOUND_STMT:  # a bare { ... } block: its statements, in place
            return self.block(c)
        if k == CK.NULL_STMT:
            return []
        if k == CK.DECL_STMT:
            return self.decls(c)
        if k == CK.IF_STMT:
            ch = list(c.get_children())
            node = ir.If(self.expr(ch[0]), self.block(ch[1]), src=self.src(c))
            if len(ch) > 2:
                node.els = self.block(ch[2])  # else if (...) is an If inside els
            return [node]
        if k == CK.WHILE_STMT:
            cond, body = list(c.get_children())
            return [ir.While(self.expr(cond), self.block(body), src=self.src(c))]
        if k == CK.DO_STMT:
            body, cond = list(c.get_children())
            return [ir.While(self.expr(cond), self.block(body), do=True, src=self.src(c))]
        if k == CK.FOR_STMT:
            return [self.for_stmt(c)]
        if k == CK.RETURN_STMT:
            ch = list(c.get_children())
            return [ir.Return(self.expr(ch[0]) if ch else None, src=self.src(c))]
        if k.name in BAD_STATEMENTS:
            self.problem(c, BAD_STATEMENTS[k.name])
            return []
        if k.is_expression():
            s = self.expr_stmt(c)
            return [s] if s is not None else []
        self.problem(c, "Light can't read this statement (%s)" % k.name.lower())
        return []

    def decls(self, c) -> list[ir.Stmt]:
        CK = ci.CursorKind
        out = []
        for d in c.get_children():
            if d.kind == CK.VAR_DECL:
                if d.storage_class == ci.StorageClass.STATIC:
                    self.problem(d, "static variables inside a function aren't supported yet")
                elif d.storage_class == ci.StorageClass.EXTERN:
                    self.problem(d, GLOBALS)
                init = [ch for ch in d.get_children() if ch.kind.is_expression()]
                out.append(ir.Decl(d.spelling, self.type(d.type, d),
                                   self.expr(init[-1]) if init else None, src=self.src(d)))
            elif d.kind in (CK.STRUCT_DECL, CK.UNION_DECL, CK.ENUM_DECL, CK.TYPEDEF_DECL):
                self.problem(d, 'define structs, enums and typedefs outside functions')
            elif d.kind == CK.FUNCTION_DECL:
                pass  # a prototype written inside a function
            else:
                self.problem(d, "Light can't read this declaration (%s)" % d.kind.name.lower())
        return out

    def for_stmt(self, c) -> ir.Stmt:
        ch = list(c.get_children())
        body, parts = ch[-1], self.for_parts(c, ch[:-1])
        init = None
        if 'init' in parts:
            p = parts['init']
            if p.kind == ci.CursorKind.DECL_STMT:
                ds = self.decls(p)
                if len(ds) > 1:
                    self.problem(p, "declare one variable in a for's first part")
                init = ds[0] if ds else None
            else:
                init = self.expr_stmt(p)
        cond = self.expr(parts['cond']) if 'cond' in parts else None
        step = self.expr_stmt(parts['step']) if 'step' in parts else None
        return ir.For(init, cond, step, self.block(body), src=self.src(c))

    def for_parts(self, c, parts: list) -> dict:
        """libclang leaves out a for's missing parts, so find which is which: by the two ';'
        in 'for (init; cond; step)', or failing that by what each part is."""
        names = ('init', 'cond', 'step')
        if len(parts) == 3:
            return dict(zip(names, parts))
        if not parts:
            return {}
        semis, depth = [], 0
        toks = self.own_tokens(c) or []
        if len(toks) > 2 and toks[0].spelling == 'for' and toks[1].spelling == '(':
            for t in toks[1:]:
                s = t.spelling
                if s == '(':
                    depth += 1
                elif s == ')':
                    depth -= 1
                    if depth == 0:
                        break
                elif s == ';' and depth == 1:
                    semis.append(self.x.location(t.location))
        if len(semis) == 2:
            out = {}
            for p in parts:
                path, _, off = self.x.location(p.extent.start)
                if path != semis[0][0]:
                    break
                out[names[0 if off < semis[0][2] else 1 if off < semis[1][2] else 2]] = p
            else:
                return out
        # no usable tokens (a for written by a macro): a declaration starts it, a comparison is
        # the condition, an assignment or call is the first part before the condition and the step after
        doing = [p.kind == ci.CursorKind.DECL_STMT or self.is_assignment(p) for p in parts]
        if len(parts) == 2:
            if doing == [True, False]:
                return {'init': parts[0], 'cond': parts[1]}
            if doing == [False, True]:
                return {'cond': parts[0], 'step': parts[1]}
            if doing == [True, True]:
                return {'init': parts[0], 'step': parts[1]}
        elif parts[0].kind == ci.CursorKind.DECL_STMT:
            return {'init': parts[0]}
        elif not doing[0]:
            return {'cond': parts[0]}
        self.problem(c, "Light can't tell the parts of this for loop apart")
        return {}

    def is_assignment(self, c) -> bool:
        CK = ci.CursorKind
        c = self.strip(c)
        if c.kind in (CK.COMPOUND_ASSIGNMENT_OPERATOR, CK.CALL_EXPR):
            return True
        if c.kind == CK.BINARY_OPERATOR:
            return c.binary_operator.is_assignment or c.binary_operator == ci.BinaryOperator.Comma
        return c.kind == CK.UNARY_OPERATOR and self.x.unary_kind(c) in INC_DEC

    def expr_stmt(self, c) -> ir.Stmt | None:
        """An expression used as a statement: x = 1; x += 2; x++; f(); printf(...); an assert."""
        CK = ci.CursorKind
        src = self.src(c)
        e = self.strip(c)
        if e.kind == CK.CSTYLE_CAST_EXPR and e.type.kind == ci.TypeKind.VOID and self.last_expr(e):
            e = self.strip(self.last_expr(e))  # (void)f();
        k = e.kind
        if k == CK.BINARY_OPERATOR and e.binary_operator == ci.BinaryOperator.Assign or \
                k == CK.COMPOUND_ASSIGNMENT_OPERATOR:
            left, right = list(e.get_children())
            target, value = self.target(left), self.expr(right)
            if target is None:
                return None
            return ir.Assign(target, self.assigns[e.binary_operator], value, src=src)
        if k == CK.UNARY_OPERATOR and self.x.unary_kind(e) in INC_DEC:
            target = self.target(next(e.get_children()))
            if target is None:
                return None
            return ir.Assign(target, INC_DEC[self.x.unary_kind(e)], src=src)
        if k == CK.CALL_EXPR:
            return self.call_stmt(e, src)
        if k == CK.BINARY_OPERATOR and e.binary_operator == ci.BinaryOperator.Comma:
            self.problem(e, "the comma operator isn't supported: write one statement per line")
            return None
        before = len(self.problems)
        self.expr(e)
        if len(self.problems) == before:
            self.problem(e, "this line works out a value and then drops it")
        return None

    def target(self, c) -> ir.Var | ir.Member | None:
        """The left side of an assignment: a variable or a struct field."""
        before = len(self.problems)
        e = self.expr(c)
        if isinstance(e, (ir.Var, ir.Member)):
            return e
        if len(self.problems) == before:
            self.problem(c, 'Light can only assign to a variable or a struct field')
        return None

    def call_stmt(self, e, src: ir.Src) -> ir.Stmt | None:
        name = self.callee(e)
        args = list(e.get_arguments())
        if name == 'printf':
            fmt = self.string_value(args[0]) if args else None
            if fmt is None:
                self.problem(e, "printf's format must be a string literal (printf(\"%d\\n\", x))")
                return None
            return ir.Printf(fmt, [self.expr(a) for a in args[1:]], src=src)
        if name in ASSERTS and self.in_shim(self.x.location(e.referenced.location)[0] or ''):
            return self.assert_stmt(name, e, args, src)
        call = self.expr(e)
        return ir.ExprStmt(call, src=src) if isinstance(call, ir.Call) else None

    def assert_stmt(self, name: str, e, args: list, src: ir.Src) -> ir.Stmt | None:
        """light_assert(ok, what, message); light_assert_near(a, b, precision, what, message);
        light_assert_str(a, b, want_equal, what, message): see shim/munit.h."""
        if len(args) != (3 if name == 'light_assert' else 5):
            self.problem(e, '%s() with the wrong number of arguments' % name)
            return None
        what = self.string_value(args[-2]) or ''
        message = self.string_value(args[-1]) or ''
        if name == 'light_assert':
            return ir.Assert(self.expr(args[0]), what, message, src=src)
        a, b = self.expr(args[0]), self.expr(args[1])
        cond = ir.Binary('==', a, b, type=ir.Prim('int'))
        third = self.x.value(args[2])
        if not isinstance(third, int):
            what_it_is = 'precision' if name == 'light_assert_near' else 'want_equal'
            self.problem(args[2], "%s()'s %s must be a whole number written in the code" % (name, what_it_is))
            return None
        if name == 'light_assert_near':
            return ir.Assert(cond, what, message, kind='near', precision=third, src=src)
        return ir.Assert(cond, what, message, kind='str' if third else 'str_ne', src=src)

    def callee(self, e) -> str | None:
        ref = e.referenced
        if ref is not None and ref.kind == ci.CursorKind.FUNCTION_DECL:
            return ref.spelling
        return None

    # -- expressions

    def strip(self, c):
        """Look through parentheses and implicit conversions."""
        while c.kind == ci.CursorKind.PAREN_EXPR or self.is_conversion(c):
            c = next(c.get_children())
        return c

    @staticmethod
    def is_conversion(c) -> bool:
        """libclang shows an implicit conversion as an UNEXPOSED_EXPR around exactly one
        expression. (A designated initializer .x = 1 is an UNEXPOSED_EXPR too, but around a
        MEMBER_REF and the value, so it isn't one.)"""
        if c.kind != ci.CursorKind.UNEXPOSED_EXPR:
            return False
        ch = list(c.get_children())
        return len(ch) == 1 and ch[0].kind.is_expression()

    @staticmethod
    def last_expr(c):
        exprs = [ch for ch in c.get_children() if ch.kind.is_expression()]
        return exprs[-1] if exprs else None

    def string_value(self, c) -> str | None:
        """The text of a string literal argument (adjacent literals already joined), or None."""
        if c is None:
            return None
        c = self.strip(c)
        if c.kind != ci.CursorKind.STRING_LITERAL:
            return None
        return decode_c_literal(c.spelling)

    def own_tokens(self, c) -> list | None:
        """The tokens c is written with, or None when libclang can't give them: for code a
        macro writes, the token range runs from the #define to where the macro is used."""
        toks = list(c.get_tokens())
        if not toks or self.x.location(toks[0].location) != self.x.location(c.extent.start):
            return None
        return toks

    def single_token(self, c) -> str | None:
        """A literal's own token, when libclang can give it (not for one a macro wrote)."""
        toks = self.own_tokens(c)
        if toks and len(toks) == 1 and toks[0].kind == ci.TokenKind.LITERAL:
            return toks[0].spelling
        return None

    def expr(self, c) -> ir.Expr:
        CK = ci.CursorKind
        k = c.kind
        if k == CK.PAREN_EXPR:
            return self.expr(next(c.get_children()))
        if k == CK.UNEXPOSED_EXPR:
            return self.conversion(c)
        if k == CK.INTEGER_LITERAL:
            v = self.x.value(c)
            if v is None:
                tok = self.single_token(c)
                v = int_from_token(tok) if tok else None
            if v is None:
                return self.bad(c, "Light can't read this number")
            return ir.Lit(int(v), type=self.type(c.type))
        if k == CK.FLOATING_LITERAL:
            tok = self.single_token(c)
            v = float_from_token(tok) if tok else None
            if v is None:
                v = self.x.value(c)
            if v is None:
                return self.bad(c, "Light can't read this number")
            return ir.Lit(float(v), type=self.type(c.type))
        if k == CK.CHARACTER_LITERAL:
            v = self.x.value(c)
            if v is None:
                tok = self.single_token(c)
                s = decode_c_literal(tok, "'") if tok else None
                v = ord(s) if s is not None and len(s) == 1 else None
            if v is None:
                return self.bad(c, "Light can't read this character")
            return ir.Lit(int(v), type=ir.Prim('char'))
        if k == CK.STRING_LITERAL:
            s = decode_c_literal(c.spelling)
            if s is None:
                return self.bad(c, "only plain \"...\" strings are supported (not wide ones)")
            return ir.Lit(s, type=ir.Ptr(ir.Prim('char')))
        if k == CK.DECL_REF_EXPR:
            return self.var(c)
        if k == CK.MEMBER_REF_EXPR:
            return self.member(c)
        if k == CK.UNARY_OPERATOR:
            return self.unary(c)
        if k == CK.BINARY_OPERATOR:
            return self.binary(c)
        if k == CK.COMPOUND_ASSIGNMENT_OPERATOR:
            return self.bad(c, ASSIGN_IN_EXPR)
        if k == CK.CALL_EXPR:
            return self.call(c)
        if k == CK.CSTYLE_CAST_EXPR:
            return self.cast(c)
        if k == CK.CXX_UNARY_EXPR:
            return self.sizeof(c)
        if k == CK.INIT_LIST_EXPR:
            return self.init_list(c, c.type)
        if k == CK.COMPOUND_LITERAL_EXPR:
            lists = [ch for ch in c.get_children() if ch.kind == CK.INIT_LIST_EXPR]
            if not lists:
                return self.bad(c, "Light can't read this compound literal")
            return self.init_list(lists[0], c.type)
        if k.name in BAD_EXPRESSIONS:
            return self.bad(c, BAD_EXPRESSIONS[k.name])
        return self.bad(c, "Light can't read this expression (%s)" % k.name.lower())

    def conversion(self, c) -> ir.Expr:
        """An implicit conversion: kept as Cast(implicit=True) only between integer and
        floating types (int -> double in (x + y) / 3.0, double -> int when stored in an int)."""
        if not self.is_conversion(c):
            ch = list(c.get_children())
            if ch and ch[0].kind == ci.CursorKind.MEMBER_REF:
                return self.bad(c, "Light can't read this initializer")
            return self.bad(c, "Light can't read this expression")
        arg = next(c.get_children())
        inner = self.expr(arg)
        to, frm = c.type, arg.type
        if (self.is_int(to) and self.is_float(frm)) or (self.is_float(to) and self.is_int(frm)):
            t = self.type(to)
            return ir.Cast(t, inner, implicit=True, type=t)
        return inner

    def var(self, c) -> ir.Expr:
        CK = ci.CursorKind
        ref = c.referenced
        if ref is None:
            return self.bad(c, "Light can't tell what '%s' is" % c.spelling)
        if ref.kind == CK.FUNCTION_DECL:
            return self.bad(c, FUNCTION_POINTERS)
        if ref.kind == CK.ENUM_CONSTANT_DECL:
            return self.bad(c, ENUMS)
        if ref.kind == CK.VAR_DECL:
            parent = ref.semantic_parent
            if parent is None or parent.kind != CK.FUNCTION_DECL or ref.storage_class == ci.StorageClass.EXTERN:
                return self.bad(c, GLOBALS)
        elif ref.kind != CK.PARM_DECL:
            return self.bad(c, "Light can't read '%s' here" % c.spelling)
        return ir.Var(c.spelling, type=self.type(c.type))

    def member(self, c) -> ir.Expr:
        base = next(c.get_children(), None)
        if base is None:
            return self.bad(c, "Light can't read this field")
        if self.is_pointer(base.type):
            return self.bad(c, ARROW)
        return ir.Member(self.expr(base), c.spelling, type=self.type(c.type))

    def unary(self, c) -> ir.Expr:
        op = self.x.unary_kind(c)
        arg = next(c.get_children())
        if op in UNARY_OPS:
            return ir.Unary(UNARY_OPS[op], self.expr(arg), type=self.type(c.type))
        if op in INC_DEC:
            return self.bad(c, INC_IN_EXPR)
        if op == 5:
            return self.bad(c, ADDRESS)
        if op == 6:
            return self.bad(c, DEREF)
        if op == 13:  # __extension__
            return self.expr(arg)
        return self.bad(c, "Light can't read this operator")

    def binary(self, c) -> ir.Expr:
        bo = c.binary_operator
        if bo == ci.BinaryOperator.Comma:
            return self.bad(c, "the comma operator isn't supported")
        if bo.is_assignment:
            return self.bad(c, ASSIGN_IN_EXPR)
        op = self.binops.get(bo)
        if op is None:
            return self.bad(c, "Light can't read this operator")
        left, right = list(c.get_children())
        if self.is_pointer(left.type) or self.is_pointer(right.type):
            if op in ('+', '-'):
                return self.bad(c, "arithmetic on pointers isn't supported")
            if op in ('<', '>', '<=', '>=', '==', '!='):
                return self.bad(c, "comparing pointers isn't supported yet (for strings, use strcmp)")
        return ir.Binary(op, self.expr(left), self.expr(right), type=self.type(c.type))

    def call(self, c) -> ir.Expr:
        name = self.callee(c)
        if name is None:
            return self.bad(c, "calling through a function pointer isn't supported")
        if self.is_pointer(c.type) and not self.is_char_pointer(c.type):
            return self.bad(c, "%s() hands back a pointer: %s" % (name, POINTERS))
        return ir.Call(name, [self.expr(a) for a in c.get_arguments()], type=self.type(c.type))

    def cast(self, c) -> ir.Expr:
        arg = self.last_expr(c)
        if arg is None:
            return self.bad(c, "Light can't read this cast")
        if c.type.kind == ci.TypeKind.VOID:
            return self.bad(c, "a (void) cast only works on a statement of its own")
        before = len(self.problems)
        to = self.type(c.type, c)
        if len(self.problems) == before and self.is_pointer(arg.type) and not self.is_char_pointer(arg.type):
            return self.bad(c, POINTERS)
        return ir.Cast(to, self.expr(arg), type=to)

    def sizeof(self, c) -> ir.Expr:
        """sizeof(T) or sizeof x. libclang says neither which keyword this is (sizeof or
        _Alignof) nor what T is, so both come from the tokens."""
        macro = "Light can't read this sizeof (is it written by a macro?)"
        toks = [t.spelling for t in self.own_tokens(c) or []]
        word = toks[0] if toks else ''
        if word in ('_Alignof', 'alignof', '__alignof__', '__alignof'):
            return self.bad(c, "_Alignof isn't supported")
        if word != 'sizeof':
            return self.bad(c, macro)
        value = self.x.value(c)
        if not isinstance(value, int):
            return self.bad(c, "Light can't work out this sizeof")
        kids = list(c.get_children())
        exprs = [k for k in kids if k.kind.is_expression()]
        if exprs:  # sizeof x, sizeof(x)
            return ir.SizeOf(self.type(exprs[0].type, c), value, type=ir.Prim('size_t'))
        # sizeof(T): T is the tokens between the parentheses, which must close at the end
        depth = 0
        for i, tok in enumerate(toks[1:], 1):
            depth += (tok == '(') - (tok == ')')
            if depth == 0:
                break
        if len(toks) < 4 or toks[1] != '(' or depth != 0 or i != len(toks) - 1:
            return self.bad(c, macro)
        return ir.SizeOf(self.sizeof_type(c, toks[2:-1], kids), value, type=ir.Prim('size_t'))

    def sizeof_type(self, c, words: list[str], kids: list) -> ir.CType:
        if any(w in ('[', ']', '(', ')') for w in words):
            self.problem(c, ARRAYS if '[' in words else FUNCTION_POINTERS)
            return ir.Prim('int')
        stars = words.count('*')
        base = [w for w in words if w not in ('*', 'const', 'volatile', 'restrict')]
        text = ' '.join(base)
        t = None
        for k in kids:  # a struct or typedef name: libclang points at what it names
            if k.kind == ci.CursorKind.TYPE_REF and k.spelling == text:
                t = self.type(k.type, c if not stars else None)
                break
        if t is None:
            name = builtin_type_name(base)
            if name is None:
                self.problem(c, "Light can't read the type in sizeof(%s)" % ' '.join(words))
                return ir.Prim('int')
            t = ir.Prim(name)
        for _ in range(stars):
            t = ir.Ptr(t)
        return t

    def init_list(self, c, t) -> ir.Expr:
        """{1, 2}, {.x = 1}, {0} or the {...} of (struct T){...} for a struct of type t:
        items named by field, in field order; fields left out are zero."""
        CK, TK = ci.CursorKind, ci.TypeKind
        canon = t.get_canonical()
        if canon.kind != TK.RECORD:
            return self.bad(c, ARRAYS if canon.kind in self.array_kinds else
                            "braces around a single value aren't supported")
        if canon.get_declaration().kind != CK.STRUCT_DECL:
            return self.bad(c, UNIONS)
        fields = list(canon.get_fields())
        names = [f.spelling for f in fields]
        kids = list(c.get_children())
        values, pos = {}, 0
        for k in kids:
            sub = list(k.get_children()) if k.kind == CK.UNEXPOSED_EXPR else []
            if sub and sub[0].kind == CK.MEMBER_REF:  # .x = value
                refs = [s for s in sub if s.kind == CK.MEMBER_REF]
                if len(refs) != 1 or refs[0].spelling not in names:
                    self.problem(k, "nested designators (.a.b = ...) aren't supported yet")
                    continue
                i, value = names.index(refs[0].spelling), sub[-1]
            else:
                if pos >= len(fields):
                    self.problem(k, 'more values than the struct has fields')
                    continue
                i, value = pos, k
            pos = i + 1
            ft = fields[i].type.get_canonical()
            if ft.kind == TK.RECORD and value.type.get_canonical().kind != TK.RECORD:
                if len(kids) == 1 and self.x.value(value) == 0:  # {0}: every field zero
                    return ir.InitList([], type=self.type(t))
                # the rest of the list would be counted against the wrong fields: stop here
                return self.bad(k, "put the values for the struct field '%s' in braces of their own" % names[i])
            values[names[i]] = self.expr(value)
        return ir.InitList([(n, values[n]) for n in names if n in values], type=self.type(t))
