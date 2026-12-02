"""Small rewrites of the IR before it becomes boxes.

- lift_returns: a Pd spine always goes on to the next statement, so an early 'return'
  inside an if is rewritten: 'if (c) { ...; return a; } rest' -> 'if (c) {...; return a;}
  else { rest }'. cprint folds it back.
- split_printf: one printf per output line ([print] always ends the line).
- implicit_main_return: main without a final return returns 0 (C99).
- count_calls: how many places call each function (1 -> a [pd f] subpatch, more -> f.pd).
- check: things v0 can't do yet, as ir.Unsupported problems.
"""

from __future__ import annotations

import copy

from . import ir


def _ends_in_return(stmts: list[ir.Stmt]) -> bool:
    if not stmts:
        return False
    last = stmts[-1]
    if isinstance(last, ir.Return):
        return True
    if isinstance(last, ir.If):
        return _ends_in_return(last.then) and _ends_in_return(last.els)
    return False


def _has_return(stmts: list[ir.Stmt]) -> bool:
    """A return anywhere in these statements, in nested ifs too (loops can't hold one)."""
    for s in stmts:
        if isinstance(s, ir.Return):
            return True
        if isinstance(s, ir.If) and (_has_return(s.then) or _has_return(s.els)):
            return True
    return False


def lift_returns(stmts: list[ir.Stmt]) -> list[ir.Stmt]:
    """Pd has no jump out of a function: a statement after an if whose branch may return
    must not run on that path. So the statements after such an if go into every branch that
    doesn't end in a return (nested ifs the same way), and every return ends its path."""
    out: list[ir.Stmt] = []
    for i, s in enumerate(stmts):
        if isinstance(s, ir.If):
            s = copy.copy(s)
            rest = stmts[i + 1:]
            if _has_return(s.then) or _has_return(s.els):
                s.then = lift_returns(s.then + ([] if _ends_in_return(s.then) else rest))
                s.els = lift_returns(s.els + ([] if _ends_in_return(s.els) else rest))
                out.append(s)
                return out
            s.then = lift_returns(s.then)
            s.els = lift_returns(s.els)
            out.append(s)
        elif isinstance(s, (ir.While, ir.For)):
            s = copy.copy(s)
            s.body = lift_returns(s.body)
            out.append(s)
        elif isinstance(s, ir.Return):
            out.append(s)
            return out  # anything after a return never runs
        else:
            out.append(s)
    return out


def _split_fmt(fmt: str) -> list[str]:
    parts = fmt.split('\n')
    if parts and parts[-1] == '':
        parts.pop()
    return parts or ['']


def _conversions(fmt: str) -> int:
    n, i = 0, 0
    while i < len(fmt):
        if fmt[i] == '%':
            if fmt[i + 1:i + 2] == '%':
                i += 2
                continue
            n += 1
        i += 1
    return n


def split_printf(stmts: list[ir.Stmt]) -> list[ir.Stmt]:
    out: list[ir.Stmt] = []
    for s in stmts:
        if isinstance(s, ir.Printf) and s.fmt.count('\n') > 1:
            args = list(s.args)
            for line in _split_fmt(s.fmt):
                k = _conversions(line)
                out.append(ir.Printf(line + '\n', args[:k], src=s.src))
                args = args[k:]
            out[-1].partial = not s.fmt.endswith('\n')
        elif isinstance(s, ir.Printf):
            s.partial = not s.fmt.endswith('\n')
            out.append(s)
        else:
            out.append(_map_children(s, split_printf))
    return out


def _map_children(s: ir.Stmt, fn) -> ir.Stmt:
    if isinstance(s, ir.If):
        s = copy.copy(s)
        s.then, s.els = fn(s.then), fn(s.els)
    elif isinstance(s, (ir.While, ir.For)):
        s = copy.copy(s)
        s.body = fn(s.body)
    return s


LINE = 'printf.line'   # the line printfs without a final \n are writing (not a C name)


def pending_lines(prog: ir.Program):
    """Pd's [print] prints whole lines, so when a printf in the program doesn't end with \\n,
    the line being written is kept in a string, LINE: such a printf adds its text to it, and
    each printf that ends a line prints LINE first and empties it."""
    if not any(isinstance(s, ir.Printf) and getattr(s, 'partial', False) for f in prog.functions for s in _flat(f.body)):
        return
    t = ir.Ptr(ir.Prim('char'))
    prog.globals.insert(0, ir.Decl(LINE, t, ir.Lit('', type=t)))

    def rewrite(stmts):
        out = []
        for s in stmts:
            if isinstance(s, ir.Printf):
                line = ir.Var(LINE, type=t)
                if getattr(s, 'partial', False):
                    out.append(ir.Assign(line, '=', ir.Format('%s' + s.fmt, [line] + list(s.args), type=t),
                                         src=s.src))
                else:
                    p = ir.Printf('%s' + s.fmt, [line] + list(s.args), src=s.src)
                    p.partial = False
                    out += [p, ir.Assign(ir.Var(LINE, type=t), '=', ir.Lit('', type=t), src=s.src)]
            else:
                out.append(_map_children(s, rewrite))
        return out
    for f in prog.functions:
        f.body = rewrite(f.body)


def implicit_main_return(f: ir.Function):
    if f.name == 'main' and not _ends_in_return(f.body):
        f.body = f.body + [ir.Return(ir.Lit(0, type=ir.Prim('int')))]


def _walk_exprs(stmts):
    for s in stmts:
        for e in _stmt_exprs(s):
            yield from _expr_nodes(e)
        for child in _child_blocks(s):
            yield from _walk_exprs(child)


def _child_blocks(s):
    if isinstance(s, ir.If):
        return [s.then, s.els]
    if isinstance(s, ir.While):
        return [s.body]
    if isinstance(s, ir.For):
        return [[x for x in (s.init, s.step) if x is not None], s.body]
    return []


def _stmt_exprs(s):
    if isinstance(s, ir.Decl):
        return [s.init] if s.init is not None else []
    if isinstance(s, ir.Assign):
        return [s.target] + ([s.value] if s.value is not None else [])
    if isinstance(s, ir.ExprStmt):
        return [s.expr]
    if isinstance(s, ir.Printf):
        return list(s.args)
    if isinstance(s, ir.Assert):
        return [s.cond]
    if isinstance(s, ir.If):
        return [s.cond]
    if isinstance(s, ir.While):
        return [s.cond]
    if isinstance(s, ir.For):
        return [s.cond] if s.cond is not None else []
    if isinstance(s, ir.Return):
        return [s.value] if s.value is not None else []
    return []


def _expr_nodes(e):
    if e is None:
        return
    yield e
    for c in _expr_children(e):
        yield from _expr_nodes(c)


def _expr_children(e):
    if isinstance(e, ir.Member):
        return [e.base]
    if isinstance(e, ir.Unary):
        return [e.arg]
    if isinstance(e, ir.Binary):
        return [e.left, e.right]
    if isinstance(e, ir.Call):
        return list(e.args)
    if isinstance(e, ir.Cast):
        return [e.arg]
    if isinstance(e, ir.InitList):
        return [v for _, v in e.items]
    if isinstance(e, ir.Cond):
        return [e.cond, e.a, e.b]
    if isinstance(e, ir.Index):
        return [e.base, e.index]
    if isinstance(e, ir.AddrOf):
        return [e.arg]
    if isinstance(e, ir.ArrayInit):
        return list(e.values)
    if isinstance(e, ir.Format):
        return list(e.args)
    return []


def count_calls(prog: ir.Program):
    counts = {f.name: 0 for f in prog.functions}
    for f in prog.functions:
        for e in _walk_exprs(f.body):
            if isinstance(e, ir.Call) and e.func in counts:
                counts[e.func] += 1
    for f in prog.functions:
        f.call_sites = counts[f.name]


def _has_call(e) -> bool:
    return any(isinstance(n, ir.Call) for n in _expr_nodes(e))


def check(prog: ir.Program) -> list[tuple[str, int, str]]:
    """Problems v0 can't translate yet (beyond what cfront already rejects)."""
    problems = []
    known = {f.name for f in prog.functions} | {'strlen'}   # (strlen: c2pd writes it as boxes)

    def where(s):
        return (s.src.file, s.src.line) if s and s.src else ('?', 0)

    def visit(stmts, fn):
        for s in stmts:
            for e in _stmt_exprs(s):
                for n in _expr_nodes(e):
                    if isinstance(n, ir.Binary) and n.op in ('&&', '||') and (_has_call(n.left) or _has_call(n.right)):
                        problems.append(where(s) + ("'%s' with a function call inside isn't supported yet "
                                                    "(Pd would run both sides)" % n.op,))
                    if isinstance(n, ir.Call) and n.func not in known:
                        problems.append(where(s) + ("calls %s(), which isn't defined in these files" % n.func,))
                    if isinstance(n, ir.Call) and n.func == fn.name:
                        problems.append(where(s) + ('%s() calls itself; recursion isn\'t supported yet' % fn.name,))
            if isinstance(s, ir.Printf) and getattr(s, 'partial', False):
                problems.append(where(s) + ("a printf that doesn't end with \\n prints part of a line, and "
                                            "Pd's [print] prints whole lines only: end it with \\n",))
            if isinstance(s, (ir.While, ir.For)) and any(isinstance(x, ir.Return) for x in _flat(s.body)):
                problems.append(where(s) + ('return inside a loop isn\'t supported yet',))
            for child in _child_blocks(s):
                visit(child, fn)

    for f in prog.functions:
        visit(f.body, f)
        for p in f.params:
            if not (ir.is_int(p.type) or ir.is_float(p.type) or ir.is_struct(p.type) or ir.is_str(p.type)
                    or ir.is_array(p.type)):
                problems.append(((f.src.file if f.src else '?'), (f.src.line if f.src else 0),
                                 "parameter %s of %s(): type %s isn't supported yet" % (p.name, f.name, ir.c_name(p.type))))
    return problems


def _flat(stmts):
    for s in stmts:
        yield s
        for child in _child_blocks(s):
            yield from _flat(child)


def missing_returns(prog: ir.Program) -> list[str]:
    """Functions that should return a value but can reach their end without one (a lesson
    you haven't finished: the C then returns garbage, the patch returns nothing)."""
    out = []
    for f in prog.functions:
        void = isinstance(f.ret, ir.Prim) and f.ret.name == 'void'
        if not void and f.name != 'main' and not _ends_in_return(f.body):
            out.append(f.name)
    return out


def prepare(prog: ir.Program) -> ir.Program:
    """All passes, in order. Raises ir.Unsupported with every problem found."""
    for f in prog.functions:
        implicit_main_return(f)
        f.body = split_printf(lift_returns(f.body))
    pending_lines(prog)
    count_calls(prog)
    problems = check(prog)
    if problems:
        raise ir.Unsupported(problems)
    return prog
