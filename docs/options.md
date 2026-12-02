# Light options

Every way to change what Light writes: the command line, the box style, and the settings.

## The command

```sh
light coord.c                 # one file -> light/coord.pd
light coord                   # the same, without .c
light .                       # every .c file in this folder -> light/main.pd
light coord.c coord_new.c     # several files -> one patch, named after the first
```

What kind of patch you get depends on the program:

| The C has | The patch |
|---|---|
| munit tests (a lesson's `main.c`) | A test runner: a `[bang(` for each test and one for all of them. PASS and FAIL lines go to the console. |
| a `main()` | A `[bang(` that runs `main()`. |
| only functions | The functions side by side. Each has a `[bang(` that calls it with example values (1, 2, 3, …), and a box under it shows what it returned. |

After writing the patch, Light checks its own work. It runs the patch in vanilla Pd without a window and the same C natively (gcc, 32-bit, like the lessons), then compares what they print. If they differ, it prints `LIGHT BUG` and a diff. Your code failing its own tests is fine: the patch just fails in the same way.

## Flags

| Flag | What it does |
|---|---|
| `--main` | Only for files with only functions (no `main()`, no tests). Instead of example values, the patch runs from the folder's own `main.c`, as the C does: its munit tests, or its `main()`. Only the tests that reach the chosen file's functions are kept, so `light coord_new.c --main` gives `coord_new.pd` with just that file's tests. The check runs the same tests natively. Same as `--set driver=main`. |
| `--flat` | Everything open on one canvas, with no subpatches. Each function's body is laid out where it is called, and each test sits on the main canvas. Same as `--set functions=inline --set tests=inline`. |
| `--vanilla` | Box style: plain Pd boxes only, with no `c.*` boxes. Written to `light/vanilla/`. Same as `--set vocabulary=vanilla`. |
| `--else` | Box style: ELSE objects where one fits, `c.*` boxes for the rest. Written to `light/else/`. Same as `--set vocabulary=else`. |
| `--open` | Opens the patch in plugdata afterwards. |
| `--no-check` | Skips running the patch and the C. |
| `--force` | Overwrites a patch you edited by hand. Without it, Light refuses and names the files. |
| `-o DIR`, `--out DIR` | Writes somewhere other than `<folder of the first file>/light`. |
| `--name NAME` | Names the main patch: by default `main` for a folder or tests, otherwise the first file's name. |
| `--set KEY=VALUE` | Changes one setting for this run (see below). Use it several times for several settings. |

The flags combine. For example, `light coord.c --flat --vanilla` writes `light/vanilla/coord.pd` in plain Pd with everything open.

## Box styles (`vocabulary`)

The same C can be drawn in three ways:

| Style | What the boxes are | Good for | Limits |
|---|---|---|---|
| `c` (default) | Light's own `c.*` abstractions, named after C: `[c.var int $0-x]`, `[c.get $0-x]`, `[c.if]`, `[c.for]`, `[c.printf]`, … Inside are plain vanilla objects. | Reading the patch like the C. plugdata's Compiled mode and Heavy accept it. You can open any box to see how it's built. | The `c.*` boxes are copied next to the patch. |
| `vanilla` | Plain Pd only: `[v $0-x]` for variables, `[unpack]`/`[pack]` for structs, `[sel]` for `if`, `[until]` for loops, `[print]`. | Seeing the most Pd-like version, and running it anywhere, with no extra files. | Reads less like C. `[value]` isn't on Heavy's list, so this style isn't for Compiled mode. |
| `else` | ELSE objects where one matches a C construct (plugdata ships ELSE), `c.*` boxes for the rest. | Seeing how plugdata's bundled library expresses the same thing. | ELSE boxes are compiled code you can't open, and Compiled mode and Heavy don't take them. |

`docs/rules.md` lists what each C construct becomes in each style.

## Settings

Settings come from these places, and later ones win:

1. Light's defaults.
2. `~/.config/light/light.toml`.
3. A `light.toml` found by searching upward from the C file.
4. `--set KEY=VALUE` and the flags above.

`light settings` shows the value of every setting and where it came from.

| Setting | Default | Values | What it changes |
|---|---|---|---|
| `vocabulary` | `c` | `c`, `vanilla`, `else` | The box style (above). |
| `driver` | `examples` | `examples`, `main` | What runs a file with only functions: a `[bang(` per function with example values, or the folder's `main.c` (`--main`). |
| `functions` | `auto` | `auto`, `subpatch`, `file`, `inline` | `auto`: a function called from one place becomes a `[pd name]` subpatch, and one called from more places becomes its own `name.pd` abstraction. `subpatch` and `file` always give one or the other. `inline` lays the body out where it's called. |
| `tests` | `subpatch` | `subpatch`, `inline` | A lesson's tests: each in a `[pd test]` subpatch, or on the main canvas. |
| `comments` | `true` | `true`, `false` | Puts each C line as a comment beside its boxes. |
| `loop_limit` | `100000` | a number | The most times one loop may run before Light stops it, so a loop bug can't freeze Pd. |
| `layout.row` | `40` | pixels | The distance from one row of boxes to the next. |
| `layout.gap` | `20` | pixels | The space between neighbouring boxes. |
| `layout.origin_x`, `layout.origin_y` | `20` | pixels | Where the first box goes. |
| `layout.font` | `12` | a font size | The patch font size. |
| `layout.iolet_px` | `30` | pixels | The minimum width per inlet or outlet for boxes that have several. |

A `light.toml` uses the same names, with the `layout.` ones in a table:

```toml
vocabulary = "vanilla"
functions = "inline"
tests = "inline"
comments = true

[layout]
row = 40
gap = 20
```

An unknown setting, or a value that isn't one of the choices above, stops Light with a message that says which setting and where it came from.

## Where the files go

| Style | Folder |
|---|---|
| `c` | `<folder of the first file>/light/` |
| `vanilla` | `<folder>/light/vanilla/` |
| `else` | `<folder>/light/else/` |

So the three versions of one file sit side by side. Next to the main patch go the struct files (`struct.T.pd`, `struct.T.get.pd` and `struct.T.set.pd`, for the `c` and `else` styles), the functions that became their own files, and the `c.*` boxes the patch uses.

The lesson runner only compiles the `.c` files at the top of a lesson folder, so `light/` never gets in its way.
