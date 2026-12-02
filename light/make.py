"""light PATH...: C files (or folders of them) -> a patch, then a check of Light's own work.

PATH is a .c file, a file's name without '.c', or a folder (every .c file at its top).
What the patch holds follows from the program:
- munit tests (a boot.dev lesson's main.c, read through Light's stand-in munit.h): a test
  runner, one [bang( per test plus one for all of them;
- a main(): main as a patch with a [bang( that runs it;
- only functions: each function with a [bang( that calls it with example values.

It writes <folder of the first file>/light/<name>.pd (main.pd for a folder or a test runner,
else <first file>.pd), the struct files and the c.* boxes. The lesson runner only compiles
the .c files at the top of a lesson folder, so light/ never gets in its way.

The check runs the patch headless in vanilla Pd and the same C natively (gcc -m32, like the
lessons), and compares what they print. Your code may fail its own tests (that's the lesson);
the patch must just fail or pass exactly like the C.
"""

from __future__ import annotations

import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from . import c2pd, cfront, ir, passes, runpd


@dataclass
class Made:
    out_dir: Path
    name: str
    kind: str                                              # 'tests', 'main' or 'library'
    written: list[str]
    pd_lines: list[str] = field(default_factory=list)      # what the patch printed (normalised)
    c_lines: list[str] | None = None                       # what the C printed (normalised)
    agree: bool | None = None                              # None: not compared
    diff: str = ''
    notes: list[str] = field(default_factory=list)


def expand(paths) -> tuple[list[Path], bool]:
    """-> (the .c files, whether a folder was given)."""
    files, folder = [], False
    for p in paths:
        p = Path(p).expanduser()
        if p.is_dir():
            folder = True
            found = sorted(q for q in p.iterdir() if q.suffix in SOURCES and q.is_file())
            if not found:
                raise ir.Unsupported([(str(p), 0, 'no .c files in this folder')])
            files += found
        elif p.is_file():
            files.append(p)
        elif p.with_name(p.name + '.c').is_file():
            files.append(p.with_name(p.name + '.c'))
        elif p.with_name(p.name + '.cpp').is_file():
            files.append(p.with_name(p.name + '.cpp'))
        else:
            raise ir.Unsupported([(str(p), 0, 'no such file or folder')])
    seen, out = set(), []
    for f in files:
        r = f.resolve()
        if r not in seen:
            seen.add(r)
            out.append(r)
    return out, folder


def default_out(first: Path, settings: dict) -> Path:
    """<folder>/light for the c.* boxes; <folder>/light/vanilla or light/else for the other
    box styles, so the three versions of one file sit side by side."""
    out = first.parent / 'light'
    return out if settings['vocabulary'] == 'c' else out / settings['vocabulary']


def include_dirs(files: list[Path]) -> list[str]:
    dirs = [cfront.SHIM_DIR]
    for f in files:
        if str(f.parent) not in dirs:
            dirs.append(str(f.parent))
    return dirs


SOURCES = ('.c',) + cfront.CXX_SUFFIXES


def is_cxx(files) -> bool:
    """C++ lessons build 64-bit with g++ -std=c++20 (lesson.sh); C ones 32-bit."""
    return any(Path(f).suffix in cfront.CXX_SUFFIXES for f in files)


def program(files: list[Path]) -> ir.Program:
    return passes.prepare(cfront.parse_files(files, include_dirs(files), m32=not is_cxx(files)))


def _reaches(prog: ir.Program, start: str, targets: set) -> bool:
    """Does function start call (directly or through others) one of targets?"""
    seen, todo = set(), [start]
    while todo:
        fn = prog.function(todo.pop())
        if fn is None or fn.name in seen:
            continue
        seen.add(fn.name)
        for e in passes._walk_exprs(fn.body):
            if isinstance(e, ir.Call):
                if e.func in targets:
                    return True
                todo.append(e.func)
    return False


@dataclass
class Selection:
    files: list[Path]            # every .c file the program is made of
    folder: bool                 # a folder was given
    prog: ir.Program
    chosen: list[Path]           # the files named on the command line
    keep: list[str] | None = None   # driver = main: only these tests (None: all of them)


def select(paths, settings: dict) -> Selection:
    """The program to translate. With driver = main (light --main), files that only define
    functions run from their folder's own main, its munit tests or main(), the way the C
    runs them, instead of from example values; the tests that never reach the chosen files'
    functions are left out, so coord_new.c --main shows only the tests of coord_new.c."""
    files, folder = expand(paths)
    prog = program(files)
    if settings['driver'] != 'main' or c2pd.kind_of(prog) != 'library':
        return Selection(files, folder, prog, files)
    chosen = set(files)
    extra = sorted(q.resolve() for q in files[0].parent.iterdir()
                   if q.suffix in SOURCES and q.is_file() and q.resolve() not in chosen)
    whole = program(files + extra)
    if c2pd.kind_of(whole) == 'library':
        raise ir.Unsupported([(str(files[0]), 0, '--main: no .c file in this folder has a main() or munit tests')])
    sel = Selection(files + extra, folder, whole, files)
    if whole.tests:
        mine = {f.name for f in whole.functions if f.src and Path(f.src.file).resolve() in chosen}
        keep = [t for t in whole.tests if _reaches(whole, t, mine)]
        if keep and len(keep) < len(whole.tests):
            whole.tests = keep
            whole.functions = [f for f in whole.functions if f.test is None or f.name in keep]
            passes.count_calls(whole)
            sel.keep = keep
    return sel


def build(paths, settings: dict, out_dir=None, name: str | None = None, force: bool = False) -> Made:
    sel = select(paths, settings)
    files, folder, prog = sel.files, sel.folder, sel.prog
    kind = c2pd.kind_of(prog)
    if name is None:
        driven = sel.chosen != sel.files   # --main brought in the folder's main.c
        name = 'main' if (folder or (kind == 'tests' and not driven)) else files[0].stem
    name = name[:-3] if name.endswith('.pd') else name
    out = Path(out_dir) if out_dir else default_out(files[0], settings)
    files = c2pd.generate(prog, settings)
    if name != 'main' and name + '.pd' in files:   # total.c with a function total(): keep both
        name += '-main'
    written = c2pd.write_output(out, files, force=force, main_name=name + '.pd')
    return Made(out, name, kind, written)


def check(paths, settings: dict, made: Made) -> Made:
    """Run the patch (headless Pd) and the C (native), and compare."""
    from . import cbuild, normalise
    sel = select(paths, settings)
    files, prog = sel.files, sel.prog
    if made.kind == 'library':
        made.notes.append('only functions here (no main or tests), so there is nothing to run by itself')
        return made
    unfinished = passes.missing_returns(prog)
    for fn in unfinished:
        made.notes.append('%s() can reach its end without a return yet; until it returns a value, '
                          'the C hands back garbage and the patch hands back nothing' % fn)
    if not runpd.find_pd():
        made.notes.append("vanilla Pd isn't installed, so the patch wasn't run (sudo pacman -S pd)")
        return made
    paths, libs = (), ()
    if settings['vocabulary'] == 'else':
        build = runpd.else_build()
        if build is None:
            made.notes.append("the ELSE style is checked with ELSE built for vanilla Pd, which isn't here yet: "
                              "run 'sh tools/build_else.sh' once (in Light's folder)")
            return made
        paths, libs = [build], [build / 'pdluajit']
    with tempfile.TemporaryDirectory(prefix='light-') as tmp:
        tmp = Path(tmp)
        c2pd.write_output(tmp / 'patch', c2pd.generate(prog, settings, autorun=True), force=True)
        run = runpd.run_patch(tmp / 'patch' / 'main.pd', paths=paths, libs=libs)
        made.pd_lines = normalise.normalise_pd(run)
        if run.timed_out:
            made.notes.append('the patch did not finish (timed out)')
        for e in run.errors:
            made.notes.append('Pd: ' + e)
        if not run.done and not run.timed_out:
            made.notes.append("the patch stopped before the end (no 'light-done')")
        try:
            sources = list(files) + ([Path(cfront.SHIM_DIR) / 'light_munit.c'] if made.kind == 'tests' else [])
            exe = cbuild.build(sources, include_dirs(files), tmp / 'native', m32=not is_cxx(files))
            crun = cbuild.run(exe, cwd=files[0].parent,
                              env={'LIGHT_TESTS': ','.join(sel.keep)} if sel.keep else None)
        except Exception as e:  # the C may not build yet: that's work in progress, not Light's
            first = str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__
            made.notes.append("the C didn't build or run, so there's nothing to compare with: " + first)
            return made
        made.c_lines = normalise.normalise_c(crun.stdout)
        if crun.timed_out:
            made.notes.append('the C did not finish (timed out)')
            return made
        if unfinished:
            return made   # garbage on the C side: comparing would only blame Light wrongly
        made.agree, made.diff = normalise.compare(made.c_lines, made.pd_lines)
        if made.kind == 'main' and made.agree and run.exit_code != crun.returncode:
            made.agree = False
            made.diff = 'main returned %s in the patch but %s in the C' % (run.exit_code, crun.returncode)
    return made
