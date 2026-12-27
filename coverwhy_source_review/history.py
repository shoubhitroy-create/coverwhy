"""Saved Git commit metadata structure. No repository/object reads or Git execution."""
from __future__ import annotations
from collections import deque
from dataclasses import dataclass
import re
from .core import Evidence, MAX_ROWS
from .gitmeta import _HASH, need, records

@dataclass(frozen=True)
class Commit:
    tree: str
    parents: tuple[str,...]
    committed: int
    authored: int
    subject: str

@dataclass
class History:
    commits: dict[str,Commit]
    children: dict[str,list[str]]

def parse(data: bytes) -> History:
    items=records(data)
    need(len(items)%6==0)
    commits={}
    widths=set()
    for i in range(0,len(items),6):
        oid,tree,parent_text,ct,at,subject=items[i:i+6]
        need(bool(_HASH.fullmatch(oid)) and bool(_HASH.fullmatch(tree)) and len(tree)==len(oid) and oid not in commits)
        widths.add(len(oid))
        parents=tuple(parent_text.split(" ")) if parent_text else ()
        need(len(parents)<=64 and len(set(parents))==len(parents)
             and all(_HASH.fullmatch(p) and len(p)==len(oid) and p!=oid for p in parents))
        need(bool(re.fullmatch(r"-?[0-9]{1,12}",ct)) and bool(re.fullmatch(r"-?[0-9]{1,12}",at)) and len(subject)<=4096)
        commits[oid]=Commit(tree,parents,int(ct),int(at),subject)
    need(len(widths)<=1)
    children:dict[str,list[str]]={x:[] for x in commits}
    indegree={}
    for oid,c in commits.items():
        local=[p for p in c.parents if p in commits]
        indegree[oid]=len(local)
        for p in local:children[p].append(oid)
    queue=deque(x for x,n in indegree.items() if not n)
    scanned=0
    while queue:
        oid=queue.popleft();scanned+=1
        for child in children[oid]:
            indegree[child]-=1
            if not indegree[child]:queue.append(child)
    need(scanned==len(commits))
    return History(commits,children)

def merges(data: bytes) -> Evidence:
    h=parse(data);e=Evidence(unknown=int(not h.commits))
    for oid,c in h.commits.items():
        if len(c.parents)>1:
            e.add((oid,),c.parents,{"declared_parent_count":len(c.parents)})
    return e

def omitted_parents(data: bytes) -> Evidence:
    h=parse(data);e=Evidence(unknown=int(not h.commits))
    for oid,c in h.commits.items():
        gaps=tuple(x for x in c.parents if x not in h.commits)
        if gaps:e.add((oid,),gaps,{"declared_parents_not_in_capture":len(gaps),"declared_parent_count":len(c.parents)})
    return e

def first_parent_tree(data: bytes) -> Evidence:
    h=parse(data);e=Evidence(unknown=int(not h.commits))
    for oid,c in h.commits.items():
        if not c.parents:continue
        parent=h.commits.get(c.parents[0])
        if parent is None:
            e.unknown+=1;continue
        if parent.tree==c.tree:
            e.add((oid,),c.parents[0],{"same_recorded_tree_as_first_parent":True})
    return e

def component_groups(nodes,neighbors):
    unseen=set(nodes)
    result=[]
    while unseen:
        first=unseen.pop()
        group=[first];pending=[first]
        while pending:
            n=pending.pop()
            for other in neighbors(n):
                if other in unseen:
                    unseen.remove(other);group.append(other);pending.append(other)
        result.append(tuple(sorted(group)))
    return result

def repeated_tree_regions(data: bytes) -> Evidence:
    h=parse(data);e=Evidence(unknown=int(not h.commits))
    grouped:dict[str,list[str]]={}
    for oid,c in h.commits.items():grouped.setdefault(c.tree,[]).append(oid)
    def neighbors(n):
        return [*h.commits[n].parents,*h.children[n]]
    for tree,members in grouped.items():
        if len(members)<2:continue
        comp=component_groups(members,neighbors)
        if len(comp)>1:
            e.add((tree,),tuple(sorted(comp)),{"tree_object_observations":len(members),"separate_same_tree_recorded_components":len(comp)})
    return e

def parent_clock(data: bytes) -> Evidence:
    h=parse(data);e=Evidence(unknown=int(not h.commits))
    for oid,c in h.commits.items():
        for parent in c.parents:
            previous=h.commits.get(parent)
            if previous is None:e.unknown+=1;continue
            if c.committed<previous.committed:
                gap=previous.committed-c.committed
                e.add((oid,parent),gap,{"recorded_child_committed_seconds_before_parent":gap})
    return e

def author_commit_gap(data: bytes) -> Evidence:
    h=parse(data);e=Evidence(unknown=int(not h.commits))
    for oid,c in h.commits.items():
        delta=c.committed-c.authored
        if delta:
            e.add((oid,),delta,{"recorded_gap_seconds":abs(delta),"committed_after_authored":delta>0})
    return e

def autosquash_markers(data: bytes) -> Evidence:
    h=parse(data);e=Evidence(unknown=int(not h.commits))
    for oid,c in h.commits.items():
        for label in ("fixup","squash","amend"):
            if c.subject.startswith(label+"! "):
                e.add((oid,),label,{"written_autosquash_marker":label})
                break
    return e

def selected_tips(data: bytes) -> Evidence:
    h=parse(data);e=Evidence(unknown=int(not h.commits))
    for oid,children in h.children.items():
        if not children:
            e.add((oid,),True,{"no_selected_child_record":True})
    return e

def disconnected_groups(data: bytes) -> Evidence:
    h=parse(data);e=Evidence(unknown=int(not h.commits))
    def neighbors(n):
        return [*h.commits[n].parents,*h.children[n]]
    for group in component_groups(h.commits,neighbors):
        # Membership is exact and private; edges outside selected log unknown.
        e.add(group,True,{"selected_component_commits":len(group)})
    return e

def consistency_pair(workflow,title,caveat,a,b,attested):
    A=parse(a);B=parse(b)
    keys=sorted(set(A.commits)&set(B.commits))
    rows=[]
    differences=0
    count_fields={"tree":0,"parents":0,"committed":0,"authored":0,"subject":0}
    if attested:
        for slot,oid in enumerate(keys,1):
            x,y=A.commits[oid],B.commits[oid]
            fields=[field for field in count_fields if getattr(x,field)!=getattr(y,field)]
            if fields:
                differences+=1
                for field in fields:count_fields[field]+=1
                if len(rows)<MAX_ROWS:rows.append({"slot":slot,"different_recorded_metadata_fields":fields})
    limited=not attested or not keys or bool(differences)
    return {"schema":"coverwhy-source-review-v1","workflow":workflow,"question":title,"advisory_only":True,
      "scope_asserted_by_user":attested,"scope_verified":False,
      "status":"limited_evidence" if limited else "no_selected_change_observed",
      "counts":{"shared_recorded_commits":len(keys) if attested else 0,"same_id_metadata_disagreements":differences,"fields":count_fields},
      "ambiguous_identities":0,"unresolved_before":int(not A.commits),"unresolved_after":int(not B.commits),
      "rows":rows,"omitted_changed_rows":differences-len(rows),
      "limits":[caveat,"Recorded object IDs and metadata are not authenticated or recomputed. No real repository state or full history is inferred.","No hashes, subjects, authors or timestamps are displayed."]}

LIMIT="Only the explicitly selected saved git log -z metadata; no object authentication, full history, reference tip, identity verification or causation."
WORKFLOWS={
 "merge-parent-records":("Did recorded commits with multiple declared parents change?",merges,LIMIT+" Does not prove merge completion or safety."),
 "selected-parent-gaps":("Which recorded parent links point outside the selected history capture?",omitted_parents,LIMIT+" Boundary gaps can be intentional, not missing objects."),
 "same-tree-first-parent":("Which selected commits record the same tree as a present first parent?",first_parent_tree,LIMIT+" Not proof an empty/redundant commit or unchanged behavior."),
 "separate-tree-observations":("Did exact same recorded tree IDs occur in separate selected same-tree components?",repeated_tree_regions,LIMIT+" Not proof of revert, repetition in chronological order or ancestry beyond recorded links."),
 "parent-timestamp-anomalies":("Did recorded child committer times precede recorded parent committer times?",parent_clock,LIMIT+" No clock verification or fraud/intent inference."),
 "authored-committed-gap":("Did observed author-time vs committer-time gaps change?",author_commit_gap,LIMIT+" Time difference does not establish rebasing, authorship or intent."),
 "autosquash-markers":("Did written fixup/squash/amend subject prefixes change?",autosquash_markers,LIMIT+" Not proof autosquash should be performed; no subject text output."),
 "selected-history-tips":("Which selected history records have no selected child?",selected_tips,LIMIT+" These are captured graph tip candidates, not real ref tips."),
 "selected-history-components":("Did selected commit-parent connectivity groups change?",disconnected_groups,LIMIT+" Disconnected selected evidence does not prove unrelated repository histories."),
}
PAIR_WORKFLOWS={
 "commit-metadata-disagreement":("Do paired saved logs disagree on metadata for the same recorded commit ID?",
                                  "Same-scope caller assertion required; explicit disagreement is uncertainty, not proof which record is correct.")
}
