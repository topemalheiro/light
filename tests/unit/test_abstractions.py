"""The c.* boxes: Heavy-safe insides, inlets/outlets in the right order, the files in step
with tools/make_abstractions.py, and each box doing its job in vanilla Pd."""

import glob
import os
import sys
import tempfile
import unittest

REPO = os.path.normpath(os.path.join(os.path.dirname(__file__), '..', '..'))
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(REPO, 'tools'))
from light import compat, pdfile, runpd  # noqa: E402
import make_abstractions as make  # noqa: E402

ABS = os.path.join(REPO, 'abstractions')


def boxes_files():
    return sorted(p for p in glob.glob(os.path.join(ABS, 'c.*.pd')) if not p.endswith('-help.pd'))


class Static(unittest.TestCase):
    def test_files_match_the_generator(self):
        want = {name: pdfile.render(cv) for name, cv in make.build_all().items()}
        have = {}
        for p in glob.glob(os.path.join(ABS, '*.pd')):
            with open(p) as f:
                have[os.path.basename(p)] = f.read()
        self.assertEqual(sorted(have), sorted(want))
        for name in want:
            self.assertEqual(have[name], want[name], '%s is out of date: run tools/make_abstractions.py' % name)

    def test_only_heavy_safe_objects(self):
        for p in glob.glob(os.path.join(ABS, '*.pd')):
            self.assertEqual(compat.check_patch(p), [], p)
            for b in pdfile.read(p).root.boxes:
                if b.kind == 'obj':
                    self.assertIn(b.name, make.ALLOWED | set(make.IOLETS), '%s: [%s]' % (p, b.text))
                    # only the string boxes may hold [s]/[r]: Pd keeps symbols by name no other way
                    if not os.path.basename(p).startswith(('c.svar', 'c.sget', 'c.sset')):
                        self.assertNotIn(b.name, ('s', 'r', 'send', 'receive'), p)

    def test_inlets_and_outlets_in_order(self):
        for p in boxes_files():
            name = os.path.basename(p)[:-3]
            ins, outs = make.IOLETS[name]
            root = pdfile.read(p).root
            got_in = sorted(b.x for b in root.boxes if b.name == 'inlet')
            got_out = sorted(b.x for b in root.boxes if b.name == 'outlet')
            self.assertEqual(len(got_in), len(ins), name)
            self.assertEqual(len(got_out), len(outs), name)
            self.assertEqual(len(set(got_in)), len(got_in), name + ': two inlets at the same x')
            self.assertEqual(len(set(got_out)), len(got_out), name + ': two outlets at the same x')

    def test_no_overlapping_boxes(self):
        for name, cv in make.build_all().items():
            self.assertEqual(make.geometry(cv)['overlaps'], [], name)


@unittest.skipUnless(runpd.find_pd(), "vanilla Pd ('pd') not installed")
class Behaviour(unittest.TestCase):
    def run_canvas(self, build, timeout=10):
        d = tempfile.mkdtemp(prefix='light-abs-')
        c = pdfile.Canvas()
        lb = c.obj(20, 20, 'loadbang')
        build(c, lb)
        path = os.path.join(d, 'main.pd')
        pdfile.write(path, c)
        return runpd.run_patch(path, timeout=timeout, paths=[ABS])

    def test_var_get_set(self):
        def build(c, lb):
            t = c.obj(20, 60, 't b b b b b')
            v = c.obj(20, 400, 'c.var int $0-x')          # declared with no value: reads 0
            g1 = c.obj(200, 100, 'c.get $0-x')
            p1 = c.obj(200, 140, 'print stdout')
            s7 = c.msg(300, 100, '7')
            st = c.obj(300, 140, 'c.set $0-x')
            g2 = c.obj(400, 100, 'c.get $0-x')
            p2 = c.obj(400, 140, 'print stdout')
            c.connect(lb, 0, t, 0)
            c.connect(t, 4, v, 0)       # bang: declare without a value
            c.connect(t, 3, g1, 0)
            c.connect(g1, 0, p1, 0)
            c.connect(t, 2, s7, 0)
            c.connect(s7, 0, st, 0)
            c.connect(t, 1, g2, 0)
            c.connect(g2, 0, p2, 0)
        run = self.run_canvas(build)
        self.assertTrue(run.ok, run.raw)
        self.assertEqual(run.stdout, ['0', '7'])

    def test_if_and_assert(self):
        for box in ('c.if', 'c.assert'):
            def build(c, lb, box=box):
                vals = ['0', '1', '-3', '0.5']
                t = c.obj(20, 60, 't ' + ' '.join('b' for _ in vals))
                cb = c.obj(20, 200, box)
                yes = c.msg(20, 240, 'then')
                no = c.msg(120, 240, 'else')
                pr = c.obj(20, 280, 'print stdout')
                for k, v in enumerate(vals):
                    m = c.msg(20 + 60 * k, 100, v)
                    c.connect(t, len(vals) - 1 - k, m, 0)   # in order: 0, 1, -3, 0.5
                    c.connect(m, 0, cb, 0)
                c.connect(lb, 0, t, 0)
                c.connect(cb, 0, yes, 0)
                c.connect(cb, 1, no, 0)
                c.connect(yes, 0, pr, 0)
                c.connect(no, 0, pr, 0)
            run = self.run_canvas(build)
            self.assertTrue(run.ok, run.raw)
            self.assertEqual(run.stdout, ['else', 'then', 'then', 'then'], box)

    def loop(self, box, cond_expr, init, step=None, cap=None, timeout=10):
        """A counting loop over $0-i with the given box; the body prints i."""
        def build(c, lb):
            t = c.obj(20, 60, 't b b')
            m = c.msg(120, 100, str(init))
            v = c.obj(120, 140, 'c.var int $0-i')
            c.connect(lb, 0, t, 0)
            c.connect(t, 1, m, 0)
            c.connect(m, 0, v, 0)
            lp = c.obj(20, 200, box + ('' if cap is None else ' %d' % cap))
            c.connect(t, 0, lp, 0)
            body_out, cond_out = (0, 3) if box == 'c.for' else (0, 1)
            gb = c.obj(20, 400, 'c.get $0-i')
            pb = c.obj(20, 440, 'print stdout')
            c.connect(lp, body_out, gb, 0)
            c.connect(gb, 0, pb, 0)
            gc = c.obj(300, 240, 'c.get $0-i')
            ec = c.obj(300, 280, 'expr ' + cond_expr)
            c.connect(lp, cond_out, gc, 0)
            c.connect(gc, 0, ec, 0)
            c.connect(ec, 0, lp, 1)
            if step is not None:
                gs = c.obj(200, 240, 'c.get $0-i')
                es = c.obj(200, 280, 'expr ' + step)
                ss = c.obj(200, 320, 'c.set $0-i')
                c.connect(lp, 2 if box == 'c.for' else 0, gs, 0) if box == 'c.for' else None
                c.connect(gs, 0, es, 0)
                c.connect(es, 0, ss, 0)
                if box != 'c.for':
                    # while / do-while: the body prints, then steps (a trigger keeps the order)
                    c.connects = [x for x in c.connects if not (x.src == lp and x.outlet == body_out)]
                    tb = c.obj(20, 360, 't b b')
                    c.connect(lp, body_out, tb, 0)
                    c.connect(tb, 1, gb, 0)
                    c.connect(tb, 0, gs, 0)
        return self.run_canvas(build, timeout=timeout)

    def test_for_counts(self):
        run = self.loop('c.for', '$i1 < 3', 0, step='$i1 + 1')
        self.assertTrue(run.ok, run.raw)
        self.assertEqual(run.stdout, ['0', '1', '2'])

    def test_while_counts_down(self):
        run = self.loop('c.while', '$i1 > 0', 3, step='$i1 - 1')
        self.assertTrue(run.ok, run.raw)
        self.assertEqual(run.stdout, ['3', '2', '1'])

    def test_dowhile_runs_once(self):
        run = self.loop('c.dowhile', '$i1 > 5', 0, step='$i1 + 1')
        self.assertTrue(run.ok, run.raw)
        self.assertEqual(run.stdout, ['0'])

    def test_loop_limit(self):
        for box in ('c.while', 'c.dowhile', 'c.for'):
            run = self.loop(box, '1', 0, cap=5)
            self.assertFalse(run.timed_out, box)
            self.assertEqual(run.stdout, ['0'] * 5, box)
            self.assertIn('light-error: loop limit reached', run.errors, box)

    def test_printf_exit_return_sizeof(self):
        def build(c, lb):
            t = c.obj(20, 60, 't b b b')
            m = c.msg(20, 100, 'x is 5')
            pf = c.obj(20, 140, 'c.printf')
            m2 = c.msg(150, 100, '12')
            rt = c.obj(150, 140, 'c.return int')
            pr = c.obj(150, 180, 'print stdout')
            sz = c.obj(280, 100, 'c.sizeof int 4')
            ex = c.obj(280, 140, 'c.exit')
            c.connect(lb, 0, t, 0)
            c.connect(t, 2, m, 0)
            c.connect(m, 0, pf, 0)
            c.connect(t, 1, m2, 0)
            c.connect(m2, 0, rt, 0)
            c.connect(rt, 0, pr, 0)
            c.connect(t, 0, sz, 0)
            c.connect(sz, 0, ex, 0)
        run = self.run_canvas(build)
        self.assertTrue(run.ok, run.raw)
        self.assertEqual(run.stdout, ['x is 5', '12'])
        self.assertEqual(run.exit_code, 4)


if __name__ == '__main__':
    unittest.main()
