import os
import re
import shutil
import sys
import tempfile
import tomllib
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))
from light import cbuild, normalise, runpd  # noqa: E402

REPO = os.path.normpath(os.path.join(os.path.dirname(__file__), '..', '..'))
CORPUS = os.path.join(REPO, 'tests', 'corpus.toml')
# the course folder, on the machine that has it (the corpus doesn't store where it is)
COURSE = os.environ.get('LIGHT_COURSE', '')
HAVE_GCC = shutil.which('gcc') is not None


def write(folder, name, text):
    path = os.path.join(folder, name)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)
    return path


@unittest.skipUnless(HAVE_GCC, 'gcc not installed')
class Build(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='light-cbuild-')
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_tiny_program_m32(self):
        src = write(self.dir, 'tiny.c', '#include <stdio.h>\n'
                    'int main(void) {\n'
                    '  printf("hello from C\\n");\n'
                    '  printf("%f %d\\n", 0.2f, (int)sizeof(void *));\n'
                    '  printf("\\n");\n'
                    '  printf("no newline at the end");\n'
                    '  return 3;\n'
                    '}\n')
        exe = cbuild.build([src], [self.dir], os.path.join(self.dir, 'out'))
        self.assertTrue(os.path.isfile(exe))
        self.assertTrue(cbuild.is_32bit(exe))
        run = cbuild.run(exe, self.dir)
        self.assertEqual(run.stdout, ['hello from C', '0.200000 4', '', 'no newline at the end'])
        self.assertEqual(run.returncode, 3)
        self.assertFalse(run.timed_out)
        self.assertFalse(run.ok)
        self.assertTrue(os.path.isfile(os.path.join(self.dir, 'out', 'tiny.c.o')))

    def test_m64_and_sanitizer_settings(self):
        src = write(self.dir, 'env.c', '#include <stdio.h>\n#include <stdlib.h>\n'
                    'int main(void) {\n'
                    '  printf("%d %s\\n", (int)sizeof(void *), getenv("ASAN_OPTIONS"));\n'
                    '  printf("%s\\n", getenv("UBSAN_OPTIONS"));\n'
                    '  return 0;\n'
                    '}\n')
        exe32 = cbuild.build([src], [], os.path.join(self.dir, 'b32'))
        self.assertEqual(cbuild.run(exe32, self.dir).stdout,
                         ['4 detect_leaks=0:print_summary=1', 'print_stacktrace=1'])
        exe64 = cbuild.build([src], [], os.path.join(self.dir, 'b64'), m32=False)
        self.assertFalse(cbuild.is_32bit(exe64))
        run = cbuild.run(exe64, self.dir)
        self.assertEqual(run.stdout[0], '8 detect_leaks=1:print_summary=1')
        self.assertTrue(run.ok)

    def test_compiler_error(self):
        src = write(self.dir, 'broken.c', 'int main(void) { return 0 }\n')
        out = os.path.join(self.dir, 'out')
        with self.assertRaises(cbuild.BuildError) as cm:
            cbuild.build([src], [], out)
        self.assertIn(os.path.join(self.dir, 'broken.c'), cm.exception.output)
        # the first line names the first error, its file without the folder
        first = str(cm.exception).splitlines()[0]
        self.assertTrue(first.startswith('compiling broken.c failed: broken.c:1:'), first)
        self.assertIn('error:', first)
        with open(os.path.join(out, 'build.log'), encoding='utf-8') as f:
            self.assertIn('error', f.read())

    def test_linker_error(self):
        src = write(self.dir, 'lonely.c', 'int missing(void);\n'
                    'int main(void) { return missing(); }\n')
        with self.assertRaises(cbuild.BuildError) as cm:
            cbuild.build([src], [], os.path.join(self.dir, 'out'))
        self.assertIn('linking lesson failed', cm.exception.message)
        self.assertIn('missing', cm.exception.message)

    def test_timeout(self):
        src = write(self.dir, 'spin.c', '#include <stdio.h>\n'
                    'int main(void) { printf("spinning\\n"); fflush(stdout); for (;;) {} }\n')
        exe = cbuild.build([src], [], os.path.join(self.dir, 'out'))
        run = cbuild.run(exe, self.dir, timeout=1)
        self.assertTrue(run.timed_out)
        self.assertIsNone(run.returncode)
        self.assertEqual(run.stdout, ['spinning'])


SYNTHETIC_H = '''#pragma once
int twice(int n);
double half(int n);
const char *pick(int n);
'''

SYNTHETIC_C = '''#include "thermo.h"
int twice(int n) { return n * 2; }
double half(int n) { return n / 2.0; }
const char *pick(int n) { return n == 1 ? "warm" : "cold"; }
'''

# Defined in the order scale, words; main() runs them as words, scale.
SYNTHETIC_MAIN = '''#include <stdio.h>

#include "munit.h"
#include "thermo.h"

munit_case(RUN, test_scale, {
  int doubled = twice(21);
  float third = 1.0f / 3.0f;
  printf("doubled is %d\\n", doubled);
  assert_int(doubled, ==, 42, "twice 21 is 42");
  assert_int(doubled + 1, <, 40);
  munit_assert_double_equal(half(3), 1.5, "half of 3");
  munit_assert_double_equal(third, 1.0 / 3.0, "a float against a double");
  munit_assert_double_equal(1000000.0, 1000000.5, "within a millionth");
  munit_assert_double_equal(1.0, 1.00001);
});

munit_case(SUBMIT, test_words, {
  const char *word = pick(1);
  munit_assert_string_equal(word, "warm", "pick 1 is warm");
  munit_assert_string_equal(word, "cold");
  munit_assert_string_not_equal(word, "cold", "not cold");
  assert_true(word[0] == 'w');
});

int main(void) {
  MunitTest tests[] = {
      munit_test("/words", test_words),
      munit_test("/scale", test_scale),
      munit_null_test,
  };
  MunitSuite suite = munit_suite("synthetic", tests);
  return munit_suite_main(&suite, NULL, 0, NULL);
}
'''

SYNTHETIC_OUT = [
    'test: RUN test_words',
    'test: PASS word == "warm" (pick 1 is warm)',
    'test: FAIL word == "cold"',
    'test: PASS word != "cold" (not cold)',
    "test: PASS word[0] == 'w'",
    'test: RUN test_scale',
    'doubled is 42',
    'test: PASS doubled == 42 (twice 21 is 42)',
    'test: FAIL doubled + 1 < 40',
    'test: PASS half(3) == 1.5 (half of 3)',
    'test: PASS third == 1.0 / 3.0 (a float against a double)',
    'test: PASS 1000000.0 == 1000000.5 (within a millionth)',
    'test: FAIL 1.0 == 1.00001',
]


@unittest.skipUnless(HAVE_GCC, 'gcc not installed')
class LightMunit(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='light-munit-')
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.lesson = os.path.join(self.dir, 'lesson')
        os.mkdir(self.lesson)

    def test_synthetic_lesson(self):
        write(self.lesson, 'thermo.h', SYNTHETIC_H)
        write(self.lesson, 'thermo.c', SYNTHETIC_C)
        write(self.lesson, 'main.c', SYNTHETIC_MAIN)
        before = sorted(os.listdir(self.lesson))
        exe = cbuild.lesson_build(self.lesson, os.path.join(self.dir, 'out'))
        self.assertTrue(cbuild.is_32bit(exe))
        self.assertEqual(sorted(os.listdir(self.lesson)), before)  # nothing written there
        run = cbuild.run(exe, self.lesson)
        self.assertEqual(run.stdout, SYNTHETIC_OUT, run.stderr)
        self.assertEqual(run.returncode, 0)  # failed checks don't fail the run

    def test_lines_survive_a_sanitizer_stop(self):
        write(self.lesson, 'main.c', '#include <limits.h>\n#include <stdio.h>\n'
              'int main(void) {\n'
              '  volatile int big = INT_MAX;\n'
              '  printf("before\\n");\n'
              '  printf("%d\\n", big + 1);\n'
              '  return 0;\n'
              '}\n')
        run = cbuild.run(cbuild.lesson_build(self.lesson, os.path.join(self.dir, 'out')),
                         self.lesson)
        self.assertEqual(run.stdout, ['before'])
        self.assertNotEqual(run.returncode, 0)
        self.assertIn('runtime error', run.stderr)

    def test_refusals(self):
        with self.assertRaises(cbuild.BuildError):  # a quiz lesson: no C files
            cbuild.lesson_build(self.lesson, os.path.join(self.dir, 'out'))
        write(self.lesson, 'main.c', 'int main(void) { return 0; }\n')
        with self.assertRaises(ValueError):         # never build into the lesson folder
            cbuild.lesson_build(self.lesson, os.path.join(self.lesson, 'out'))
        self.assertEqual(os.listdir(self.lesson), ['main.c'])

    def test_sources_and_include_order(self):
        write(self.lesson, 'b.c', '')
        write(self.lesson, 'a.c', '')
        write(self.lesson, 'notes.h', '')
        self.assertEqual([p.name for p in cbuild.lesson_sources(self.lesson)], ['a.c', 'b.c'])
        flags = cbuild.common_flags([cbuild.SHIM, self.lesson])
        incs = [f for f in flags if f.startswith('-I')]
        self.assertEqual(incs, ['-I' + str(cbuild.SHIM), '-I' + os.path.realpath(self.lesson)])
        self.assertIn('-m32', flags)
        self.assertNotIn('-Wextra', flags)


class Normalise(unittest.TestCase):
    def same(self, c_lines, pd_lines):
        ok, diff = normalise.compare(normalise.normalise_c(c_lines),
                                     normalise.normalise_pd(pd_lines))
        self.assertTrue(ok, diff)

    def differ(self, c_lines, pd_lines):
        ok, diff = normalise.compare(normalise.normalise_c(c_lines),
                                     normalise.normalise_pd(pd_lines))
        self.assertFalse(ok)
        return diff

    def test_floats(self):
        self.same(['Throttle speed: 0.200000'], ['Throttle speed: 0.2'])
        self.same(['pi: 3.141592'], ['pi: 3.14159'])
        self.same(['1725.000000 11.0 2194'], ['1725 11 2194'])
        self.assertEqual(normalise.normalise_c(['0.200000']), ['0.2'])

    def test_big_numbers(self):
        self.same(['1234567'], ['1.23457e+06'])
        self.same(['16777217'], ['1.67772e+07'])  # past 2^24 a float can't tell them apart
        self.assertEqual(normalise.normalise_c(['1234567']), ['1.23457e+06'])

    def test_integers_match_exactly(self):
        self.same(['Max memory: 2048'], ['Max memory: 2048'])
        self.differ(['x is 7'], ['x is 8'])
        self.differ(['42'], ['42.5'])
        self.differ(['999999'], ['1e+06'])

    def test_numbers_inside_words(self):
        self.same(['reverse(start=5, end=1):'], ['reverse(start=5\\, end=1):'])
        self.same(['x=0.200000, done.'], ['x=0.2\\, done.'])
        self.assertEqual(normalise.normalise_c(['test_snek_1 v1.2.3 x2 0x1F']),
                         ['test_snek_1 v1.2.3 x2 0x1F'])
        self.assertEqual(normalise.normalise_c(['1.2.3 007 -0.000000 sum: 2.500000.']),
                         ['1.2.3 7 -0 sum: 2.5.'])

    def test_escapes(self):
        self.same(['Hey TJ, when is it done?'], ['Hey TJ\\, when is it done?'])
        self.same(['a;b $1 c\\d e f'], ['a\\;b \\$1 c\\\\d e\\ f'])
        self.assertEqual(normalise.unescape('a\\,b\\;c\\$1\\\\d\\ e\\n'), 'a,b;c$1\\d e\\n')

    def test_bang_is_an_empty_line(self):
        self.same(['first', '', 'second'], ['first', 'bang', 'second'])
        self.assertEqual(normalise.normalise_pd(['bang']), [''])

    def test_spaces(self):
        self.same(['sizeof(char)   = 1', '  padded\tout  '], ['sizeof(char) = 1', 'padded out'])

    def test_test_lines_interleaved(self):
        pd = runpd.parse_output('stdout: hello\n'
                                'test: RUN test_a\n'
                                'stdout: 0.2\n'
                                'test: PASS x == 1 (should be 1.0)\n'
                                'test: FAIL y == 2 (error: y is wrong)\n'
                                'stdout: bang\n'
                                'exit: 0\n')
        self.assertEqual(pd.lines, ['hello', 'test: RUN test_a', '0.2',
                                    'test: PASS x == 1 (should be 1.0)',
                                    'test: FAIL y == 2 (error: y is wrong)', 'bang'])
        self.assertEqual(pd.stdout, ['hello', '0.2', 'bang'])  # unchanged
        self.assertEqual(pd.errors, [])                        # a test line isn't Pd's error
        self.assertEqual(pd.exit_code, 0)
        c = ['hello', 'test: RUN test_a', '0.200000', 'test: PASS x == 1.0 (should be 1.0)',
             'test: FAIL y == 2 (error: y is wrong)', '']
        self.same(c, pd)
        self.assertEqual(normalise.normalise_pd(pd)[3], 'test: PASS x == 1 (should be 1)')
        # the same lines in another order are a difference, and the diff shows it
        diff = self.differ(['test: RUN test_a', 'hello'], ['hello', 'test: RUN test_a'])
        self.assertIn('--- c', diff)
        self.assertIn('+++ pd', diff)

    def test_test_prefix_kept(self):
        self.assertEqual(normalise.normalise_c(['test: RUN  test_x', 'test:', 'tested: 3.000000']),
                         ['test: RUN test_x', 'test:', 'tested: 3'])
        self.assertEqual(normalise.normalise_pd(['test: bang']), ['test: bang'])

    def test_compare(self):
        self.assertEqual(normalise.compare(['a', ''], ['a', '']), (True, ''))
        ok, diff = normalise.compare(['a', 'b'], ['a', 'c'])
        self.assertFalse(ok)
        self.assertIn('-b', diff.splitlines())
        self.assertIn('+c', diff.splitlines())

    def test_run_objects(self):
        crun = cbuild.CRun(stdout=['0.500000'], returncode=0)
        pdrun = runpd.PdRun(stdout=['0.5'])  # a PdRun without .lines falls back to .stdout
        self.assertEqual(normalise.normalise_c(crun), normalise.normalise_pd(pdrun))


SMALL_PATCH = '''#N canvas 0 50 450 300 12;
#X obj 20 20 loadbang;
#X obj 20 50 t b b b b b;
#X obj 20 300 print stdout;
#X obj 200 300 print test;
#X msg 220 100 Throttle speed: 0.2;
#X msg 180 130 RUN test_a;
#X msg 140 160 big 1234567 a\\,b;
#X msg 100 190 bang;
#X msg 60 220 PASS x == 1 (should be 1);
#X connect 0 0 1 0;
#X connect 1 4 4 0;
#X connect 1 3 5 0;
#X connect 1 2 6 0;
#X connect 1 1 7 0;
#X connect 1 0 8 0;
#X connect 4 0 2 0;
#X connect 5 0 3 0;
#X connect 6 0 2 0;
#X connect 7 0 2 0;
#X connect 8 0 3 0;
'''


@unittest.skipUnless(runpd.find_pd(), "vanilla Pd ('pd') not installed")
class NormaliseRealPd(unittest.TestCase):
    def test_pd_output_matches_c_output(self):
        with tempfile.TemporaryDirectory() as d:
            path = write(d, 'main.pd', SMALL_PATCH)
            run = runpd.run_patch(path, timeout=10)
        self.assertTrue(run.ok, run.raw)
        self.assertEqual(run.lines, ['Throttle speed: 0.2', 'test: RUN test_a',
                                     'big 1.23457e+06 a\\,b', 'bang',
                                     'test: PASS x == 1 (should be 1)'])
        c = ['Throttle speed: 0.200000', 'test: RUN test_a', 'big 1234567 a,b', '',
             'test: PASS x == 1.0 (should be 1)']
        ok, diff = normalise.compare(normalise.normalise_c(c), normalise.normalise_pd(run))
        self.assertTrue(ok, diff)


def load_corpus():
    with open(CORPUS, 'rb') as f:
        return tomllib.load(f)


class Corpus(unittest.TestCase):
    MODES = {'main', 'munit', 'skip'}
    KEYS = {'dir', 'mode', 'needs', 'reason', 'note'}

    def test_parses_and_is_well_formed(self):
        data = load_corpus()
        features = data['features']
        lessons = data['lesson']
        self.assertGreater(len(lessons), 20)
        dirs = [e['dir'] for e in lessons]
        self.assertEqual(len(dirs), len(set(dirs)), 'a folder is listed twice')
        for e in lessons:
            where = e.get('dir', e)
            self.assertLessEqual(set(e), self.KEYS, where)
            self.assertIn(e['mode'], self.MODES, where)
            self.assertIn(e['dir'].split('/')[0], data['chapters'], where)
            self.assertIsInstance(e['needs'], list, where)
            self.assertLessEqual(set(e['needs']), set(features), where)
            self.assertEqual(len(e['needs']), len(set(e['needs'])), where)
            if e['mode'] == 'skip':
                self.assertTrue(e.get('reason', '').strip(), where)
                self.assertNotIn('\n', e['reason'], where)
                self.assertEqual(e['needs'], [], where)
            else:
                self.assertNotIn('reason', e, where)
                self.assertTrue(e['needs'], where)
            if e['mode'] == 'munit':
                self.assertTrue(any(n.startswith('assert_') for n in e['needs']), where)

    def test_every_listed_folder_exists(self):
        data = load_corpus()
        course = COURSE
        if not course or not os.path.isdir(course):
            self.skipTest('set LIGHT_COURSE to the course folder to run this')
        for e in data['lesson']:
            self.assertTrue(os.path.isdir(os.path.join(course, e['dir'])), e['dir'])

    def test_lists_every_lesson_folder(self):
        data = load_corpus()
        course = COURSE
        if not course or not os.path.isdir(course):
            self.skipTest('set LIGHT_COURSE to the course folder to run this')
        on_disk = {'%s/%s' % (ch, d) for ch in data['chapters']
                   for d in os.listdir(os.path.join(course, ch))
                   if os.path.isdir(os.path.join(course, ch, d))}
        self.assertEqual({e['dir'] for e in data['lesson']}, on_disk)

    def test_modes_match_the_folders(self):
        data = load_corpus()
        course = COURSE
        if not course or not os.path.isdir(course):
            self.skipTest('set LIGHT_COURSE to the course folder to run this')
        for e in data['lesson']:
            folder = os.path.join(course, e['dir'])
            texts = []
            for p in cbuild.lesson_sources(folder):
                with open(p, encoding='utf-8', errors='replace') as f:
                    texts.append(f.read())
            uses_munit = any(re.search(r'#include\s+"munit\.h"', t) for t in texts)
            has_main = any(re.search(r'\bmain\s*\(', t) for t in texts)
            if e['mode'] == 'skip':
                self.assertEqual(texts, [], e['dir'])
            else:
                self.assertTrue(has_main, e['dir'])
                self.assertEqual(uses_munit, e['mode'] == 'munit', e['dir'])


if __name__ == '__main__':
    unittest.main()
