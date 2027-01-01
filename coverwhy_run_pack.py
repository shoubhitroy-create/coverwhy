"""Inspect and compare selected local saved test/coverage report packs."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
import hashlib
import hmac
import json
import os
from pathlib import Path, PurePosixPath
import re
import time
from typing import Any, Optional, Sequence

from coverwhy_json_contract import lossless_json_integers
from coverwhy_doctor import DoctorError, Snapshot, _engine, _snapshot
from coverwhy_evidence_io import (
    EvidenceArgumentParser, EvidenceIOError, _check_windows_drive,
    _lexical_path, emit_stdout, read_selected_bytes,
)
from coverwhy_workspace.plan import metadata, plan as workspace_plan
from coverwhy_workspace.safeio import _stable, directory, relative, validate_root
from coverwhy_workspace.scan import Limits, MIB, Scan

SCHEMA = "coverwhy-run-pack-v1"
MAX_REPORT = 8 * MIB
MAX_TREE_REPORTS = 16
MAX_CAPTURE_BYTES = 32 * MIB
MAX_MANIFEST = MIB
MAX_ENGINE_SECONDS = 60
LIMITS = Limits(depth=8, entries=10_000, size=MAX_REPORT, probes=32, seconds=15)
SHA = re.compile(r"[0-9a-f]{64}")
ORDINAL = re.compile(r"report[-_]\d{3,}\.(?:out|json|lcov|xml|cobertura|junit|txt|info|cov)", re.I)
LIMITATIONS = [
    "Selected saved evidence only. Neither report identity, producer provenance, completed run scope nor safe merge is independently established.",
    "Each result belongs to one report or one exact report pair. No coverage/test counts are combined across files, formats or shards.",
    "An identical file, a missing or unrecognized report, an omitted path or an unmatched identity does not establish unchanged testing.",
    "Default output omits paths, fingerprints, source and test identities. Local-view paths and digests are private; even aggregate observations may be sensitive.",
    "The analyzer reads stable local files only. No project code, tests, discovered commands, archive extraction, network or filesystem writes. Separate reads are not an atomic snapshot.",
]
# Workspace scanner reason vocabulary is fixed; preserve distinctions rather
# than overloading omitted counts as estimates of unseen descendants.
OMISSIONS = {
    "time limit": "time_limit",
    "link or special file": "link_or_special_file",
    "outside report name policy": "outside_report_name_policy",
    "empty": "empty_candidate",
    "size limit": "size_limit",
    "read or probe limit": "read_or_probe_limit",
    "parser timeout": "parser_timeout",
    "unrecognized or invalid": "unrecognized_or_invalid_candidate",
    "unavailable, changed or parser stopped": "unavailable_changed_or_parser_stopped",
    "entry limit (directory skipped)": "entry_limit_directory_skipped",
    "private, ignored or unsafe name": "private_ignored_or_unsafe_name",
    "depth limit": "depth_limit",
    "unreadable or changed entry": "unreadable_or_changed_entry",
    "requested file missing": "requested_file_missing",
}


class PackError(ValueError):
    """Fixed local failure with safe status."""

    def __init__(self, status: str) -> None:
        super().__init__("Selected run-pack evidence cannot be used.")
        self.status = status


@dataclass
class Inventory:
    root: str
    scanner: Scan = field(repr=False)
    raw: dict[str, Any] = field(repr=False)
    manifest_path: Optional[str] = field(default=None, repr=False)
    manifest_sha: Optional[str] = field(default=None, repr=False)
    run: dict[str, Any] = field(default_factory=dict, repr=False)
    manifest_matches: bool = True
    manifest_material_omissions: dict[str, int] = field(default_factory=dict)

    @property
    def reports(self) -> list[dict[str, Any]]:
        return self.raw["reports"]

    @property
    def by_path(self) -> dict[str, dict[str, Any]]:
        return {r["path"]: r for r in self.reports}

    @property
    def omissions(self) -> dict[str, int]:
        return {OMISSIONS.get(k, "other_excluded_entry"): n for k, n in self.raw["omitted"].items()}

    @property
    def material_omissions(self) -> bool:
        # Known unrelated report-name policy exclusions (such as an inventory
        # JSON) are explicit but not an indication of an attempted report
        # parse. All other omissions prevent an all-selected-evidence result.
        return bool(self.manifest_material_omissions) or any(
            n for code,n in self.omissions.items() if code != "outside_report_name_policy")


@dataclass
class PairPlan:
    inventories: tuple[Inventory, Inventory] = field(repr=False)
    only: tuple[str, ...]
    pairs: list[dict[str, Any]] = field(repr=False)
    blocks: list[str]
    digest: str

    @property
    def ready_count(self) -> int:
        return sum(r["state"] == "ready_exact" for r in self.pairs)

    @property
    def unresolved_count(self) -> int:
        return len(self.pairs) - self.ready_count


def _root_path(value: str) -> str:
    windows = os.name == "nt"
    if value not in ((".", "./", ".\\") if windows else (".", "./")):
        _lexical_path(value, windows=windows)
    path = validate_root(value)
    absolute = _lexical_path(path, windows=windows)
    if windows:
        _check_windows_drive(absolute)
    return str(path)


def _nonoverlap(first: str, second: str) -> None:
    # Held directory identities also reject exact aliases and actual ancestor
    # overlap. No resolution follows symlinks. Mount provenance is unverified.
    with directory(first) as a, directory(second) as b:
        ai, bi = os.fstat(a.fd), os.fstat(b.fd)
        if os.path.samestat(ai, bi):
            raise PackError("overlapping_roots")
        try:
            with directory(first, forbidden=bi), directory(second, forbidden=ai):
                pass
        except ValueError:
            raise PackError("overlapping_roots") from None


def _selection(values: Sequence[str]) -> tuple[str, ...]:
    paths = []
    if len(values) > MAX_TREE_REPORTS:
        raise PackError("selection_limit")
    for value in values:
        if len(value) > 8192:
            raise PackError("invalid_selection")
        lexical = _lexical_path(value, windows=os.name == "nt")
        if lexical.anchor:
            raise PackError("invalid_selection")
        paths.append("/".join(relative(value)))
    if len(set(paths)) != len(paths):
        raise PackError("duplicate_selection")
    return tuple(sorted(paths))


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise PackError("invalid_manifest")
    return result


def _bad_constant(_: str) -> Any:
    raise PackError("invalid_manifest")


def _manifest_integer(value: str) -> int:
    if re.fullmatch(r"0|[1-9][0-9]{0,17}",value) is None:
        raise PackError("invalid_manifest")
    return int(value)


def _manifest(path: str, inventory: Inventory) -> None:
    # Only an explicit existing workspace inventory file, never a filename
    # discovered from report content or arbitrary snapshot marker format.
    target = _root_path(path)
    if not Path(target).name.endswith(".cw.json"):
        raise PackError("invalid_manifest")
    raw = read_selected_bytes(target, MAX_MANIFEST)
    doc = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_bad_constant,
                     parse_int=_manifest_integer, parse_float=_bad_constant)
    if (not isinstance(doc, dict) or
            set(doc) != {"schema","kind","partial","omitted","reports","run"} or
            type(doc["schema"]) is not int or doc["schema"] != 1 or
            doc["kind"] != "inventory" or doc["partial"] is not False or
            not isinstance(doc["reports"], list) or len(doc["reports"]) > MAX_TREE_REPORTS or
            not isinstance(doc["omitted"], dict) or len(doc["omitted"]) > 32 or
            not all(k in OMISSIONS and type(v) is int and 0 <= v <= 100_000
                    for k,v in doc["omitted"].items()) or
            not isinstance(doc["run"], dict) or set(doc["run"]) != set(metadata())):
        raise PackError("invalid_manifest")
    # Compare exact canonical inventory with actual discovered reports. No
    # filename from this metadata is opened or used as a discovery directive.
    inventory.run = metadata(**doc["run"])
    # A saved inventory may remember malformed or empty report evidence
    # no longer visible in the freshly scanned directory. Report-list equality
    # does not erase that recorded uncertainty. Keep the two counts separate;
    # they may refer to the same omitted entries, or different ones.
    inventory.manifest_material_omissions = {OMISSIONS[key]: count for key, count in doc["omitted"].items()
                                             if count and key != "outside report name policy"}
    inventory.manifest_matches = (json.dumps(doc["reports"],sort_keys=True,allow_nan=False) ==
                                  json.dumps(inventory.reports,sort_keys=True,allow_nan=False))
    inventory.manifest_path = target
    inventory.manifest_sha = hashlib.sha256(raw).hexdigest()


def _inventory(root: str, only: tuple[str, ...], manifest_path: Optional[str]) -> Inventory:
    scanner = Scan(LIMITS)
    raw = scanner.run(root, only, missing_ok=True)
    scanner.recheck(root)
    inv = Inventory(root,scanner,raw,run=metadata())
    if manifest_path:
        _manifest(manifest_path,inv)
    return inv


def _blocks(invs: Sequence[Inventory]) -> list[str]:
    out = []
    if any(inv.raw["partial"] for inv in invs):
        out.append("partial_discovery")
    if any(len(inv.reports) > MAX_TREE_REPORTS for inv in invs):
        out.append("recognized_report_limit")
    if sum(r["size"] for inv in invs for r in inv.reports) > MAX_CAPTURE_BYTES:
        out.append("combined_capture_byte_limit")
    if any(not inv.manifest_matches for inv in invs):
        out.append("manifest_inventory_mismatch")
    if len(invs)==2 and any(invs[0].run[k] and invs[1].run[k] and invs[0].run[k]!=invs[1].run[k]
                            for k in ("tool","config_id")):
        out.append("declared_run_context_mismatch")
    return out


def _pairs(a: Inventory, b: Inventory, only: tuple[str, ...], blocks: list[str]) -> list[dict[str, Any]]:
    # Reuse the existing structural match rules, deliberately ignoring the
    # planner's proposed argv: never execute or expose command strings.
    p = workspace_plan(a.root,b.root,[a.raw,b.raw],[None,None])
    left,right=a.by_path,b.by_path
    rows=[]
    for match in p["matches"]:
        x,y=left.get(match["base"]),right.get(match["head"])
        state=match["status"]
        if state=="exact":
            assert x is not None and y is not None
            if blocks:
                state="blocked"
            elif ORDINAL.fullmatch(PurePosixPath(x["path"]).name):
                state="opaque_ordinal_identity_unverified"
            elif x["sha256"]==y["sha256"]:
                state="identical_bytes_distinct_run_unestablished"
            else:
                state="ready_exact"
        elif state=="unmatched":
            state="baseline_report_without_paired_candidate" if x else "candidate_report_without_paired_baseline"
        reason={
            "same relative path, format, unit and mode":"same_relative_path_and_signature",
            "same path but different format, unit or mode":"incompatible_format_unit_or_mode",
            "duplicate bytes within a snapshot":"duplicate_bytes_in_snapshot",
            "unique basename and format, different directories":"moved_path_not_verified",
            "no unique relative path match":"ambiguous_matching_paths",
            "no candidate of the same format, unit or mode":"no_compatible_candidate",
            "no baseline selected":"no_selected_baseline",
            "review inventory or scan warnings":"inventory_or_discovery_warning",
        }.get(match["reason"],"structural_match_needs_review")
        if state in ("blocked","opaque_ordinal_identity_unverified","identical_bytes_distinct_run_unestablished"):
            reason=state
        rows.append({"state":state,"reason":reason,"baseline":x,"candidate":y})
    # An explicitly selected path absent/unrecognized on *both* sides is
    # otherwise invisible in the existing planner. Keep that unknown visible.
    for name in only:
        if name not in left and name not in right:
            rows.append({"state":"selected_path_unavailable_both","reason":"absent_or_unrecognized_in_both_scans","baseline":None,"candidate":None,"selected_path":name})
    return rows


def _token(a: Inventory,b: Inventory,only: tuple[str,...],pairs: list[dict[str,Any]],blocks: list[str]) -> str:
    def bind(inv: Inventory) -> dict[str,Any]:
        st=inv.scanner.origin
        assert st is not None
        return {"root":inv.root,"root_identity":[st.st_dev,st.st_ino],"reports":inv.reports,
                "partial":inv.raw["partial"],"omissions":inv.raw["omitted"],
                "manifest":{"path":inv.manifest_path,"sha256":inv.manifest_sha,"matches":inv.manifest_matches,
                            "declared_run":inv.run}}
    canonical={"schema":SCHEMA,"intent":"compare_exact_recognized_same_scope_after_caller_confirmation",
               "selection":list(only),"limits":{"depth":LIMITS.depth,"entries":LIMITS.entries,"per_report":MAX_REPORT,
               "probes":LIMITS.probes,"scan_seconds":LIMITS.seconds,"recognized_per_tree":MAX_TREE_REPORTS,
               "combined_bytes":MAX_CAPTURE_BYTES,"engine_seconds":MAX_ENGINE_SECONDS},
               "inputs":[bind(a),bind(b)],"pairs":pairs,"blocks":blocks}
    return hashlib.sha256(json.dumps(canonical,sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False).encode("ascii")).hexdigest()


def build_plan(base: str, head: str, only: Sequence[str]=(),base_manifest: Optional[str]=None,
               head_manifest: Optional[str]=None) -> PairPlan:
    roots=(_root_path(base),_root_path(head))
    _nonoverlap(*roots)
    selected=_selection(only)
    a=_inventory(roots[0],selected,base_manifest)
    b=_inventory(roots[1],selected,head_manifest)
    # The original discovered directory/file identities must survive both scans.
    for inv in (a,b):
        inv.scanner.recheck(inv.root)
    _nonoverlap(*roots)
    blocks=_blocks((a,b))
    pairs=_pairs(a,b,selected,blocks)
    for inv in (a,b):
        inv.scanner.recheck(inv.root)
    return PairPlan((a,b),selected,pairs,blocks,_token(a,b,selected,pairs,blocks))


def _capture(invs: Sequence[Inventory]) -> list[dict[str,Snapshot]]:
    if _blocks(invs):
        raise PackError("capture_blocked")
    captured=[]
    # Capture every recognized report, *including unmatched and identical
    # rows*, before any worker is called. All selected bytes are revalidated
    # against the recently rebuilt reviewed inventory.
    for inv in invs:
        out={}
        for r in inv.reports:
            snap=_snapshot(inv.root,r["path"],MAX_REPORT)
            if snap.sha256 != r["sha256"] or len(snap.data)!=r["size"]:
                raise PackError("evidence_changed")
            _stable(inv.scanner.identities[r["path"]],snap.identity)
            out[r["path"]]=snap
        captured.append(out)
    for inv in invs:
        inv.scanner.recheck(inv.root)
        if inv.manifest_path:
            raw=read_selected_bytes(inv.manifest_path,MAX_MANIFEST)
            if hashlib.sha256(raw).hexdigest()!=inv.manifest_sha:
                raise PackError("evidence_changed")
    if len(invs)==2:
        _nonoverlap(invs[0].root,invs[1].root)
    return captured


def _safe_report(row: Optional[dict[str,Any]],local: bool) -> Optional[dict[str,Any]]:
    if row is None:
        return None
    out={k:row[k] for k in ("format","unit","mode","size")}
    if local:
        out.update(path=row["path"],sha256=row["sha256"])
    return out


def _pair_rows(plan: PairPlan,local: bool) -> list[dict[str,Any]]:
    out=[]
    for i,r in enumerate(plan.pairs,1):
        row={"slot":i,"state":r["state"],"reason":r["reason"],"baseline":_safe_report(r["baseline"],local),
             "candidate":_safe_report(r["candidate"],local),"diagnostic":None}
        if local and "selected_path" in r:
            row["selected_relative_path"]=r["selected_path"]
        out.append(row)
    return out


def _base(mode: str,status: str,only: Sequence[str],invs: Sequence[Inventory],
          local: bool) -> dict[str,Any]:
    return {"schema":SCHEMA,"mode":mode,"status":status,"advisory_only":True,
            "selected_scope":"explicit_paths" if only else "recognized_reports_in_selected_directories",
            "scope_confirmed_by_user":False,"scope_verified":False,"whole_run_completeness":"unverified",
            "exact_recognized_bytes_revalidated":False,
            "inventories":[{"side":("current" if len(invs)==1 else ("baseline","candidate")[n]),
                            "recognized_report_count":len(inv.reports),
                            "scan_partial":inv.raw["partial"],"omitted":inv.omissions,
                            "manifest_material_omissions":inv.manifest_material_omissions,
                            "inventory_manifest":"matches_selected_scan" if inv.manifest_path and inv.manifest_matches else
                            "mismatch" if inv.manifest_path else "not_supplied",
                            **({"local_root":inv.root} if local else {})} for n,inv in enumerate(invs)],
            "plan_digest":None,"rows":[],"blocks":[],"limits":LIMITATIONS}


def _counts(result: dict[str,Any]) -> dict[str,Any]:
    rows=result["rows"]
    result["counts"]={"rows":len(rows),"rows_by_state":dict(sorted(Counter(r["state"] for r in rows).items())),
                      "current_report_observations":sum(r["state"]=="current_observed" for r in rows),
                      "compared_report_pairs":sum(r["state"]=="compared" for r in rows),
                      "rows_with_diagnostic_notes":sum(bool(r.get("diagnostic") and r["diagnostic"]["review_reasons"]) for r in rows),
                      "rows_with_review_observations":sum(bool(r.get("review_observations")) for r in rows)}
    return result


def plan_report(plan: PairPlan, local: bool=False) -> dict[str,Any]:
    limited=bool(plan.unresolved_count or any(inv.material_omissions for inv in plan.inventories))
    status=("plan_blocked" if plan.blocks else "nothing_to_compare" if not plan.ready_count else
            "plan_ready_with_unknown" if limited else "plan_ready")
    result=_base("plan",status,plan.only,plan.inventories,local)
    result.update(rows=_pair_rows(plan,local),blocks=plan.blocks,
                  ready_pairs=plan.ready_count,unresolved_plan_rows=plan.unresolved_count,
                  plan_digest=plan.digest if local and plan.ready_count and not plan.blocks else None)
    return _counts(result)


def _engine_call(snapshots: Sequence[Snapshot],deadline: float) -> dict[str,Any]:
    remaining=deadline-time.monotonic()
    if remaining<1:
        raise PackError("parser_budget_exhausted")
    # Existing bounded trusted worker consumes bytes only. Its explicit
    # aggregate projection contains no names/messages/paths; never forward
    # the underlying comparison's changed-file or testcase identity rows.
    result=_engine(snapshots,min(15,int(remaining)))
    fields=("status","headline","metrics","review_reasons","signature" if len(snapshots)==1 else "signatures")
    return {key:result[key] for key in fields if key in result}


def _review_observations(diag: dict[str,Any]) -> list[str]:
    """Fixed labels selecting existing numeric facts; not a new inference or gate."""
    metrics=diag["metrics"]
    codes=[]
    if diag["status"]=="compared" and diag["signatures"][0][0]=="junit":
        change=metrics["change_counts"]
        for key,code in (("regression","matched_test_regressions"),("newly_skipped","matched_newly_skipped_tests"),
                         ("persistent_failure","matched_persistent_failures"),("failure_kind_changed","matched_failure_kind_changes"),
                         ("unknown_outcome","matched_unknown_outcomes"),("ambiguous_identity","ambiguous_test_identities"),
                         ("baseline_only","baseline_only_test_identities")):
            if change[key]:codes.append(code)
        outcomes=metrics["candidate"]["outcomes"]
        if outcomes["failure"] or outcomes["error"]:codes.append("candidate_failing_or_errored_test_records")
    elif diag["status"]=="compared":
        if metrics["scope_changed"]:codes.append("coverage_reported_scope_changed")
        if metrics["diagnosis_code"] in ("coverage_down","pct_up_no_more_covered","pct_down_no_fewer_covered"):
            codes.append("coverage_headline_needs_review")
    elif diag["status"]=="current" and diag["signature"][0]=="junit":
        outcomes=metrics["outcomes"]
        if outcomes["failure"] or outcomes["error"]:codes.append("current_failing_or_errored_test_records")
        if outcomes["unknown"]:codes.append("current_unknown_test_outcomes")
    if diag["review_reasons"]:
        codes.append("existing_diagnostic_review_notes")
    return codes


def _signature(r: dict[str,Any]) -> list[Any]:
    return [r["format"],r["unit"],r["mode"]]


def inspect_directory(root: str, only: Sequence[str]=(),manifest: Optional[str]=None,
                      local: bool=False) -> tuple[dict[str,Any],int]:
    selected=_selection(only)
    inv=_inventory(_root_path(root),selected,manifest)
    result=_base("inspect","current_observations",selected,(inv,),local)
    blocks=_blocks((inv,))
    result["blocks"]=blocks
    repeats=Counter(r["sha256"] for r in inv.reports)
    rows: list[dict[str,Any]]=[{"slot":i,"state":"blocked" if blocks else "recognized","report":_safe_report(r,local),
           "repeated_content_in_selection":repeats[r["sha256"]]>1,"diagnostic":None}
          for i,r in enumerate(inv.reports,1)]
    found=inv.by_path
    for name in selected:
        if name not in found:
            row: dict[str,Any]={"slot":len(rows)+1,"state":"selected_path_unavailable","report":None,
                 "repeated_content_in_selection":False,"diagnostic":None}
            if local:
                row["selected_relative_path"]=name
            rows.append(row)
    result["rows"]=rows
    if blocks:
        result["status"]="blocked"
        return _counts(result),2
    snapshots=_capture((inv,))[0]
    result["exact_recognized_bytes_revalidated"]=True
    deadline=time.monotonic()+MAX_ENGINE_SECONDS
    processor_error=False
    for r,row in zip(inv.reports,rows):
        try:
            diag=_engine_call([snapshots[r["path"]]],deadline)
            if diag.get("signature")!=_signature(r) or diag.get("status")!="current":
                raise PackError("parser_result_not_current")
        except (DoctorError,PackError,KeyError,ValueError,OverflowError,RecursionError):
            row["state"]="diagnosis_unavailable"
            processor_error=True
            continue
        row.update(state="current_observed",diagnostic=diag,review_observations=_review_observations(diag))
    if processor_error or inv.material_omissions or not inv.reports or any(
        row["state"]!="current_observed" or row["repeated_content_in_selection"] for row in rows
    ):
        result["status"]="evidence_incomplete"
    elif any(row.get("review_observations") for row in rows):
        result["status"]="current_observations_with_notes"
    return _counts(result),2 if processor_error else 0


def _compare_confirmed_plan(plan: PairPlan, confirmation: str, scope_confirmed: bool,
                 local: bool=False) -> tuple[dict[str,Any],int]:
    result=_base("compare","compared_selected_pairs",plan.only,plan.inventories,local)
    result.update(rows=_pair_rows(plan,local),blocks=plan.blocks,ready_pairs=plan.ready_count,
                  unresolved_plan_rows=plan.unresolved_count)
    # Only compare a newly rebuilt plan whose exact bytes/paths and scope
    # selection match the caller's reviewed digest; no saved command object.
    if not scope_confirmed or not SHA.fullmatch(confirmation):
        result["status"]="confirmation_required"
        return _counts(result),2
    if not hmac.compare_digest(plan.digest,confirmation):
        result["status"]="plan_changed"
        return _counts(result),2
    if plan.blocks or not plan.ready_count:
        result["status"]="blocked"
        return _counts(result),2
    try:
        left,right=_capture(plan.inventories)
    except (EvidenceIOError,DoctorError,PackError,OSError,ValueError):
        result["status"]="evidence_changed_or_unavailable"
        return _counts(result),2
    result.update(scope_confirmed_by_user=True,exact_recognized_bytes_revalidated=True)
    if local:
        result["plan_digest"]=plan.digest
    deadline=time.monotonic()+MAX_ENGINE_SECONDS
    processor_error=False
    for pair,row in zip(plan.pairs,result["rows"]):
        if pair["state"]!="ready_exact":
            continue
        x,y=pair["baseline"],pair["candidate"]
        a,b=left[x["path"]],right[y["path"]]
        try:
            if os.path.samestat(a.identity,b.identity) or a.sha256==b.sha256:
                raise PackError("distinct_pair_unavailable")
            diag=_engine_call([a,b],deadline)
            if diag.get("status")!="compared" or diag.get("signatures")!=[_signature(x),_signature(y)]:
                raise PackError("parser_result_not_comparable")
        except (DoctorError,PackError,KeyError,ValueError,OverflowError,RecursionError):
            row["state"]="comparison_unavailable"
            processor_error=True
            continue
        row.update(state="compared",diagnostic=diag,review_observations=_review_observations(diag))
    if processor_error or plan.unresolved_count or any(inv.material_omissions for inv in plan.inventories):
        result["status"]="evidence_incomplete"
    elif any(row.get("review_observations") for row in result["rows"]):
        result["status"]="compared_selected_pairs_with_notes"
    return _counts(result),2 if processor_error else 0


def compare_directories(base: str,head: str,confirmation: str,scope_confirmed: bool,
                        only: Sequence[str]=(),base_manifest: Optional[str]=None,
                        head_manifest: Optional[str]=None,local: bool=False) -> tuple[dict[str,Any],int]:
    """Always rebuild the plan from the currently selected local evidence."""
    plan=build_plan(base,head,only,base_manifest,head_manifest)
    return _compare_confirmed_plan(plan,confirmation,scope_confirmed,local)


def _lossless(value: Any) -> Any:
    return lossless_json_integers(value)


def _error_report(mode: str,status: str) -> dict[str,Any]:
    result=_base(mode,status,(),(),False)
    result["blocks"]=["selected_evidence_unavailable"]
    return _counts(result)


def _human(result: dict[str,Any]) -> str:
    counts=result["counts"]
    lines=[f"Run pack: {result['status'].replace('_',' ')} (advisory only)",
           f"Selected report observations: {counts['current_report_observations']}; compared report pairs: {counts['compared_report_pairs']}.",
           "Whole-run completeness and comparable provenance are unverified."]
    if result.get("ready_pairs") is not None:
        lines.append(f"Exact ready pairs: {result['ready_pairs']}; other planned rows: {result['unresolved_plan_rows']}.")
    if result["blocks"]:
        lines.append("Blocked: "+", ".join(code.replace("_"," ") for code in result["blocks"]))
    for inv in result["inventories"]:
        lines.append(f"{inv['side'].title()}: {inv['recognized_report_count']} recognized report(s).")
        if inv["omitted"]:
            lines.append("  Excluded/unchecked: "+", ".join(f"{k.replace('_',' ')} ({v})" for k,v in sorted(inv["omitted"].items())))
        if inv["manifest_material_omissions"]:
            lines.append("  Saved inventory excluded/unchecked (may overlap current exclusions): "+", ".join(
                f"{k.replace('_',' ')} ({v})" for k,v in sorted(inv["manifest_material_omissions"].items())))
        if "local_root" in inv:
            # Local-view text uses JSON quoting to avoid interpreting paths as
            # shell commands or workflow markup, even for explicit display.
            lines.append("  Local directory: "+json.dumps(inv["local_root"],ensure_ascii=True))
    for row in result["rows"]:
        refs=[r for r in (row.get("baseline"),row.get("candidate"),row.get("report")) if r]
        kinds="/".join(dict.fromkeys(r["format"] for r in refs)) or "unavailable"
        lines.append(f"  [{row['slot']}] {kinds}: {row['state'].replace('_',' ')}")
        if "reason" in row and row["state"]!="compared":
            lines.append("    "+row["reason"].replace("_"," "))
        for ref in refs:
            if "path" in ref:
                lines.append("    Local path/hash: "+json.dumps([ref["path"],ref["sha256"]],ensure_ascii=True))
        if "selected_relative_path" in row:
            lines.append("    Local unavailable selection: "+json.dumps(row["selected_relative_path"],ensure_ascii=True))
        if row["diagnostic"]:
            if row.get("review_observations"):
                lines.append("    Review recorded observations: "+", ".join(code.replace("_"," ") for code in row["review_observations"]))
            lines.append("    "+row["diagnostic"]["headline"])
            lines.extend("    Review: "+reason for reason in row["diagnostic"]["review_reasons"])
    if result.get("plan_digest"):
        lines.append("Local reviewed plan SHA-256: "+result["plan_digest"])
    elif result["mode"]=="plan" and result.get("ready_pairs") and not result["blocks"]:
        lines.append("Re-run plan with --local-view to review exact paths, hashes and the plan digest.")
    if result["mode"]=="plan" and result.get("ready_pairs"):
        lines.append("Compare only after reviewing the full plan and confirming equivalent selected runs.")
    lines.append("No whole-run totals or pass/fail verdict. See --json for bounded per-report observations.")
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]]=None) -> int:
    p=EvidenceArgumentParser(prog="python -m coverwhy_run_pack",description=__doc__)
    sub=p.add_subparsers(dest="action",required=True)
    for action in ("inspect","plan","compare"):
        q=sub.add_parser(action,help={"inspect":"Inspect every recognized current report in a selected directory.",
                                   "plan":"Review exact same-path compatible saved report pairs.",
                                   "compare":"Rebuild and verify a reviewed plan, then compare its exact ready pairs."}[action])
        if action=="inspect":
            q.add_argument("root");q.add_argument("--manifest",help="optional explicit existing workspace .cw.json inventory")
        else:
            q.add_argument("baseline");q.add_argument("candidate")
            q.add_argument("--base-manifest");q.add_argument("--head-manifest")
        q.add_argument("--only",action="append",default=[],help="restrict to explicit relative report paths, repeatable")
        q.add_argument("--local-view",action="store_true",help="show private local paths, fingerprints and reviewed plan digest")
        q.add_argument("--json",action="store_true")
        if action=="compare":
            q.add_argument("--confirm-plan",required=True,help="exact SHA-256 from the reviewed local plan")
            q.add_argument("--confirm-scope",action="store_true",required=True,help="caller confirms intended comparable completed runs")
    a=p.parse_args(argv)
    rc=0
    try:
        if a.action=="inspect":
            result,rc=inspect_directory(a.root,a.only,a.manifest,a.local_view)
        else:
            plan=build_plan(a.baseline,a.candidate,a.only,a.base_manifest,a.head_manifest)
            if a.action=="plan":
                result=plan_report(plan,a.local_view);rc=2 if plan.blocks else 0
            else:
                result,rc=_compare_confirmed_plan(plan,a.confirm_plan,a.confirm_scope,a.local_view)
    except PackError as e:
        result=_error_report(a.action,e.status);rc=2
    except (EvidenceIOError,DoctorError,OSError,ValueError,KeyError,TypeError,MemoryError,RecursionError,OverflowError):
        result=_error_report(a.action,"invalid_or_unavailable_evidence");rc=2
    text=json.dumps(_lossless(result),indent=2,ensure_ascii=True,allow_nan=False) if a.json else _human(result)
    return rc if emit_stdout(text,limit_bytes=4*MIB)==0 else 2


if __name__=="__main__":raise SystemExit(main())
