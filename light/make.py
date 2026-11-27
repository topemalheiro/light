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
            found = sorted(q for q in p.iterdir() if q.suffix == '.c' and q.is_file())
            if not found:
                raise ir.Unsupported([(str(p), 0, 'no .c files in this folder')])
            files += found
        elif p.is_file():
            files.append(p)
        elif p.with_name(p.name + '.c').is_file():
            files.append(p.with_name(p.name + '.c'))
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


def program(files: list[Path]) -> ir.Program:
    return passes.prepare(cfront.parse_files(files, include_dirs(files)))


def build(paths, settings: dict, out_dir=None, name: str | None = None, force: bool = False) -> Made:
    files, folder = expand(paths)
    prog = program(files)
    kind = c2pd.kind_of(prog)
    if name is None:
        name = 'main' if (folder or kind == 'tests') else files[0].stem
    name = name[:-3] if name.endswith('.pd') else name
    out = Path(out_dir) if out_dir else default_out(files[0], settings)
    written = c2pd.write_output(out, c2pd.generate(prog, settings), force=force, main_name=name + '.pd')
    return Made(out, name, kind, written)


def check(paths, settings: dict, made: Made) -> Made:
    """Run the patch (headless Pd) and the C (native), and compare."""
    from . import cbuild, normalise
    files, _ = expand(paths)
    prog = program(files)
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
            exe = cbuild.build(sources, include_dirs(files), tmp / 'native')
            crun = cbuild.run(exe, cwd=files[0].parent)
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
