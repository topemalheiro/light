import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))
from light import pdfile, runpd, settings  # noqa: E402


class Settings(unittest.TestCase):
    def test_defaults(self):
        with tempfile.TemporaryDirectory() as home:
            values, sources = settings.load(None, (), home=home)
        self.assertEqual(values['layout.row'], 40)
        self.assertEqual(sources['layout.row'], 'default')

    def test_project_file_and_set(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as home:
            with open(os.path.join(d, 'light.toml'), 'w') as f:
                f.write('comments = false\n[layout]\nrow = 50\n')
            sub = os.path.join(d, 'a', 'b')
            os.makedirs(sub)
            values, sources = settings.load(sub, ['loop_limit=7'], home=home)
        self.assertEqual(values['layout.row'], 50)
        self.assertFalse(values['comments'])
        self.assertEqual(values['loop_limit'], 7)
        self.assertEqual(sources['loop_limit'], '--set')

    def test_unknown_key(self):
        with self.assertRaises(KeyError):
            settings.coerce('nope', '1')


class ParseOutput(unittest.TestCase):
    def test_lines(self):
        run = runpd.parse_output('stdout: hello\nstdout: 3\nexit: 0\nlight-done: bang\n'
                                 'blah ... couldn\'t create\n')
        self.assertEqual(run.stdout, ['hello', '3'])
        self.assertEqual(run.exit_code, 0)
        self.assertTrue(run.done)
        self.assertEqual(len(run.errors), 1)


@unittest.skipUnless(runpd.find_pd(), "vanilla Pd ('pd') not installed")
class RunPd(unittest.TestCase):
    def patch(self, build):
        d = tempfile.mkdtemp()
        c = pdfile.Canvas()
        build(c)
        path = os.path.join(d, 'main.pd')
        pdfile.write(path, c)
        return path

    def test_prints_and_exits(self):
        def build(c):
            lb = c.obj(20, 20, 'loadbang')
            t = c.obj(20, 60, 't b b')
            m1 = c.msg(60, 100, 'hello')
            p1 = c.obj(60, 140, 'print stdout')
            e = c.obj(20, 180, 'expr 7/2')
            p2 = c.obj(20, 220, 'print exit')
            c.connect(lb, 0, t, 0)
            c.connect(t, 1, m1, 0)
            c.connect(m1, 0, p1, 0)
            c.connect(t, 0, e, 0)
            c.connect(e, 0, p2, 0)
        run = runpd.run_patch(self.patch(build), timeout=10)
        self.assertEqual(run.stdout, ['hello'])
        self.assertEqual(run.exit_code, 3)
        self.assertTrue(run.ok, run.raw)

    def test_runaway_loop_times_out(self):
        def build(c):
            lb = c.obj(20, 20, 'loadbang')
            u = c.obj(20, 60, 'until')
            c.connect(lb, 0, u, 0)
        run = runpd.run_patch(self.patch(build), timeout=2)
        self.assertTrue(run.timed_out)

    def test_broken_box_is_an_error(self):
        run = runpd.run_patch(self.patch(lambda c: c.obj(20, 20, 'no-such-object-xyz')), timeout=10)
        self.assertFalse(run.ok)


if __name__ == '__main__':
    unittest.main()
