"""Additional saved Git evidence: no repository access or Git execution."""
from __future__ import annotations
import re
from typing import Any
from .core import Evidence, InputError, MAX_RECORDS
from .gitmeta import records, need, _HASH, _MODES

def stages(data: bytes, unmerged_only: bool):
    paths: dict[str, dict[int, tuple[str, str]]] = {}
    for row in records(data):
        meta,tab,path=row.partition("\t")
        fields=meta.split(" ")
        need(bool(tab and path) and len(fields)==3)
        mode,oid,stage=fields
        need(mode in _MODES-{"000000"} and bool(_HASH.fullmatch(oid)) and stage in ("0","1","2","3"))
        n=int(stage)
        need(not unmerged_only or n!=0)
        group=paths.setdefault(path,{})
        need(n not in group)
        group[n]=(mode,oid)
    for group in paths.values():
        need(not (0 in group and len(group)>1))
    return paths

def index_objects(data: bytes) -> Evidence:
    e=Evidence()
    for path,group in stages(data,False).items():
        if 0 not in group:
            e.unknown+=1
            continue
        mode,oid=group[0]
        e.add((path,),(mode,oid),{"stage_zero":True,"recorded_mode":mode})
    return e

def cherry_equivalence(data: bytes) -> Evidence:
    e = Evidence()
    widths = set()
    for row in plain_lines(data):
        marker, sep, oid = row.partition(" ")
        need(bool(sep) and marker in ("+", "-") and bool(_HASH.fullmatch(oid)))
        need((oid,) not in e.records)
        widths.add(len(oid))
        state = "equivalent_patch_recorded" if marker == "-" else "no_equivalent_patch_recorded"
        e.add((oid,), state, {"recorded_patch_equivalence": state})
    need(len(widths) <= 1)
    return e

def undo_stages(data: bytes) -> Evidence:
    e=Evidence()
    for path,group in stages(data,True).items():
        e.add((path,),tuple(sorted(group.items())),{"resolve_undo_stages":len(group)})
    return e

_EOL={"lf","crlf","mixed","none","-text",""}
_EOL_ROW=re.compile(r"i/([^ ]*) +w/([^ ]*) +attr/(.*)\Z")
def line_endings(data: bytes) -> Evidence:
    e=Evidence()
    for row in records(data):
        meta,tab,path=row.partition("\t")
        parsed=_EOL_ROW.fullmatch(meta)
        need(bool(tab and path) and bool(parsed))
        assert parsed is not None
        i,w,attr=parsed.groups()
        need(i in _EOL and w in _EOL and (path,) not in e.records)
        e.add((path,),(i,w,attr.rstrip(" ")),{"index_eol":i or "unrecorded","worktree_eol":w or "unrecorded","attribute_marker_recorded":bool(attr.strip())})
    return e

_ATTRS={"filter","merge","diff","working-tree-encoding","ident","export-ignore","export-subst"}
def attributes(data: bytes) -> Evidence:
    e=Evidence()
    rows=records(data)
    need(len(rows)%3==0)
    seen=set()
    for i in range(0,len(rows),3):
        path,attr,value=rows[i:i+3]
        key=(path,attr)
        need(bool(path and attr and value) and key not in seen)
        seen.add(key)
        if attr not in _ATTRS:
            # Text/EOL is deliberately owned by line-endings; other attributes are outside selection.
            continue
        state=value if value in ("set","unset","unspecified") else "explicit_value"
        e.add(key,value,{"attribute":attr,"written_state":state})
    return e

def ignore_rules(data: bytes) -> Evidence:
    e=Evidence()
    rows=records(data)
    need(len(rows)%4==0)
    for i in range(0,len(rows),4):
        source,number,rule,path=rows[i:i+4]
        need(bool(path) and (path,) not in e.records)
        public: dict[str, Any]
        if not source and not number and not rule:
            public={"rule_recorded":False,"negated_marker":False}
        else:
            need(bool(source and rule) and bool(re.fullmatch(r"[1-9][0-9]{0,8}",number)))
            public={"rule_recorded":True,"negated_marker":rule.startswith("!"),"rule_line":int(number)}
        e.add((path,),(source,number,rule),public)
    return e

def plain_lines(data: bytes) -> list[str]:
    try:text=data.decode("utf-8",errors="strict")
    except UnicodeError:raise InputError("Saved metadata must be UTF-8") from None
    need(not text or text.endswith("\n"))
    rows=text[:-1].split("\n") if text else []
    need(len(rows)<=MAX_RECORDS and all(x and all(ord(c)>=32 and c!="\x7f" for c in x) for x in rows))
    return rows

def sparse_rules(data: bytes) -> Evidence:
    e=Evidence()
    for row in plain_lines(data):
        # Exact written selection record; no pattern expansion or path opening.
        e.add((row,),True,{"selection_record":True})
    return e

def tag_references(data: bytes) -> Evidence:
    e=Evidence()
    tags={}
    peeled={}
    widths=set()
    for row in plain_lines(data):
        oid,sep,ref=row.partition(" ")
        need(bool(sep) and bool(_HASH.fullmatch(oid)) and ref.startswith("refs/tags/") and len(ref)>len("refs/tags/") and not any(c.isspace() for c in ref))
        widths.add(len(oid))
        if ref.endswith("^{}"):
            label=ref[:-3]
            need(label not in peeled)
            peeled[label]=oid
        else:
            need(ref not in tags)
            tags[ref]=oid
    need(set(peeled)<=set(tags) and len(widths)<=1)
    for ref,oid in tags.items():
        e.add((ref,),(oid,peeled.get(ref)),{"tag_reference_record":True,"peeled_record":ref in peeled})
    return e

def reflog_sequence(data: bytes) -> Evidence:
    e=Evidence()
    ids=plain_lines(data)
    need(all(_HASH.fullmatch(x) for x in ids))
    if ids:
        e.add(("sequence",),tuple(ids),{"recorded_entries":len(ids),"distinct_object_records":len(set(ids)),"repeated_entries":len(ids)-len(set(ids))})
    else:e.unknown+=1
    return e

_BOOL={"true","false","yes","no","on","off","0","1",""}
_CONFIG={
 "core.autocrlf":_BOOL|{"input"},
 "core.eol":{"lf","crlf","native"},
 "core.ignorecase":_BOOL,
 "core.filemode":_BOOL,
 "core.safecrlf":_BOOL|{"warn"},
 "merge.renormalize":_BOOL,
}
def local_git_settings(data: bytes) -> Evidence:
    e=Evidence()
    for row in records(data):
        name,sep,value=row.partition("\n")
        name=name.lower()
        need(bool(sep) and name in _CONFIG)
        state=value.lower()
        if state not in _CONFIG[name]:
            e.unknown+=1
            continue
        e.add((name,),state,{"setting":name,"written_value":state or "empty"})
    return e

WORKFLOWS={
 "index-object-records":("Did recorded stage-zero index object identities or modes change?",index_objects,"Saved git ls-files --stage -z. Object names private and not verified against a Git store; unmerged rows abstain."),
 "cherry-patch-equivalence":("Did Git's recorded upstream patch-equivalence markers change?",cherry_equivalence,"Saved git cherry <upstream> <head> without -v, same selected comparison scope. Patch-equivalence observations only, no object verification, merge, cherry-pick or proof of semantic equality."),
 "resolve-undo-records":("Did recorded resolve-undo evidence appear, disappear or change?",undo_stages,"Saved git ls-files --resolve-undo -z. Does not prove recovery possible or execute a checkout/reset."),
 "index-worktree-eol":("Did Git's recorded index/worktree line-ending classification change?",line_endings,"Saved git ls-files --eol -z. No direct file reread, rewriting, or EOL normalization."),
 "git-attribute-drivers":("Did explicit recorded filter/merge/diff/encoding/export attribute settings change?",attributes,"Saved git check-attr -z --stdin --all. Exact selected attribute records only; no driver execution, and unknown attributes not inspected."),
 "ignore-rule-provenance":("Did a recorded ignore-rule identity/location or negation marker change?",ignore_rules,"Saved git check-ignore -v -n -z --stdin with same selected path list. Does not evaluate rules or check actual tracked state."),
 "sparse-selection-records":("Did written sparse-checkout list selection records change?",sparse_rules,"Saved git sparse-checkout list plain UTF-8 lines; compare exact export tokens, no pattern expansion or worktree access."),
 "tag-reference-targets":("Did recorded Git tag object/peeled target evidence change?",tag_references,"Saved git show-ref --tags -d. No signature, ancestry, release or object content verification."),
 "reflog-recorded-sequence":("Did recorded reflog target sequence/multiplicity change?",reflog_sequence,"Saved git reflog show --format=%H for an explicitly selected ref; no inference of recoverability or unsupplied history."),
 "git-local-settings":("Did selected written local Git behavior settings change?",local_git_settings,"Saved git config --local --null --get-regexp output for only documented keys, not resolved effective config; no credentials read."),
}
