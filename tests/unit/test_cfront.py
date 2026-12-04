import os
import sys
import tempfile
import textwrap
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))
from light import cfront, ir  # noqa: E402

# the course folder, on the machine that has it; the lesson tests skip without it
LESSONS = os.environ.get('LIGHT_COURSE', '')
INT, DOUBLE, CHAR, SIZE_T = ir.Prim('int'), ir.Prim('double'), ir.Prim('char'), ir.Prim('size_t')
COORD = ir.StructT('Coordinate')
COORD_H = '''\
#pragma once
#include <stdbool.h>
struct Coordinate {
  int x;
  int y;
  int z;
};
struct Coordinate new_coord(int x, int y, int z);
'''


def lit(v, t=INT):
    return ir.Lit(v, type=t)


def var(name, t=INT):
    return ir.Var(name, type=t)


def walk_stmts(stmts):
    for s in stmts:
        yield s
        if isinstance(s, ir.If):
            yield from walk_stmts(s.then)
            yield from walk_stmts(s.els)
        elif isinstance(s, ir.While):
            yield from walk_stmts(s.body)
        elif isinstance(s, ir.For):
            yield from walk_stmts([x for x in (s.init, s.step) if x is not None])
            yield from walk_stmts(s.body)


def stmt_exprs(s):
    for name in ('init', 'value', 'cond', 'expr'):
        e = getattr(s, name, None)
        if isinstance(e, ir.Expr):
            yield e
    yield from getattr(s, 'args', [])
    if isinstance(s, ir.Assign):
        yield s.target


def walk_expr(e):
    yield e
    for name in ('base', 'arg', 'left', 'right'):
        sub = getattr(e, name, None)
        if isinstance(sub, ir.Expr):
            yield from walk_expr(sub)
    for sub in getattr(e, 'args', []):
        yield from walk_expr(sub)
    for _, sub in getattr(e, 'items', []):
        yield from walk_expr(sub)


@unittest.skipIf(cfront.ci is None, "clang's Python bindings (clang.cindex) aren't installed")
class CTest(unittest.TestCase):
    """Writes small C files into a temp folder and parses them."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

    def write(self, name, text):
        path = os.path.join(self.dir, name)
        with open(path, 'w') as f:
            f.write(textwrap.dedent(text))
        return path

    def parse(self, text, shim=False, m32=True, name='main.c', **headers):
        for h, t in headers.items():
            self.write(h.replace('_h', '.h'), t)
        path = self.write(name, text)
        return cfront.parse_files([path], include_dirs=[cfront.SHIM_DIR] if shim else [], m32=m32)

    def problems(self, text, **kw):
        with self.assertRaises(ir.Unsupported) as cm:
            self.parse(text, **kw)
        return [(os.path.basename(f), line, msg) for f, line, msg in cm.exception.problems]

    def body(self, text, fn='f', **kw):
        return self.parse(text, **kw).function(fn).body


class StructLayouts(CTest):
    SNEK = '''\
    struct SneklangVar {
      char type;
      char *name;
      int value;
      double weight;
      char is_constant;
      int scope_level;
    };
    '''

    def test_coordinate(self):
        prog = self.parse('struct Coordinate { int x; int y; int z; };\n')
        sd = prog.struct('Coordinate')
        self.assertEqual((sd.size, sd.align), (12, 4))
        self.assertEqual([(f.name, f.type, f.offset) for f in sd.fields],
                         [('x', INT, 0), ('y', INT, 4), ('z', INT, 8)])
        self.assertIsNone(sd.typedef)
        self.assertEqual((sd.src.line, sd.src.text), (1, 'struct Coordinate { int x; int y; int z; };'))

    def test_sneklang_var_32_bit(self):
        sd = self.parse(self.SNEK).struct('SneklangVar')
        self.assertEqual((sd.size, sd.align), (28, 4))
        self.assertEqual([f.offset for f in sd.fields], [0, 4, 8, 12, 20, 24])
        self.assertEqual(sd.fields[1].type, ir.Ptr(CHAR))

    def test_sneklang_var_64_bit(self):
        sd = self.parse(self.SNEK, m32=False).struct('SneklangVar')
        self.assertEqual((sd.size, sd.align), (40, 8))
        self.assertEqual([f.offset for f in sd.fields], [0, 8, 16, 24, 32, 36])

    def test_nested_struct_field(self):
        prog = self.parse('struct In { char c; int i; };\nstruct Out { char a; struct In in; };\n')
        out = prog.struct('Out')
        self.assertEqual([(f.name, f.type, f.offset) for f in out.fields],
                         [('a', CHAR, 0), ('in', ir.StructT('In'), 4)])
        self.assertEqual(out.size, 12)


class Typedefs(CTest):
    def test_named_struct(self):
        prog = self.parse('''\
        struct Coordinate { int x; int y; int z; };
        typedef struct Coordinate coord_t;
        void f(void) { coord_t c; }
        ''')
        self.assertEqual(prog.struct('Coordinate').typedef, 'coord_t')
        self.assertEqual(prog.typedefs, {'coord_t': COORD})
        self.assertEqual(prog.function('f').body[0].type, ir.Named('coord_t', COORD))

    def test_anonymous_struct_takes_the_typedef_name(self):
        prog = self.parse('''\
        typedef struct {
          int a;
          double b;
        } pair_t;
        pair_t make(void) { pair_t p = {1, 2.5}; return p; }
        ''')
        self.assertEqual([s.tag for s in prog.structs], ['pair_t'])
        sd = prog.struct('pair_t')
        self.assertEqual((sd.typedef, sd.size), ('pair_t', 12))
        f = prog.function('make')
        self.assertEqual(f.ret, ir.Named('pair_t', ir.StructT('pair_t')))
        self.assertEqual(f.body[0].init.type, ir.Named('pair_t', ir.StructT('pair_t')))
        self.assertEqual(prog.typedefs['pair_t'], ir.StructT('pair_t'))

    def test_typedef_written_with_the_definition(self):
        prog = self.parse('typedef struct Coordinate { int x; } coord_t;\ntypedef coord_t point_t;\n')
        self.assertEqual(prog.struct('Coordinate').typedef, 'coord_t')
        self.assertEqual(prog.typedefs, {'coord_t': COORD, 'point_t': COORD})

    def test_typedefs_light_cannot_use_are_left_out(self):
        prog = self.parse('typedef int triple[3];\ntypedef int *intp;\ntypedef char *text;\n')
        # (an array of numbers is fine now; a pointer to int still isn't)
        self.assertEqual(prog.typedefs, {'text': ir.Ptr(CHAR), 'triple': ir.Array(ir.Prim('int'), 3),
                                         'intp': ir.Array(ir.Prim('int'), None)})

    def test_scalar_typedefs(self):
        body = self.body('''\
        #include <stddef.h>
        #include <stdint.h>
        #include <stdbool.h>
        typedef double meters;
        void f(void) {
          size_t n = 3;
          uint8_t b = 1;
          bool ok = true;
          meters m = 2.5;
        }
        ''')
        self.assertEqual([d.type for d in body],
                         [SIZE_T, ir.Named('uint8_t', ir.Prim('unsigned char')), ir.Prim('bool'),
                          ir.Named('meters', DOUBLE)])
        self.assertEqual(body[2].init, lit(1))  # stdbool's true is the macro 1


class Initializers(CTest):
    HEADER = 'struct Coordinate { int x; int y; int z; };\n'

    def decl_init(self, line):
        return self.body(self.HEADER + 'void f(int a) {\n  %s\n}\n' % line)[0].init

    def test_designated(self):
        e = self.decl_init('struct Coordinate c = {.z = a, .x = 1};')
        self.assertEqual(e, ir.InitList([('x', lit(1)), ('z', var('a'))], type=COORD))

    def test_positional(self):
        e = self.decl_init('struct Coordinate c = {1, 2};')
        self.assertEqual(e.items, [('x', lit(1)), ('y', lit(2))])

    def test_positional_carries_on_after_a_designator(self):
        e = self.decl_init('struct Coordinate c = {.y = 5, 6};')
        self.assertEqual(e.items, [('y', lit(5)), ('z', lit(6))])

    def test_zero(self):
        e = self.decl_init('struct Coordinate c = {0};')
        self.assertEqual(e, ir.InitList([('x', lit(0))], type=COORD))

    def test_compound_literal(self):
        body = self.body(self.HEADER + '''\
        struct Coordinate f(int a) {
          struct Coordinate c;
          c = (struct Coordinate){.y = a};
          return (struct Coordinate){1, 2, 3};
        }
        ''')
        self.assertEqual(body[1], ir.Assign(var('c', COORD), '=', ir.InitList([('y', var('a'))], type=COORD),
                                            src=body[1].src))
        self.assertEqual(body[2].value.items, [('x', lit(1)), ('y', lit(2)), ('z', lit(3))])
        self.assertEqual(body[2].value.type, COORD)

    def test_value_converted_for_its_field(self):
        e = self.decl_init('struct Coordinate c = {.x = 2.5};')
        self.assertEqual(e.items, [('x', ir.Cast(INT, lit(2.5, DOUBLE), implicit=True, type=INT))])

    def test_nested_struct(self):
        body = self.body(self.HEADER + '''\
        struct Line { struct Coordinate a; struct Coordinate b; };
        void f(void) {
          struct Line l = {{1, 2, 3}, .b = {.z = 9}};
          struct Line zero = {0};
        }
        ''')
        a, b = body[0].init.items
        self.assertEqual(a, ('a', ir.InitList([('x', lit(1)), ('y', lit(2)), ('z', lit(3))], type=COORD)))
        self.assertEqual(b, ('b', ir.InitList([('z', lit(9))], type=COORD)))
        self.assertEqual(body[1].init, ir.InitList([], type=ir.StructT('Line')))


class Statements(CTest):
    HEADER = 'struct Coordinate { int x; int y; int z; };\n'

    def test_struct_copy(self):
        body = self.body(self.HEADER + '''\
        void f(struct Coordinate a) {
          struct Coordinate b = a;
          b = a;
        }
        ''')
        self.assertEqual(body[0].init, var('a', COORD))
        self.assertEqual((body[1].target, body[1].op, body[1].value), (var('b', COORD), '=', var('a', COORD)))

    def test_field_compound_assignment(self):
        body = self.body(self.HEADER + 'void f(struct Coordinate c) {\n  c.x *= 2;\n  c.y++;\n  --c.z;\n}\n')
        member = ir.Member(var('c', COORD), 'x', type=INT)
        self.assertEqual(body[0], ir.Assign(member, '*=', lit(2), src=ir.Src(body[0].src.file, 3, 'c.x *= 2;')))
        self.assertEqual([(s.op, s.target.name, s.value) for s in body[1:]], [('++', 'y', None), ('--', 'z', None)])

    def test_struct_by_value(self):
        prog = self.parse(self.HEADER + '''\
        struct Coordinate scale(struct Coordinate c, int k) {
          struct Coordinate out = {c.x * k, c.y * k, c.z * k};
          return out;
        }
        ''')
        f = prog.function('scale')
        self.assertEqual(f.ret, COORD)
        self.assertEqual(f.params, [ir.Param('c', COORD), ir.Param('k', INT)])
        x = f.body[0].init.items[0]
        self.assertEqual(x, ('x', ir.Binary('*', ir.Member(var('c', COORD), 'x', type=INT), var('k'), type=INT)))
        self.assertEqual(f.body[1].value, var('out', COORD))
        self.assertEqual((f.src.line, f.src.text), (2, 'struct Coordinate scale(struct Coordinate c, int k) {'))

    def test_if_else_if_else(self):
        body = self.body('''\
        int f(int t) {
          if (t < 70) {
            return 1;
          } else if (t > 90) {
            return 2;
          } else {
            t = -t;
          }
          if (t) ;
          return 3;
        }
        ''')
        top = body[0]
        self.assertEqual((top.cond, top.src.line), (ir.Binary('<', var('t'), lit(70), type=INT), 2))
        self.assertEqual(top.then, [ir.Return(lit(1), src=top.then[0].src)])
        inner, = top.els
        self.assertIsInstance(inner, ir.If)
        self.assertEqual((inner.src.line, inner.src.text), (4, '} else if (t > 90) {'))
        self.assertEqual(inner.then[0].value, lit(2))
        self.assertEqual(inner.els[0].value, ir.Unary('-', var('t'), type=INT))
        self.assertEqual((body[1].then, body[1].els), ([], []))

    def test_loops(self):
        body = self.body('''\
        void f(int n) {
          for (int i = 0; i < n; i++) {
            n -= 1;
          }
          int k = 0;
          while (k < n) k += 2;
          do {
            k--;
          } while (k > 0);
          for (k = 0; ; k++) {}
          for (; k < 10; ) k++;
          for (;;) {}
        }
        ''')
        loop = body[0]
        self.assertIsInstance(loop, ir.For)
        self.assertEqual(loop.init, ir.Decl('i', INT, lit(0), src=loop.init.src))
        self.assertEqual(loop.cond, ir.Binary('<', var('i'), var('n'), type=INT))
        self.assertEqual((loop.step.op, loop.step.target), ('++', var('i')))
        self.assertEqual(loop.body[0].op, '-=')
        w, d = body[2], body[3]
        self.assertEqual((type(w), w.do, w.body[0].op), (ir.While, False, '+='))
        self.assertEqual((type(d), d.do, d.body[0].op, d.cond.op), (ir.While, True, '--', '>'))
        self.assertEqual((d.src.line, d.body[0].src.line), (7, 8))
        parts = [(type(x.init).__name__, x.cond is not None, type(x.step).__name__) for x in body[4:]]
        self.assertEqual(parts, [('Assign', False, 'Assign'), ('NoneType', True, 'NoneType'),
                                 ('NoneType', False, 'NoneType')])

    def test_printf(self):
        body = self.body('''\
        #include <stdio.h>
        void f(int n, double d, char *s) {
          printf("%d and %f\\n", n, d);
          printf("tab\\there "
                 "%s \\"quoted\\"\\n", s);
          printf("done\\n");
        }
        ''')
        self.assertEqual(body[0], ir.Printf('%d and %f\n', [var('n'), var('d', DOUBLE)], src=body[0].src))
        self.assertEqual(body[1].fmt, 'tab\there %s "quoted"\n')
        self.assertEqual(body[1].args, [var('s', ir.Ptr(CHAR))])
        self.assertEqual((body[1].src.line, body[1].src.text), (4, 'printf("tab\\there "'))
        self.assertEqual(body[2].args, [])

    def test_sizeof(self):
        text = self.HEADER + '''\
        #include <stddef.h>
        void f(void) {
          struct Coordinate c;
          size_t a = sizeof(struct Coordinate);
          size_t b = sizeof c;
          size_t d = sizeof(long);
          size_t e = sizeof(char *);
          size_t g = sizeof(unsigned) + 1;
        }
        '''
        inits = [d.init for d in self.body(text)[1:]]
        self.assertEqual(inits[:4], [ir.SizeOf(COORD, 12, type=SIZE_T), ir.SizeOf(COORD, 12, type=SIZE_T),
                                     ir.SizeOf(ir.Prim('long'), 4, type=SIZE_T),
                                     ir.SizeOf(ir.Ptr(CHAR), 4, type=SIZE_T)])
        self.assertEqual(inits[4], ir.Binary('+', ir.SizeOf(ir.Prim('unsigned int'), 4, type=SIZE_T),
                                             lit(1), type=SIZE_T))
        wide = [d.init for d in self.body(text, m32=False)[1:]]
        self.assertEqual([s.value for s in wide[:4]], [12, 12, 8, 8])

    def test_int_double_conversions(self):
        body = self.body('''\
        double f(int x, int y, int z) {
          double avg = (x + y + z) / 3.0;
          int back = avg;
          float g = 3.141592;
          char c = 'A';
          long l = x;
          avg = (double)x / 2;
          return avg;
        }
        ''')
        total = ir.Binary('+', ir.Binary('+', var('x'), var('y'), type=INT), var('z'), type=INT)
        self.assertEqual(body[0].init, ir.Binary('/', ir.Cast(DOUBLE, total, implicit=True, type=DOUBLE),
                                                 lit(3.0, DOUBLE), type=DOUBLE))
        self.assertEqual(body[1].init, ir.Cast(INT, var('avg', DOUBLE), implicit=True, type=INT))
        self.assertEqual(body[2].init, lit(3.141592, DOUBLE))  # double -> float: not an int/float change
        self.assertEqual(body[3].init, lit(65, CHAR))          # a char literal is an int of type char
        self.assertEqual(body[4].init, var('x'))               # int -> long: unwrapped
        cast = body[5].value.left
        self.assertEqual((cast.to, cast.implicit, cast.arg), (DOUBLE, False, var('x')))

    def test_call_arguments_converted_to_the_parameters(self):
        body = self.body('''\
        float half(float v) { return v / 2; }
        void f(int n) { half(n); }
        ''')
        call = body[0].expr
        self.assertEqual(call, ir.Call('half', [ir.Cast(ir.Prim('float'), var('n'), implicit=True,
                                                         type=ir.Prim('float'))], type=ir.Prim('float')))

    def test_literals(self):
        body = self.body('''\
        #define LIMIT 10
        void f(void) {
          int a = 017;
          unsigned long b = 4000000000ul;
          char c = '\\n';
          char *s = "caf\\303\\251 \\x41";
          int d = LIMIT;
          float e = 1.5f;
          char *t = "a" "b";
        }
        ''')
        vals = [(d.init.value, d.init.type) for d in body]
        self.assertEqual(vals, [(15, INT), (4000000000, ir.Prim('unsigned long')), (10, CHAR),
                                ('café A', ir.Ptr(CHAR)), (10, INT), (1.5, ir.Prim('float')),
                                ('ab', ir.Ptr(CHAR))])

    def test_code_written_by_macros(self):
        # libclang can't give the tokens of code a macro writes: values come from clang's own
        # evaluation, and a for's parts from what each part is
        body = self.body('''\
        #include <stdio.h>
        #define COUNT_DOWN(n) for (; n > 0; ) n--
        #define FROM_ZERO(n) for (n = 0; ; n++) if (n > 3) return
        #define HALF 0.5f
        #define MSG "k is %d\\n"
        void f(void) {
          int k = 3;
          COUNT_DOWN(k);
          FROM_ZERO(k);
          float h = HALF;
          printf(MSG, k);
        }
        ''')
        down, up = body[1], body[2]
        self.assertEqual((down.init, down.cond.op, down.step, down.body[0].op), (None, '>', None, '--'))
        self.assertEqual((down.src.line, down.src.text), (8, 'COUNT_DOWN(k);'))
        self.assertEqual((up.init.op, up.cond, up.step.op), ('=', None, '++'))
        self.assertEqual(body[3].init, lit(0.5, ir.Prim('float')))
        self.assertEqual(body[4].fmt, 'k is %d\n')

    def test_every_statement_has_src_and_every_expr_a_type(self):
        prog = self.parse(self.HEADER + '''\
        #include <stdio.h>
        int g(struct Coordinate c) { return c.x; }
        void f(int n) {
          struct Coordinate c = {.x = n};
          for (int i = 0; i < n; i++) {
            if (i % 2 == 0) { c.y += i; } else if (i > 3) { c.z = g(c); } else { c.x--; }
          }
          while (n > 0) { n = n - 1; printf("%d\\n", (int)sizeof(c) + n); }
        }
        ''')
        count = 0
        for fn in prog.functions:
            for s in walk_stmts(fn.body):
                self.assertIsNotNone(s.src, s)
                self.assertTrue(s.src.text, s)
                for e in stmt_exprs(s):
                    for sub in walk_expr(e):
                        self.assertIsNotNone(sub.type, sub)
                        count += 1
        self.assertGreater(count, 30)


class Files(CTest):
    def test_includes_written_in_the_files(self):
        prog = self.parse('#include <stdio.h>\n#include "coord.h"\nint main(void) { return 0; }\n',
                          coord_h=COORD_H)
        self.assertEqual(prog.includes, ['<stdio.h>', '"coord.h"'])  # not coord.h's <stdbool.h>

    def test_merge(self):
        self.write('coord.h', COORD_H + 'static int twice(int v) { return 2 * v; }\n')
        a = self.write('coord.c', '''\
        #include "coord.h"
        struct Coordinate new_coord(int x, int y, int z) {
          struct Coordinate c = {x, y, twice(z)};
          return c;
        }
        ''')
        b = self.write('main.c', '''\
        #include <stdio.h>
        #include "coord.h"
        int main(void) {
          struct Coordinate c = new_coord(1, 2, 3);
          printf("%d\\n", c.z);
          return 0;
        }
        ''')
        prog = cfront.parse_files([a, b])
        self.assertEqual([s.tag for s in prog.structs], ['Coordinate'])
        self.assertEqual([f.name for f in prog.functions], ['twice', 'new_coord', 'main'])
        self.assertEqual(prog.includes, ['"coord.h"', '<stdio.h>'])
        self.assertEqual(prog.files, [a, b])
        self.assertEqual(prog.tests, [])
        self.assertEqual(prog.function('main').src.file, b)          # the path as given
        self.assertTrue(prog.function('twice').src.file.endswith('coord.h'))

    def test_problems_in_every_file(self):
        a = self.write('a.c', 'int counter = 0;\nint f(void) { return 1; }\n')
        b = self.write('b.c', 'struct S { int x; };\nvoid g(void) {\n  struct S *v;\n}\n')
        with self.assertRaises(ir.Unsupported) as cm:
            cfront.parse_files([a, b])
        # (a.c's global is fine now)
        self.assertEqual(cm.exception.problems, [(b, 3, cfront.POINTERS)])

    def test_clashes_between_files(self):
        a = self.write('a.c', 'struct S { int x; };\nint f(struct S s) { return s.x; }\n')
        b = self.write('b.c', 'struct S { double y; };\nint f(void) { return 2; }\n')
        with self.assertRaises(ir.Unsupported) as cm:
            cfront.parse_files([a, b])
        self.assertEqual(cm.exception.problems, [(b, 1, "two different structs are named 'S'"),
                                                 (b, 2, "two functions are named 'f'")])

    def test_missing_file(self):
        with self.assertRaises(ir.Unsupported) as cm:
            cfront.parse_files([os.path.join(self.dir, 'nope.c')])
        self.assertEqual(cm.exception.problems[0][2], 'file not found')


class MunitTests(CTest):
    TESTS = '''\
    #include "munit.h"

    int twice(int x) { return 2 * x; }

    munit_case(RUN, test_first, {
      int y = twice(2);
      assert_int(y, ==, 4, "two twos");
    });

    munit_case(SUBMIT, test_second, {
      munit_assert_double_equal(0.5 * 2, 1.0, "half of two");
      munit_assert_float_equal(1.5f, 1.5, 3, "close");
      munit_assert_string_equal("ab", "a" "b");
      munit_assert_string_not_equal("a", "b", "differ");
      munit_assert_true(twice(0) == 0);
    });

    int main() {
      MunitTest tests[] = {
          munit_test("/second", test_second),
          munit_test("/first", test_first),
          munit_null_test,
      };
      MunitSuite suite = munit_suite("t", tests);
      return munit_suite_main(&suite, NULL, 0, NULL);
    }
    '''

    def test_tags_and_order(self):
        prog = self.parse(self.TESTS, shim=True)
        self.assertEqual([(f.name, f.test) for f in prog.functions],
                         [('twice', None), ('test_first', 'RUN'), ('test_second', 'SUBMIT')])
        self.assertEqual(prog.tests, ['test_second', 'test_first'])
        self.assertIsNone(prog.function('main'))
        self.assertEqual(prog.includes, ['"munit.h"'])
        self.assertEqual([s.tag for s in prog.structs], [])  # MunitTest comes from the shim
        self.assertEqual(prog.typedefs, {})

    def test_lines_inside_munit_case(self):
        prog = self.parse(self.TESTS, shim=True)
        first = prog.function('test_first')
        self.assertEqual((first.src.line, first.src.text), (5, 'munit_case(RUN, test_first, {'))
        decl, check = first.body
        self.assertEqual((decl.src.line, decl.src.text), (6, 'int y = twice(2);'))
        self.assertEqual(check, ir.Assert(ir.Binary('==', var('y'), lit(4), type=INT), 'y == 4', 'two twos',
                                          src=ir.Src(check.src.file, 7, 'assert_int(y, ==, 4, "two twos");')))

    def test_asserts(self):
        near, near3, same, differ, true = self.parse(self.TESTS, shim=True).function('test_second').body
        self.assertEqual((near.kind, near.what, near.message), ('near', '0.5 * 2 == 1.0', 'half of two'))
        self.assertEqual(near.cond.op, '==')
        self.assertEqual(near.cond.left, ir.Binary('*', lit(0.5, DOUBLE), ir.Cast(DOUBLE, lit(2), implicit=True,
                                                                                    type=DOUBLE), type=DOUBLE))
        self.assertIsInstance(near.precision, int)
        self.assertEqual((near3.kind, near3.precision, near3.message), ('near', 3, 'close'))
        self.assertEqual(near3.cond.left, lit(1.5, ir.Prim('float')))  # float -> double: unwrapped
        self.assertEqual((same.kind, same.what, same.message), ('str', '"ab" == "a" "b"', ''))
        self.assertEqual(same.cond, ir.Binary('==', lit('ab', ir.Ptr(CHAR)), lit('ab', ir.Ptr(CHAR)), type=INT))
        self.assertEqual((differ.kind, differ.message), ('str_ne', 'differ'))
        self.assertEqual((true.kind, true.what), ('cond', 'twice(0) == 0'))
        self.assertEqual(true.cond.op, '!')

    def test_definition_order_without_main(self):
        prog = self.parse('#include "munit.h"\nmunit_case(SUBMIT, test_b, {});\nmunit_case(RUN, test_a, {});\n',
                          shim=True)
        self.assertEqual(prog.tests, ['test_b', 'test_a'])

    def test_only_the_shims_asserts_are_asserts(self):
        body = self.body('''\
        void light_assert(int ok, const char *what, const char *message) {}
        void f(void) { light_assert(1, "x", "y"); }
        ''')
        self.assertEqual(type(body[0]), ir.ExprStmt)

    def test_plain_main_is_kept(self):
        prog = self.parse('#include <stdio.h>\nint main() {\n  printf("hi\\n");\n}\n')
        self.assertEqual([f.name for f in prog.functions], ['main'])
        self.assertEqual(prog.tests, [])

    def test_clang_errors_are_problems_at_their_line(self):
        problems = self.problems('''\
        #include "munit.h"
        munit_case(RUN, test_x, {
          int y = 1;
          assert_int(z, ==, y);
        });
        ''', shim=True)
        self.assertEqual(problems, [('main.c', 4, "C error: use of undeclared identifier 'z'")])


class Problems(CTest):
    def test_several_problems_with_their_lines(self):
        problems = self.problems('''\
        struct P { int x; };
        int f(struct P *p) {
          int a[3];
          int y = p->x;
          switch (y) {
            default: break;
          }
          return y;
        }
        ''')
        # (the switch is fine now: it becomes an if / else chain)
        # (int a[3] is fine now: arrays of numbers are tables)
        self.assertEqual(problems, [('main.c', 2, cfront.POINTERS), ('main.c', 4, cfront.ARROW)])

    def test_more_problems(self):
        problems = self.problems('''\
        int g;
        enum Color { RED };
        union U { int i; float f; };
        int f(int x) {
          int *p = &x;
          int y = x > 1 ? 2 : 3;
          y = x++ + 1;
          while (1) { break; }
          for (;;) { continue; }
          struct { int q; } anon;
          return *p;
        }
        ''')
        self.assertEqual([(line, msg) for _, line, msg in problems], [
            (3, cfront.UNIONS),   # (line 1's global and line 2's enum are fine now)
            # (line 5's int *p = &x and line 11's *p are fine now: a pointer names x's table)
            # (line 6's ?: is fine now)
            (7, cfront.INC_IN_EXPR), (8, "break isn't supported yet"), (9, "continue isn't supported yet"),
            (10, 'define structs, enums and typedefs outside functions'),
            (10, 'a struct without a name: give it one (struct Name {...}) or a typedef')])

    def test_functions_and_declarations_light_cannot_take(self):
        problems = self.problems('''\
        #define SIZE sizeof(int)
        int sum(int n, ...) { return n; }
        int first(int) { return 0; }
        void f(char *s, char *t) {
          static int calls = 0;
          int n = SIZE;
          n;
          if (s == t) n = 1;
          n = (n = 2);
        }
        ''')
        self.assertEqual([(line, msg) for _, line, msg in problems], [
            (2, "functions that take '...' aren't supported"), (3, 'every parameter needs a name'),
            # (line 5's static local is fine now: a global only its function names)
            (6, "Light can't read this sizeof (is it written by a macro?)"),
            (7, 'this line works out a value and then drops it'),
            (8, "comparing pointers isn't supported yet (for strings, use strcmp)"),
            (9, cfront.ASSIGN_IN_EXPR)])

    def test_brace_elision_is_a_problem(self):
        problems = self.problems('''\
        struct A { int x; int y; };
        struct B { struct A a; int z; };
        void f(void) {
          struct B b = {1, 2, 3};
        }
        ''')
        self.assertEqual(problems, [('main.c', 4, "put the values for the struct field 'a' in braces of their own")])


class Literals(unittest.TestCase):
    def test_decode(self):
        d = cfront.decode_c_literal
        self.assertEqual(d('"a\\tb\\n"'), 'a\tb\n')
        self.assertEqual(d('"a" "b"'), 'ab')
        self.assertEqual(d('"\\x41\\101\\0"'), 'AA\0')
        self.assertEqual(d('"caf\\303\\251"'), 'café')
        self.assertEqual(d('"\\"q\\" \\\\"'), '"q" \\')
        self.assertEqual(d('u8"x"'), 'x')
        self.assertIsNone(d('L"wide"'))
        self.assertIsNone(d('"open'))
        self.assertEqual(d("'\\n'", "'"), '\n')

    def test_numbers(self):
        self.assertEqual([cfront.int_from_token(t) for t in ('10', '0x1F', '017', '0b101', '7ul', '0')],
                         [10, 31, 15, 5, 7, 0])
        self.assertEqual([cfront.float_from_token(t) for t in ('3.0', '1.5f', '.5', '1e3', '0x1p3f')],
                         [3.0, 1.5, 0.5, 1000.0, 8.0])

    def test_builtin_type_names(self):
        n = cfront.builtin_type_name
        self.assertEqual(n(['unsigned']), 'unsigned int')
        self.assertEqual(n(['long', 'int']), 'long')
        self.assertEqual(n(['unsigned', 'long', 'long', 'int']), 'unsigned long long')
        self.assertEqual(n(['signed', 'char']), 'signed char')
        self.assertEqual(n(['const', 'char']), 'char')
        self.assertEqual(n(['_Bool']), 'bool')
        self.assertEqual(n(['long', 'double']), 'long double')
        self.assertIsNone(n(['size_t']))
        self.assertIsNone(n([]))


@unittest.skipIf(cfront.ci is None, "clang's Python bindings (clang.cindex) aren't installed")
class RealLessons(unittest.TestCase):
    """Read-only smoke tests on the course (skipped where it isn't checked out)."""

    def lesson(self, *parts):
        path = os.path.join(LESSONS, *parts)
        if not os.path.exists(path):
            # a lesson folder may get a mark added to its name ('2 Initializers F'): the one
            # folder in the chapter with the same number is the lesson
            parent, name = os.path.split(path)
            num = name.split(' ', 1)[0]
            found = [d for d in (os.listdir(parent) if os.path.isdir(parent) else [])
                     if d.split(' ', 1)[0] == num]
            if len(found) == 1:
                path = os.path.join(parent, found[0])
        if not os.path.exists(path):
            self.skipTest('%s not found' % path)
        return path

    # only what the lessons give (names, parameters, boot.dev's tests), not how they're solved

    def test_functions_lesson(self):
        prog = cfront.parse_files([self.lesson('1 C Basics', '12 Functions', 'main.c')])
        names = [f.name for f in prog.functions]
        for name in ('max_sneklang_memory', 'init_sneklang', 'main'):
            self.assertIn(name, names)
        self.assertIn('<stdio.h>', prog.includes)
        self.assertTrue(any(isinstance(s, ir.Printf) for s in prog.function('init_sneklang').body))

    def test_for_loop_exercise(self):
        prog = cfront.parse_files([self.lesson('1 C Basics', '21 For Loop', 'exercise.c')])
        self.assertEqual(prog.function('print_numbers').params, [ir.Param('start', INT), ir.Param('end', INT)])

    def test_while_loop_exercise(self):
        prog = cfront.parse_files([self.lesson('1 C Basics', '22 While Loop', 'exercise.c')])
        self.assertIsNotNone(prog.function('print_numbers_reverse'))

    def test_structs_lesson(self):
        prog = cfront.lesson_program(self.lesson('2 Structs', '1 Structs'))
        sd = prog.struct('Coordinate')
        self.assertEqual((sd.size, [f.offset for f in sd.fields]), (12, [0, 4, 8]))
        self.assertEqual(prog.tests, ['test_new_coordinate1', 'test_new_coordinate2', 'test_new_coordinate3',
                                      'test_new_coordinate4'])
        self.assertEqual([prog.function(t).test for t in prog.tests], ['RUN', 'RUN', 'SUBMIT', 'SUBMIT'])
        self.assertIsNone(prog.function('main'))
        first = prog.function('test_new_coordinate1').body
        self.assertTrue(all(s.src.file.endswith('main.c') and s.src.line > 4 for s in first))
        self.assertTrue(any(isinstance(s, ir.Assert) for s in first))

    def test_unfinished_lessons_parse_or_fail_cleanly(self):
        # the user's own, unfinished code: only check that Light answers with a Program or with
        # ir.Unsupported, nothing about what's in them
        for name in ('2 Initializers', '3 Scaling Coordinate', '4 Typedef', '6 Struct Padding'):
            with self.subTest(lesson=name):
                try:
                    cfront.lesson_program(self.lesson('2 Structs', name))
                except ir.Unsupported as u:
                    self.assertTrue(u.problems)


if __name__ == '__main__':
    unittest.main()
