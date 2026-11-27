import contextlib
import glob
import importlib.util
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), '..', '..'))
sys.path.insert(0, ROOT)
from light import compat, heavy_compat, pdfile  # noqa: E402
from light.__main__ import main as light_main  # noqa: E402


def _load_generator():
    path = os.path.join(ROOT, 'tools', 'gen_heavy_compat.py')
    spec = importlib.util.spec_from_file_location('gen_heavy_compat', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


GEN = _load_generator()
HEADERS = GEN.DEFAULT_F.is_file() and GEN.DEFAULT_P.is_file()

# the brief's lists of what the c.* boxes may and may not use
LIGHT_USES = '''t trigger f float i int + - * / % div mod max min abs expr until sel select moses
    spigot route pack unpack print table tabread tabwrite inlet outlet loadbang change swap
    bang b symbol == != < > <= >= && || & | << >> clip wrap sqrt pow log exp delay del
    metro'''.split()
LIGHT_AVOIDS = 'array value v makefilename list text struct pointer get set append'.split()


class Snapshot(unittest.TestCase):
    def test_verified_facts(self):
        self.assertIn('list', heavy_compat.F_ONLY)
        self.assertIn('array', heavy_compat.P_ONLY)
        self.assertFalse(heavy_compat.F_ONLY & heavy_compat.ALLOWED)
        self.assertFalse(heavy_compat.P_ONLY & heavy_compat.ALLOWED)
        self.assertFalse(heavy_compat.F_ONLY & heavy_compat.P_ONLY)

    def test_light_vocabulary_fits(self):
        self.assertEqual([n for n in LIGHT_USES if n not in heavy_compat.ALLOWED], [])
        self.assertEqual([n for n in LIGHT_AVOIDS if n in heavy_compat.ALLOWED], [])

    @unittest.skipUnless(HEADERS, 'both CompatibleObjects.h headers are needed')
    def test_matches_live_headers(self):
        f, _ = GEN.header_names(GEN.DEFAULT_F)
        p, _ = GEN.header_names(GEN.DEFAULT_P)
        self.assertEqual(heavy_compat.ALLOWED, f & p)
        self.assertEqual(heavy_compat.F_ONLY, f - p)
        self.assertEqual(heavy_compat.P_ONLY, p - f)

    @unittest.skipUnless(HEADERS, 'both CompatibleObjects.h headers are needed')
    def test_file_is_exactly_what_the_generator_writes(self):
        f, _ = GEN.header_names(GEN.DEFAULT_F)
        p, _ = GEN.header_names(GEN.DEFAULT_P)
        text = GEN.render(f, p, GEN.DEFAULT_F.resolve(), GEN.DEFAULT_P.resolve())
        with open(heavy_compat.__file__, encoding='utf-8') as fh:
            self.assertEqual(fh.read(), text, 'run python3 tools/gen_heavy_compat.py')


class HeaderParser(unittest.TestCase):
    HEADER = '''/* "not_this", */
class HeavyCompatibleObjects {
    static inline StackArray<SmallString, 4> const one = {
        "a",
        "b", // ignored
        // "c",
        "d//e"
    };
    static inline StringArray const two = { "f", /* "g", */ "h" };
    static inline StringArray const unused = { "u" };
    static inline int const numbers[] = { 1, 2 };
    static HeapArray<SmallString> init()
    {
        HeapArray<SmallString> all;
        all.add_array(one);
        all.addArray(two);
        return all;
    }
public:
    static bool isCompatible(SmallString const& type) { return all.contains(type.upToFirstOccurrenceOf(" ")); }
};
'''

    def test_arrays_comments_and_sizes(self):
        h = GEN.parse_header(self.HEADER)
        self.assertEqual(h.arrays, {'one': ['a', 'b', 'd//e'], 'two': ['f', 'h'], 'unused': ['u']})
        self.assertEqual(h.added, ['one', 'two'])
        self.assertEqual(h.sizes, {'one': 4})

    def test_only_added_arrays_count(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'CompatibleObjects.h')
            with open(path, 'w') as fh:
                fh.write(self.HEADER)
            names, notes = GEN.header_names(path)
        self.assertEqual(names, {'a', 'b', 'd//e', 'f', 'h'})
        self.assertTrue(any('unused' in n for n in notes), notes)
        self.assertTrue(any('declared with 4 slots but lists 3' in n for n in notes), notes)

    def test_rejects_arrays_it_does_not_understand(self):
        with self.assertRaises(ValueError):
            GEN.parse_header('static inline StringArray const x = { "a", SOME_MACRO };')

    def test_render_is_sorted_one_per_line(self):
        text = GEN.render({'b', 'a', 'list'}, {'a', 'b', 'array'}, 'F.h', 'P.h')
        self.assertIn("ALLOWED = frozenset({\n    'a',\n    'b',\n})\n", text)
        space = {}
        exec(text, space)
        self.assertEqual(space['F_ONLY'], {'list'})
        self.assertEqual(space['P_ONLY'], {'array'})


class Check(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        # keep whatever is in the repo's abstractions folder out of these tests
        patcher = mock.patch.object(compat, 'ABSTRACTIONS', Path(self.dir, 'no-such-folder'))
        patcher.start()
        self.addCleanup(patcher.stop)

    def write(self, name, canvas_or_text):
        path = os.path.join(self.dir, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if isinstance(canvas_or_text, str):
            with open(path, 'w', encoding='utf-8') as fh:
                fh.write(canvas_or_text)
        else:
            pdfile.write(path, canvas_or_text)
        return path

    @staticmethod
    def canvas(*objects):
        c = pdfile.Canvas()
        for i, text in enumerate(objects):
            c.obj(20, 20 + 40 * i, text)
        return c

    def test_only_allowed_objects_pass(self):
        inner2 = pdfile.Canvas(header=pdfile.subpatch_header('deeper'))
        for i, t in enumerate(['inlet', 'until', 'spigot', 'moses 3', 'route 1 2', 'pack f f',
                               'unpack f f', 'change', 'swap', 'clip 0 9', 'wrap', 'outlet']):
            inner2.obj(10, 10 + 30 * i, t)
        inner = pdfile.Canvas(header=pdfile.subpatch_header('loop'))
        for i, t in enumerate(['inlet', 'table $0-t 8', 'tabread $0-t', 'tabwrite $0-t',
                               '== 0', '>= 2', '&& 1', '<< 1', 'div 2', 'mod 3', '% 4', 'outlet']):
            inner.obj(10, 10 + 30 * i, t)
        inner.subpatch(200, 10, 'deeper', inner2)
        c = self.canvas('loadbang', 't b b', 'f 0', 'i', '+ 1', '- 1', '* 2', '/ 2', '/~ 2', '7',
                        'sel 0', 'select 1 2',
                        'expr $f1*2', 'print stdout', 'symbol', 'b', 'del 10', 'metro 100',
                        'max 1', 'sqrt', 'pow 2', 'abs', 'declare -path .', 'pd empty')
        c.msg(300, 20, 'x is $1, done')
        c.comment(300, 60, 'int x = 3;')
        c.add('floatatom', 300, 100, '5 0 0 0 - - - 0')
        c.add('symbolatom', 300, 140, '10 0 0 0 - - - 0')
        c.subpatch(300, 180, 'loop', inner)
        self.assertEqual(compat.check_patch(self.write('main.pd', c)), [])

    def test_array_define_in_a_subpatch(self):
        inner = pdfile.Canvas(header=pdfile.subpatch_header('new_point'))
        for i, t in enumerate(['inlet', 't b b', 'f', 'array define x', 'outlet']):
            inner.obj(10, 10 + 30 * i, t)
        c = self.canvas('loadbang')
        c.subpatch(20, 60, 'new_point', inner)
        self.assertEqual(compat.check_patch(self.write('main.pd', c)),
                         ['main.pd > pd new_point > box 3 [array define x]: not Heavy-compatible'])

    def test_unknown_and_one_build_only_names(self):
        path = self.write('main.pd', self.canvas('loadbang', 'no_such_thing', 'list append', 'value x'))
        self.assertEqual(compat.check_patch(path), [
            'main.pd > box 1 [no_such_thing]: not found',
            'main.pd > box 2 [list append]: not Heavy-compatible',
            'main.pd > box 3 [value x]: not found',
        ])

    def test_abstraction_in_the_patch_folder_is_checked_inside(self):
        main = self.write('main.pd', self.canvas('loadbang', 'myabs 3'))
        self.write('myabs.pd', self.canvas('inlet', 'helper', 'outlet'))
        self.write('helper.pd', self.canvas('inlet', '+ 1', 'outlet'))
        self.assertEqual(compat.check_patch(main), [])
        self.write('helper.pd', self.canvas('inlet', 'array define y', 'outlet'))
        self.assertEqual(compat.check_patch(main), [
            'main.pd > box 1 [myabs 3] > myabs.pd > box 1 [helper] > helper.pd > box 1 '
            '[array define y]: not Heavy-compatible'])

    def test_numbers_and_names_made_from_arguments(self):
        # filt.pd names its inner object after its first argument, the way heavylib's
        # [hv.filter~ lowpass] uses [hv.filters/$1]; Pd makes a [float] of [$3], [-1] and [7]
        # (checked against Pd 0.56: [filt lowpass 3 42] prints 42 and 15 with no errors)
        self.write('filt.pd', self.canvas('inlet', 'filters/$1 $2', '$3', '-1', 'outlet'))
        self.write('filters/lowpass.pd', self.canvas('inlet', '* $1', 'outlet'))
        self.write('filters/leaky.pd', self.canvas('inlet', 'value $1', 'outlet'))
        self.write('op.pd', self.canvas('inlet', '$1 $2', 'outlet'))
        main = self.write('main.pd', self.canvas('filt lowpass 3 42', 'filt leaky 2', 'op + 1',
                                                 'op list 1', '7'))
        self.assertEqual(compat.check_patch(main), [
            'main.pd > box 1 [filt leaky 2] > filt.pd > box 1 [filters/$1 $2] > leaky.pd > '
            'box 1 [value $1]: not found',
            'main.pd > box 3 [op list 1] > op.pd > box 1 [$1 $2]: not Heavy-compatible (made as [list])',
        ])
        # opened on its own, as Pd would: $1 has no value, so there is no filters/$1.pd
        self.assertEqual(compat.check_patch(os.path.join(self.dir, 'filt.pd')),
                         ['filt.pd > box 1 [filters/$1 $2]: not found'])
        self.assertEqual(compat.check_patch(os.path.join(self.dir, 'op.pd')), [])  # [0 0]: a float

    def test_arguments_passed_through_a_middle_abstraction(self):
        self.write('mid.pd', self.canvas('inlet', 'leaf $1', 'outlet'))
        self.write('leaf.pd', self.canvas('inlet', '$1 1', 'outlet'))
        main = self.write('main.pd', self.canvas('mid +', 'mid list', 'mid -'))
        self.assertEqual(compat.check_patch(main), [
            'main.pd > box 1 [mid list] > mid.pd > box 1 [leaf $1] > leaf.pd > box 1 [$1 1]: '
            'not Heavy-compatible (made as [list])'])

    def test_files_whose_names_ignore_arguments_are_walked_once(self):
        self.write('mid.pd', self.canvas('inlet', 'f $1', 'leaf $1 $2', 'outlet'))
        self.write('leaf.pd', self.canvas('inlet', '+ $1', 'sel $2', 'outlet'))
        main = self.write('main.pd', self.canvas(*['mid %d %d' % (i, i * 2) for i in range(50)]))
        walked = []
        real_canvas = compat._Checker.canvas

        def counting_canvas(checker, canvas, where, *rest):
            walked.append(where)
            return real_canvas(checker, canvas, where, *rest)

        with mock.patch.object(compat._Checker, 'canvas', counting_canvas):
            self.assertEqual(compat.check_patch(main), [])
        self.assertEqual(sorted(walked), ['leaf.pd', 'main.pd', 'mid.pd'])

    def test_each_file_is_read_once(self):
        main = self.write('main.pd', self.canvas(*['myabs'] * 5))
        self.write('myabs.pd', self.canvas('inlet', 'v x'))
        reads = []
        real_read = pdfile.read

        def counting_read(path):
            reads.append(os.path.basename(path))
            return real_read(path)

        with mock.patch.object(compat.pdfile, 'read', counting_read):
            problems = compat.check_patch(main)
        self.assertEqual(sorted(reads), ['main.pd', 'myabs.pd'])
        self.assertEqual(len(problems), 5)  # once for each box that uses it
        self.assertEqual(problems[4], 'main.pd > box 4 [myabs] > myabs.pd > box 1 [v x]: not found')

    def test_search_folders(self):
        lib = os.path.join(self.dir, 'lib')
        self.write('lib/far.pd', self.canvas('inlet'))
        main = self.write('main.pd', self.canvas('far'))
        self.assertEqual(compat.check_patch(main), ['main.pd > box 0 [far]: not found'])
        self.assertEqual(compat.check_patch(main, paths=[lib]), [])
        self.assertEqual(compat.check_patch(main, paths=lib), [])  # one folder as a string
        with mock.patch.object(compat, 'ABSTRACTIONS', Path(lib)):  # Light's own folder
            self.assertEqual(compat.check_patch(main), [])
        # a name that is a relative path
        self.assertEqual(compat.check_patch(self.write('main2.pd', self.canvas('lib/far'))), [])

    def test_declare_path(self):
        self.write('sub/helper.pd', self.canvas('inlet'))
        c = self.canvas('declare -path sub', 'helper')
        c.preamble.append(pdfile.Record(['#X', 'declare', '-path', 'sub']))  # as Pd saves it
        self.assertEqual(compat.check_patch(self.write('saved.pd', c)), [])
        # the box without the record: Pd can't find helper while loading, so neither do we
        c = self.canvas('declare -path sub', 'helper')
        self.assertEqual(compat.check_patch(self.write('boxonly.pd', c)),
                         ['boxonly.pd > box 1 [helper]: not found'])

    def test_abstraction_that_contains_itself(self):
        self.write('pong.pd', self.canvas('ping'))
        ping = self.write('ping.pd', self.canvas('pong'))
        self.assertEqual(compat.check_patch(ping), [
            'ping.pd > box 0 [pong] > pong.pd > box 0 [ping]: '
            'the abstraction contains itself (ping.pd > pong.pd > ping.pd)'])
        me = self.write('me.pd', self.canvas('inlet', 'me'))
        self.assertEqual(compat.check_patch(me),
                         ['me.pd > box 1 [me]: the abstraction contains itself (me.pd > me.pd)'])

    def test_atoms_graphs_and_other_records(self):
        text = ('#N canvas 0 50 450 300 12;\n'
                '#X floatatom 20 20 5 0 0 0 - - - 0;\n'
                '#X symbolatom 20 50 10 0 0 0 - - - 0;\n'
                '#X listbox 20 80 20 0 0 0 - - - 0;\n'
                '#N canvas 0 50 450 250 (subpatch) 0;\n'
                '#X array arr 10 float 2;\n'
                '#X coords 0 1 10 -1 200 140 1 0 0;\n'
                '#X restore 20 110 graph;\n'
                '#X obj 20 260 tabread arr;\n'
                '#X array loose 4 float 0;\n'
                '#N canvas 0 50 450 300 @hv_obj 0;\n'
                '#X obj 10 10 whatever_heavy_knows;\n'
                '#X restore 20 300 pd @hv_obj whatever;\n')
        self.assertEqual(compat.check_patch(self.write('main.pd', text)), [
            'main.pd > box 2 [listbox]: not Heavy-compatible',
            'main.pd > box 5 [array loose 4 float 0]: not Heavy-compatible',
        ])

    def test_box_kinds_are_not_objects(self):
        c = self.canvas('msg hi', 'comment', 'graph', 'floatbox', '', 'else/knob', 'else/nope')
        self.assertEqual(compat.check_patch(self.write('main.pd', c)), [
            'main.pd > box 0 [msg hi]: not found',
            'main.pd > box 1 [comment]: not found',
            'main.pd > box 2 [graph]: not found',
            'main.pd > box 3 [floatbox]: not found',
            'main.pd > box 4 []: empty object box',
            'main.pd > box 6 [else/nope]: not found',
        ])

    def test_unreadable_files(self):
        problems = compat.check_patch(os.path.join(self.dir, 'nope.pd'))
        self.assertEqual(len(problems), 1)
        self.assertTrue(problems[0].startswith('nope.pd: cannot read it ('), problems)
        self.write('broken.pd', '#N canvas 0 50 450 300 12;\n#X obj 10 10 inlet\n')
        problems = compat.check_patch(self.write('main.pd', self.canvas('broken')))
        self.assertEqual(len(problems), 1)
        self.assertTrue(problems[0].startswith('main.pd > box 0 [broken] > broken.pd: cannot read it ('),
                        problems)

    def test_cli(self):
        good = self.write('good.pd', self.canvas('loadbang', 'print stdout'))
        bad = self.write('bad.pd', self.canvas('value x'))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(light_main(['check', good]), 0)
            self.assertEqual(light_main(['check', good, bad]), 1)
        self.assertEqual(out.getvalue(), '%s: bad.pd > box 0 [value x]: not found\n' % bad)


ABSTRACTION_FILES = sorted(glob.glob(os.path.join(ROOT, 'abstractions', '*.pd')))


@unittest.skipUnless(ABSTRACTION_FILES, 'no abstractions/*.pd yet')
class RepoAbstractions(unittest.TestCase):
    def test_every_abstraction_is_heavy_safe(self):
        for path in ABSTRACTION_FILES:
            with self.subTest(os.path.basename(path)):
                self.assertEqual(compat.check_patch(path), [])


if __name__ == '__main__':
    unittest.main()
