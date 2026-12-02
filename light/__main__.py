"""python3 -m light <command> ...  (run from the repo folder, or with it on PYTHONPATH)

  light PATH...      C files (or a folder, or a file's name without .c) -> a patch in light/
Commands:
  run PATCH          run a patch in vanilla Pd without a window; print what it printed
  check PATCH...     check every box against plugdata's Compiled-mode list (Heavy-safe)
  settings           show the settings in effect and where each one came from
  version            print Light's version
  c2pd, pd2c, lesson, score, watch: being built (see README.md)
"""

from __future__ import annotations

import argparse
import sys

from . import __version__


FLAT_HELP = ('everything open in one canvas: function bodies laid out where they are called and '
             'tests on the main canvas, no subpatches (functions=inline, tests=inline)')


def _style_flags(p):
    g = p.add_mutually_exclusive_group()
    g.add_argument('--vanilla', action='store_true',
                   help='plain Pd boxes only, no c.* boxes (vocabulary=vanilla); written to light/vanilla/')
    g.add_argument('--else', dest='else_', action='store_true',
                   help='ELSE objects where one fits, c.* boxes for the rest (vocabulary=else); '
                        'written to light/else/')


def _not_yet(name: str, milestone: str):
    def run(_args):
        print('light %s: not built yet (%s in README.md)' % (name, milestone), file=sys.stderr)
        return 2
    return run


def cmd_run(args) -> int:
    from .runpd import run_patch
    run = run_patch(args.patch, timeout=args.timeout)
    for line in run.stdout:
        print(line)
    for e in run.errors:
        print('pd: ' + e, file=sys.stderr)
    if run.timed_out:
        print('pd: timed out after %ss' % args.timeout, file=sys.stderr)
        return 124
    if run.errors:
        return 1
    return run.exit_code or 0


def _settings(args, start):
    """--flat first, so an explicit --set still wins over it."""
    from .settings import FLAT, load
    extra = list(FLAT) if getattr(args, 'flat', False) else []
    if getattr(args, 'vanilla', False):
        extra.append('vocabulary=vanilla')
    if getattr(args, 'else_', False):
        extra.append('vocabulary=else')
    if getattr(args, 'main', False):
        extra.append('driver=main')
    values, _ = load(start, extra + (getattr(args, 'set', []) or []))
    return values


def _problems(u) -> int:
    c_errors = [p for p in u.problems if p[2].startswith('C error')]
    light = [p for p in u.problems if not p[2].startswith('C error')]
    if c_errors:
        print("the C doesn't compile yet (fix these first; Light needs C that builds):", file=sys.stderr)
        for f, line, msg in c_errors:
            print('  %s:%s: %s' % (f, line, msg[len('C error: '):] if msg.startswith('C error: ') else msg),
                  file=sys.stderr)
    if light:
        print("Light can't translate this yet:", file=sys.stderr)
        for f, line, msg in light:
            print('  %s:%s: %s' % (f, line, msg), file=sys.stderr)
    return 3


def cmd_c2pd(args) -> int:
    from . import c2pd, cfront, ir, passes
    try:
        settings = _settings(args, args.files[0])
    except (KeyError, ValueError, TypeError) as e:
        print('light: %s' % e, file=sys.stderr)
        return 2
    try:
        prog = passes.prepare(cfront.parse_files(args.files, args.include))
        files = c2pd.generate(prog, settings, autorun=args.autorun)
        written = c2pd.write_output(args.out, files, force=args.force)
    except ir.Unsupported as u:
        return _problems(u)
    except FileExistsError as e:
        print('light: %s' % e, file=sys.stderr)
        return 4
    print('wrote %d files to %s: open main.pd in plugdata and click [bang(' % (len(written), args.out))
    return 0


def cmd_make(args) -> int:
    from . import ir, make
    try:
        settings = _settings(args, args.paths[0])
    except (KeyError, ValueError, TypeError) as e:
        print('light: %s' % e, file=sys.stderr)
        return 2
    try:
        made = make.build(args.paths, settings, args.out, args.name, force=args.force)
    except ir.Unsupported as u:
        return _problems(u)
    except FileExistsError as e:
        print('light: %s' % e, file=sys.stderr)
        return 4
    what = {'tests': 'click a test\'s [bang( (or the one for all tests)',
            'main': 'click [bang( to run main()',
            'library': 'click a function\'s [bang( to call it'}[made.kind]
    print('wrote %s/%s.pd: open it in plugdata, %s, and turn on Detective to watch it run'
          % (made.out_dir, made.name, what))
    if args.open:
        import shutil
        import subprocess
        exe = shutil.which('plugdata')
        if exe:
            subprocess.Popen([exe, str(made.out_dir / (made.name + '.pd'))], start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            print('light: plugdata is not on PATH', file=sys.stderr)
    if args.no_check:
        return 0
    made = make.check(args.paths, settings, made)
    if made.pd_lines:
        print('\nthe patch printed (run headless in vanilla Pd):')
        for line in made.pd_lines:
            print('  ' + line)
    for n in made.notes:
        print('note: ' + n)
    if made.agree is True:
        print('\nthe patch and the C agree, line for line')
    elif made.agree is False:
        print('\nLIGHT BUG: the patch and the C disagree (this is about Light, not your code):\n' + made.diff)
        return 5
    return 1 if any(line.startswith('test: FAIL') for line in made.pd_lines) else 0


def cmd_check(args) -> int:
    from .compat import check_patch
    bad = 0
    for p in args.patch:
        for problem in check_patch(p):
            print('%s: %s' % (p, problem))
            bad += 1
    return 1 if bad else 0


def cmd_settings(args) -> int:
    from .settings import load
    values, sources = load(args.start, args.set)
    for k in sorted(values):
        print('%-16s %-10r %s' % (k, values[k], sources[k]))
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog='light', description='Translate between C and Pd patches.')
    sub = p.add_subparsers(dest='cmd', required=True)

    r = sub.add_parser('run', help='run a patch headless in vanilla Pd')
    r.add_argument('patch')
    r.add_argument('--timeout', type=float, default=20)
    r.set_defaults(func=cmd_run)

    c = sub.add_parser('check', help="check boxes against plugdata's Compiled-mode list")
    c.add_argument('patch', nargs='+')
    c.set_defaults(func=cmd_check)

    s = sub.add_parser('settings', help='show the settings in effect')
    s.add_argument('start', nargs='?', help='a file or folder to search upward from for light.toml')
    s.add_argument('--set', action='append', default=[], metavar='KEY=VALUE')
    s.set_defaults(func=cmd_settings)

    v = sub.add_parser('version')
    v.set_defaults(func=lambda _a: print(__version__) or 0)

    cp = sub.add_parser('c2pd', help='C files -> a patch folder')
    cp.add_argument('files', nargs='+')
    cp.add_argument('-o', '--out', required=True, help='the folder to write main.pd and friends into')
    cp.add_argument('-I', '--include', action='append', default=[], help='another folder for #include')
    cp.add_argument('--autorun', action='store_true', help='run main() when the patch opens (for tests)')
    cp.add_argument('--force', action='store_true', help='overwrite files you changed by hand')
    cp.add_argument('--flat', action='store_true', help=FLAT_HELP)
    _style_flags(cp)
    cp.add_argument('--set', action='append', default=[], metavar='KEY=VALUE')
    cp.set_defaults(func=cmd_c2pd)

    for name in ('make', 'lesson'):
        mk = sub.add_parser(name, help=('C files or folders -> a patch in <folder>/light/ (the default: '
                                        "'light coord.c' is 'light make coord.c')") if name == 'make'
                            else 'the same as make')
        mk.add_argument('paths', nargs='+', metavar='PATH', help='a .c file, its name without .c, or a folder')
        mk.add_argument('-o', '--out', help='write somewhere else than <folder of the first file>/light')
        mk.add_argument('--name', help='the main patch\'s name (default: main for a folder or tests, '
                                       'else the first file\'s name)')
        mk.add_argument('--force', action='store_true', help='overwrite files you changed by hand')
        mk.add_argument('--open', action='store_true', help='open the patch in plugdata')
        mk.add_argument('--no-check', action='store_true', help="don't run the patch and the C to compare them")
        mk.add_argument('--flat', action='store_true', help=FLAT_HELP)
        mk.add_argument('--main', action='store_true',
                        help="files with only functions run from the folder's main.c (its tests or main()), "
                             'as the C does, instead of example values (driver=main)')
        _style_flags(mk)
        mk.add_argument('--set', action='append', default=[], metavar='KEY=VALUE')
        mk.set_defaults(func=cmd_make)

    for name, ms in (('pd2c', 'milestone 8'), ('score', 'milestone 5'), ('watch', 'milestone 9')):
        x = sub.add_parser(name)
        x.add_argument('rest', nargs='*')
        x.set_defaults(func=_not_yet(name, ms))

    argv = list(sys.argv[1:] if argv is None else argv)
    commands = set(sub.choices)
    if argv and argv[0] not in commands and not argv[0].startswith('-'):
        argv = ['make'] + argv          # light coord.c == light make coord.c
    args = p.parse_args(argv)
    return args.func(args)


if __name__ == '__main__':
    sys.exit(main())
