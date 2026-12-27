"""Conservative lexical maintenance findings; no CFG, execution, or security verdict."""
from __future__ import annotations
import ast
from collections import Counter
from typing import Optional
from .core import Evidence, Source, Decl, Fn, definitions, nested_nodes, own_nodes, shape, unlisted_scopes

def by_callable(s: Source, collector, module: bool = True, identify=None) -> Evidence:
    """identify adds private site identity, so equal counts of different findings differ."""
    e, rows = definitions(s)
    nothing = ast.Module(body=[], type_ignores=[])
    # A finding outside the listed scopes is unresolved evidence, not a zero.
    e.unknown += sum(any(collector(nothing, nodes).values()) for nodes in unlisted_scopes(s, rows))
    if module:
        counts = collector(s.tree, own_nodes(s.tree))
        if any(counts.values()):
            e.add(("<module>",), counts, counts, 1)
    for key, fn in rows:
        counts = collector(fn, own_nodes(fn))
        if counts:
            e.add(key, counts if identify is None else (counts, identify(own_nodes(fn))), counts, fn.lineno)
    return e

# Absent before Python 3.10 and 3.11, where such source does not parse either.
MATCH_CASE = getattr(ast, "match_case", None)
MATCH_AS = getattr(ast, "MatchAs", None)
TRY = tuple(kind for kind in (ast.Try, getattr(ast, "TryStar", None)) if kind is not None)

def tested_case(n: ast.AST) -> bool:
    """A match case that can fail to match; a bare `case _` or `case name` is the else."""
    if MATCH_CASE is None or MATCH_AS is None or not isinstance(n, MATCH_CASE):
        return False
    guard, pattern = getattr(n, "guard", None), getattr(n, "pattern", None)
    return guard is not None or not (isinstance(pattern, MATCH_AS) and getattr(pattern, "pattern", None) is None)

def complexity(s: Source) -> Evidence:
    def scan(fn, nodes):
        branch = sum(isinstance(n, (ast.If, ast.IfExp, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler)) or tested_case(n) for n in nodes)
        boolean = sum(len(n.values) - 1 for n in nodes if isinstance(n, ast.BoolOp))
        comprehensions = sum(len(n.ifs) + 1 for n in nodes if isinstance(n, ast.comprehension))
        return {"branch_constructs": branch, "boolean_alternatives": boolean, "comprehension_paths": comprehensions}
    return by_callable(s, scan)

def duplicate_declarations(s: Source) -> Evidence:
    e = Evidence(unknown=s.conditional_declarations)
    pending: list[tuple[tuple[str, ...], list[ast.stmt]]] = [((), s.tree.body)]
    while pending:
        prefix, body = pending.pop()
        groups: dict[str, list] = {}
        for n in body:
            if isinstance(n, Decl):
                groups.setdefault(n.name, []).append(n)
        for name, nodes in groups.items():
            key = (*prefix, name)
            if len(nodes) > 1:
                e.add(key, len(nodes), {"same_scope_declarations": len(nodes)}, nodes[0].lineno)
            elif isinstance(nodes[0], ast.ClassDef):
                pending.append((key, nodes[0].body))
    return e

MUTABLE = (ast.List, ast.Dict, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp)

def mutable_defaults(s: Source) -> Evidence:
    e, rows = definitions(s)
    for key, fn in rows:
        values = fn.args.defaults + [d for d in fn.args.kw_defaults if d is not None]
        n = sum(isinstance(x, MUTABLE) for x in values)
        a = fn.args
        positional = a.posonlyargs + a.args
        named = list(zip(positional[len(positional) - len(a.defaults):], a.defaults)) + list(zip(a.kwonlyargs, a.kw_defaults))
        owners = tuple(sorted(arg.arg for arg, value in named if isinstance(value, MUTABLE)))
        e.unknown += any(isinstance(x, MUTABLE)
                         for inner in nested_nodes(fn) if isinstance(inner, Fn)
                         for x in inner.args.defaults + inner.args.kw_defaults)
        if n:
            e.add(key, (n, owners), {"literal_mutable_or_comprehension_defaults": n}, fn.lineno)
    return e

def broad_handlers(s: Source) -> Evidence:
    def scan(fn, nodes):
        bare = sum(isinstance(n, ast.ExceptHandler) and n.type is None for n in nodes)
        broad = sum(isinstance(n, ast.ExceptHandler) and isinstance(n.type, ast.Name) and n.type.id in ("Exception", "BaseException") for n in nodes)
        return {"bare_handlers": bare, "broad_name_handlers": broad} if bare or broad else {}
    return by_callable(s, scan)

def empty_handlers(s: Source) -> Evidence:
    def scan(fn, nodes):
        empty = 0
        for n in nodes:
            if not isinstance(n, ast.ExceptHandler):
                continue
            body = n.body
            if body and all(isinstance(x, ast.Pass) or isinstance(x, ast.Expr) and isinstance(x.value, ast.Constant) and x.value.value is Ellipsis for x in body):
                empty += 1
        return {"pass_or_ellipsis_handlers": empty} if empty else {}
    return by_callable(s, scan)

def own_subtree(body: list[ast.stmt]):
    stack: list[ast.AST] = list(body)
    while stack:
        n = stack.pop()
        if isinstance(n, (*Decl, ast.Lambda)):
            continue
        yield n
        stack.extend(ast.iter_child_nodes(n))

def finally_exits(s: Source) -> Evidence:
    def scan(fn, nodes):
        # Unique AST sites: nested finally blocks can contain the same exit.
        found: dict[int, str] = {}
        for n in nodes:
            if not isinstance(n, TRY):
                continue
            for x in own_subtree(n.finalbody):
                if isinstance(x, (ast.Return, ast.Raise, ast.Break, ast.Continue)):
                    found[id(x)] = type(x).__name__.lower()
        return dict(Counter(found.values())) if found else {}
    return by_callable(s, scan)

def duplicate_dict_keys(s: Source) -> Evidence:
    def repeated(nodes) -> tuple[tuple[str, ...], ...]:
        found = []
        for n in nodes:
            if not isinstance(n, ast.Dict):
                continue
            seen: dict[object, str] = {}
            again = []
            for key in n.keys:
                if isinstance(key, ast.Constant) and isinstance(key.value, (str, bytes, int, float, complex, bool, type(None))):
                    if key.value in seen:
                        again.append(seen[key.value])
                    else:
                        seen[key.value] = shape(key)
            if again:
                found.append(tuple(sorted(again)))
        return tuple(sorted(found))
    def scan(fn, nodes):
        found = repeated(nodes)
        return {"duplicate_literal_keys": sum(map(len, found)), "affected_dict_literals": len(found)} if found else {}
    # The stated limit is own callable bodies; module dictionaries stay outside it.
    return by_callable(s, scan, module=False, identify=repeated)

def async_blocking(s: Source) -> Evidence:
    e, rows = definitions(s)
    modules: dict[str, str] = {}
    conflicts = set()
    known = {"time": {"sleep"}, "subprocess": {"run", "call", "check_call", "check_output"}}
    for node in s.tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in known:
                    name = alias.asname or alias.name
                    if name in modules and modules[name] != alias.name:
                        conflicts.add(name)
                    modules[name] = alias.name
        # Only direct lexical import markers, never import or call the module.
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.ImportFrom, *Decl)):
            conflicts.update(n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store))
            if isinstance(node, Decl):
                conflicts.add(node.name)
            elif isinstance(node, ast.ImportFrom):
                conflicts.update(x.asname or x.name for x in node.names)
    for key, fn in rows:
        if not isinstance(fn, ast.AsyncFunctionDef):
            continue
        nodes = own_nodes(fn)
        a = fn.args
        locals_ = {x.arg for x in a.args+a.posonlyargs+a.kwonlyargs+([a.vararg] if a.vararg else [])+([a.kwarg] if a.kwarg else [])}
        locals_.update(n.id for n in nodes if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store))
        for n in nodes:
            if isinstance(n, (ast.Import, ast.ImportFrom)):
                locals_.update(x.asname or x.name.split(".")[0] for x in n.names)
        counts: Counter[str] = Counter()
        for n in nodes:
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name):
                binding = n.func.value.id
                module = modules.get(binding)
                if module and n.func.attr in known[module]:
                    if binding in locals_ or binding in conflicts:
                        e.unknown += 1
                    else:
                        counts["sleep_calls" if module == "time" else "subprocess_calls"] += 1
        if counts:
            e.add(key, dict(counts), dict(counts), fn.lineno)
    return e

def import_time_calls(s: Source) -> Evidence:
    e = Evidence()
    # Only direct executable expressions/assignments in module body.
    sites = []
    statements = []
    for node in s.tree.body:
        value: Optional[ast.expr]
        if isinstance(node, ast.Expr):
            value = node.value
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            value = node.value
        else:
            continue
        if isinstance(value, ast.Call):
            sites.append(type(node).__name__)
            statements.append(shape(node))
    counts = dict(Counter(sites))
    if sites:
        e.add(("module",), (counts, tuple(statements)), {"direct_top_level_call_sites": len(sites), "expression_or_assignment": counts})
    return e

def after_terminal(s: Source) -> Evidence:
    def scan(fn, nodes):
        parents = [fn] + nodes
        found = set()
        for node in parents:
            for name in ("body", "orelse", "finalbody"):
                body = getattr(node, name, None)
                if not isinstance(body, list):
                    continue
                terminal = False
                for item in body:
                    if not isinstance(item, ast.stmt):
                        continue
                    if terminal:
                        found.add(id(item))
                    if isinstance(item, (ast.Return, ast.Raise, ast.Break, ast.Continue)):
                        terminal = True
        return {"statements_after_direct_terminal": len(found)} if found else {}
    return by_callable(s, scan)

WORKFLOWS = {
    "branch-structure": ("Did selected callable branch constructs increase or decrease?", complexity, "Lexical branch and Boolean constructs only, not cyclomatic complexity, path coverage or runtime cost."),
    "duplicate-declarations": ("Which direct same-scope declarations reuse a name?", duplicate_declarations, "Direct lexical definitions only; overload declarations can be intentional and runtime resolution is not inferred."),
    "literal-mutable-defaults": ("Did literal mutable default expressions appear or disappear?", mutable_defaults, "Literal mutable containers/comprehensions only; factory calls and runtime intent not resolved."),
    "broad-exception-handlers": ("Did bare or broad-name exception handlers change?", broad_handlers, "Bare except and literal Exception/BaseException names only; name binding and intent unknown."),
    "empty-exception-handlers": ("Did pass/ellipsis-only catch blocks change?", empty_handlers, "Observed handler body syntax only; suppression can be intentional."),
    "finally-control-exits": ("Did control transfers inside finally blocks change?", finally_exits, "Static sites that may override prior flow; reachability and behavior not evaluated."),
    "duplicate-literal-keys": ("Did dictionaries gain/lose repeated constant keys?", duplicate_dict_keys, "Primitive constant-key equality only within own callable bodies; dynamic/unpack keys excluded."),
    "async-blocking-markers": ("Did direct potential blocking calls in async declarations change?", async_blocking, "Explicit top-level time/subprocess module imports and direct known attribute calls only; obvious shadowing withheld, monkeypatching unresolved."),
    "module-executable-calls": ("Did direct module-body call statements or assignments change?", import_time_calls, "Does not prove side effects; excludes decorators, class bodies, imports and control-flow execution."),
    "after-terminal-statements": ("Did statements following direct terminal statements in the same block change?", after_terminal, "Lexical direct block observation; no whole-program control-flow or reachability guarantee."),
}
