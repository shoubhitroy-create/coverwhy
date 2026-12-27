"""Actual Python declaration drift, not runtime introspection or API compatibility proof."""
from __future__ import annotations
import ast
from typing import Optional
from .core import Evidence, Source, definitions, own_nodes, qualified, shape

def callables(s: Source) -> Evidence:
    e, rows = definitions(s)
    for key, fn in rows:
        e.add(key, True, {"declared_callable": True}, fn.lineno)
    return e

def parameters(s: Source) -> Evidence:
    e, rows = definitions(s)
    for key, fn in rows:
        a = fn.args
        positional = a.posonlyargs + a.args
        required = len(positional) - len(a.defaults)
        kw_required = sum(d is None for d in a.kw_defaults)
        # Internal ordered names/kinds/requiredness. No default expressions here.
        signature = (tuple(x.arg for x in a.posonlyargs), tuple(x.arg for x in a.args), required,
                     tuple((x.arg, d is None) for x, d in zip(a.kwonlyargs, a.kw_defaults)),
                     a.vararg is not None, a.kwarg is not None)
        e.add(key, signature, {"positional_only": len(a.posonlyargs), "positional_or_keyword": len(a.args),
            "required_positional": required, "keyword_only": len(a.kwonlyargs), "required_keyword_only": kw_required,
            "variadic_positional": a.vararg is not None, "variadic_keyword": a.kwarg is not None}, fn.lineno)
    return e

def defaults(s: Source) -> Evidence:
    e, rows = definitions(s)
    for key, fn in rows:
        a = fn.args
        positional = a.posonlyargs + a.args
        for arg, value in zip(positional[len(positional)-len(a.defaults):], a.defaults):
            e.add((*key, "pos_default", arg.arg), shape(value), {"default_expression": True}, fn.lineno)
        for arg, value in zip(a.kwonlyargs, a.kw_defaults):
            if value is not None:
                e.add((*key, "kw_default", arg.arg), shape(value), {"default_expression": True}, fn.lineno)
    return e

def annotation_changes(s: Source) -> Evidence:
    e, rows = definitions(s)
    for key, fn in rows:
        a = fn.args
        args = a.posonlyargs + a.args + a.kwonlyargs + ([a.vararg] if a.vararg else []) + ([a.kwarg] if a.kwarg else [])
        for arg in args:
            if arg.annotation is not None:
                e.add((*key, "parameter", arg.arg), shape(arg.annotation), {"annotation_kind": "parameter"}, fn.lineno)
        if fn.returns is not None:
            e.add((*key, "return"), shape(fn.returns), {"annotation_kind": "return"}, fn.lineno)
    return e

def async_contract(s: Source) -> Evidence:
    e, rows = definitions(s)
    for key, fn in rows:
        state = "async" if isinstance(fn, ast.AsyncFunctionDef) else "sync"
        e.add(key, state, {"declaration": state}, fn.lineno)
    return e

def generators(s: Source) -> Evidence:
    e, rows = definitions(s)
    for key, fn in rows:
        y = sum(isinstance(n, (ast.Yield, ast.YieldFrom)) for n in own_nodes(fn))
        state = bool(y)
        e.add(key, state, {"yield_syntax": state, "yield_sites": y}, fn.lineno)
    return e

def descriptors(s: Source) -> Evidence:
    e, rows = definitions(s)
    fixed = {"classmethod": "class_method", "staticmethod": "static_method", "property": "property"}
    for key, fn in rows:
        if len(key) < 2:
            continue
        labels = tuple(fixed[n.id] for n in fn.decorator_list if isinstance(n, ast.Name) and n.id in fixed)
        unresolved = sum(not isinstance(n, ast.Name) or n.id not in fixed for n in fn.decorator_list)
        e.unknown += unresolved
        e.add(key, labels, {"declared_descriptor_markers": list(labels), "other_decorators": unresolved}, fn.lineno)
    return e

def exports(s: Source) -> Evidence:
    e = Evidence(unknown=s.conditional_declarations)
    candidates: list[Optional[ast.expr]] = []
    for node in s.tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) and node.targets[0].id == "__all__":
            candidates.append(node.value)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "__all__":
            candidates.append(node.value)
        elif any(isinstance(x, ast.Name) and x.id == "__all__" for x in ast.walk(node)):
            e.unknown += 1
    # Any later mutation/read not resolved means export set is not complete.
    if len(candidates) != 1 or e.unknown:
        e.unknown += 1
        return e
    value = candidates[0]
    if not isinstance(value, (ast.List, ast.Tuple)) or not all(isinstance(x, ast.Constant) and isinstance(x.value, str) for x in value.elts):
        e.unknown += 1
        return e
    for item in value.elts:
        assert isinstance(item, ast.Constant) and isinstance(item.value, str)
        e.add((item.value,), True, {"literal_export": True}, getattr(item, "lineno", None))
    return e

def bases(s: Source) -> Evidence:
    e, rows = definitions(s, True)
    for key, cls in rows:
        value = tuple(shape(x) for x in cls.bases) + tuple(shape(x) for x in cls.keywords)
        e.add(key, value, {"declared_bases": len(cls.bases), "class_keywords": len(cls.keywords)}, cls.lineno)
    return e

def positional_fields(cls: ast.ClassDef, marker: ast.expr) -> Optional[tuple[str, ...]]:
    """Written field names in positional order; None when a deciding setting is not literal."""
    def written(node: Optional[ast.expr], default: bool, name: str = "kw_only") -> Optional[bool]:
        calls = node.keywords if isinstance(node, ast.Call) else []
        if any(k.arg is None for k in calls):
            return None
        values = [k.value for k in calls if k.arg == name]
        if not values:
            return default
        return values[0].value if isinstance(values[0], ast.Constant) and isinstance(values[0].value, bool) else None
    def label(node: ast.expr) -> str:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value.split("[")[0].strip().rsplit(".", 1)[-1]
        return (qualified(node.value if isinstance(node, ast.Subscript) else node) or "").rsplit(".", 1)[-1]
    keyword_only = written(marker, False)
    # With init=False alone the order still binds through __match_args__.
    if written(marker, True, "init") is False and written(marker, True, "match_args") is False:
        return ()
    names: dict[str, None] = {}
    for node in cls.body:
        if not isinstance(node, ast.AnnAssign) or not isinstance(node.target, ast.Name):
            continue
        kind = label(node.annotation)
        if kind == "KW_ONLY":
            keyword_only = True
        elif kind != "ClassVar":
            is_field = isinstance(node.value, ast.Call) and qualified(node.value.func) in ("field", "dataclasses.field")
            own = keyword_only if keyword_only is None or not is_field else written(node.value, keyword_only)
            in_init = written(node.value, True, "init") if is_field else True
            if own is None or in_init is None:
                return None
            if in_init and not own:
                names.setdefault(node.target.id)
    return tuple(names)

def dataclass_fields(s: Source) -> Evidence:
    e, rows = definitions(s, True)
    for key, cls in rows:
        markers = [qualified(x.func if isinstance(x, ast.Call) else x) for x in cls.decorator_list]
        if not any(x in ("dataclass", "dataclasses.dataclass") for x in markers):
            continue
        # A syntactic marker, not proof the decorator resolves to stdlib.
        marker = next(x for x, m in zip(cls.decorator_list, markers) if m in ("dataclass", "dataclasses.dataclass"))
        order = positional_fields(cls, marker)
        if order is None:
            e.unknown += 1
        else:
            e.add((*key, "<positional order>"), order, {"ordered_positional_fields": len(order)}, cls.lineno)
        for node in cls.body:
            if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                e.add((*key, node.target.id), (shape(node.annotation), shape(node.value)),
                      {"annotated_field": True, "has_default_expression": node.value is not None}, node.lineno)
    return e

WORKFLOWS = {
    "callable-inventory": ("Which directly declared callables appeared or disappeared?", callables, "Direct module/class definitions only; dynamic, nested and conditional declarations are not resolved."),
    "parameter-contract": ("Did a callable's declared parameter binding shape change?", parameters, "Names, order, kinds and declared requiredness only; no actual call binding or compatibility guarantee."),
    "default-drift": ("Which matched parameter default expressions changed?", defaults, "Compares AST expression structure, not evaluated defaults or runtime values."),
    "annotation-drift": ("Did declared callable type annotations change?", annotation_changes, "Annotation syntax only, not type resolution or compatibility."),
    "async-contract": ("Did matched callables switch between sync and async declarations?", async_contract, "Syntactic def/async def only, not runtime coroutine behavior."),
    "generator-contract": ("Did matched callables gain or lose own-body yield syntax?", generators, "Nested declarations excluded; no reachability or runtime return-type claim."),
    "descriptor-contract": ("Did class method/property binding markers change?", descriptors, "Recognizes direct built-in marker spellings only; decorator aliasing or replacement is unknown."),
    "explicit-exports": ("Which literal __all__ export names changed?", exports, "One sole-target literal list/tuple assignment only; observed aliases and other direct __all__ references are inconclusive. Indirect dynamic runtime behavior is not resolved."),
    "inheritance-declarations": ("Did a class's declared base/keyword expressions change?", bases, "No class loading, MRO resolution or semantic inheritance claim."),
    "dataclass-fields": ("Which explicitly marked dataclass field declarations changed?", dataclass_fields, "Matches literal dataclass decorator spellings and direct annotated members; ClassVar/InitVar and actual generated constructor semantics are not resolved."),
}
