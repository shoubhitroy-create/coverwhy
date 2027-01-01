"""Local-only reported policy patch locations checked against an immutable Git diff."""
from __future__ import annotations

from pathlib import Path

from coverwhy_changed_quality import MAX_CHANGED, _patch
from coverwhy_diff_review_summary import _path as display_path
from coverwhy_git_diff import acquire_git_diff

STATES=("covered","uncovered","partial","unmeasured")
DISPLAY_STATES=("uncovered","partial","unmeasured")
LABELS={"uncovered":"Reported uncovered", "partial":"Reported partial", "unmeasured":"Unmeasured (not classified as uncovered)"}
MAX_ROWS=20
MAX_LINES=16
ERROR="Unable to reconcile local saved policy locations with the selected immutable Git patch."


def _need(ok:bool)->None:
    if not ok:raise ValueError(ERROR)


def _rows(report:dict,root:Path,base:str,head:str)->tuple[list,dict,str]:
    patch=report.get("patch_files");total=report["scopes"]["total"].get("patch")
    _need(type(patch) is dict and type(total) is dict and total.get("status") in ("observed","not_applicable","inconclusive"))
    # Independently reacquire the selected immutable Git coordinate space.
    # The ordinary policy `--git-base` uses merge-base without rename
    # detection; require the exact selected base to be that merge base.
    saved=acquire_git_diff(root,mode="merge-base",base=base,head=head,detect_renames=False)
    _need(saved.base_commit==base and saved.head_commit==head)
    changed,opaque,_removed=_patch(saved.text.encode("utf-8","surrogateescape"),False)
    counts=dict.fromkeys(STATES,0);targets=[];observed=0
    for path,row in sorted(patch.items()):
        _need(type(path) is str and path in changed and path not in opaque and type(row) is dict and set(row)==set(STATES))
        seen=set();added=set(changed[path][1])
        for state in STATES:
            lines=row[state]
            _need(type(lines) is list and all(type(n) is int and n>0 for n in lines))
            observed+=len(lines);_need(observed<=MAX_CHANGED)
            distinct=set(lines);_need(len(distinct)==len(lines) and not (seen&distinct) and distinct<=added)
            seen.update(distinct);counts[state]+=len(lines)
            if state in DISPLAY_STATES and lines:targets.append((path,state,sorted(lines)))
        _need(bool(seen))
    _need(all(type(total.get(state)) is int and total[state]==counts[state] for state in STATES))
    _need(type(total.get("measured")) is int and total["measured"]==sum(counts[state] for state in STATES if state!="unmeasured"))
    _need(total["status"]!="observed" or total["measured"]>0)
    _need(total["status"]!="not_applicable" or total["measured"]==0)
    return targets,counts,total["status"]


def render(report:dict,root:Path,base:str,head:str)->list[str]:
    """Advisory navigation only; no coverage rerun or raw provenance claim."""
    lines=["", "### Local changed-line navigation (explicit opt-in)", ""]
    try:
        rows,counts,status=_rows(report,root,base,head)
    except (ValueError,OSError,RuntimeError,KeyError,TypeError,RecursionError,OverflowError):
        return lines+["Locations unavailable: the saved patch evidence and selected local immutable Git revision pair could not be reconciled. No change to the strict result."]
    lines += [f"Policy-reported changed coordinates match the selected immutable Git added lines; patch status: `{status}`.",
              f"Reported uncovered: {counts['uncovered']}; partial: {counts['partial']}; unmeasured: {counts['unmeasured']}.", ""]
    if not rows:
        lines += ["No uncovered, partial or unmeasured locations were recorded in the selected patch rows; not a completeness claim."]
    else:
        lines += ["| File at selected head | Recorded state | Changed lines |", "|---|---|---|"]
        for path,state,numbers in rows[:MAX_ROWS]:
            locations=", ".join(map(str,numbers[:MAX_LINES]))
            if len(numbers)>MAX_LINES:locations+=f", … (+{len(numbers)-MAX_LINES} more)"
            lines.append(f"| {display_path(path)} | {LABELS[state]} | {locations} |")
        if len(rows)>MAX_ROWS:lines += ["",f"{len(rows)-MAX_ROWS} more file/state rows in the original policy JSON."]
    lines += ["", "These are saved reported line states checked against immutable Git coordinates, not a new coverage test or authenticated producer/source provenance. Unmeasured is not automatically uncovered. Open the selected head revision (not an unrelated working tree) and original policy JSON for exact locations; escaped or truncated paths are display-only."]
    if status=="inconclusive":lines.append("Patch evidence is inconclusive; reported locations are only the observed subset.")
    return lines
