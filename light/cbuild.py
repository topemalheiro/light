"""Build and run C the way the lessons are built: the native reference run.

The model is Training Code/scripts/lesson.sh, its build() function and its run section:
- every .c is compiled on its own, 'gcc -std=gnu17 <common> -c f.c -o <out>/f.c.o', and the
  objects are linked with 'gcc <common> *.o -lm -o <out>/lesson', where <common> is
      -g -O0 -Wall -fno-omit-frame-pointer -fsanitize=address,undefined
      -fno-sanitize-recover=undefined -I<dir>... [-m32]
  boot.dev's chapters of the C course (1-11) build 32-bit, since boot.dev runs C as 32-bit
  WebAssembly and some tests expect 4-byte pointers, and with -Wall only, since boot.dev's
  own test code trips -Wextra (lesson.sh adds -Wextra for the later chapters:
  extra_warnings=True);
- the program runs with ASAN_OPTIONS=detect_leaks=0:print_summary=1 when it's 32-bit
  (LeakSanitizer doesn't run there; detect_leaks=1 otherwise) and
  UBSAN_OPTIONS=print_stacktrace=1.

lesson_build() builds a lesson folder: its top-level *.c files plus light/shim/light_munit.c,
with light/shim before the lesson folder on the include path, so a lesson's
'#include "munit.h"' gets Light's stand-in instead of the lesson harness. The stand-in prints
the 'test: ...' lines the generated patch prints. Light only reads lesson folders: the build
goes to out_dir, which may not be inside the lesson folder.
"""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SHIM = REPO / 'light' / 'shim'
LIGHT_MUNIT = SHIM / 'light_munit.c'

CC = 'gcc'
CFLAGS = ['-std=gnu17']
SANITIZE = ['-fsanitize=address,undefined', '-fno-sanitize-recover=undefined']


class BuildError(Exception):
    """The compiler or linker failed. message: one line, with the first error in it.
    output: everything the compiler printed in this build, warnings from the files before
    included, ending with the failure. command: the failing command line."""

    def __init__(self, message: str, output: str = '', command: list[str] | None = None):
        self.message = message
        self.output = output
        self.command = command
        super().__init__(message + ('\n' + output.rstrip('\n') if output.strip() else ''))


def first_error(output: str) -> str:
    """The first error in compiler output, its file named without the folder:
    "main.c:5:3: error: unknown type name 'point_t'", or a linker's undefined reference."""
    for line in output.splitlines():
        if 'error:' in line or 'undefined reference' in line:
            m = re.match(r'(.*?\.[ch]):\d', line)
            if m:
                line = os.path.basename(m.group(1)) + line[len(m.group(1)):]
            return line.strip()
    return ''


@dataclass
class CRun:
    stdout: list[str] = field(default_factory=list)  # what the program printed, line by line
    returncode: int | None = None                    # None when it timed out; -N for signal N
    timed_out: bool = False
    stderr: str = ''                                 # sanitizer reports and the like

    @property
    def ok(self) -> bool:
        return not self.timed_out and self.returncode == 0


def common_flags(include_dirs=(), m32: bool = True, extra_warnings: bool = False) -> list[str]:
    """lesson.sh's 'common' flags, used for compiling and for linking."""
    flags = ['-g', '-O0', '-Wall'] + (['-Wextra'] if extra_warnings else [])
    flags += ['-fno-omit-frame-pointer', *SANITIZE]
    flags += ['-I' + str(Path(d).resolve()) for d in include_dirs]
    return flags + (['-m32'] if m32 else [])


def run_env(m32: bool) -> dict[str, str]:
    """The sanitizer settings lesson.sh runs a lesson with."""
    return {'ASAN_OPTIONS': 'detect_leaks=%d:print_summary=1' % (0 if m32 else 1),
            'UBSAN_OPTIONS': 'print_stacktrace=1'}


def _text(data) -> str:
    if data is None:
        return ''
    if isinstance(data, str):
        return data
    return data.decode('utf-8', 'replace')


def split_lines(data) -> list[str]:
    """Program output -> lines, split at '\\n' only; a last line without its '\\n' still
    counts, and printf("\\n") is one empty line."""
    text = _text(data)
    if not text:
        return []
    lines = text.split('\n')
    if lines[-1] == '':
        lines.pop()
    return lines


def _object_name(src: Path, used: set[str]) -> str:
    name = src.name + '.o'  # lesson.sh: "$objdir/$(basename "$f").o"
    n = 1
    while name in used:     # two sources with the same name from different folders
        n += 1
        name = '%d-%s.o' % (n, src.name)
    used.add(name)
    return name


def _call(cmd: list[str], what: str, log: list[str], timeout: float):
    try:
        proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, timeout=timeout)
    except FileNotFoundError:
        raise BuildError("%s: %s isn't installed" % (what, cmd[0]), ''.join(log), cmd) from None
    except subprocess.TimeoutExpired as e:
        log.append(_text(e.output))
        raise BuildError('%s: no result after %gs' % (what, timeout), ''.join(log), cmd) from None
    log.append(_text(proc.stdout))
    if proc.returncode != 0:
        first = first_error(log[-1])
        raise BuildError('%s failed%s' % (what, ': ' + first if first else ''), ''.join(log), cmd)


def build(sources, include_dirs, out_dir, m32: bool = True, *, name: str = 'lesson',
          extra_warnings: bool = False, cc: str | None = None, timeout: float = 120) -> Path:
    """Compile and link C sources like lesson.sh; returns the path of the executable
    (<out_dir>/<name>). Everything the compiler printed is also saved in
    <out_dir>/build.log. Raises BuildError (with the compiler's output) on failure."""
    srcs = [Path(s).resolve() for s in sources]
    if not srcs:
        raise BuildError('nothing to build: no C sources')
    for s in srcs:
        if not s.is_file():
            raise BuildError('no such source file: %s' % s)
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    cc = cc or CC
    common = common_flags(include_dirs, m32, extra_warnings)
    log: list[str] = []
    exe = out / name
    try:
        objs, used = [], set()
        cxx = any(s.suffix in ('.cpp', '.cc', '.cxx') for s in srcs)
        for src in srcs:
            obj = out / _object_name(src, used)
            if src.suffix in ('.cpp', '.cc', '.cxx'):   # lesson.sh: g++ -std=c++20 -pedantic-errors
                cmd = ['g++', '-std=c++20', '-pedantic-errors', *common, '-c', str(src), '-o', str(obj)]
            else:
                cmd = [cc, *CFLAGS, *common, '-c', str(src), '-o', str(obj)]
            _call(cmd, 'compiling ' + src.name, log, timeout)
            objs.append(str(obj))
        _call(['g++' if cxx else cc, *common, *objs, '-lm', '-o', str(exe)], 'linking ' + name, log, timeout)
    finally:
        (out / 'build.log').write_text(''.join(log), encoding='utf-8')
    return exe


def is_32bit(exe) -> bool:
    """True for a 32-bit ELF executable (byte 4 of the ELF header, EI_CLASS, is 1)."""
    with open(exe, 'rb') as f:
        head = f.read(5)
    return head[:4] == b'\x7fELF' and head[4:5] == b'\x01'


def run(exe, cwd=None, timeout: float = 10, *, m32: bool | None = None,
        env: dict[str, str] | None = None) -> CRun:
    """Run a built program the way lesson.sh does and collect what it printed. cwd: the
    folder it runs in (lesson.sh uses the lesson folder; None: the executable's folder).
    m32: None reads it from the executable. env: extra environment variables."""
    exe = Path(exe).resolve()
    if m32 is None:
        m32 = is_32bit(exe)
    environ = dict(os.environ)
    environ.update(run_env(m32))
    if env:
        environ.update(env)
    try:
        proc = subprocess.run([str(exe)], cwd=str(cwd) if cwd is not None else str(exe.parent),
                              env=environ, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        return CRun(split_lines(e.stdout), None, True, _text(e.stderr))
    return CRun(split_lines(proc.stdout), proc.returncode, False, _text(proc.stderr))


def lesson_sources(lesson_dir) -> list[Path]:
    """The lesson's own top-level *.c files, as lesson.sh's "$dir"/*.c finds them."""
    d = Path(lesson_dir)
    return sorted(p for p in d.glob('*.c') if p.is_file() and not p.name.startswith('.'))


def lesson_build(lesson_dir, out_dir, m32: bool = True) -> Path:
    """The native reference build of a lesson: its *.c files plus light_munit.c, with the
    shim folder first on the include path. Returns the executable's path; raises
    BuildError when the lesson has no C code or doesn't compile (an unfinished lesson
    often doesn't)."""
    lesson = Path(lesson_dir).resolve()
    if not lesson.is_dir():
        raise BuildError('no such lesson folder: %s' % lesson)
    out = Path(out_dir).resolve()
    if out == lesson or lesson in out.parents:
        raise ValueError('out_dir %s is inside the lesson folder; Light only reads lessons' % out)
    sources = lesson_sources(lesson)
    if not sources:
        raise BuildError('%s has no C files (a quiz or reading lesson)' % lesson)
    return build(sources + [LIGHT_MUNIT], [SHIM, lesson], out, m32=m32)
