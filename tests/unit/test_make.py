"""light --main: a file with only functions runs from its folder's main.c, keeping only the
tests that reach that file's functions; the native run keeps the same tests."""

import os
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))
from light import cfront, make, runpd, settings  # noqa: E402

FILES = {
    'shapes.h': '''
        #pragma once
        int twice(int x);
        int square(int x);
    ''',
    'twice.c': '''
        #include "shapes.h"
        int twice(int x) { return x * 2; }
    ''',
    'square.c': '''
        #include "shapes.h"
        int square(int x) { return x * x; }
    ''',
    'main.c': '''
        #include "munit.h"
        #include "shapes.h"
        munit_case(RUN, test_twice, { assert_int(twice(3), ==, 6, "twice"); });
        munit_case(RUN, test_square, { assert_int(square(3), ==, 9, "square"); });
        munit_case(SUBMIT, test_both, { assert_int(square(twice(1)), ==, 4, "both"); });
        int main() {
          MunitTest tests[] = {
              munit_test("/twice", test_twice),
              munit_test("/square", test_square),
              munit_test("/both", test_both),
              munit_null_test,
          };
          MunitSuite suite = munit_suite("shapes", tests);
          return munit_suite_main(&suite, NULL, 0, NULL);
        }
    ''',
}


def load(*sets):
    with tempfile.TemporaryDirectory() as home:
        return settings.load(None, list(sets), home=home)[0]


def have_clang():
    try:
        cfront.clang_args()
        import clang.cindex  # noqa: F401
        return True
    except Exception:
        return False


@unittest.skipUnless(have_clang(), "needs clang's Python bindings")
class DriverMain(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix='light-main-'))
        for name, text in FILES.items():
            (self.dir / name).write_text(textwrap.dedent(text))

    def test_examples_by_default(self):
        sel = make.select([self.dir / 'square.c'], load())
        self.assertEqual(sel.files, [(self.dir / 'square.c').resolve()])
        self.assertIsNone(sel.keep)

    def test_main_keeps_the_tests_that_reach_the_file(self):
        sel = make.select([self.dir / 'square.c'], load('driver=main'))
        self.assertEqual(sel.keep, ['test_square', 'test_both'])
        self.assertEqual(sel.prog.tests, ['test_square', 'test_both'])
        self.assertIn((self.dir / 'main.c').resolve(), sel.files)

    @unittest.skipUnless(runpd.find_pd(), 'needs vanilla Pd')
    def test_main_patch_agrees_with_the_c(self):
        st = load('driver=main')
        out = self.dir / 'out'
        made = make.build([self.dir / 'twice.c'], st, out_dir=out, force=True)
        # twice.c defines twice(), which gets its own twice.pd: the main patch steps aside
        self.assertEqual(made.name, 'twice-main')
        self.assertEqual(made.kind, 'tests')
        made = make.check([self.dir / 'twice.c'], st, made)
        self.assertTrue(made.agree, made.diff)
        self.assertEqual([x for x in made.pd_lines if x.startswith('test: RUN')],
                         ['test: RUN test_twice', 'test: RUN test_both'])


PROGRAMS = Path(__file__).resolve().parent.parent / 'programs'


@unittest.skipUnless(have_clang() and runpd.find_pd(), "needs clang's Python bindings and vanilla Pd")
class Names(unittest.TestCase):
    """Names Pd would read as something else."""

    def test_a_function_named_like_a_pd_object_gets_its_own_file_name(self):
        out = Path(tempfile.mkdtemp(prefix='light-names-'))
        made = make.build([PROGRAMS / 'pd_names.c'], load(), out_dir=out, force=True)
        for name in ('fn.max.pd', 'fn.swap.pd'):
            self.assertIn(name, made.written)
        self.assertNotIn('max.pd', made.written)
        self.assertNotIn('swap.pd', made.written)

    def test_file_statics_with_one_name_stay_apart(self):
        d = Path(tempfile.mkdtemp(prefix='light-statics-'))
        (d / 'a.c').write_text('static int count = 1;\nint bump_a(void) { count += 1; return count; }\n')
        (d / 'b.c').write_text('static int count = 100;\nint bump_b(void) { count += 10; return count; }\n')
        (d / 'main.c').write_text('#include <stdio.h>\nint bump_a(void);\nint bump_b(void);\n'
                                  'int main(void) {\n  bump_a();\n  bump_b();\n'
                                  '  printf("%d %d\\n", bump_a(), bump_b());\n  return 0;\n}\n')
        st = load()
        made = make.build([d], st, out_dir=d / 'light', force=True)
        made = make.check([d], st, made)
        if made.agree is None:
            self.skipTest('\n'.join(made.notes))
        self.assertTrue(made.agree, made.diff)
        self.assertEqual(made.c_lines, ['3 120'])

    def test_a_patch_of_functions_sets_its_globals_when_it_opens(self):
        d = Path(tempfile.mkdtemp(prefix='light-libglobal-'))
        (d / 'lib.c').write_text('int scale = 3;\nint times(int x) { return x * scale; }\n')
        made = make.build([d / 'lib.c'], load(), out_dir=d / 'light', force=True)
        text = (d / 'light' / 'lib.pd').read_text()
        self.assertIn('loadbang', text)
        self.assertIn('light-scale', text)


class Programs(unittest.TestCase):
    """Light's own example programs (tests/programs/*.c): each style's patch prints what the C prints."""

    def test_every_program_in_every_style(self):
        for prog in sorted(list(PROGRAMS.glob('*.c')) + list(PROGRAMS.glob('*.cpp'))):
            for vocab, flat in (('c', False), ('vanilla', False), ('else', False), ('c', True)):
                if vocab == 'else' and not runpd.else_build():
                    continue
                with self.subTest(program=prog.name, style=vocab, flat=flat):
                    st = load('vocabulary=' + vocab, *(settings.FLAT if flat else ()))
                    out = Path(tempfile.mkdtemp(prefix='light-prog-'))
                    made = make.build([prog], st, out_dir=out, force=True)
                    made = make.check([prog], st, made)
                    self.assertTrue(made.agree, '\n'.join(made.notes) + made.diff)


if __name__ == '__main__':
    unittest.main()
