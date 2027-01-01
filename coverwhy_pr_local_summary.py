"""Local developer summary: strict check outcome plus separate saved advisory observations."""
from __future__ import annotations

from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Optional

import coverwhy_pr_check_preview as check
import coverwhy_pr_health as health
from coverwhy_evidence_io import EvidenceArgumentParser, emit_stdout, read_selected_bytes

MAX_GATES_SHOWN=20
MAX_OUTPUT=32*1024
ERROR="Unable to prepare a consistent local strict-check summary."
_SHA=re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
_PIN=re.compile(r"[0-9a-f]{64}")
_NUMBER=re.compile(r"(?:[+-]?\d{1,18}(?:\.\d{1,18})?|\d{1,18}/\d{1,18})")


def _need(ok:bool)->None:
    if not ok:raise ValueError(ERROR)


def _pinned(path:Path,pin:str,limit:int)->bytes:
    _need(type(pin) is str and _PIN.fullmatch(pin) is not None)
    raw=read_selected_bytes(path,limit);_need(hashlib.sha256(raw).hexdigest()==pin);return raw


def _number(value)->str:
    # Numeric-only display, never free-form policy labels or messages. Values
    # with other legitimate representations remain in the underlying JSON.
    if value is None:return "—"
    return value if type(value) is str and _NUMBER.fullmatch(value) else "see JSON"


def _percent(covered:int,measured:int)->str:
    hundredths=covered*10000//measured
    return f"{hundredths//100}.{hundredths%100:02d}%"


def _strict(raw:bytes,digest:str,base:str,head:str,native:int,policy:int)->tuple[dict,dict]:
    _need(_SHA.fullmatch(base) is not None and _SHA.fullmatch(head) is not None and base!=head)
    _need(type(native) is int and 0<=native<=255 and type(policy) is int and policy in (0,1))
    verdict,counts,problems=check._counts(raw,digest,head,policy)
    report=json.loads(raw.decode("utf-8"),object_pairs_hook=check._pairs,parse_constant=check._invalid)
    # This particular review compares an explicitly selected baseline and
    # current policy evaluation. Do not invent a base for a single-run check.
    _need(report.get("baseline_commit")==base)
    result=("failed_policy" if verdict=="fail" else "inconclusive" if verdict=="inconclusive"
            else "no_applicable_gate" if counts["pass"]==0 else "passed")
    reason="native_failed" if native else result;exit_code=native or policy or int(result!="passed")
    plan={"conclusion":"failure" if exit_code else "success","head_sha":head,"reason":reason,"native_exit":native,
          "policy_exit":policy,"policy_result":result,"gates":counts,"problem_count":problems,"exit_code":exit_code}
    return plan,report


def _failed_minimum_details(report:dict,shown:list[tuple[int,dict]])->list[str]:
    """Explain exact minimum-gate shortfalls in their own measured units.

    Called only for displayed failed minimum checks after the strict preview
    validator has reconciled their measured numerator and denominator.
    """
    details=[]
    metric_rows={kind: (metric,mode) for (metric,mode),kind in check.METRIC_ROWS.items()}
    for index,item in shown:
        if item["status"]!="fail" or item["rule"]!="min":
            continue
        scope=report.get("scopes",{}).get(item["scope"])
        if scope is None:
            continue
        kind=item["kind"]
        if kind=="project":
            row=scope
            unit={"lines":"measured lines","statements":"measured statements"}.get(scope.get("unit"),"measured units")
        elif kind=="patch":
            row=scope["patch"];unit="measured changed lines"
        elif kind in metric_rows:
            metric,mode=metric_rows[kind]
            row=scope["metrics"][metric][mode]
            unit="recorded branch outcomes" if metric=="branches" else "recorded function entries"
        else:
            continue
        covered,measured=row["covered"],row["measured"]
        needed=check.parse_threshold(item["threshold"],name="min",maximum=100)*measured/100
        minimum=-(-needed.numerator//needed.denominator)
        details.append(f"- Check #{index}: {covered}/{measured} {unit} covered; minimum requires {minimum}/{measured} ({minimum-covered} more covered).")
    if not details:
        return []
    return ["","### Failed minimum gates: exact recorded counts","",*details,"",
            "Shortfalls are arithmetic at the recorded denominator only. They do not predict which tests will add coverage or whether a changed source/report scope would pass."]


def _relative_drop_details(report:dict,shown:list[tuple[int,dict]])->list[str]:
    """Explain blocking relative gates without inventing exact baseline counts."""
    details=[]
    for index,item in shown:
        if item["rule"]!="max_drop_pp" or item["status"] not in ("fail","inconclusive"):
            continue
        scope=report.get("scopes",{}).get(item["scope"],{})
        baseline=item.get("baseline")
        baseline_text=baseline+"%" if baseline is not None else "unavailable"
        unit=scope.get("unit")
        unit="measured lines" if unit=="lines" else "measured statements" if unit=="statements" else "measured units"
        covered,measured=scope.get("covered"),scope.get("measured")
        observed=(type(covered) is int and type(measured) is int and 0<=covered<=measured and measured>0)
        if item["status"]=="fail":
            # The strict validator has reconciled exact current counts,
            # reported drop display and stated gate status.
            candidate=f"candidate {covered}/{measured} {unit} covered ({_percent(covered,measured)})."
        else:
            candidate=(f"candidate recorded {covered}/{measured} {unit} covered" if observed else "candidate counts unavailable")+"; comparable drop unproven."
        details.append(f"- Check #{index}: baseline percentage display {baseline_text}; {candidate}")
    if not details:
        return []
    return ["","### Blocking relative gates: recorded baseline and candidate evidence","",*details,"",
            "Exact baseline counts are not in the policy receipt. Inconclusive candidate counts, if supplied, are recorded evidence only, not proof of complete or comparable scope."]


def _patch_state_details(report:dict,shown:list[tuple[int,dict]])->list[str]:
    """Explain the measured changed-line denominator from reconciled recorded counts."""
    details=[]
    for index,item in shown:
        if item["kind"]!="patch" or item["rule"]!="min":
            continue
        scope=report.get("scopes",{}).get(item["scope"],{})
        patch=scope.get("patch",{})
        if not isinstance(patch,dict):
            continue
        covered,uncovered,partial,unmeasured,measured=(patch.get(key) for key in (
            "covered","uncovered","partial","unmeasured","measured"))
        if (not all(type(value) is int and value>=0 for value in (covered,uncovered,partial,unmeasured,measured))
                or covered+uncovered+partial!=measured):
            continue
        if not (uncovered or partial or unmeasured):
            continue
        additions="addition" if unmeasured==1 else "additions"
        coverage_label="fully covered" if scope.get("unit")=="statements" else "covered"
        details.append(f"- Check #{index}: {covered} {coverage_label}, {uncovered} uncovered, {partial} partial; "
                       f"{measured} measured changed lines. {unmeasured} unmeasured {additions} outside that denominator.")
        if item["status"]=="inconclusive":
            details.append("  These are recorded states only; complete comparable patch evidence is unproven.")
        if scope.get("unit")=="statements":
            pc,pm=scope.get("covered"),scope.get("measured")
            if scope.get("status")=="observed" and type(pc) is int and type(pm) is int and 0<=pc<=pm and pm>0:
                details.append(f"  Same scope records {pc}/{pm} weighted Go statements in the project metric; "
                               "the patch states are block-derived changed lines, not branch coverage.")
            else:
                details.append("  The Go project metric uses weighted statements; the patch states are block-derived changed lines, not branch coverage.")
    if not details:
        return []
    return ["","### Recorded changed-line states","",*details,"",
            "Partial changed lines count in the measured denominator, but not as covered. Unmeasured additions are not automatically uncovered."]


def _scope_evidence_rows(report:dict,shown:list[tuple[int,dict]])->list[str]:
    """Project reconciled exact counts for displayed determinate coverage gates."""
    rows=[]
    metric_rows={kind: (metric,mode) for (metric,mode),kind in check.METRIC_ROWS.items()}
    for index,item in shown:
        status,kind,rule=item["status"],item["kind"],item["rule"]
        if status not in ("pass","fail","not_applicable"):
            continue
        scope=report.get("scopes",{}).get(item["scope"],{})
        baseline="—"
        if kind=="project" and status!="not_applicable":
            row=scope
            unit={"lines":"measured lines","statements":"measured statements"}.get(scope.get("unit"),"measured units")
            if rule=="max_drop_pp":
                baseline=_number(item.get("baseline"))
        elif kind=="patch":
            row=scope.get("patch",{});unit="measured changed lines"
        elif kind in metric_rows:
            metric,mode=metric_rows[kind]
            row=scope.get("metrics",{}).get(metric,{}).get(mode,{})
            unit="recorded branch outcomes" if metric=="branches" else "recorded function entries"
        else:
            continue
        covered,measured=row.get("covered"),row.get("measured")
        if not (type(covered) is int and type(measured) is int and 0<=covered<=measured
                and (measured>0 if status!="not_applicable" else measured==0)):
            continue
        rows.append(f"| {index} | {unit} | {covered} | {measured} | {baseline} | {status} |")
    lines=["","### Exact candidate measurement counts (displayed gates)","",
           "| Policy check index | Unit | Covered | Measured | Baseline percentage display | Status |",
           "|---:|---|---:|---:|---:|---|"]
    lines.extend(rows or ["No displayed determinate coverage gate counts."])
    lines += ["", "Only displayed determinate coverage gates and reconciled empty patch/metric gates are listed; inconclusive and non-coverage gates remain in the gate table.",
              "Counts use each recorded gate's own scope and measurement unit, not a combined score. Empty measurements are not zero percent; exact baseline counts are not in this policy receipt."]
    return lines


def _gate_rows(report:dict,scope_evidence:bool=False)->list[str]:
    lines=["", "### Evaluated gate details (local)","", "| Policy check index | Scope | Gate / rule | Threshold | Actual | Status |",
           "|---:|---|---|---:|---:|---|"]
    scopes={};items=report["checks"]
    indexed=list(enumerate(items,1))
    # Keep the original policy check positions and anonymized scope labels
    # even when the bounded table has to prioritize actionable checks.
    for _,item in indexed:
        scope=item["scope"]
        if scope not in scopes:
            category="Total" if scope=="total" else "Flag" if scope.startswith("flag:") else "Component" if scope.startswith("component:") else "Scope"
            scopes[scope]=category if category=="Total" else f"{category} #{len(scopes)+1}"
    if len(indexed)>MAX_GATES_SHOWN:
        blocking={"fail","inconclusive"}
        indexed=[pair for pair in indexed if pair[1]["status"] in blocking]+[
            pair for pair in indexed if pair[1]["status"] not in blocking]
    shown=indexed[:MAX_GATES_SHOWN]
    for index,item in shown:
        actual=_number(item["actual"]) if item["status"] in ("pass","fail") else "—"
        lines.append(f"| {index} | {scopes[item['scope']]} | {item['kind']} / {item['rule']} | {_number(item['threshold'])} | {actual} | {item['status']} |")
    if len(items)>MAX_GATES_SHOWN:
        omitted=Counter(item["status"] for _,item in indexed[MAX_GATES_SHOWN:])
        lines.append(f"Showing {len(shown)} of {len(items)} checks, prioritizing failed and inconclusive checks in original policy order.")
        lines.append(f"Not shown: {omitted['pass']} passed, {omitted['fail']} failed, {omitted['inconclusive']} inconclusive, {omitted['not_applicable']} not applicable. The policy JSON retains every check.")
    if not items:lines.append("No configured gate rows.")
    lines.extend(_failed_minimum_details(report,shown))
    lines.extend(_relative_drop_details(report,shown))
    lines.extend(_patch_state_details(report,shown))
    if scope_evidence:
        lines.extend(_scope_evidence_rows(report,shown))
    lines += ["", "Min gates use percentages, max_drop_pp uses percentage points, and max_lost_lines uses line counts.", "Check indexes are 1-based positions in the selected policy JSON `checks` array; scope names and problem details stay in that local file."]
    return lines


# Precisely observed policy reasons for ordinary missing report scope.
# Do not render arbitrary reason strings, interpolate any labels, or match
# prefixes that might reinterpret an unrelated/scoped producer description.
_MISSING_SCOPE_REASON_LABELS={
    "file measured by this flag in the baseline is now missing from its reports":
        "Baseline source absent from a flag's current reports",
    "file was measured in the baseline and is now missing from every report":
        "Baseline source absent from all current reports",
}


def _policy_problem_details(report:dict)->list[str]:
    """Classify only exact known policy-wide observations; keep other details private."""
    problems=report["problems"]
    if not problems:
        return []
    counts=Counter()
    unknown=0
    for item in problems:
        label=_MISSING_SCOPE_REASON_LABELS.get(item["reason"])
        if label is None:
            unknown+=1
        else:
            counts[label]+=1
    lines=["","### Recorded policy-wide evidence problems",""]
    for label in _MISSING_SCOPE_REASON_LABELS.values():
        n=counts[label]
        if n:
            plural="record" if n==1 else "records"
            lines.append(f"- {label}: {n} problem {plural}.")
    lines.append(f"- Other/unclassified problem records: {unknown}.")
    if counts:
        lines.append("Review the current report inventory and measurement scope before rerunning policy.")
    lines += ["These counts describe policy-wide problem records, not unique files or causes assigned to individual gates.",
              "Exact flags, paths and other reason details stay in the original local policy JSON."]
    return lines


def _advisory(family:str,path:Optional[Path],pin:Optional[str],base:str,head:str)->list[str]:
    label="Coverage" if family=="coverage" else "JUnit tests"
    lines=["", f"### {label}: selected saved observations", ""]
    if path is None or pin is None:
        return lines+["Not supplied with both a file and its independent SHA-256. No change to the strict result."]
    try:
        raw=_pinned(path,pin,health.MAX_FILE_BYTES);report=health.parse_json(raw);obs=health.adapt(family,report)
        if family=="coverage":
            a,b=report["before"];c,d=report["after"]
            unit={"go":"statements","coverage-py":"lines","lcov":"lines","cobertura":"lines"}.get(report.get("format"),"units")
            lines += [f"Observed coverage: {a}/{b} ({_percent(a,b)}) → {c}/{d} ({_percent(c,d)}).",
                      f"Reported measurement unit: {unit}. Covered units change: {c-a:+d}; measured units change: {d-b:+d}.",
                      "Coverage comparison has no independently verified revision pair; its scope may differ from strict policy."]
            # Use the exact saved counts, not their truncated percentages.
            # This is advisory on that pair only, never a strict policy claim.
            if d<b and c<=a and c*b>a*d:
                change="fewer covered units" if c<a else "no additional covered units"
                lines.append(f"Higher saved percentage with {change}: the measured denominator shrank, not evidence of better tests.")
        else:
            old,new=report["baseline"]["outcomes"],report["candidate"]["outcomes"]
            if obs.revisions!=(None,None) and any(value is not None and value!=expected for value,expected in zip(obs.revisions,(base,head))):
                return lines+["Saved JUnit revision labels differ from the selected pair; observations withheld. No change to the strict result."]
            lines += [f"Test records: {report['baseline']['records']} → {report['candidate']['records']}.",
                      f"Failure/error records: {old['failure']+old['error']} → {new['failure']+new['error']}; skipped records: {old['skipped']} → {new['skipped']}.",
                      ("Saved JUnit caller revision labels match the selected pair; these are not provenance." if obs.revisions==(base,head)
                       else "Saved JUnit caller revision labels are incomplete or absent; scope is unverified.")]
        already_shown={"covered","measured","test_records","candidate_failed_tests"}
        lines += ["- " + m["label"] + ": " + str(m["value"]) for m in obs.metrics if m["code"] not in already_shown]
        if obs.review:lines += ["Review observations: " + "; ".join(reason.replace("_"," ") for reason in obs.review) + "."]
        if obs.unknown:lines += ["Evidence limits: " + "; ".join(reason.replace("_"," ") for reason in obs.unknown) + "."]
        if not obs.review and not obs.unknown:lines += ["No selected concerning observation; not a separate pass or completeness proof."]
        return lines
    except (ValueError,OSError,KeyError,TypeError,IndexError,OverflowError,RecursionError):
        return ["",f"### {label}: selected saved observations","Unavailable or unsupported pinned comparison. No change to the strict result."]


def render(policy_report:Path,policy_sha:str,base:str,head:str,native:int,policy:int,coverage:Optional[Path]=None,
           coverage_sha:Optional[str]=None,tests:Optional[Path]=None,tests_sha:Optional[str]=None,patch_git_root:Optional[Path]=None,
           scope_evidence:bool=False)->tuple[str,int]:
    raw=_pinned(policy_report,policy_sha,check.MAX_REPORT);plan,report=_strict(raw,policy_sha,base,head,native,policy)
    lines=["# Local PR review summary","", "Strict check outcome (native exit takes precedence):", "",check._summary(plan), "",
           f"Selected baseline: `{base}`", ""]
    lines.extend(_gate_rows(report,scope_evidence))
    lines.extend(_policy_problem_details(report))
    if patch_git_root is not None:
        from coverwhy_pr_patch_locations import render as patch_locations
        lines.extend(patch_locations(report,patch_git_root,base,head))
    lines.extend(_advisory("coverage",coverage,coverage_sha,base,head));lines.extend(_advisory("tests",tests,tests_sha,base,head))
    lines += ["", "Open the selected policy JSON for exact scope names, every gate and problem details; open the original comparison JSON or specialist local report for file/line/test navigation.",
              "Advisory observations do not alter the strict outcome. No common report provenance, native execution authentication, merge approval or published check is established."]
    return "\n".join(lines),plan["exit_code"]


def main()->int:
    parser=EvidenceArgumentParser(description=__doc__);once=check._Once
    for name in ("policy-report",):parser.add_argument("--"+name,required=True,type=Path,action=once)
    for name in ("policy-sha256","base","head"):parser.add_argument("--"+name,required=True,action=once)
    parser.add_argument("--native-exit",required=True,type=check._exit,action=once);parser.add_argument("--policy-exit",required=True,type=check._exit,choices=(0,1),action=once)
    for name in ("coverage","tests"):
        parser.add_argument("--"+name,type=Path,action=once);parser.add_argument("--"+name+"-sha256",action=once)
    parser.add_argument("--patch-git-root",type=Path,action=once,help="opt-in local path/line navigation checked against selected immutable Git revision pair")
    parser.add_argument("--scope-evidence",action="store_true",help="show exact candidate counts for displayed determinate coverage gates")
    args=parser.parse_args()
    try:
        summary,status=render(args.policy_report,args.policy_sha256,args.base,args.head,args.native_exit,args.policy_exit,
                              args.coverage,args.coverage_sha256,args.tests,args.tests_sha256,args.patch_git_root,args.scope_evidence)
        output_error=emit_stdout(summary,limit_bytes=MAX_OUTPUT)
        return args.native_exit or output_error or status
    except (ValueError,OSError,KeyError,TypeError,IndexError,OverflowError,RecursionError):
        print(ERROR,file=sys.stderr);return args.native_exit or 2


if __name__=="__main__":
    sys.exit(main())
