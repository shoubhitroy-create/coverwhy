"""Static Python class/data-model declaration contracts; never evaluate classes."""
from __future__ import annotations
import ast
from collections import Counter
from typing import Optional, Union
from .core import Evidence, Source, Fn, definitions, qualified, shape

def class_rows(s):
    return definitions(s,True)

def has_base(cls,names):
    return any(qualified(n) in names for n in cls.bases)

def enum_members(s: Source) -> Evidence:
    e,rows=class_rows(s)
    markers={"Enum","IntEnum","Flag","IntFlag","StrEnum","enum.Enum","enum.IntEnum","enum.Flag","enum.IntFlag","enum.StrEnum"}
    for key,cls in rows:
        if not has_base(cls,markers):continue
        for n in cls.body:
            if isinstance(n,ast.Assign):
                for target in n.targets:
                    if isinstance(target,ast.Name) and not target.id.startswith("_"):
                        e.add((*key,target.id),shape(n.value),{"enum_member_assignment":True},n.lineno)
    return e

def typeddict_fields(s: Source) -> Evidence:
    e,rows=class_rows(s)
    for key,cls in rows:
        if not has_base(cls,{"TypedDict","typing.TypedDict","typing_extensions.TypedDict"}):continue
        total=True
        totals=[kw.value for kw in cls.keywords if kw.arg=="total"]
        if totals:
            if len(totals)!=1 or not isinstance(totals[0],ast.Constant) or not isinstance(totals[0].value,bool):
                e.unknown+=1
                continue
            total=totals[0].value
        for n in cls.body:
            if isinstance(n,ast.AnnAssign) and isinstance(n.target,ast.Name):
                required="required" if total else "optional"
                ann=n.annotation
                if isinstance(ann,ast.Subscript):
                    label=qualified(ann.value)
                    if label in ("Required","typing.Required","typing_extensions.Required"):required="required"
                    elif label in ("NotRequired","typing.NotRequired","typing_extensions.NotRequired"):required="optional"
                e.add((*key,n.target.id),(required,shape(ann)),{"declared_requirement":required},n.lineno)
    return e

def namedtuple_fields(s: Source) -> Evidence:
    e,rows=class_rows(s)
    for key,cls in rows:
        if not has_base(cls,{"NamedTuple","typing.NamedTuple","typing_extensions.NamedTuple"}):continue
        fields=[]
        for n in cls.body:
            if isinstance(n,ast.AnnAssign) and isinstance(n.target,ast.Name):
                fields.append((n.target.id,shape(n.annotation),shape(n.value)))
        if len(set(x[0] for x in fields))!=len(fields):
            e.ambiguous.add(key)
            continue
        e.add(key,tuple(fields),{"ordered_annotated_fields":len(fields),"explicit_default_expressions":sum(bool(x[2]) for x in fields)},cls.lineno)
    return e

def literal_class_tuple(s: Source,field: str,solo: bool) -> Evidence:
    e,rows=class_rows(s)
    for key,cls in rows:
        values: list[Optional[ast.expr]] = []
        for n in cls.body:
            if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id==field for t in n.targets):values.append(n.value)
            elif isinstance(n,ast.AnnAssign) and isinstance(n.target,ast.Name) and n.target.id==field:values.append(n.value)
        if not values:continue
        if len(values)>1:
            e.ambiguous.add(key)
            continue
        val=values[0]
        names: tuple[str, ...]
        if solo and isinstance(val,ast.Constant) and isinstance(val.value,str):
            names=(val.value,)
        elif isinstance(val,(ast.List,ast.Tuple)) and all(isinstance(x,ast.Constant) and isinstance(x.value,str) for x in val.elts):
            literal_names = []
            for item in val.elts:
                assert isinstance(item, ast.Constant) and isinstance(item.value, str)
                literal_names.append(item.value)
            names=tuple(literal_names)
        else:
            e.unknown+=1
            continue
        if len(set(names))!=len(names):
            e.ambiguous.add(key)
            continue
        e.add(key, names if not solo else tuple(sorted(names)),{"declared_names":len(names)},cls.lineno)
    return e

def slots(s: Source) -> Evidence:
    return literal_class_tuple(s,"__slots__",True)

def match_args(s: Source) -> Evidence:
    return literal_class_tuple(s,"__match_args__",False)

def abstract_markers(s: Source) -> Evidence:
    e,rows=definitions(s)
    for key,fn in rows:
        if len(key)>1 and any(qualified(d) in ("abstractmethod","abc.abstractmethod") for d in fn.decorator_list):
            e.add(key,True,{"abstract_marker":True},fn.lineno)
    return e

def accessors(s: Source) -> Evidence:
    e,rows=class_rows(s)
    for key,cls in rows:
        access: dict[str,Counter[str]]={}
        for n in cls.body:
            if not isinstance(n,Fn):continue
            for dec in n.decorator_list:
                if isinstance(dec,ast.Name) and dec.id=="property":
                    access.setdefault(n.name,Counter())["getter"]+=1
                elif isinstance(dec,ast.Attribute) and isinstance(dec.value,ast.Name) and dec.attr in ("setter","deleter","getter"):
                    access.setdefault(dec.value.id,Counter())[dec.attr]+=1
        for name,counts in access.items():
            identity=(*key,name)
            if any(c>1 for c in counts.values()):
                e.ambiguous.add(identity)
                continue
            flags={kind:bool(counts[kind]) for kind in ("getter","setter","deleter")}
            e.add(identity,flags,flags,cls.lineno)
    return e

def overload_sets(s: Source) -> Evidence:
    e=Evidence(unknown=s.conditional_declarations)
    class_evidence,classes=class_rows(s)
    e.ambiguous.update(class_evidence.ambiguous)
    for key,body in [((),s.tree.body),*[(k,c.body) for k,c in classes]]:
        groups: dict[str, list[Union[ast.FunctionDef, ast.AsyncFunctionDef]]] = {}
        for n in body:
            if isinstance(n,Fn):
                groups.setdefault(n.name,[]).append(n)
        for name,nodes in groups.items():
            variants=[]
            implementation=0
            for n in nodes:
                if any(qualified(d) in ("overload","typing.overload","typing_extensions.overload") for d in n.decorator_list):
                    variants.append((shape(n.args),shape(n.returns),isinstance(n,ast.AsyncFunctionDef)))
                else:
                    implementation+=1
            if variants:
                identity=(*key,name)
                if implementation>1:
                    e.ambiguous.add(identity)
                    continue
                e.add(identity,(tuple(variants),implementation),{"overload_variants":len(variants),"implementation_declared":bool(implementation)},nodes[0].lineno)
    return e

def equality_hash(s: Source) -> Evidence:
    e,rows=class_rows(s)
    for key,cls in rows:
        eq=hash_methods=hash_none=hash_other=0
        for n in cls.body:
            if isinstance(n,Fn):
                eq+=n.name=="__eq__"
                hash_methods+=n.name=="__hash__"
            elif isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=="__hash__" for t in n.targets):
                if isinstance(n.value,ast.Constant) and n.value.value is None:hash_none+=1
                else:hash_other+=1
        if eq or hash_methods or hash_none or hash_other:
            if eq>1 or hash_methods+hash_none+hash_other>1:
                e.ambiguous.add(key);continue
            if hash_other:e.unknown+=1
            state={"equality_method_written":bool(eq),"hash_method_written":bool(hash_methods),"hash_none_written":bool(hash_none),"other_hash_assignment":bool(hash_other)}
            e.add(key,state,state,cls.lineno)
    return e

def context_protocol(s: Source) -> Evidence:
    e,rows=class_rows(s)
    names=("__enter__","__exit__","__aenter__","__aexit__")
    for key,cls in rows:
        counts=Counter(n.name for n in cls.body if isinstance(n,Fn) and n.name in names)
        if not counts:continue
        if any(x>1 for x in counts.values()):
            e.ambiguous.add(key);continue
        flags={label:bool(counts[n]) for label,n in zip(("sync_enter","sync_exit","async_enter","async_exit"),names)}
        e.add(key,flags,flags,cls.lineno)
    return e

WORKFLOWS={
 "enum-member-declarations":("Did explicitly written enum member assignment declarations change?",enum_members,"Syntactically recognized enum base names and direct nonprivate assignments; auto(), aliases/member values, subclassing and runtime identity are not resolved."),
 "typed-dictionary-contract":("Did written TypedDict field requirement/annotation declarations change?",typeddict_fields,"Recognized TypedDict bases and literal total/Required/NotRequired spellings only; inheritance and type checker behavior unresolved."),
 "namedtuple-layout":("Did written ordered NamedTuple class field declarations change?",namedtuple_fields,"Class syntax only; functional NamedTuple calls, generated constructors, alias and type resolution excluded."),
 "slot-declarations":("Did explicitly declared literal __slots__ member set change?",slots,"Literal strings/list/tuple only. Does not establish inherited layout or runtime slot behavior."),
 "pattern-match-layout":("Did literal __match_args__ positional pattern declaration order change?",match_args,"Explicit literal list/tuple strings only; generated match behavior unresolved."),
 "abstract-method-markers":("Did direct written abstractmethod marker declarations change?",abstract_markers,"Recognized decorator spellings only; actual abstractness/ABC machinery not resolved."),
 "property-accessors":("Did literal property getter/setter/deleter declaration presence change?",accessors,"Direct @property and named accessor decorator syntax only; descriptors and overloaded properties unresolved."),
 "overload-sets":("Did ordered written overload declarations or concrete implementation presence change?",overload_sets,"Recognized direct overload marker spellings; no overload resolution, call compatibility or type inference."),
 "equality-hash-contract":("Did written equality-method/hash-method/hash-none declarations change?",equality_hash,"Direct declaration evidence only; inherited/generated equality and hashability are not determined."),
 "context-protocol-pairs":("Did explicit context manager entry/exit method pairs change?",context_protocol,"Direct sync/async protocol declaration names only; no actual context manager behavior or resource lifecycle."),
}
