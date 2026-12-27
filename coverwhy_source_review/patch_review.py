"""Inspect validated patch content, not merely previously available patch counts."""
from __future__ import annotations
from dataclasses import dataclass
from collections import Counter
import re
from typing import Optional
import coverwhy_changes as gitpatch
from .core import Evidence, InputError, MAX_ROWS

@dataclass(frozen=True)
class Row:
    tag: str
    text: str
    old: Optional[int]
    new: Optional[int]
    anchor: int
    patch_line: int

@dataclass
class FilePatch:
    change: gitpatch.Change
    rows: list[Row]
    old_no_eof: bool
    new_no_eof: bool

def parse(data: bytes) -> list[FilePatch]:
    try:
        changes=gitpatch.parse_patch(data)
        raw=gitpatch._lines(data)  # same validated framing as the immutable existing parser
    except gitpatch.PatchError:
        raise InputError("Selected patch is not in the supported validated Git format") from None
    result=[]
    for change in changes:
        rows=[]
        old_eof=new_eof=False
        for h in change.hunks:
            i=h.patch_line
            old=h.old_start if h.old_count else h.old_start+1
            new=h.new_start if h.new_count else h.new_start+1
            remain_old,remain_new=h.old_count,h.new_count
            prev=""
            while i<len(raw):
                text=raw[i]
                if text=="\\ No newline at end of file":
                    old_eof|=prev in (" ","-")
                    new_eof|=prev in (" ","+")
                    i+=1;prev=""
                    continue
                if not remain_old and not remain_new:break
                tag=text[0];content=text[1:]
                rows.append(Row(tag,content,old if tag!="+" else None,new if tag!="-" else None,old-1,i+1))
                if tag!="+":old+=1;remain_old-=1
                if tag!="-":new+=1;remain_new-=1
                prev=tag;i+=1
        result.append(FilePatch(change,rows,old_eof,new_eof))
    return result

def key(file):
    return (file.change.before or "",file.change.after or "")

def by_file(data,scan) -> Evidence:
    e=Evidence()
    for file in parse(data):
        if file.change.binary:
            e.unknown+=1
            continue
        findings=scan(file)
        if findings:
            private,public=findings
            e.add(key(file),private,public,file.change.patch_line)
    return e

_CONFLICT=re.compile(r"^(?:<{7}(?: |$)|={7}$|>{7}(?: |$)|\|{7}(?: |$))")
def conflict_markers(data: bytes) -> Evidence:
    def scan(f):
        matches=[r for r in f.rows if r.tag=="+" and _CONFLICT.match(r.text)]
        if matches:
            counts=Counter({"start":0,"separator":0,"end":0,"ancestor":0})
            kinds={"<":"start","=":"separator",">":"end","|":"ancestor"}
            counts.update(kinds[r.text[0]] for r in matches)
            return dict(counts),dict(counts)
    return by_file(data,scan)

def added_trailing(data: bytes) -> Evidence:
    def scan(f):
        rows=[r for r in f.rows if r.tag=="+" and r.text.endswith((" ","\t"))]
        if rows:
            facts={"added_trailing_whitespace_lines":len(rows),"whitespace_only_added_lines":sum(not r.text.strip(" \t") for r in rows)}
            return facts,facts
    return by_file(data,scan)

def eof_markers(data: bytes) -> Evidence:
    def scan(f):
        if f.old_no_eof or f.new_no_eof:
            flags={"old_no_final_newline_marker":f.old_no_eof,"new_no_final_newline_marker":f.new_no_eof}
            return flags,flags
    return by_file(data,scan)

def exact_line_reposition(data: bytes) -> Evidence:
    def scan(f):
        old=Counter(r.text for r in f.rows if r.tag=="-" and len(r.text.strip())>=12)
        new=Counter(r.text for r in f.rows if r.tag=="+" and len(r.text.strip())>=12)
        # Only unique, sufficiently substantial exact text on each side.
        matches=tuple(sorted(k for k,v in old.items() if v==1 and new[k]==1))
        if matches:return matches,{"unique_exact_removed_readded_lines":len(matches)}
    return by_file(data,scan)

def indentation_edits(data: bytes) -> Evidence:
    def scan(f):
        old={};new={}
        for r in f.rows:
            if r.tag not in ("+","-"):continue
            stripped=r.text.lstrip(" \t")
            if len(stripped.strip())<8:continue
            (old if r.tag=="-" else new).setdefault(stripped,[]).append(r.text)
        matches=tuple(sorted(k for k,rows in old.items() if len(rows)==1 and len(new.get(k,[]))==1 and rows[0]!=new[k][0]))
        if matches:
            value=tuple((k,old[k][0],new[k][0]) for k in matches)
            return value,{"unique_indentation_only_candidate_lines":len(matches)}
    return by_file(data,scan)

def line_markers(data: bytes, predicate, description: str) -> Evidence:
    def scan(f):
        old=tuple(r.text for r in f.rows if r.tag=="-" and predicate(f,r,r.old))
        new=tuple(r.text for r in f.rows if r.tag=="+" and predicate(f,r,r.new))
        if old or new:
            return (old,new),{"marker":description,"removed_marker_lines":len(old),"added_marker_lines":len(new)}
    return by_file(data,scan)

def shebang_edits(data: bytes) -> Evidence:
    return line_markers(data,lambda f,r,n:n==1 and r.text.startswith("#!"),"first_line_shebang")

_COOKIE=re.compile(r"^[ \t\f]*#.*?coding[:=][ \t]*[-\w.]+",re.ASCII)
def encoding_cookie_edits(data: bytes) -> Evidence:
    return line_markers(data,lambda f,r,n:n in (1,2) and (f.change.after or f.change.before or "").endswith((".py",".pyw")) and bool(_COOKIE.match(r.text)),"python_source_encoding_cookie")

_SPDX=re.compile(r"^[ \t]*(?:#|//|/\*|\*|<!--|--)[ \t]*SPDX-License-Identifier:",re.ASCII)
def spdx_notice_edits(data: bytes) -> Evidence:
    return line_markers(data,lambda f,r,n:bool(_SPDX.match(r.text)),"spdx_source_notice_marker")

@dataclass
class BaseRecord:
    old_text: dict[int,str]
    removed: set[int]
    inserted: set[int]

def old_coordinate_records(files):
    results={}
    unknown=0
    for file in files:
        path=file.change.before
        if file.change.binary or not path:
            unknown+=1;continue
        record=results.setdefault(path,BaseRecord({},set(),set()))
        for row in file.rows:
            if row.old is not None:
                if row.old in record.old_text and record.old_text[row.old]!=row.text:
                    raise InputError("Conflicting old-line observations inside selected patch")
                record.old_text[row.old]=row.text
                if row.tag=="-":record.removed.add(row.old)
            else:
                record.inserted.add(row.anchor)
    return results,unknown

def pair_report(workflow,title,caveat,a,b,attested,overlap):
    A,ua=old_coordinate_records(parse(a));B,ub=old_coordinate_records(parse(b))
    counts={"shared_old_coordinates":0,"different_recorded_old_text":0,"shared_removed_coordinates":0,"shared_insertion_anchors":0}
    rows=[]
    changed=0
    if attested:
        for slot,path in enumerate(sorted(set(A)&set(B)),1):
            x,y=A[path],B[path]
            shared=set(x.old_text)&set(y.old_text)
            disagreement={n for n in shared if x.old_text[n]!=y.old_text[n]}
            removed=(x.removed&y.removed)-disagreement
            anchors=x.inserted&y.inserted
            counts["shared_old_coordinates"]+=len(shared)
            counts["different_recorded_old_text"]+=len(disagreement)
            counts["shared_removed_coordinates"]+=len(removed)
            counts["shared_insertion_anchors"]+=len(anchors)
            selected=(removed or anchors) if overlap else disagreement
            if selected:
                changed+=1
                if len(rows)<MAX_ROWS:
                    # No source names/content; coordinate samples only, bounded.
                    row={"slot":slot,"different_old_text_coordinates":sorted(disagreement)[:12]}
                    if overlap:
                        row.update({"shared_removed_coordinates":sorted(removed)[:12],"shared_insertion_anchors":sorted(anchors)[:12]})
                    rows.append(row)
    limited=not attested or bool(ua or ub or overlap and counts["different_recorded_old_text"])
    return {"schema":"coverwhy-source-review-v1","workflow":workflow,"question":title,"advisory_only":True,
            "scope_asserted_by_user":attested,"scope_verified":False,
            "status":"limited_evidence" if limited else "changes_observed" if changed else "no_selected_change_observed",
            "counts":counts,"ambiguous_identities":0,"unresolved_before":ua,"unresolved_after":ub,
            "rows":rows,"omitted_changed_rows":changed-len(rows),"limits":[caveat,
              "Only saved textual hunk records for identical explicitly selected old-path coordinates were reviewed. No actual Git base, source checkout, conflict or application was verified.",
              "Review private numeric coordinate evidence before sharing."]}

PATCH_LIMIT="Only changed lines from validated saved Git patches; context may be incomplete, binary records are uninspected, no source files or patch application."
WORKFLOWS={
 "patch-conflict-markers":("Did added text contain written conflict-marker-shaped lines?",conflict_markers,PATCH_LIMIT+" Marker-shaped text can be intentional."),
 "patch-trailing-whitespace":("Did recorded added trailing/whitespace-only text lines change?",added_trailing,PATCH_LIMIT+" Not a linter or assertion of invalid whitespace."),
 "patch-eof-markers":("Did explicit old/new no-final-newline evidence change?",eof_markers,PATCH_LIMIT+" Missing marker does not prove complete file newline status."),
 "patch-exact-readded-lines":("Did unique substantial exact removed/readded text observations change?",exact_line_reposition,PATCH_LIMIT+" Possible movement, not proof of moved code or equivalent behavior."),
 "patch-indentation-edits":("Did unique leading-indentation-only candidate edits change?",indentation_edits,PATCH_LIMIT+" Indentation can be semantic; no whitespace-safe or equivalent-code claim."),
 "patch-shebang-edits":("Did explicit changed first-line shebang markers appear/disappear?",shebang_edits,PATCH_LIMIT+" No interpreter detection, loading or execution."),
 "patch-python-encoding-cookie":("Did recorded first-two-line Python source encoding marker edits change?",encoding_cookie_edits,PATCH_LIMIT+" No codec evaluation or whole-file encoding verification."),
 "patch-spdx-notice-edits":("Did source SPDX notice marker edits change?",spdx_notice_edits,PATCH_LIMIT+" Not a legal interpretation, license verification or permission claim."),
}
PAIR_WORKFLOWS={
 "patch-parallel-edit-overlap":("Do explicitly paired saved patches touch common old deletion coordinates or insertion anchors?",
                                "Same-base assertion required. Shared coordinates suggest review; no conflict or compatibility prediction.",True),
 "patch-base-context-disagreement":("Do explicitly paired saved patches disagree on recorded old line text at common coordinates?",
                                    "Same-base assertion required. Differing recorded text contradicts same-coordinate evidence, not proof which file/revision is correct.",False),
}
