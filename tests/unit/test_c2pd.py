"""C -> Pd on hand-built IR (Light's own example programs, not lesson answers):
the layout rules hold, and the patches run in vanilla Pd with the right output."""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))
from light import c2pd, ir, passes, pdfile, pdgeom, runpd, settings  # noqa: E402

I, V0 = ir.Prim('int'), ir.Prim('void')
P = ir.StructT('Point')


def src(n, text):
    return ir.Src('example.c', n, text)


def var(n, t=I):
    return ir.Var(n, type=t)


def lit(v):
    return ir.Lit(v, type=I)


def mem(base, f):
    return ir.Member(var(base, P), f, type=I)


def b(op, l, r):
    return ir.Binary(op, l, r, type=I)


def flow_program():
    """int main(void): if/else, for, while, do-while and printf."""
    body = [
        ir.Decl('x', I, lit(3), src=src(3, 'int x = 3;')),
        ir.If(b('>', var('x'), lit(2)),
              [ir.Printf('big\n', [], src=src(4, 'printf("big\\n");'))],
              [ir.Printf('small\n', [], src=src(6, 'printf("small\\n");'))], src=src(4, 'if (x > 2) {')),
        ir.For(ir.Decl('i', I, lit(0)), b('<', var('i'), var('x')), ir.Assign(var('i'), '++'),
               [ir.Printf('%d\n', [var('i')], src=src(9, 'printf("%d\\n", i);'))],
               src=src(8, 'for (int i = 0; i < x; i++) {')),
        ir.Decl('n', I, lit(3), src=src(11, 'int n = 3;')),
        ir.While(b('>', var('n'), lit(0)), [ir.Assign(var('n'), '--', src=src(13, 'n--;'))],
                 src=src(12, 'while (n > 0) {')),
        ir.While(b('<', var('n'), lit(2)), [ir.Assign(var('n'), '++', src=src(16, 'n++;'))], do=True,
                 src=src(15, 'do {')),
        ir.Printf('n=%d, done\n', [var('n')], src=src(18, 'printf("n=%d, done\\n", n);')),
        ir.Return(lit(0), src=src(19, 'return 0;')),
    ]
    main = ir.Function('main', I, [], body, src=src(2, 'int main(void) {'))
    return ir.Program(functions=[main], files=['example.c'])


def struct_program():
    """A Point struct, a function that returns one, and two lesson-style tests."""
    sd = ir.StructDef('Point', [ir.Field('x', I, 0), ir.Field('y', I, 4)], 8, 4)
    new_point = ir.Function('new_point', P, [ir.Param('x', I), ir.Param('y', I)], [
        ir.Decl('p', P, ir.InitList([('x', var('x')), ('y', var('y'))], type=P),
                src=src(3, 'struct Point p = {.x = x, .y = y};')),
        ir.Return(var('p', P), src=src(4, 'return p;')),
    ], src=src(2, 'struct Point new_point(int x, int y) {'))
    t1 = ir.Function('test_new_point', V0, [], [
        ir.Decl('a', P, ir.Call('new_point', [lit(1), lit(2)], type=P), src=src(8, 'struct Point a = new_point(1, 2);')),
        ir.Assert(b('==', mem('a', 'x'), lit(1)), 'a.x == 1', 'should set x', src=src(9, 'assert_int(...);')),
        ir.Assert(b('==', mem('a', 'y'), lit(2)), 'a.y == 2', 'should set y', src=src(10, 'assert_int(...);')),
    ], test='RUN')
    t2 = ir.Function('test_copy', V0, [], [
        ir.Decl('a', P, ir.Call('new_point', [lit(4), lit(5)], type=P), src=src(13, 'struct Point a = new_point(4, 5);')),
        ir.Decl('b', P, var('a', P), src=src(14, 'struct Point b = a;')),
        ir.Assign(mem('b', 'x'), '*=', lit(2), src=src(15, 'b.x *= 2;')),
        ir.Assert(b('==', mem('b', 'x'), lit(8)), 'b.x == 8', 'doubled', src=src(16, 'assert_int(...);')),
        ir.Assert(b('==', mem('a', 'x'), lit(5)), 'a.x == 5', 'a mistake on purpose', src=src(17, 'assert_int(...);')),
    ], test='SUBMIT')
    return ir.Program(structs=[sd], functions=[new_point, t1, t2], tests=['test_new_point', 'test_copy'],
                      files=['example.c', 'main.c'])


def call(name, *args, t=I):
    return ir.Call(name, list(args), type=t)


def twice_fn():
    return ir.Function('twice', I, [ir.Param('x', I)], [
        ir.Return(b('*', var('x'), lit(2)), src=src(2, 'return x * 2;')),
    ], src=src(1, 'int twice(int x) {'))


def calls_program():
    """Calls inside calls, a function used from several places, and two returns:
    int pick(int a, int b) returns the bigger one."""
    pick = ir.Function('pick', I, [ir.Param('a', I), ir.Param('b', I)], [
        ir.If(b('>', var('a'), var('b')), [ir.Return(var('a'), src=src(5, 'return a;'))],
              [ir.Return(var('b'), src=src(7, 'return b;'))], src=src(4, 'if (a > b) {')),
    ], src=src(3, 'int pick(int a, int b) {'))
    main = ir.Function('main', I, [], [
        ir.Decl('y', I, call('pick', call('twice', lit(3)), lit(5)), src=src(11, 'int y = pick(twice(3), 5);')),
        ir.Printf('%d\n', [var('y')], src=src(12, 'printf("%d\\n", y);')),
        ir.Printf('%d\n', [call('pick', lit(1), call('twice', lit(1)))],
                  src=src(13, 'printf("%d\\n", pick(1, twice(1)));')),
        ir.Return(lit(0), src=src(14, 'return 0;')),
    ], src=src(10, 'int main(void) {'))
    return ir.Program(functions=[twice_fn(), pick, main], files=['example.c'])


def library_program():
    """Only functions, nothing that calls them: the patch to try each one."""
    prog = struct_program()
    return ir.Program(structs=prog.structs, functions=[prog.functions[0], twice_fn()], files=['example.c'])


def defaults():
    with tempfile.TemporaryDirectory() as home:
        return settings.load(None, (), home=home)[0]


def flat():
    """light --flat: functions and tests laid out inline, everything on one canvas."""
    with tempfile.TemporaryDirectory() as home:
        return settings.load(None, settings.FLAT, home=home)[0]


def style(vocab, flat_too=False):
    """light --vanilla / --else (and --flat)."""
    with tempfile.TemporaryDirectory() as home:
        return settings.load(None, ['vocabulary=' + vocab] + (list(settings.FLAT) if flat_too else []), home=home)[0]


ALL_STYLES = [(v, fl) for v in ('c', 'vanilla', 'else') for fl in (False, True)]


def all_boxes(files):
    for root in files.values():
        for _, cv in canvases(root):
            yield from cv.boxes


def subpatches(cv):
    return [bx for bx in cv.boxes if bx.kind == 'restore']


def canvases(cv, path='main'):
    yield path, cv
    for i, bx in enumerate(cv.boxes):
        if bx.kind == 'restore' and bx.canvas is not None:
            yield from canvases(bx.canvas, '%s > %s' % (path, ' '.join(bx.words)))


def rect(bx):
    if bx.kind == 'text':
        w = min(int(round(pdgeom.inter_width(bx.text))) + 13, 420)
        return (bx.x, bx.y, w, 20)
    text = ' '.join(bx.words) if bx.kind != 'restore' else 'pd ' + ' '.join(bx.words[1:])
    w = c2pd.box_width('msg' if bx.kind == 'msg' else 'obj', text, bx.nin or 1, bx.nout or 1, bx.width)
    return (bx.x, bx.y, w, pdgeom.TEXT_H)


def overlaps(a, b):
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


class Layout(unittest.TestCase):
    def check_rules(self, files):
        st = defaults()
        for fname, root in files.items():
            for where, cv in canvases(root, fname):
                for bx in cv.boxes:
                    self.assertEqual((bx.y - st['layout.origin_y']) % st['layout.row'], 0,
                                     '%s: box off the grid: %s' % (where, bx.text))
                    # [s]/[r] only where the rules allow them: named storage ($0-... or light-...)
                    if bx.kind == 'obj' and bx.name in ('s', 'r', 'send', 'receive'):
                        self.assertTrue(len(bx.words) > 1 and bx.words[1].startswith(('$0-', 'light-')), where)
                rects = [(rect(bx), bx) for bx in cv.boxes]
                for i in range(len(rects)):
                    for j in range(i + 1, len(rects)):
                        self.assertFalse(overlaps(rects[i][0], rects[j][0]),
                                         '%s: %r overlaps %r' % (where, rects[i][1].text, rects[j][1].text))
                seen = set()
                for c in cv.connects:
                    key = (c.src, c.outlet)
                    self.assertNotIn(key, seen, '%s: fan-out from box %d outlet %d' % (where, c.src, c.outlet))
                    seen.add(key)
                    s, d = cv.boxes[c.src], cv.boxes[c.dst]
                    if d.y < s.y:   # only loops go up, and always as segmented cords
                        self.assertIsNotNone(c.path, '%s: upward cord without a path' % where)
                        # loop boxes; plain Pd's [until] and its counter's [f]
                        self.assertTrue(d.name.startswith('c.') or d.name in ('until', 'f'), where)
                        self.assertGreaterEqual(len(pdgeom.points_from_cord_path(c.path, (0, 0))), 2)

    def test_flow_layout(self):
        prog = passes.prepare(flow_program())
        self.check_rules(c2pd.generate(prog, defaults()))

    def test_struct_lesson_layout(self):
        prog = passes.prepare(struct_program())
        files = c2pd.generate(prog, defaults(), lesson=True)
        # new_point is called from two tests, so it is an abstraction: new_point.pd
        self.assertEqual(sorted(files), ['main.pd', 'new_point.pd', 'struct.Point.get.pd', 'struct.Point.pd',
                                         'struct.Point.set.pd'])
        self.check_rules(files)

    def test_flat_flow_layout(self):
        self.check_rules(c2pd.generate(passes.prepare(flow_program()), flat()))

    def test_flat_struct_lesson_layout(self):
        files = c2pd.generate(passes.prepare(struct_program()), flat(), lesson=True)
        # no new_point.pd and no [pd ...] at all: every test and both calls are on main.pd
        self.assertEqual(sorted(files), ['main.pd', 'struct.Point.get.pd', 'struct.Point.pd', 'struct.Point.set.pd'])
        self.assertEqual(subpatches(files['main.pd']), [])
        self.check_rules(files)

    def test_calls_layout(self):
        for st in (defaults(), flat()):
            files = c2pd.generate(passes.prepare(calls_program()), st)
            self.check_rules(files)
            if st['functions'] == 'inline':
                self.assertEqual(sorted(files), ['main.pd'])
                self.assertEqual(subpatches(files['main.pd']), [])
                # pick has two returns: they meet in one [t a] per copy of it
                self.assertEqual(sum(1 for bx in files['main.pd'].boxes if bx.text == 't a'), 2)

    def test_library_layout(self):
        for st in (defaults(), flat()):
            files = c2pd.generate(passes.prepare(library_program()), st)
            self.check_rules(files)
            main = files['main.pd']
            self.assertEqual(len(subpatches(main)), 0 if st['functions'] == 'inline' else 2)
            # what each function returns shows in a box: the Point as its two fields
            texts = [bx.text for bx in main.boxes if bx.kind == 'msg']
            self.assertIn('set $1 $2', texts)
            self.assertIn('set $1', texts)

    def test_every_style_keeps_the_rules(self):
        for vocab, fl in ALL_STYLES:
            st = style(vocab, fl)
            for name, prog, lesson in (('flow', flow_program, False), ('struct', struct_program, True),
                                       ('calls', calls_program, False), ('library', library_program, False)):
                with self.subTest(style=vocab, flat=fl, program=name):
                    files = c2pd.generate(passes.prepare(prog()), st, lesson=lesson)
                    self.check_rules(files)
                    names = {bx.name for bx in all_boxes(files) if bx.kind == 'obj'}
                    if vocab == 'vanilla':
                        # plain Pd: no c.* box, no else/ box, no struct files
                        self.assertFalse({n for n in names if n.startswith(('c.', 'struct.', 'else/'))}, names)
                        self.assertFalse([f for f in files if f.startswith('struct.')])
                    if vocab == 'else':
                        self.assertFalse([f for f in files if f.startswith('struct.')])
                        self.assertNotIn('c.var', names)
                        self.assertNotIn('c.get', names)
                    if vocab == 'c':
                        self.assertFalse({n for n in names if n.startswith('else/')})

    def test_else_printf_formats_like_c(self):
        files = c2pd.generate(passes.prepare(flow_program()), style('else'))
        fmt = [bx for bx in all_boxes(files) if bx.name == 'else/format']
        # one atom: printf's own format, spaces and the comma escaped
        self.assertEqual([bx.args[1] for bx in fmt], ['%d', 'n=%d\\,\\ done'])

    def test_whole_float_literals_stay_floats_in_expr(self):
        # [expr] reads a lone word 3.0 as the int 3 (so 11 / 3.0 gave 3); '(3.0)' stays a float
        D = ir.Prim('double')
        e = ir.Binary('/', var('x'), ir.Lit(3.0, type=D), type=D)
        self.assertEqual(c2pd.expr_text(e, lambda leaf: '$i1')[0], '$i1 / (3.0)')
        half = ir.Binary('*', var('x'), ir.Lit(0.5, type=D), type=D)
        self.assertEqual(c2pd.expr_text(half, lambda leaf: '$i1')[0], '$i1 * 0.5')

    def test_unknown_setting_value(self):
        with tempfile.TemporaryDirectory() as home:
            with self.assertRaises(ValueError):
                settings.load(None, ['functions=open'], home=home)

    def test_comment_text(self):
        self.assertEqual(c2pd.comment_text('for (int i = 0; i < 3; i++) {'), 'for (int i = 0; i < 3; i++)')
        self.assertEqual(c2pd.comment_text('return p;'), 'return p')


@unittest.skipUnless(runpd.find_pd() and (c2pd.ABSTRACTIONS / 'c.for.pd').exists(),
                     'needs vanilla Pd and the c.* boxes')
class RunsInPd(unittest.TestCase):
    def run_files(self, files, vocab='c'):
        d = tempfile.mkdtemp(prefix='light-test-')
        c2pd.write_output(d, files, force=True)
        paths, libs = (), ()
        if vocab == 'else':
            build = runpd.else_build()
            paths, libs = [build], [build / 'pdluajit']
        return runpd.run_patch(os.path.join(d, 'main.pd'), timeout=20, paths=paths, libs=libs)

    def styles(self):
        """Every box style that can run here: ELSE needs tools/build_else.sh run once."""
        return [(v, fl) for v, fl in ALL_STYLES if v != 'else' or runpd.else_build()]

    def test_every_style_runs_the_same(self):
        for vocab, fl in self.styles():
            st = style(vocab, fl)
            with self.subTest(style=vocab, flat=fl, program='flow'):
                run = self.run_files(c2pd.generate(passes.prepare(flow_program()), st, autorun=True), vocab)
                self.assertTrue(run.ok, run.raw)
                self.assertEqual(run.stdout, ['big', '0', '1', '2', 'n=2, done'])
                self.assertEqual(run.exit_code, 0)
                self.assertTrue(run.done)
            with self.subTest(style=vocab, flat=fl, program='struct lesson'):
                run = self.run_files(c2pd.generate(passes.prepare(struct_program()), st, lesson=True,
                                                   autorun=True), vocab)
                self.assertTrue(run.ok, run.raw)
                self.assertEqual(run.lines, self.STRUCT_LINES)
                self.assertTrue(run.done)
            with self.subTest(style=vocab, flat=fl, program='calls'):
                run = self.run_files(c2pd.generate(passes.prepare(calls_program()), st, autorun=True), vocab)
                self.assertTrue(run.ok, run.raw)
                self.assertEqual(run.stdout, ['6', '2'])
                self.assertEqual(run.exit_code, 0)

    def test_flow(self):
        prog = passes.prepare(flow_program())
        run = self.run_files(c2pd.generate(prog, defaults(), autorun=True))
        self.assertTrue(run.ok, run.raw)
        self.assertEqual(run.stdout, ['big', '0', '1', '2', 'n=2, done'])
        self.assertEqual(run.exit_code, 0)
        self.assertTrue(run.done)

    def test_float_division(self):
        """int x = 11; printf("%f\\n", x / 3.0); -> 3.66667, not the int division's 3."""
        D = ir.Prim('double')

        def prog():
            body = [ir.Decl('x', I, lit(11), src=src(2, 'int x = 11;')),
                    ir.Printf('%f\n', [ir.Binary('/', var('x'), ir.Lit(3.0, type=D), type=D)],
                              src=src(3, 'printf("%f\\n", x / 3.0);')),
                    ir.Return(lit(0), src=src(4, 'return 0;'))]
            return ir.Program(functions=[ir.Function('main', I, [], body, src=src(1, 'int main(void) {'))],
                              files=['example.c'])
        for vocab, fl in self.styles():
            with self.subTest(style=vocab, flat=fl):
                run = self.run_files(c2pd.generate(passes.prepare(prog()), style(vocab, fl), autorun=True), vocab)
                self.assertTrue(run.ok, run.raw)
                # ELSE's [format] prints C's %f (3.666667); the others print Pd's %g (3.66667)
                self.assertIn(run.stdout[0], ('3.66667', '3.666667'))

    STRUCT_LINES = [
        'test: RUN test_new_point',
        'test: PASS a.x == 1 (should set x)',
        'test: PASS a.y == 2 (should set y)',
        'test: RUN test_copy',
        'test: PASS b.x == 8 (doubled)',
        'test: FAIL a.x == 5 (a mistake on purpose)',
    ]

    def test_struct_lesson(self):
        prog = passes.prepare(struct_program())
        run = self.run_files(c2pd.generate(prog, defaults(), lesson=True, autorun=True))
        self.assertTrue(run.ok, run.raw)
        # a.x is 4 and b is a copy, so b.x *= 2 gives 8 and leaves a alone: the last check fails on purpose
        self.assertEqual(run.lines, self.STRUCT_LINES)
        self.assertTrue(run.done)

    def test_flat_struct_lesson(self):
        prog = passes.prepare(struct_program())
        run = self.run_files(c2pd.generate(prog, flat(), lesson=True, autorun=True))
        self.assertTrue(run.ok, run.raw)
        self.assertEqual(run.lines, self.STRUCT_LINES)
        self.assertTrue(run.done)

    def test_calls(self):
        # pick(twice(3), 5) is 6 and pick(1, twice(1)) is 2, both as boxes and laid out inline
        for st in (defaults(), flat()):
            run = self.run_files(c2pd.generate(passes.prepare(calls_program()), st, autorun=True))
            self.assertTrue(run.ok, run.raw)
            self.assertEqual(run.stdout, ['6', '2'], st['functions'])
            self.assertEqual(run.exit_code, 0)
            self.assertTrue(run.done)


if __name__ == '__main__':
    unittest.main()
