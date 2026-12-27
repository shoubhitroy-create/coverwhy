"""Selected native stash and reconstructed-merge receipt review."""
from __future__ import annotations

from .core import OID, Report, need, nul, number, path_token

def commit_parents(raw: bytes, minimum: int, maximum: int) -> tuple[bytes,list[bytes]]:
    fields=nul(raw)
    need(len(fields)==2 and OID.fullmatch(fields[0]))
    oid=fields[0];parents=fields[1].split(b" ") if fields[1] else []
    need(minimum<=len(parents)<=maximum and all(OID.fullmatch(p) and len(p)==len(oid) and p!=oid for p in parents)
         and len(set(parents))==len(parents))
    return oid,parents

def names_status(raw: bytes) -> dict[bytes,str]:
    fields=nul(raw);need(len(fields)%2==0);out={}
    kinds={b"A":"added",b"D":"deleted",b"M":"modified",b"T":"type_changed"}
    for i in range(0,len(fields),2):
        state,p=fields[i:i+2];need(state in kinds)
        p=path_token(p);need(p not in out)
        out[p]=kinds[state]
    return out

def stash_layers(meta: bytes, staged: bytes, working: bytes, untracked: bytes, r: Report) -> None:
    _oid,parents=commit_parents(meta,2,3)
    index=names_status(staged);work=names_status(working)
    new_rows=[path_token(x) for x in nul(untracked)];new=set(new_rows)
    need(len(new_rows)==len(new) and (len(parents)==3 or not new))
    ordered=list(dict.fromkeys([*index,*work,*new_rows]))
    for slot,p in enumerate(ordered,1):
        a,b,c=index.get(p),work.get(p),p in new
        if c and (a is not None or b is not None):
            r.add("same_path_listed_in_tracked_and_untracked_layers",unknown=True,path_slot=slot)
        r.add("recorded_stash_path_layers",path_slot=slot,staged_status=a,unstaged_status=b,untracked_listed=c)
    r.counts={"recorded_stash_parents":len(parents),"staged_path_records":len(index),"unstaged_path_records":len(work),
              "untracked_path_records":len(new),"distinct_listed_paths":len(ordered),"paths_listed_in_both_tracked_layers":len(set(index)&set(work))}
    if not ordered:r.add("no_stash_path_records_listed",unknown=True)

def remerge(meta: bytes, diff: bytes, r: Report) -> None:
    oid,_parents=commit_parents(meta,2,2)
    fields=nul(diff)
    need(fields and fields[0]==oid)
    seen=set();added=removed=binary=0
    for slot,record in enumerate(fields[1:],1):
        if slot==1:
            need(record.startswith(b"\n"));record=record[1:]
        parts=record.split(b"\t",2);need(len(parts)==3)
        a,b,p=parts;p=path_token(p);need(p not in seen);seen.add(p)
        if (a,b)==(b"-",b"-"):
            binary+=1;r.add("binary_path_remerge_difference_recorded",review=True,path_record_slot=slot)
        else:
            x,y=number(a),number(b);added+=x;removed+=y
            r.add("text_path_remerge_difference_recorded",review=True,path_record_slot=slot,added_line_records=x,removed_line_records=y)
    r.counts={"recorded_parents":2,"listed_remerge_changed_paths":len(seen),"binary_path_records":binary,
              "listed_added_line_records":added,"listed_removed_line_records":removed}
