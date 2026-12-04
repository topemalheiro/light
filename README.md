# Light

Light translates C code into Pd patches, and those patches back into C. It is the mirror image of Heavy, which compiles Pd to C/C++.

The patches are made of `c.*` boxes named after C (`[c.for]`, `[c.if]`, `[c.get x]`), so a patch reads like the program it came from. Open one in plugdata and you can watch it run with Detective Mode, which animates every message along its cord in the order it happens.

Detective Mode is a plugdata feature written by Light's author. It's being finished upstream for a coming plugdata release (plugdata-team/plugdata, branch `detective-mode`); until then it's in [the author's plugdata fork](https://github.com/topemalheiro/plugdata).

## Goal

Make programs and Pd easy to understand by watching them run. C goes to Pd and Pd back to C; next, other languages (JavaScript/TypeScript, Python) to Pd and back. Seeing each message travel along its cord, one at a time, shows what a program does faster than reading it, in any of those languages, and it teaches Pd along the way.

Every box inside the `c.*` abstractions is on plugdata's Compiled-mode (Heavy) list. That holds for both plugdata and PgD4S.

## Use it

```
light coord.c        # one file (or just: light coord)  -> light/coord.pd
light .              # every .c file in this folder      -> light/main.pd
light . --open       # ...and open it in plugdata
light . --flat       # everything open in one canvas, no subpatches
light . --vanilla    # plain Pd boxes only        -> light/vanilla/main.pd
light . --else       # ELSE objects where they fit -> light/else/main.pd
```

Every option is in [docs/options.md](docs/options.md). What each C construct becomes in each box style (`c.*`, plain Pd, ELSE), and the layout rules, are in [docs/rules.md](docs/rules.md).

Light works out what kind of patch to write from the program itself:

- **munit tests** (a lesson's main.c): a test runner;
- **a `main()`**: a `[bang(` that runs it;
- **only functions**: the functions side by side, each with a `[bang(` that calls it with example values. What it returns shows in a box under it.

A function called from one place becomes a `[pd name]` subpatch there. One called from more places becomes its own `name.pd` abstraction (`fn.name.pd` when plugdata already has an object called `name`, like `swap` or `max`).

With `--flat` there are no subpatches at all. Each function's body is laid out where it is called, and each test sits on the main canvas. Detective only shows canvases that are open, so this shows everything at once. Group parts yourself afterwards in plugdata: select them, then right-click → Encapsulate (Ctrl+Shift+E). `--flat` is short for `--set functions=inline --set tests=inline`.

`light` is a small wrapper script in `~/.local/bin`. It runs `python3 -m light` with this repo on `PYTHONPATH`, so from this folder `python3 -m light lesson <folder>` does the same.

This writes `<lesson>/light/main.pd`, a test runner with a `[bang(` for each munit test and one for all of them. Next to it go:

- a patch for each function the lesson defines (`new_coord.pd`, …);
- the struct files;
- the `c.*` boxes.

Open `main.pd` in plugdata and click a `[bang(`. The PASS and FAIL lines go to the console. Open a test or a function patch and turn on Detective to watch it run.

The lesson runner only compiles the `.c` files at the top of a lesson folder, so `light/` doesn't interfere with it.

`lesson` also checks Light's own work, in four steps:

1. It runs the patch headless in vanilla Pd.
2. It runs the same tests natively, with gcc and Light's stand-in `munit.h`.
3. It compares the two outputs.
4. If they differ, it prints `LIGHT BUG` and a diff.

Your own code failing its tests is expected while you solve the lesson. The patch just fails in the same way the C does.

Options:

| Option | What it does |
|---|---|
| `--open` | Opens the patch in plugdata. |
| `--flat` | Everything open in one canvas: function bodies and tests laid out inline. |
| `--no-check` | Skips the comparison. |
| `--force` | Overwrites a patch you edited by hand; without it, Light refuses. |
| `--set loop_limit=500` | Changes a setting. |

## Other commands

| Command | What it does |
|---|---|
| `python3 -m light c2pd a.c b.c -o OUT [--autorun]` | Turns C files with a `main()` into `OUT/main.pd`. |
| `python3 -m light run PATCH` | Runs a patch headless in vanilla Pd and prints what it printed. |
| `python3 -m light check PATCH` | Lists every box that plugdata's Compiled mode would reject. |
| `python3 -m light settings` | Shows the settings in effect and where each one came from. |

Settings come from four places, and each overrides the one before: the defaults in `light/settings.py`, `~/.config/light/light.toml`, a `light.toml` found by searching upward from the input, and `--set key=value`.

## Status

**Works** (36 lessons of the C and C++ courses translate and agree with the compiler in all three box styles):

- **C:**
  - `int`/`float`/`char` variables, arithmetic, `if`/`else`, `?:`, `switch`, enums, the three loops, and functions;
  - structs: definition, typedef, initializers, copies, and passing and returning by value;
  - strings, as Pd symbols: literals, `char *` variables, `%s`, `strlen`, `s[i]`, and string asserts;
  - arrays of numbers, as tables, including array parameters;
  - pointers to numbers (`&x`, `*p`);
  - globals and `static` locals;
  - `sizeof`, `printf` (widths and precisions too, and lines printed in pieces), and munit lesson tests;
  - `&a == &b` between variables (munit's pointer asserts), worked out when Light translates.
- **C++** (`.cpp`): the same, plus namespaces, overloading, `bool`, `static_cast`, `std::cout`, `std::format` and `std::string` literals.
- **Three box styles** (`c.*`, `--vanilla`, `--else`), `--flat`, and `--main`: see `docs/options.md` and `docs/rules.md`.

**Not yet:**

- `pd2c` (Pd → C), `score` and `watch`;
- pointers to structs, `NULL`, pointer arithmetic and comparisons, `malloc`, unions, arrays of structs or strings, `break` out of loops, and `continue`;
- C++ classes, references and templates;
- other languages.

Unsupported code stops Light with a list of every problem, each with its file and line.

## Layout of the patches

- **Statements run top to bottom.** A spine of `[t b b, f 7]` boxes carries them. Each statement hangs off a right outlet, and its C line sits beside it as a comment.
- **Cords run straight down.** Every box sits on a fixed grid, directly under the outlet that feeds it.
- **Loops are the only cords that go up.** They are drawn as right-angle segmented cords.
- **No hidden connections.** There are no `[s]`/`[r]`, because Detective only sees cords. There are no fan-outs either; ordering always goes through a `[t]`.
- **Variables are one-cell tables.** Each C variable is a table named `$0-<name>` (a struct gets one per field, `$0-<name>.<field>`), declared with `[c.var]`.
- **Functions:**
  - A function called from one place becomes a `[pd name]` subpatch.
  - A function called from more places, and in lesson mode every function, becomes its own `name.pd`.
  - Inlets go left to right in parameter order.

## Repo layout

| Path | What it holds |
|---|---|
| `light/` | The package: `cfront.py` (C → IR, using libclang), `ir.py`, `passes.py`, `c2pd.py` (IR → patches and layout), `lesson.py`, `pdfile.py` (.pd read/write), `pdgeom.py` (plugdata box geometry, copied from Spite's m4l2pd.py), `runpd.py`, `cbuild.py`, `normalise.py`, `compat.py` and `heavy_compat.py` (the Compiled-mode check), and `shim/` (the stand-in `munit.h`). |
| `abstractions/` | The `c.*` boxes and their help files. |
| `tests/unit/` | The tests: `python3 -m unittest discover -s tests/unit`. Pd tests skip when vanilla Pd (`pd`) isn't installed. The tests on the C course's lessons need `LIGHT_COURSE` set to the course folder, the m4l2pd comparison `LIGHT_M4L2PD`, and the check against both plugdata builds `PGD4S` (the PgD4S folder); each skips without it. |
| `tests/corpus.toml` | The boot.dev lessons Light is tested against. Light only reads them and never stores their answers. |

**Requirements:** Python 3.11 or newer and libclang's Python bindings (Arch: the `clang` package). The headless runs need vanilla Pd (`pd`). Only the standard library is used apart from those.
