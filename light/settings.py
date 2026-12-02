"""Light's settings.

Later sources win: the defaults below, then ~/.config/light/light.toml, then a light.toml
found by searching upward from the input file, then --set key=value on the command line.
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path

DEFAULTS = {
    'layout.row': 40,        # px from one row of boxes to the next
    'layout.gap': 20,        # px between neighbouring boxes
    'layout.origin_x': 20,
    'layout.origin_y': 20,
    'layout.font': 12,       # the patch font size written in '#N canvas'
    'comments': True,        # put each C line beside its boxes as a comment
    'loop_limit': 100000,    # the most times one loop may run before Light stops it
    'vocabulary': 'c',       # which boxes to write: 'c' (Light's c.* boxes, Heavy-safe), 'vanilla'
                             # (plain Pd boxes only) or 'else' (ELSE objects where one fits, c.* for the rest)
    'functions': 'auto',     # auto: called from one place -> [pd name] subpatch, from more -> name.pd
                             # (also 'subpatch' or 'file' for always one or the other, or 'inline':
                             # the body laid out where it is called, no box around it)
    'tests': 'subpatch',     # a lesson's tests: each in a [pd test] subpatch, or 'inline' on the main canvas
    'layout.iolet_px': 30,   # a box with several inlets or outlets is at least this wide per one
    'driver': 'examples',    # files with only functions: 'examples' (a [bang( per function with example
                             # values) or 'main' (run from the folder's main.c, its tests or main())
}

# settings that take one of a few words
CHOICES = {
    'functions': ('auto', 'subpatch', 'file', 'inline'),
    'tests': ('subpatch', 'inline'),
    'vocabulary': ('c', 'vanilla', 'else'),
    'driver': ('examples', 'main'),
}

# light --flat: everything open on one canvas
FLAT = ('functions=inline', 'tests=inline')


def _flatten(d: dict, prefix: str = '') -> dict:
    out = {}
    for k, v in d.items():
        key = prefix + k
        if isinstance(v, dict):
            out.update(_flatten(v, key + '.'))
        else:
            out[key] = v
    return out


def coerce(key: str, text: str):
    """--set values are text; turn them into the type of the default."""
    if key not in DEFAULTS:
        raise KeyError('unknown setting %r (known: %s)' % (key, ', '.join(sorted(DEFAULTS))))
    d = DEFAULTS[key]
    if isinstance(d, bool):
        low = text.strip().lower()
        if low in ('1', 'true', 'yes', 'on'):
            return True
        if low in ('0', 'false', 'no', 'off'):
            return False
        raise ValueError('%s wants true or false, not %r' % (key, text))
    if isinstance(d, int):
        return int(text)
    if isinstance(d, float):
        return float(text)
    return text


def find_project_file(start) -> Path | None:
    p = Path(start).resolve()
    if p.is_file():
        p = p.parent
    for d in [p, *p.parents]:
        f = d / 'light.toml'
        if f.is_file():
            return f
    return None


def load(start=None, overrides=(), home=None) -> tuple[dict, dict]:
    """Returns (values, sources): sources says where each value came from."""
    values, sources = dict(DEFAULTS), {k: 'default' for k in DEFAULTS}
    files = []
    home = Path(home) if home else Path(os.environ.get('XDG_CONFIG_HOME', Path.home() / '.config'))
    user = home / 'light' / 'light.toml'
    if user.is_file():
        files.append(user)
    if start is not None:
        proj = find_project_file(start)
        if proj and proj not in files:
            files.append(proj)
    for f in files:
        with open(f, 'rb') as fh:
            for k, v in _flatten(tomllib.load(fh)).items():
                if k not in DEFAULTS:
                    raise KeyError('%s: unknown setting %r' % (f, k))
                if type(v) is not type(DEFAULTS[k]):
                    raise TypeError('%s: %s should be %s' % (f, k, type(DEFAULTS[k]).__name__))
                values[k], sources[k] = v, str(f)
    for item in overrides:
        k, sep, v = item.partition('=')
        if not sep:
            raise ValueError('--set wants key=value, not %r' % item)
        k = k.strip()
        values[k], sources[k] = coerce(k, v), '--set'
    for k, allowed in CHOICES.items():
        if values[k] not in allowed:
            raise ValueError('%s must be one of %s, not %r (from %s)'
                             % (k, ', '.join(allowed), values[k], sources[k]))
    return values, sources
