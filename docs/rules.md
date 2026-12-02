# Light's compiler rules (C → Pd)

How Light turns C into a patch: how it lays boxes out, how it names things, and what each C construct becomes in each of the three box styles. `docs/options.md` covers the options that change these.

## 1. What kind of patch

| The C has | Light writes |
|---|---|
| munit tests (a lesson's `main.c`, read through Light's stand-in `munit.h`) | A test runner. One `[bang(` runs all the tests, and each test also has its own `[bang(`. Each test prints `RUN name`, then a `PASS` or `FAIL` line per assert, through `[print test]`. |
| a `main()` | `main()` as a patch, started by a `[bang(`. Its return value prints as `exit: N`. |
| only functions | The functions side by side. Each has a `[bang(` that calls it with example values (1, 2, 3, …; a struct's fields 1, 2, 3, …), and a box under it shows what it returned. With `--main`, the folder's `main.c` runs them instead, as in C: a test runner with only the tests that reach these functions (or `main()`). |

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
- **Names Pd already has.** A box finds a built-in object before a file, so a function whose name plugdata already has an object for (vanilla, ELSE, cyclone, pdlua: `swap`, `max`, `f`, `print`, `list` …) gets `fn.` in front of its file name: `[fn.swap]` and `fn.swap.pd`. `light/pd_names.txt` holds the list; `tools/make_pd_names.py` makes it from plugdata's object reference. A C++ namespace's `::` becomes a dot in a file name (`snek.max_memory.pd`), because Windows file names can't contain `:`.
- **Globals.** `light-<name>`, with no `$0` (see section 6). Two file-level `static`s with one name in different files stay apart as `count` and `count~2`. A static local is `light-<function>.<name>`.

## 4. Functions

- **Where it goes** (`functions` setting):
  - `auto`: a function called from one place becomes a `[pd name]` subpatch at that place, and one called from more places becomes its own `name.pd` (`fn.name.pd` when Pd already has an object called `name`: see section 3). In a functions-only patch, the `[bang(` counts as a call.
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
| `char *s = "hi";` (a string is a symbol) | `[symbol hi(` → `[c.svar char* $0-s]` | `[symbol hi(` → `[s $0-s]` | as `c` |
| read `s` | `[c.sget $0-s]` | `[r $0-s]` keeps a `[symbol]` up to date; a bang reads it | as `c` |
| `s = …;` | `[c.sset $0-s]` | `[s $0-s]` | as `c` |
| `c ? a : b` | c → `[c.if]` → a or b → `[t a]` | c → `[sel 1 0]` → a or b → `[t a]` | as `c` |
| `switch` | an if / else-if chain (below) | the same | the same |
| an enum constant (`RED`) | its value, as a number | the same | the same |
| a `const`/`constexpr` global number | its value, as a number | the same | the same |
| `int a[5] = {1, 2};` | `[table $0-a 5]`; `[const 0, 0 1 2(` → `[s $0-a]` | the same | the same |
| `a[i]` | i → `[tabread $0-a]` | the same | the same |
| `a[i] = v;` | `[t b b]`: i → `[tabwrite $0-a]` right inlet, v → left | the same | the same |
| an array parameter `int a[]` / `int *a` | holds the caller's table's name (a symbol); `[set $1(` points its `[tabread]`/`[tabwrite]` at it | the same | the same |
| `&x` (x a number) | `[symbol $0-x]`: the name of x's table | the same; x then lives in `[table $0-x 1]` | the same; x then lives in `[c.var]` |
| `*p` | `p[0]` | the same | the same |
| a global or a `static` local | stored under `light-<name>` (no `$0`: every canvas shares it), set when the program starts | the same | the same |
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
  - A printf that ends with `\n` prints one line. One that doesn't adds to a line that a later printf ends (see *A line printed in pieces* below).
  - String and char literals are formatted into the text when Light translates, widths included (`%5s` of `"ab"` is `   ab`).
  - In `c` and `vanilla`, a value printed with plain `%d`, `%i`, `%u`, `%g` or `%s` goes into the message as it is, and Pd prints numbers its own way (2.5, 3.66667). Any other conversion, or one with flags, a width or a precision (`%f`, `%.2f`, `%5d`, `%03d`, `%x`, `%e`, `%c`, `%-4s`), first goes through `[makefilename <conversion>]`, which formats it with C's own printf into a symbol: `%.2f` of 3.14159 prints `3.14`, as in C.
  - ELSE's `[format]` formats every value itself, the way C does.
  - ELSE's format text is one escaped word with C's size modifiers dropped (`%zu` becomes `%u`): Pd's numbers are floats anyway. `[format]` halves every run of backslashes, so Light doubles the ones in the format text. It halves them in the values too, so when any string or char in the program holds a backslash, printfs with `%s` or `%c` use a message box instead of `[format]`.
  - A message is a list of words, so a run of spaces inside the printed text shows as one space (`[   ab]` prints as `[ ab]`); Light's check collapses spaces on both sides.
- **Strings.** A `char *` is a Pd symbol. A string literal is a `[symbol …(` message, with its spaces escaped. Pd keeps symbols by name only through `[s]`/`[r]`, so string variables use them, hidden inside `[c.svar]`, `[c.sget]` and `[c.sset]` in the `c` and `else` styles. `%s` prints a string, and `%c` of a char variable goes through `[makefilename %c]` (`else`: ELSE's `[format]` does it). `s[i]` reads a char through `[list fromsymbol]` and `[list store]`, and `strlen(s)` is `[list length]`. A string that looks like a number (`"42"`) is built from its character codes with `[list tosymbol]`, because a message box would make it a number. A string holding a tab or a newline is refused: a Pd symbol can't hold one. `assert_string_equal(a, b)` is `[sel]` with b sent into its right inlet first, then a: equal leaves by outlet 0. A string can't contain `$` followed by a digit: in a message box that is always an argument.
- **switch.** A `switch` becomes an if / else-if chain, because Pd has no jumps:
  - each case runs until a `break` or a `return`;
  - a case that falls through gets the next case's statements as well, which is what falling through does;
  - stacked labels (`case 1: case 2:`) are joined with `||`;
  - `default` is the last `else`;
  - a switch value that isn't a plain variable is stored once first, so it's worked out once.
- **`?:`** runs only the chosen side, as in C, so a call on the other side doesn't happen.
- **Comparing two addresses.** `&a == &b` and `&a != &b` (munit's `assert_ptr_equal` and `assert_ptr_not_equal`) are worked out when Light translates: one variable has one address, and two variables never share one. Other pointer comparisons are refused.
- **Arrays and pointers.** A local array is a table, `[table $0-a N]`.
  - **Filling it:** a message sent through `[s $0-a]`. In a message box Pd turns `$0` into `0`, so the name has to come from an object box.
  - **Passing it:** an array passed to a function goes as its table's name, `[symbol $0-a]`. In the function, `[set $1(` points each `[tabread]`/`[tabwrite]` at the caller's table, so writes in the function change the caller's array, as in C.
  - **Pointers:** a pointer to a number is the same kind of name. `&x` is x's table, so a variable whose address is taken lives in a one-cell table in every style, and `*p` is `p[0]`.
  - **Still refused:** pointer arithmetic, comparing pointers, `NULL`, pointers to structs, and arrays of anything but numbers.
- **Globals and statics.** A global, or a `static` inside a function, is stored under `light-<name>`. With no `$0` in the name, every canvas and abstraction of the program shares it. Its first value is set when the program starts: at the top of `main`, on the test runner's spine before the first test, or, in a patch of functions only, by a `[loadbang]` when the patch opens. A static local keeps its value between calls, as in C. An `extern` declaration in a header and the definition in a `.c` file are one global, with the definition's value.
- **A line printed in pieces.** Pd's `[print]` prints whole lines only. When some printf in the program doesn't end with `\n`, Light keeps the line being written in a string, `light-printf.line` (a global, empty at the start):
  - a printf without a final `\n` adds its text to it: `[symbol $1row\ $2:(` makes the old line plus the new text into one symbol, its spaces kept;
  - every printf that ends with `\n` prints that line in front of its own text, then empties it.

  So `printf("row %d:", n); for (...) printf(" %d", i); printf("\n");` prints one line, as in C. Only programs that have such a printf get the extra string.
- **Structs in `vanilla` and `else`** need no generated files. In `c` style, each struct gets `struct.T.pd` (declare), `struct.T.get.pd` and `struct.T.set.pd`, plus `[c.typedef]` when it has a typedef name.

## 7. C++

Files ending in `.cpp` are read as C++20 and checked against `g++ -std=c++20`, 64-bit, the way the C++ lessons build. What C++ adds so far:
- **Namespaces:** a function's name includes them, so `[pd snek::max_memory]`.
- **Overloads:** functions that share a name get their parameter types added (`bytes_needed.int`, `bytes_needed.double`, `bytes_needed.char*`), and each call uses the one clang picked.
- **Small things:** `true` and `false` are 1 and 0; `static_cast<T>(x)` and `T(x)` are casts; `using` declarations, `static_assert` and unnamed parameters are fine; `sizeof(T)` of a struct named without `struct` works, and its value is clang's.
- **Printing:** `std::cout << a << b << '\n'` becomes one printf, and so does `std::endl`. Ints print with `%d`, floats with `%g` (cout's 6 digits), chars with `%c` and strings with `%s`. A `std::format("…{}…", x)` inside it gets the same treatment, and `{{`/`}}` become braces.
- **`std::string`:** a string, so a symbol in Pd. One made from a literal is that literal, and one made from another string is that string; other string operations aren't supported yet.
- **Refused:** a format spec in `std::format` (`{:>5}`, `{:.2f}`): only plain `{}` is translated.

Not yet: classes, member functions, constructors, references, templates, and `std::string`'s own operations.

## 8. The three styles side by side

| | `c` | `vanilla` | `else` |
|---|---|---|---|
| Reads like C | most | least | in between |
| Extra files next to the patch | the `c.*` boxes it uses, struct files | none | the `c.*` boxes it uses |
| plugdata's Compiled mode and Heavy | yes | no (`[value]`) | no (ELSE) |
| Open a box to see inside | yes | — | ELSE boxes are compiled |
| Where Light writes it | `light/` | `light/vanilla/` | `light/else/` |

## 9. Checking

After writing a patch, Light runs it headless in vanilla Pd 0.56 and runs the same C natively (gcc with the lessons' flags, 32-bit). It compares the two outputs after normalising them: numbers as 32-bit floats printed with `%g`, Pd's escapes undone, and whitespace collapsed. A difference is reported as `LIGHT BUG`, with a diff.

- **ELSE style.** Plugdata has ELSE built in, but vanilla Pd doesn't. Run `sh tools/build_else.sh` once; it builds the few ELSE objects Light uses into `~/.cache/light/else-pd`, and the check loads them from there.
- **Unfinished code.** When the C doesn't build yet, or a function can end without returning a value, the comparison is skipped and a note says why.

## 10. Not translated yet

Light stops and lists every place it can't translate yet, each with its file and line:
- pointer arithmetic, comparing pointers, `NULL`, pointers to structs (`p->x`), `&` of a char, function pointers, and arrays of structs or strings;
- changing a string's chars (`s[i] = …`), `strcpy`, `memset`, comparing strings with `==`, and strings holding a tab or a newline;
- a compound assignment with a call inside the index (`a[next()] += 1`), because the index would be worked out twice;
- `break` outside a switch, `continue` and `goto`;
- recursion;
- unions, and stack addresses (`__builtin_frame_address`);
- a `return` inside a loop, and an early `return;` in a void function;
- nested structs, and struct fields that aren't numbers;
- calls inside `&&` or `||`.
