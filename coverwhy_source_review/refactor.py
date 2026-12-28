"""Lexical refactoring review for explicitly selected Python files."""
from __future__ import annotations
import ast
from collections import Counter
import io
import re
import tokenize
from .core import Evidence, Source, definitions, own_nodes, qualified, shape, InputError

def substantial_body(fn):
    # Skip trivial declarations and avoid claiming every 'pass' moved.
    if len(own_nodes(fn)) < 10:
        return None
    return tuple(shape(n) for n in fn.body)

def body_relocation(s: Source) -> Evidence:
    e, rows = definitions(s)
    for identity, fn in rows:
        body = substantial_body(fn)
        if body is not None:
            # Exact normalized body as a private identity, declaration as value.
            e.add(body, identity, {"substantial_identical_body": True}, fn.lineno)
    return e

def mutable_class_state(s: Source) -> Evidence:
    e, rows = definitions(s, True)
    for key, cls in rows:
        # Class-body direct initializers, not self writes, constructor defaults or execution.
        for node in cls.body:
            targets = []
            value = None
            if isinstance(node, ast.Assign):
                targets, value = node.targets, node.value
            elif isinstance(node, ast.AnnAssign):
                targets, value = [node.target], node.value
            if isinstance(value, ast.List):
                kind = "list"
            elif isinstance(value, ast.Dict):
                kind = "dictionary"
            elif isinstance(value, ast.Set):
                kind = "set"
            else:
                continue
            for target in targets:
                if not isinstance(target, ast.Name):
                    e.unknown += 1
                    continue
                e.add((*key, target.id), shape(value),
                      {"literal_mutable_initializer": kind}, node.lineno)
    return e

def explicit_raises(s: Source) -> Evidence:
    e, rows = definitions(s)
    for key, fn in rows:
        counts: Counter[tuple[str, ...]] = Counter()
        for node in own_nodes(fn):
            if not isinstance(node, ast.Raise):
                continue
            if node.exc is None:
                counts[("reraises",)] += 1
                continue
            spelling = qualified(node.exc.func if isinstance(node.exc, ast.Call) else node.exc)
            if spelling is None:
                e.unknown += 1
            else:
                counts[("named_target",spelling)] += 1
        for name, count in counts.items():
            e.add((*key,*name), count, {"raise_kind":name[0],"sites":count},fn.lineno)
    return e

def context_open(s: Source) -> Evidence:
    e, rows = definitions(s)
    for key, fn in rows:
        sites = own_nodes(fn)
        called = {id(n) for n in sites if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "open"}
        managed = {id(item.context_expr) for n in sites if isinstance(n,(ast.With,ast.AsyncWith)) for item in n.items
                   if id(item.context_expr) in called}
        if called:
            counts={"direct_open_call_sites":len(called),"direct_with_context_sites":len(managed),"other_open_sites":len(called-managed)}
            e.add(key,counts,counts,fn.lineno)
    return e

def instance_writes(s: Source) -> Evidence:
    e, rows = definitions(s)
    for key, fn in rows:
        if len(key)<2:
            continue
        positional = fn.args.posonlyargs+fn.args.args
        if not positional or positional[0].arg!="self":
            continue
        counts=Counter(n.attr for n in own_nodes(fn) if isinstance(n,ast.Attribute) and isinstance(n.ctx,ast.Store)
                       and isinstance(n.value,ast.Name) and n.value.id=="self")
        for name,count in counts.items():
            e.add((*key,name),count,{"assignment_sites":count,"initializer":key[-1]=="__init__"},fn.lineno)
    return e

def scope_declarations(s: Source) -> Evidence:
    e,rows=definitions(s)
    for key,fn in rows:
        for n in own_nodes(fn):
            if isinstance(n,(ast.Global,ast.Nonlocal)):
                kind="global" if isinstance(n,ast.Global) else "nonlocal"
                for name in n.names:
                    compound=(*key,name,kind)
                    # repeated equivalent declaration statements do not make ambiguity.
                    if compound not in e.records:
                        e.add(compound,True,{"scope_declaration":kind},fn.lineno)
    return e

def docstrings(s: Source) -> Evidence:
    e=Evidence(unknown=s.conditional_declarations)
    for key,node in [((),s.tree),*s.definitions.items()]:
        if any(key[:n] in s.duplicates for n in range(1,len(key)+1)):
            e.ambiguous.add(key)
            continue
        assert isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        raw=ast.get_docstring(node,clean=False)
        if raw is not None:
            e.add(key,raw,{"docstring_declared":True,"characters":len(raw)},getattr(node,"lineno",1))
    return e

_TODO = re.compile(r"\b(TODO|FIXME|HACK|XXX)\b", re.ASCII)
def debt_markers(s: Source) -> Evidence:
    e=Evidence()
    counts: Counter[str]=Counter()
    try:
        for t in tokenize.generate_tokens(io.StringIO(s.text).readline):
            if t.type==tokenize.COMMENT:
                counts.update(_TODO.findall(t.string))
    except (tokenize.TokenError,IndentationError):
        raise InputError("Source tokenization failed") from None
    for name,count in counts.items():
        e.add((name,),count,{"marker_kind":name,"mentions":count})
    return e

def import_bindings(s: Source) -> Evidence:
    e=Evidence()
    names: dict[str,set[tuple[str,...]]]={}
    for n in s.tree.body:
        if isinstance(n,ast.Import):
            for alias in n.names:
                bound=alias.asname or alias.name.split(".")[0]
                # 'import a.b' and 'import a.c' bind the same package a.
                target=alias.name if alias.asname else bound
                names.setdefault(bound,set()).add(("import",target))
        elif isinstance(n,ast.ImportFrom):
            for alias in n.names:
                if alias.name=="*":
                    e.unknown+=1
                    continue
                bound=alias.asname or alias.name
                names.setdefault(bound,set()).add(("from",str(n.level),n.module or "",alias.name))
    for bound,targets in names.items():
        if len(targets)>1:
            e.add((bound,),tuple(sorted(targets)),{"distinct_import_target_declarations":len(targets)})
    return e

def local_call_shapes(s: Source) -> Evidence:
    e,rows=definitions(s)
    declared={key[0] for key,node in rows if len(key)==1}
    for identity,fn in rows:
        for n in own_nodes(fn):
            if not isinstance(n,ast.Call) or not isinstance(n.func,ast.Name) or n.func.id not in declared:
                continue
            names=tuple(sorted(x.arg or "**" for x in n.keywords))
            positional=sum(not isinstance(x,ast.Starred) for x in n.args)
            starred=sum(isinstance(x,ast.Starred) for x in n.args)
            signature=(positional,starred,names)
            key=(*identity,n.func.id,str(signature))
            prev=e.records.get(key)
            count=1 if prev is None else prev.summary["call_sites"]+1
            if prev:
                del e.records[key]  # intentional aggregation of identical shapes, not identity ambiguity
            e.add(key,count,{"positional_arguments":positional,"starred_arguments":starred,
                             "named_keywords":sum(x!="**" for x in names),"keyword_unpacking":names.count("**"),"call_sites":count},fn.lineno)
    return e

WORKFLOWS={
 "exact-body-relocation":("Did a substantial exact normalized callable body acquire a different lexical declaration identity?",body_relocation,"Unique exact AST bodies only. Reuse, movement or refactoring is not proven; duplicate bodies abstain."),
 "literal-mutable-class-state":("Did direct class-body mutable literal initializers appear or change?",mutable_class_state,"Exact direct list/dict/set literal assignments in selected class bodies only. No inferred instance state, actual sharing, dataclass validity, attribute binding or mutation."),
 "raise-target-drift":("Did direct written raise target expressions change?",explicit_raises,"Named target spellings and bare re-raises only; exception classes, runtime effects and propagated errors are not resolved."),
 "open-context-markers":("Did direct open call sites shift into or out of an immediate with context?",context_open,"Direct open spelling and exact with context only; no resource lifetime/leak guarantee or binding resolution."),
 "instance-write-sites":("Did direct self-attribute store sites change?",instance_writes,"Class methods with first argument literally self; direct Store nodes only, no inferred object fields or execution."),
 "scope-declaration-drift":("Did explicit global/nonlocal declarations change?",scope_declarations,"Lexical declarations only, not actual writes or runtime scope lookup."),
 "source-docstrings":("Did source declaration docstrings appear, disappear or change?",docstrings,"Private exact literal text compared without displaying contents; no documentation correctness claim."),
 "comment-debt-markers":("Did source comment debt marker mentions change?",debt_markers,"Tokenized comments only; fixed TODO/FIXME/HACK/XXX spellings, not issue status or debt severity."),
 "import-binding-collisions":("Did direct source imports bind the same name to distinct written targets?",import_bindings,"Direct import declarations only, not import execution, graph resolution or proof of accidental shadowing."),
 "local-call-shapes":("Did observed direct local-name call argument shapes change?",local_call_shapes,"Calls matching a directly declared module callable spelling; dynamic shadowing and actual binding compatibility unresolved."),
}
