import ast
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))
from light import pdgeom  # noqa: E402

# Spite's tools/m4l/m4l2pd.py, on the machine that has it; the comparison skips without it
M4L2PD = os.environ.get('LIGHT_M4L2PD', '')
COPIED = ['INTER', 'TEXT_H', 'MARGIN', 'JUCE_B64', 'inter_width', 'wrap_like_pd', 'text_bounds',
          'iolet_centre', 'simplify', 'juce_base64', 'juce_unbase64']


def _segments(path):
    with open(path) as f:
        src = f.read()
    out = {}
    for node in ast.parse(src).body:
        if isinstance(node, ast.FunctionDef):
            out[node.name] = ast.get_source_segment(src, node)
        elif isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            out[node.targets[0].id] = ast.get_source_segment(src, node)
    return out


class Geometry(unittest.TestCase):
    def test_trigger_box(self):
        b = pdgeom.text_bounds(0, 0, 't b b', nin=1, nout=2)
        self.assertEqual(b, (0, 0, 39, 21))
        left = pdgeom.iolet_centre(b, 0, False, 1, 2)
        right = pdgeom.iolet_centre(b, 1, False, 1, 2)
        self.assertEqual(right[0] - left[0], 14)

    def test_cord_path_round_trip(self):
        o = (100, 50)
        pts = [o, (100, 60), (273, 60), (273, -100), (100, -100), (100, -90)]
        path = pdgeom.cord_path_from_points(pts, o)
        self.assertEqual(pdgeom.points_from_cord_path(path, o), pts)

    def test_cord_path_needs_two_points(self):
        with self.assertRaises(ValueError):
            pdgeom.cord_path_from_points([(1, 1)], (1, 1))


@unittest.skipUnless(os.path.exists(M4L2PD), 'm4l2pd.py not on this machine')
class Drift(unittest.TestCase):
    def test_copies_match_m4l2pd(self):
        theirs = _segments(M4L2PD)
        ours = _segments(pdgeom.__file__)
        for name in COPIED:
            self.assertEqual(ours[name], theirs[name], '%s differs from m4l2pd.py' % name)


if __name__ == '__main__':
    unittest.main()
