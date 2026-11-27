"""Run a patch in vanilla Pd without a window and collect what it printed.

plugdata's own Pd can't quit when told to (its s_inter.c turns 'pd quit' into a no-op), so
tests use vanilla Pd ('pacman -S pd'). With -batch, Pd runs every loadbang while opening
the patch, then the -send messages, then its scheduler until 'pd quit' (s_main.c:449-461,
m_sched.c:737-742). With -nogui, [print] writes to stderr without a 'verbose' prefix.

What the c.* boxes print:
- [c.printf] is [print stdout]: one 'stdout: ...' line per printf;
- a lesson test's checks print through [print test]: 'test: RUN ...', 'test: PASS ...';
- [c.exit] is [print exit]: 'exit: N' when main returns;
- a patch made with --autorun ends with [print light-done]: 'light-done: bang'.

PdRun.lines keeps the program's lines in the order Pd printed them: the stdout lines
without 'stdout: ' and the test lines whole ('test: ...'), as light/normalise.py wants them.
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

ERROR_MARKS = ('error:', "couldn't create", 'stack overflow', 'connection failed',
               'cannot connect', 'multiply defined', 'syntax error', 'bad arguments')


@dataclass
class PdRun:
    stdout: list[str] = field(default_factory=list)   # program lines, 'stdout: ' removed
    exit_code: int | None = None                       # from 'exit: N'; None if never reached
    done: bool = False                                 # 'light-done: bang' seen
    errors: list[str] = field(default_factory=list)    # Pd's complaints, in order
    raw: str = ''                                      # everything Pd printed
    timed_out: bool = False
    returncode: int | None = None
    lines: list[str] = field(default_factory=list)     # stdout lines (no prefix) and
                                                       # 'test: ...' lines, in order

    @property
    def ok(self) -> bool:
        return not self.errors and not self.timed_out


def find_pd() -> str | None:
    return shutil.which('pd')


def parse_output(text: str) -> PdRun:
    run = PdRun(raw=text)
    for line in text.splitlines():
        if line.startswith('stdout: ') or line == 'stdout:':
            run.stdout.append(line[len('stdout: '):])
            run.lines.append(line[len('stdout: '):])
        elif line.startswith('test: ') or line == 'test:':
            run.lines.append(line)
        elif line.startswith('exit: '):
            try:
                run.exit_code = int(float(line[len('exit: '):].split()[0]))
            except (ValueError, IndexError):
                run.errors.append(line)
        elif line.startswith('light-done:'):
            run.done = True
        elif any(m in line for m in ERROR_MARKS):
            run.errors.append(line)
    return run


def else_build() -> Path | None:
    """Where tools/build_else.sh put ELSE for vanilla Pd, if it did (LIGHT_ELSE_PD overrides)."""
    import os
    base = os.environ.get('LIGHT_ELSE_PD') or os.path.join(
        os.environ.get('XDG_CACHE_HOME') or os.path.expanduser('~/.cache'), 'light', 'else-pd')
    p = Path(base)
    return p if (p / 'else' / 'var.pd_linux').is_file() and (p / 'pdluajit.pd_linux').is_file() else None


def run_patch(patch, timeout: float = 20, paths=(), pd: str | None = None, libs=()) -> PdRun:
    """Open patch in 'pd -batch' and return what it printed. paths: extra search folders
    (-path); libs: libraries to load first (-lib); -noprefs and -nostdpath keep the user's
    own Pd setup out of the test."""
    pd = pd or find_pd()
    if not pd:
        raise FileNotFoundError("vanilla Pd ('pd') isn't installed: sudo pacman -S pd")
    patch = Path(patch).resolve()
    cmd = [pd, '-nogui', '-batch', '-noprefs', '-nostdpath', '-stderr']
    for p in paths:
        cmd += ['-path', str(p)]
    for lib in libs:
        cmd += ['-lib', str(lib)]
    cmd += ['-open', str(patch), '-send', 'pd quit']
    try:
        proc = subprocess.run(cmd, cwd=patch.parent, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or b'').decode('utf-8', 'replace')
        run = parse_output(out)
        run.timed_out = True
        return run
    run = parse_output(proc.stdout.decode('utf-8', 'replace'))
    run.returncode = proc.returncode
    return run
