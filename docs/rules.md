# Light's compiler rules (C → Pd)

How Light turns C into a patch: how it lays boxes out, how it names things, and what each C construct becomes in each of the three box styles. `docs/options.md` covers the options that change these.

## 1. What kind of patch

| The C has | Light writes |
|---|---|
| munit tests (a lesson's `main.c`, read through Light's stand-in `munit.h`) | A test runner. One `[bang(` runs all the tests, and each test also has its own `[bang(`. Each test prints `RUN name`, then a `PASS` or `FAIL` line per assert, through `[print test]`. |
| a `main()` | `main()` as a patch, started by a `[bang(`. Its return value prints as `exit: N`. |
| only functions | The functions side by side. Each has a `[bang(` that calls it with example values (1, 2, 3, …; a struct's fields 1, 2, 3, …), and a box under it shows what it returned. |

Nothing runs when a patch opens. Light's own check adds a `[loadbang]` and a final `[print light-done]`, but only to the temporary copy it runs.

## 2. Layout

- **Grid.** Rows are 40 px apart, neighbouring boxes 20 px apart, and the first box is at (20, 20) (`layout.*` settings).
- **Spine.** Statements run down a column of `[t b b, f 7]` boxes. Each one fires its right outlet first, to the statement hanging off to the right, then its left outlet, down to the next statement.
- **Comments.** Each statement's C line sits beside its spine box as a comment, without its trailing `{` or `;`.
- **Straight cords.** Every box sits straight under the outlet that feeds it.
- **Fans.** When several values go into one box (an `[expr]`, a `[pack]`, a function), a `[t b b …]` fires one column per value, right to left, so the left (hot) inlet gets its value last. The trigger and the join box are widened (`, f N`) until their outlets and inlets line up with the columns.
- **No fan-outs.** An outlet has one cord; a `[t]` splits it when needed.
- **No `[s]`/`[r]`.** Every connection is a visible cord.
- **Upward cords** come only from loops: back into the loop box (`c.*` style), into `[until]`'s stop inlet, or into a counter's `[f]` (plain Pd). They're drawn as right-angle segmented cords around the right side, with at least two points.
- **Box width.** Box width comes from plugdata's font metrics. A box with several inlets or outlets is at least 30 px per inlet or outlet (`layout.iolet_px`).
- **Windows** open big enough for what's in them, up to 1400 × 900.

## 3. Names and storage

- **Variables.** Every C variable is stored under `$0-<name>`, and a struct field under `$0-<name>.<field>`. `$0` keeps it local to its patch or abstraction.
- **Prefixes.** A `[pd]` subpatch shares its parent's `$0`, so names that live in one get a prefix:
  - `fname:` for a function's first copy, and `fname~2:`, `fname~3:` … for further copies;
  - `t1:`, `t2:` … for the tests.
  
  A function laid out inline (`functions=inline`) gets the same prefixes. A name declared twice in one scope becomes `name~2`.
- **Separate files.** A function in its own `name.pd` file has its own `$0` and needs no prefix.

## 4. Functions

- **Where it goes** (`functions` setting):
  - `auto`: a function called from one place becomes a `[pd name]` subpatch at that place, and one called from more places becomes its own `name.pd`. In a functions-only patch, the `[bang(` counts as a call.
  - `subpatch` and `file` force one or the other.
  - `inline` puts the body where it's called, with no box around it.
- **Parameters.** A function's `[inlet]`s are ordered by x, because Pd numbers inlets by position.
  - Parameter 1 goes through `[t b a]`: store it, then run the body.
  - The other parameters go straight into their storage.
  
  The caller's fan fires right to left, so they're all stored before parameter 1 arrives.
- **Returns.**
  - The value goes through `[c.return T]` to the one `[outlet]` (`c` and `else` styles), or straight to the `[outlet]` (plain Pd).
  - Early returns are first rewritten as if/else, so every return ends a branch.
  - Inline, several returns meet in one `[t a]`.

## 5. Expressions

- **One `[expr]`.** A computed value is one `[expr]` fed by a fan of its leaves (variables, fields, calls, `sizeof`). Int leaves are `$i1…` and float leaves are `$f1…`, so `[expr]` does C's integer division where C does.
- **Casts.** A float stored into an int gets `int(…)`, which drops the fraction the way C does. An explicit `(float)` cast gets `float(…)`.
- **Whole-number float literals** are written `(3.0)`. `[expr]` decides int or float for each word of the box, and a lone `3.0` reaches it as the number 3, an int, so `11 / 3.0` would give 3. In parentheses it stays a float.
- **`fabs`.** C's `fabs` is `abs()`, because `[expr]` has no `fabs`. Float asserts become `abs(a - b) <= 1e-06`.
- **Literals.** A literal value is a message box. A struct initializer made only of literals is one message box (`[1 2 0(`); otherwise it's a `[pack]` with the literal fields filled in and the others fed by columns. Fields an initializer leaves out are 0.
- **`&&` and `||`.** They stay inside `[expr]`. Light refuses them when one side calls a function, because `[expr]` evaluates both sides, where C may skip one.

## 6. What each C construct becomes

| C | `c` (default) | `vanilla` | `else` |
|---|---|---|---|
| `int x;` | `[c.var int $0-x]` | nothing; the comment shows it | nothing |
| `int x = e;` | e → `[c.var int $0-x]` | e → `[v $0-x]` | e → `[else/var $0-x]` |
| read `x` | `[c.get $0-x]` | `[v $0-x]`, banged | `[else/var $0-x]`, banged |
| `x = e;`, `x += e;`, `x++` | e → `[c.set $0-x]` (`+=` reads, adds in `[expr]`, writes) | e → `[v $0-x]` | e → `[else/var $0-x]` |
| `struct S s = {…};` | list → `[struct.S $0-s]` | list → `[unpack f f]` → `[v $0-s.x]` `[v $0-s.y]` | list → `[else/var $0-s.x $0-s.y]` |
| read the whole `s` | `[struct.S.get $0-s]` | `[t b b]` → the fields' `[v]`s → `[pack f f]` | `[else/var $0-s.x $0-s.y]`, banged |
| `s = …;` | `[struct.S.set $0-s]` | `[unpack f f]` → the fields' `[v]`s | `[else/var $0-s.x $0-s.y]` |
| `s.x` | `[c.get $0-s.x]` / `[c.set $0-s.x]` | `[v $0-s.x]` | `[else/var $0-s.x]` |
| `if (c) … else …` | `[c.if]`: then hangs from the left outlet, else from the right | `[sel 1 0]` on c's truth (see below) | `[c.if]` |
| `while (c) body` | `[c.while]`: the condition comes back up into its right inlet | `[N(` → `[until]` → c → `[sel 1 0]`: 1 runs the body, 0 goes up into `[until]`'s stop inlet | `[c.while]` |
| `do body while (c);` | `[c.dowhile]` | `[N(` → `[until]` → `[t b b]` (body, then c) → `[sel 1 0]`: 0 stops `[until]` | `[c.dowhile]` |
| `for (init; c; step) body` | `[c.for]`, with init, step and condition hanging from its outlets | `[t b b]`: init, then `[N(` → `[until]` → c → `[sel 1 0]` → `[t b b]`: body, then step | `[c.for]` |
| counted `for (int i = a; i < b; i++)` | `[c.for]` | the count (b − a) → `[until]` → `[f]` × `[+ 1]` counter starting at a → `[t b f f]`: step the counter, store i in `[v $0-i]`, run the body | the count → `[else/loop -offset a]` → `[t b f]`: store i in `[else/var $0-i]`, run the body |
| `printf("x=%d\n", x);` | x → `[x=$1(` → `[c.printf]`; several values → `[pack f f]` first | the same, into `[print stdout]` | x → `[else/format x=%d]` → `[list trim]` → `[c.printf]` |
| `return v;` | v → `[c.return T]` → `[outlet]` | v → `[outlet]` | v → `[c.return T]` → `[outlet]` |
| `return n;` in `main` | `[c.exit]` (prints `exit: n`) | `[print exit]` | `[c.exit]` |
| a test assert | c → `[c.assert]` → `[PASS …(` or `[FAIL …(` → `[print test]` | c → `[sel 1 0]` → the same boxes | `[c.assert]` |
| `sizeof(T)` | `[c.sizeof T N]` (N from the compiler, 32-bit) | `[N(` | `[c.sizeof T N]` |
| a returned value, shown (functions-only patch) | `[t a a]` → `[set $1 $2(` → a message box that keeps showing it, plus `[print name]` | the same | `[else/display]` → `[print name]` |

Rules behind the table:

- **Counted loops.** A `for` counts as a counted loop only when:
  - its init declares an int i;
  - its condition is `i < b` or `i <= b` with an int b;
  - its step is `i++`, `++i` or `i += 1`;
  - the body never assigns i or anything b reads;
  - b calls no function.
  
  b is then the same every round, so counting b − a rounds up front does what C does. ELSE's `[loop]` also needs a whole-number literal start. Every other `for` uses the general loop.
- **Loop limit.**
  - `[c.while]`, `[c.dowhile]` and `[c.for]` stop after `loop_limit` rounds and print `light-error: loop limit reached`.
  - Plain Pd's general loops stop there quietly, because `[N(` caps `[until]` and the gate needed for the message can't be drawn without crossing cords.
  - Counted loops have no limit, because they can't run forever, the same as in C.
- **C truth in plain Pd.** `[sel 1 0]` needs a 0 or 1, so a condition that isn't already a comparison (`while (n)`) is tested as `n != 0` inside its `[expr]`.
- **printf.**
  - The format must end with `\n`: each printf is one line of output.
  - String literals and char literals are written straight into the text.
  - Printing a string or a char variable isn't supported, except `%c` in the `else` style.
  - `c` and `vanilla` print numbers the way Pd does (`%g`: 2.5, 3.66667). ELSE's `[format]` prints them the way C does (`%f`: 2.500000). Light's check compares numbers as 32-bit floats, so both pass.
  - ELSE's format text is one escaped word with C's size modifiers dropped (`%zu` becomes `%u`): Pd's numbers are floats anyway.
- **Structs in `vanilla` and `else`** need no generated files. In `c` style, each struct gets `struct.T.pd` (declare), `struct.T.get.pd` and `struct.T.set.pd`, plus `[c.typedef]` when it has a typedef name.

## 7. The three styles side by side

| | `c` | `vanilla` | `else` |
|---|---|---|---|
| Reads like C | most | least | in between |
| Extra files next to the patch | the `c.*` boxes it uses, struct files | none | the `c.*` boxes it uses |
| plugdata's Compiled mode and Heavy | yes | no (`[value]`) | no (ELSE) |
| Open a box to see inside | yes | — | ELSE boxes are compiled |
| Where Light writes it | `light/` | `light/vanilla/` | `light/else/` |

## 8. Checking

After writing a patch, Light runs it headless in vanilla Pd 0.56 and runs the same C natively (gcc with the lessons' flags, 32-bit). It compares the two outputs after normalising them: numbers as 32-bit floats printed with `%g`, Pd's escapes undone, and whitespace collapsed. A difference is reported as `LIGHT BUG`, with a diff.

- **ELSE style.** Plugdata has ELSE built in, but vanilla Pd doesn't. Run `sh tools/build_else.sh` once; it builds the few ELSE objects Light uses into `~/.cache/light/else-pd`, and the check loads them from there.
- **Unfinished code.** When the C doesn't build yet, or a function can end without returning a value, the comparison is skipped and a note says why.

## 9. Not translated yet

Light stops and lists every place it can't translate yet, each with its file and line:
- pointers and arrays;
- string and char variables (except `%c` in the ELSE style);
- `switch`, `break`, `continue` and `goto`;
- recursion;
- a `return` inside a loop, and an early `return;` in a void function;
- nested structs, and struct fields that aren't numbers;
- calls inside `&&` or `||`.
