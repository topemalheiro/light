import glob
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))
from light import pdfile  # noqa: E402

HEAVYLIB = os.path.normpath(os.path.join(os.path.dirname(__file__), '..', '..', '..', 'heavylib'))


class Atoms(unittest.TestCase):
    def test_escape(self):
        self.assertEqual(pdfile.escape('$0-x'), '\\$0-x')
        self.assertEqual(pdfile.escape('$i1'), '$i1')          # Pd leaves $ before a letter
        self.assertEqual(pdfile.escape('a b;c,d\\'), 'a\\ b\\;c\\,d\\\\')

    def test_unescape(self):
        self.assertEqual(pdfile.unescape('\\$0-x'), '$0-x')
        self.assertEqual(pdfile.unescape('a\\ b\\;'), 'a b;')

    def test_text_atoms_like_pd(self):
        # Pd saves the comment 'printf("%d\n", i);' as: printf("%d\\n" \, i) \;
        self.assertEqual(pdfile.text_atoms('printf("%d\\n", i);'),
                         ['printf("%d\\\\n"', '\\,', 'i)', '\\;'])
        self.assertEqual(pdfile.text_atoms('expr pow(2, $f1)'), ['expr', 'pow(2', '\\,', '$f1)'])
        self.assertEqual(pdfile.text_atoms('c.var int $0-x'), ['c.var', 'int', '\\$0-x'])

    def test_canonical(self):
        self.assertEqual(pdfile.canonical(['#X', 'obj', '20', '60', 't', 'b', 'b', ',', 'f', '7']),
                         '#X obj 20 60 t b b, f 7;')


class Records(unittest.TestCase):
    def test_split_keeps_escapes(self):
        recs, tail = pdfile.split_records('#N canvas 0 50 450 300 12;\n#X msg 20 60 hello \\, 3;\n')
        self.assertEqual(recs[1].atoms, ['#X', 'msg', '20', '60', 'hello', '\\,', '3'])
        self.assertEqual(tail, '\n')

    def test_unterminated(self):
        with self.assertRaises(ValueError):
            pdfile.split_records('#N canvas 0 50 450 300 12')


class Tree(unittest.TestCase):
    TEXT = ('#N canvas 0 50 450 300 12;\n'
            '#X obj 20 20 inlet;\n'
            '#N canvas 0 50 450 300 sub 0;\n'
            '#X obj 10 10 inlet;\n'
            '#X obj 10 50 outlet;\n'
            '#X connect 0 0 1 0;\n'
            '#X restore 20 60 pd sub;\n'
            '#X f 12;\n'
            '#X obj 20 100 t b b, f 7;\n'
            '#X connect 0 0 1 0;\n'
            '#X connect 1 0 2 0 2.AAAAAAAAAAAAAAAA;\n')

    def test_indices_widths_paths(self):
        p = pdfile.parse(self.TEXT)
        root = p.root
        self.assertEqual([b.kind for b in root.boxes], ['obj', 'restore', 'obj'])
        self.assertEqual(root.boxes[1].name, 'pd')
        self.assertEqual(root.boxes[1].width, 12)
        self.assertEqual(len(root.boxes[1].canvas.boxes), 2)
        self.assertEqual(root.boxes[2].width, 7)
        self.assertEqual(root.boxes[2].args, ['t', 'b', 'b'])
        self.assertEqual(root.connects[1].path, '2.AAAAAAAAAAAAAAAA')
        self.assertEqual(p.write(), self.TEXT)

    def test_render_rebuilt_tree(self):
        p = pdfile.parse(self.TEXT)
        self.assertEqual(pdfile.render(p.root), self.TEXT)

    def test_build_from_scratch(self):
        c = pdfile.Canvas()
        a = c.obj(20, 20, 'loadbang')
        b = c.msg(20, 60, 'x is $1, done')
        t = c.comment(100, 20, 'int x = 3;')
        c.connect(a, 0, b, 0)
        text = pdfile.render(c)
        self.assertIn('#X msg 20 60 x is \\$1 \\, done;', text)
        self.assertIn('#X text 100 20 int x = 3 \\;;', text)
        again = pdfile.parse(text).root
        self.assertEqual(again.boxes[b].words, ['x', 'is', '$1', ',', 'done'])
        self.assertEqual(again.boxes[t].text, 'int x = 3 ;')


@unittest.skipUnless(os.path.isdir(HEAVYLIB), 'heavylib not found next to light')
class Heavylib(unittest.TestCase):
    def files(self):
        fs = sorted(glob.glob(os.path.join(HEAVYLIB, '*.pd')))
        self.assertGreater(len(fs), 10)
        return fs

    @staticmethod
    def text(f):
        with open(f, encoding='utf-8', errors='surrogateescape') as fh:
            return fh.read()

    def test_lossless(self):
        for f in self.files():
            text = self.text(f)
            self.assertEqual(pdfile.parse(text).write(), text, f)

    def test_tree_matches_records(self):
        for f in self.files():
            p = pdfile.read(f)
            # rebuilding the tree and writing it again keeps every atom
            again = pdfile.parse(pdfile.render(p.root))
            self.assertEqual([r.atoms for r in again.records], [r.atoms for r in p.records], f)

    def test_canonical_matches_modern_pd(self):
        # files saved by modern Pd keep one record per line; ours must be byte-identical
        same = 0
        for f in self.files():
            text = self.text(f)
            if all(not line or line.endswith(';') for line in text.split('\n')):
                self.assertEqual(pdfile.parse(text).canonical(), text, f)
                same += 1
        self.assertGreater(same, 10)


if __name__ == '__main__':
    unittest.main()
