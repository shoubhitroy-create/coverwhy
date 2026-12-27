"""Inspect only already-saved native Git metadata; the product never invokes Git."""
from __future__ import annotations
from dataclasses import dataclass
from typing import Optional
import re
from .core import Evidence, InputError, MAX_RECORDS

_HASH = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
_XY = re.compile(r"[.MTADRCU]{2}\Z")
_SUB = re.compile(r"(?:N\.\.\.|S[C.][M.][U.])\Z")
_MODES = {"000000","100644","100755","120000","160000"}

def need(ok):
    if not ok:
        raise InputError("Unsupported or inconsistent saved Git metadata")

def records(data: bytes) -> list[str]:
    # Native -z exports, not shell-quoted or newline-delimited approximations.
    if not data:
        return []
    need(data.endswith(b"\0"))
    try:
        text=data.decode("utf-8",errors="strict")
    except UnicodeError:
        raise InputError("Saved metadata must be UTF-8") from None
    rows=text[:-1].split("\0")
    need(len(rows)<=MAX_RECORDS*6)
    return rows

@dataclass(frozen=True)
class PathStatus:
    kind: str
    xy: str=".."
    submodule: str="N..."
    original: str=""
    transform: str=""
    score: int=0

@dataclass
class Status:
    paths: dict[str,PathStatus]
    headers: dict[str,str]

def status(data: bytes) -> Status:
    rows=records(data)
    outputs: dict[str,PathStatus]={}
    headers: dict[str,str]={}
    index=0
    widths=set()
    while index<len(rows):
        row=rows[index]
        index+=1
        if row.startswith("# "):
            need(not outputs)
            field,sep,value=row[2:].partition(" ")
            need(bool(sep and value) and field in ("branch.oid","branch.head","branch.upstream","branch.ab","stash") and field not in headers)
            if field=="branch.oid":
                need(value=="(initial)" or bool(_HASH.fullmatch(value)))
                if value!="(initial)":widths.add(len(value))
            elif field=="branch.ab":
                need(bool(re.fullmatch(r"\+[0-9]{1,9} -[0-9]{1,9}",value)))
            elif field=="stash":
                need(bool(re.fullmatch(r"[0-9]{1,9}",value)))
            headers[field]=value
            continue
        kind=row[:1]
        if kind in ("?","!"):
            need(row.startswith(kind+" ") and len(row)>2)
            path=row[2:]
            item=PathStatus(kind)
        elif kind in ("1","2","u"):
            fields=row.split(" ",8 if kind=="1" else 9 if kind=="2" else 10)
            need(len(fields)==(9 if kind=="1" else 10 if kind=="2" else 11))
            need(fields[0]==kind and bool(_XY.fullmatch(fields[1])) and bool(_SUB.fullmatch(fields[2])))
            code=fields[1]
            if kind=="u":need(code in ("DD","AU","UD","UA","DU","AA","UU"))
            elif kind=="1":need(code!=".." and not any(x in code for x in "RCU"))
            else:need(any(x in code for x in "RC") and "U" not in code)
            mode_count=4 if kind=="u" else 3
            hash_count=3 if kind=="u" else 2
            modes=fields[3:3+mode_count]
            hashes=fields[3+mode_count:3+mode_count+hash_count]
            need(all(m in _MODES for m in modes) and all(_HASH.fullmatch(h) for h in hashes))
            widths.update(len(h) for h in hashes)
            path=fields[-1]
            if kind=="2":
                marker=fields[-2]
                need(index<len(rows) and bool(rows[index]) and bool(re.fullmatch(r"[RC](?:100|[0-9]{1,2})",marker)))
                original=rows[index]
                need(original!=path and marker[0] in code)
                index+=1
                item=PathStatus(kind,fields[1],fields[2],original,marker[0],int(marker[1:]))
            else:
                item=PathStatus(kind,fields[1],fields[2])
        else:
            raise InputError("Unsupported saved porcelain v2 record")
        need(bool(path) and path not in outputs and len(outputs)<MAX_RECORDS)
        outputs[path]=item
    need("branch.oid" in headers and "branch.head" in headers and len(widths)<=1)
    need("branch.ab" not in headers or "branch.upstream" in headers)
    return Status(outputs,headers)

def staging(data: bytes) -> Evidence:
    s=status(data);e=Evidence()
    for path,r in s.paths.items():
        if r.kind in ("1","2") and r.xy[0]!="." and r.xy[1]!=".":
            e.add((path,),r.xy,{"index_and_worktree_changed":True,"index_code":r.xy[0],"worktree_code":r.xy[1]})
    return e

def untracked(data: bytes) -> Evidence:
    s=status(data);e=Evidence()
    for path,r in s.paths.items():
        if r.kind=="?":e.add((path,),True,{"untracked_record":True})
    return e

def conflicts(data: bytes) -> Evidence:
    s=status(data);e=Evidence()
    for path,r in s.paths.items():
        if r.kind=="u":e.add((path,),r.xy,{"unmerged_record":True,"conflict_code":r.xy})
    return e

def pending_renames(data: bytes) -> Evidence:
    s=status(data);e=Evidence()
    for path,r in s.paths.items():
        if r.kind=="2":
            e.add((path,r.original), (r.transform,r.score,r.xy),
                  {"transformation":"rename" if r.transform=="R" else "copy","recorded_similarity":r.score,
                   "index_code":r.xy[0],"worktree_code":r.xy[1]})
    return e

def branch_sync(data: bytes) -> Evidence:
    h=status(data).headers
    e=Evidence()
    detached=h["branch.head"]=="(detached)"
    unborn=h["branch.oid"]=="(initial)"
    relation=h.get("branch.ab")
    ahead: Optional[int] = None
    behind: Optional[int] = None
    if relation:
        ahead,behind=map(lambda x:int(x[1:]),relation.split())
    else:
        if "branch.upstream" in h:e.unknown+=1
    detail={"detached_head":detached,"unborn_head":unborn,"upstream_recorded":"branch.upstream" in h,"ahead":ahead,"behind":behind}
    e.add(("branch",),(h["branch.head"],h.get("branch.upstream"),detached,unborn,ahead,behind),detail)
    return e

def submodule_dirty(data: bytes) -> Evidence:
    s=status(data);e=Evidence()
    for path,r in s.paths.items():
        if r.submodule.startswith("S"):
            flags=r.submodule
            e.add((path,),flags,{"commit_changed":flags[1]=="C","modified_content":flags[2]=="M","untracked_content":flags[3]=="U"})
    return e

def worktrees(data: bytes) -> list[dict[str,str]]:
    rows=records(data)
    result=[]
    current: dict[str,str]={}
    seen=set()
    for row in rows:
        if not row:
            need("worktree" in current)
            path=current["worktree"]
            need(path not in seen and bool(path))
            seen.add(path)
            bare="bare" in current
            need((bare and "branch" not in current and "detached" not in current) or
                 (not bare and "HEAD" in current and (("branch" in current) != ("detached" in current))))
            result.append(current)
            current={}
            continue
        k,sep,v=row.partition(" ")
        need(k in ("worktree","HEAD","branch","detached","bare","locked","prunable") and k not in current)
        need(bool(current) or k=="worktree")
        if k in ("worktree","HEAD","branch"):
            need(bool(sep and v))
        if k=="HEAD":
            need(bool(_HASH.fullmatch(v)))
        if k in ("detached","bare"):
            need(not sep)
        if k=="branch":
            need(v.startswith("refs/heads/") and len(v)>len("refs/heads/"))
        current[k]=v
    need(not current and bool(result))
    return result

def worktree_availability(data: bytes) -> Evidence:
    e=Evidence()
    for row in worktrees(data):
        if "locked" in row or "prunable" in row:
            flags={"locked": "locked" in row,"prunable":"prunable" in row}
            e.add((row["worktree"],),flags,flags)
    return e

def branch_occupancy(data: bytes) -> Evidence:
    e=Evidence()
    branch_paths: dict[str,list[str]]={}
    for row in worktrees(data):
        if "branch" in row:
            branch_paths.setdefault(row["branch"],[]).append(row["worktree"])
    for branch,paths in branch_paths.items():
        e.add((branch,),tuple(sorted(paths)),{"recorded_worktree_assignments":len(paths)})
    return e

def hidden_index(data: bytes) -> Evidence:
    e=Evidence();seen=set()
    for row in records(data):
        need(len(row)>2 and row[1]==" " and row[0].upper() in "HSMRCK?U")
        tag,path=row[0],row[2:]
        need(path not in seen)
        seen.add(path)
        if tag.islower() or tag.upper()=="S":
            flags={"assume_unchanged_marker":tag.islower(),"skip_worktree_marker":tag.upper()=="S"}
            e.add((path,),flags,flags)
    return e

def tracked_ignored(data: bytes) -> Evidence:
    e=Evidence()
    for path in records(data):
        need(bool(path) and (path,) not in e.records)
        e.add((path,),True,{"tracked_ignored_record":True})
    return e

STATUS_LIMIT="Saved porcelain v2 -z --branch --untracked-files=all output only. Recorded status is not a fresh worktree inspection."
WT_LIMIT="Saved git worktree list --porcelain -z only; no live worktree, checkout, lock or ownership verification."
WORKFLOWS={
    "staging-divergence":("Which saved tracked paths show both staged and unstaged changes?",staging,STATUS_LIMIT+" This concerns index/worktree divergence, not a committed patch."),
    "untracked-work":("Which recorded untracked paths appeared or disappeared?",untracked,STATUS_LIMIT+" Missing records do not establish a clean directory."),
    "unmerged-worktree":("Which saved worktree paths contain unmerged status records?",conflicts,STATUS_LIMIT+" No merge strategy or resolution is inferred."),
    "pending-renames":("Did saved staged/worktree rename or copy records change?",pending_renames,STATUS_LIMIT+" Git's written similarity is not proof of semantic identity."),
    "branch-tracking":("Did recorded upstream divergence or detached/unborn state change?",branch_sync,STATUS_LIMIT+" Upstream counts can be stale without a separate authorized fetch; none occurs here."),
    "submodule-worktree":("Did saved submodule commit/content/untracked flags change?",submodule_dirty,STATUS_LIMIT+" No submodule traversal or network."),
    "worktree-availability":("Which recorded worktrees became locked or prunable?",worktree_availability,WT_LIMIT+" Reasons withheld; no prune recommendation or deletion."),
    "branch-occupancy":("Did recorded branch-to-worktree assignment change?",branch_occupancy,WT_LIMIT+" Does not prove another user or process has access."),
    "hidden-index-flags":("Which recorded skip-worktree or assume-unchanged index flags changed?",hidden_index,"Saved git ls-files -v -z only; these flags do not prove hidden modifications."),
    "tracked-ignored-files":("Which recorded tracked-but-ignored paths changed?",tracked_ignored,"Saved git ls-files --cached --ignored --exclude-standard -z only; no actual ignore rule or working file inspection."),
}
