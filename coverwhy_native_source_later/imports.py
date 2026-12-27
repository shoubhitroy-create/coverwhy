"""Explicit bounded local Python source declarations; never import or execute."""
from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import Optional

from coverwhy_evidence_io import read_selected_bytes
from .core import DOTTED, MAX_SOURCE, Report, need

@dataclass
class Module:
    slot:int
    package:bool
    tree:Optional[ast.Module]
    bindings:set[str]
    uncertain:bool

def under(name:str,roots:list[str])->bool:
    return any(name==root or name.startswith(root+".") for root in roots)

def assignment_names(node:ast.AST)->tuple[set[str],bool]:
    if isinstance(node,ast.Name):return {node.id},False
    if isinstance(node,(ast.Tuple,ast.List)):
        names:set[str]=set();unknown=False
        for part in node.elts:
            a,b=assignment_names(part);names.update(a);unknown|=b
        return names,unknown
    if isinstance(node,ast.Starred):return assignment_names(node.value)
    return set(),True

def module_bindings(tree:ast.Module)->tuple[set[str],bool]:
    names:set[str]=set();unknown=False
    for row in tree.body:
        if isinstance(row,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)):
            names.add(row.name)
            if row.name=="__getattr__":unknown=True
        elif isinstance(row,ast.Assign):
            for t in row.targets:
                n,u=assignment_names(t);names.update(n);unknown|=u
            # Executable value expressions may mutate globals, rather than
            # being a complete declaration inventory. Only simple constants
            # and literal container trees are safely treated as written data.
            if any(isinstance(n,(ast.Call,ast.NamedExpr,ast.Lambda)) for n in ast.walk(row.value)):unknown=True
        elif isinstance(row,ast.AnnAssign):
            if row.value is not None:
                n,u=assignment_names(row.target);names.update(n);unknown|=u
                if any(isinstance(n,(ast.Call,ast.NamedExpr,ast.Lambda)) for n in ast.walk(row.value)):unknown=True
        elif isinstance(row,ast.Import):
            names.update(a.asname or a.name.split(".")[0] for a in row.names)
        elif isinstance(row,ast.ImportFrom):
            for a in row.names:
                if a.name=="*":unknown=True
                else:names.add(a.asname or a.name)
        elif isinstance(row,ast.Expr) and isinstance(row.value,ast.Constant) and isinstance(row.value.value,str):
            continue
        elif isinstance(row,ast.Pass):
            continue
        else:
            # Control flow, dynamic declaration statements, executable
            # expressions, deletes and unsupported AST forms are unresolved.
            unknown=True
    return names,unknown

def resolve_from(name:str,package:bool,node:ast.ImportFrom)->Optional[str]:
    if not node.level:return node.module
    parent=name if package else name.rpartition(".")[0]
    parts=parent.split(".") if parent else []
    if node.level>len(parts):return None
    prefix=parts[:len(parts)-node.level+1]
    if node.module:prefix+=node.module.split(".")
    return ".".join(prefix)

def imports_contract(modules:list[list[str]],packages:list[list[str]],roots:list[str],complete:bool,r:Report)->None:
    entries=[(pair[0],pair[1],False) for pair in modules]+[(pair[0],pair[1],True) for pair in packages]
    need(0<len(entries)<=32 and 0<len(roots)<=16 and len(set(roots))==len(roots))
    need(all(DOTTED.fullmatch(root) and len(root)<=256 for root in roots))
    seen:set[str]=set();selected:dict[str,Module]={};total_bytes=total_nodes=0
    for slot,(name,path,is_package) in enumerate(entries,1):
        need(DOTTED.fullmatch(name) and len(name)<=256 and name not in seen and under(name,roots))
        seen.add(name)
        raw=read_selected_bytes(path,MAX_SOURCE);total_bytes+=len(raw)
        need(total_bytes<=4*1024*1024)
        try:source=raw.decode("utf-8-sig")
        except UnicodeError:
            need(False);return
        need("\x00" not in source)
        try:
            tree=ast.parse(source,filename="<selected-source>",mode="exec")
        except (SyntaxError,ValueError,RecursionError):
            selected[name]=Module(slot,is_package,None,set(),True)
            r.add("local_source_parse_unavailable",unknown=True,module_slot=slot)
            continue
        for _ in ast.walk(tree):
            total_nodes+=1;need(total_nodes<=200_000)
        bindings,unknown=module_bindings(tree)
        selected[name]=Module(slot,is_package,tree,bindings,unknown)
    # A selected child beneath an explicitly marked non-package is a
    # caller inventory contradiction, not a Python resolver assumption.
    for name in selected:
        parts=name.split(".")
        for i in range(1,len(parts)):
            ancestor=selected.get(".".join(parts[:i]))
            need(ancestor is None or ancestor.package)
    counts={"selected_modules":len(selected),"written_import_target_records":0,"outside_selected_local_roots":0,
            "listed_local_target_records":0,"recorded_submodule_candidates":0,"listed_direct_local_symbols":0,"missing_declared_local_modules":0,
            "unlisted_direct_local_symbols":0,"unresolved_local_imports":0,"source_parse_unavailable":sum(m.tree is None for m in selected.values())}
    def target(name:str,importer:Module,line:int,symbol:Optional[str]=None)->None:
        counts["written_import_target_records"]+=1
        if not under(name,roots):
            counts["outside_selected_local_roots"]+=1;return
        local=selected.get(name)
        # Missing intermediary namespace candidates cannot be assumed absent.
        namespace=any(k.startswith(name+".") for k in selected)
        if local is None:
            child=selected.get(name+"."+symbol) if symbol else None
            if child is not None:
                counts["listed_local_target_records"]+=1;counts["recorded_submodule_candidates"]+=1;return
            if complete and not namespace and r.scope:
                counts["missing_declared_local_modules"]+=1
                r.add("written_import_module_not_listed_in_attested_inventory",review=True,module_slot=importer.slot,source_line=line)
            else:
                counts["unresolved_local_imports"]+=1
                r.add("local_module_or_namespace_inventory_unverified",unknown=True,module_slot=importer.slot,source_line=line)
            return
        counts["listed_local_target_records"]+=1
        if symbol is None:return
        if symbol=="*":
            counts["unresolved_local_imports"]+=1
            r.add("star_import_binding_unverified",unknown=True,module_slot=importer.slot,source_line=line,target_module_slot=local.slot)
        elif symbol in local.bindings:
            counts["listed_direct_local_symbols"]+=1
        elif local.package and name+"."+symbol in selected:
            counts["recorded_submodule_candidates"]+=1
        elif local.uncertain or local.tree is None or not complete or not r.scope or (
            local.package and any(k.startswith(name+"."+symbol+".") for k in selected)
        ):
            counts["unresolved_local_imports"]+=1
            r.add("written_import_target_binding_unverified",unknown=True,module_slot=importer.slot,source_line=line,target_module_slot=local.slot)
        else:
            counts["unlisted_direct_local_symbols"]+=1
            r.add("written_import_symbol_not_listed_among_direct_bindings",review=True,module_slot=importer.slot,source_line=line,target_module_slot=local.slot)
    for name,item in selected.items():
        if item.tree is None:continue
        for node in ast.walk(item.tree):
            if isinstance(node,ast.Import):
                for alias in node.names:target(alias.name,item,node.lineno)
            elif isinstance(node,ast.ImportFrom):
                resolved=resolve_from(name,item.package,node)
                if not resolved:
                    counts["written_import_target_records"]+=len(node.names)
                    counts["unresolved_local_imports"]+=len(node.names)
                    r.add("relative_import_package_context_unavailable",unknown=True,module_slot=item.slot,source_line=node.lineno)
                else:
                    for alias in node.names:target(resolved,item,node.lineno,alias.name)
    r.counts=counts
    if not complete:r.add("local_module_inventory_not_asserted_complete",unknown=True)
