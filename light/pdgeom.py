"""plugdata geometry: box sizes, inlet/outlet positions and cord paths.

Copied verbatim from the Spite repo's tools/m4l/m4l2pd.py (commit 4288be871d) so that Light
runs without Spite (Spite's download installs m4l2pd as one renamed file, so it can't be
imported there). tests/unit/test_pdgeom.py checks the copies still match m4l2pd.py when it
is on disk. Only cord_path_from_points() at the end is Light's own.
"""

import re
import struct

INTER = [576, 589, 954, 1297, 1314, 2011, 1319, 614, 747, 747, 1026, 1355, 590, 942, 590, 738, 1292, 833,
         1249, 1265, 1323, 1245, 1270, 1159, 1267, 1270, 590, 618, 1355, 1355, 1355, 1047, 1978, 1413, 1340,
         1496, 1478, 1231, 1209, 1528, 1522, 550, 1169, 1376, 1158, 1850, 1543, 1566, 1308, 1566, 1318, 1314,
         1322, 1524, 1413, 2018, 1397, 1390, 1288, 747, 738, 747, 965, 934, 661, 1150, 1254, 1170, 1254, 1194,
         758, 1256, 1211, 496, 496, 1124, 496, 1794, 1210, 1228, 1254, 1254, 771, 1081, 670, 1211, 1151, 1676,
         1118, 1151, 1131, 873, 681, 873, 1355]


TEXT_H = 21  # a one-line text box in plugdata: max (text height + 5, 20)


def inter_width(text, height=15.0):
    return sum(INTER[ord(c) - 32] if 32 <= ord(c) < 127 else 1150 for c in text) * height / 2478.0


def wrap_like_pd(text, chars):
    """CommentObject::wrapTextLikePd: words onto lines of at most chars characters"""
    lines, cur = [], ''
    for word in text.split(' '):
        cand = (cur + ' ' + word) if cur else word
        if len(cand) <= chars:
            cur = cand
            continue
        if cur:
            lines.append(cur)
        while len(word) > chars:
            lines.append(word[:chars])
            word = word[chars:]
        cur = word
    return lines + [cur] if cur or not lines else lines


def text_bounds(x, y, text, nin=1, nout=1, h=TEXT_H):
    """plugdata's size of a text object with automatic width"""
    w = max(min(int(round(inter_width(re.sub(r'\\(.)', r'\1', text)))) + 13, 420), 18 * max(nin, nout, 1), 7)
    return (x, y, w, h)


MARGIN = 6  # plugdata Object::margin


def iolet_centre(bounds, idx, inlet, n_in, n_out):
    """plugdata's Iolet::getCanvasBounds ().getCentre (), in Pd coordinates (default iolet layout)"""
    x, y, w, h = bounds
    W, H = w + 2 * MARGIN, h + 2 * MARGIN
    max_w = min((W - 12) // max(n_in, 1) - 4, (W - 12) // max(n_out, 1) - 4)
    s = max(min(13, max_w, int(H / 2.0 - 2)), 10)
    border = int(7 + (s - 10) * 5 / 3.0)
    n = n_in if inlet else n_out
    space = max(0, min(border, W - 6 * n - border))
    iy = int((MARGIN + 1 if inlet else H - MARGIN) - s / 2.0)
    if n <= 1:
        ix = int(W // 2 - (s - 1) / 2.0) if W < 25 + s else space
    else:
        ix = int(space + (W - 2 * space - s) / float(n - 1) * idx)
    return x - MARGIN + ix + s // 2, y - MARGIN + iy + s // 2


def simplify(pts):
    """drop repeated points and the middle points of straight runs"""
    out = []
    for p in pts:
        if out and p == out[-1]:
            continue
        if len(out) >= 2 and ((out[-2][0] == out[-1][0] == p[0]) or (out[-2][1] == out[-1][1] == p[1])):
            out[-1] = p
            continue
        out.append(p)
    return out


JUCE_B64 = '.ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+'


def juce_base64(data):
    """juce::MemoryBlock::toBase64Encoding (): '<size>.' then 6-bit groups taken
    from the bytes' bits, least significant first, in JUCE's own alphabet. JUCE
    plugins read their LV2 state back with fromBase64Encoding ()."""
    out, acc, bits = [], 0, 0
    for byte in data:  # streamed: a plugin state can be megabytes
        acc |= byte << bits
        bits += 8
        while bits >= 6:
            out.append(JUCE_B64[acc & 63])
            acc >>= 6
            bits -= 6
    if bits:
        out.append(JUCE_B64[acc & 63])
    return '%d.%s' % (len(data), ''.join(out))


def juce_unbase64(s):
    """the inverse of juce_base64 ()"""
    size, _, rest = s.partition('.')
    out, acc, bits = bytearray(), 0, 0
    for c in rest:
        acc |= JUCE_B64.index(c) << bits
        bits += 6
        while bits >= 8:
            out.append(acc & 255)
            acc >>= 8
            bits -= 8
    return bytes(out[:int(size)])


# ---- Light's own


def cord_path_from_points(points, outlet_centre):
    """A segmented cord through points (canvas px, absolute), from the outlet centre to
    the inlet centre, as plugdata's path symbol: JUCE base64 of little-endian int32 x, y
    pairs relative to the outlet centre (as m4l2pd.cord_path builds it, M:682).
    plugdata needs at least 2 points (one point crashes its snap(): Containers.h:356-365)."""
    pts = simplify([tuple(map(int, p)) for p in points])
    if len(pts) < 2:
        raise ValueError('a segmented cord needs at least 2 points')
    ox, oy = map(int, outlet_centre)
    return juce_base64(b''.join(struct.pack('<ii', x - ox, y - oy) for x, y in pts))


def points_from_cord_path(path, outlet_centre):
    """the inverse of cord_path_from_points (): absolute points"""
    data = juce_unbase64(path)
    ox, oy = map(int, outlet_centre)
    return [(x + ox, y + oy) for x, y in struct.iter_unpack('<ii', data[:len(data) // 8 * 8])]

