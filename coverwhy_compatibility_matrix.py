"""Offline release compatibility checklist for explicitly saved platform evidence.

No CI access, runner control, process execution, machine discovery, automatic
release gate or release verification claim. Actual observations and caller
attestations remain distinct from provider job names/labels.
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
import json
import re
import sys
from typing import Any, NoReturn, Optional, Sequence

import job_health

from coverwhy_safe_output import (
    broken_stdout_error as _broken_stdout_error,
    discard_failed_stdout as _discard_failed_stdout,
    stdout_is_pipe as _stdout_is_pipe,
)

MAX_CELLS = 128
MAX_CHECKS = 2048
MAX_CHECKS_PER_CELL = 32
MAX_RECORDS = 4096
MAX_TOOLS = 32
MAX_NAME_BYTES = 256
TOP = 12
_OS = {"linux", "windows", "macos", "freebsd"}
_ARCH = {"x86_64", "arm64", "x86", "armv7", "riscv64", "ppc64le", "s390x"}
_CHECK_KINDS = ("test", "packaging", "install", "producer", "smoke", "other")
_STATES = ("passed", "failed", "queued", "running", "cancelled", "runner_unavailable", "skipped",
           "not_run", "timed_out", "unknown", "neutral")
_EXECUTION = {"native", "emulated", "cross_compile", "unknown"}
_PROBE = {"runtime_probe", "caller_attested"}
_REVISION = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z", re.ASCII)
_DIGEST = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
_SATISFIED = {"native_pass_recorded", "permitted_non_native_pass_recorded"}
_FAILURE = {"native_failure_recorded", "non_native_failure_recorded"}
_BASIS = (
    "Only explicitly saved records and declared requirements are assessed. No execution, native machine, actual test success, "
    "artifact validity, or release readiness is inferred from a job label or provider status alone. "
    "A runtime-probe record is a caller-supplied observation, not independently authenticated. "
    "Missing, queued, cancelled, skipped, runner-unavailable and unknown evidence are not failed native tests or successful checks. "
    "Exact commit/tree and required artifact identity are checked before classifying candidate evidence. "
    "Explicit identical-tree reuse is a separate attested class, never fresh native verification of the candidate. "
    "Expected axes and required check kinds are not interchangeable; no architecture or packaging coverage is inferred from another cell. "
    "Default reports use ordinal cells/checks and fixed platform labels; local identifiers require explicit opt-in. "
    "This is an advisory compatibility checklist, not a release gate."
)


class InputError(ValueError):
    """Fixed safe diagnostics."""


@dataclass(frozen=True)
class Axes:
    os: Optional[str]
    architecture: Optional[str]
    runtime_name: Optional[str]
    runtime_version: Optional[str]
    tools: dict[str, Optional[str]]

    def identity(self) -> tuple[Any, ...]:
        return (self.os, self.architecture, self.runtime_name, self.runtime_version, tuple(sorted(self.tools.items())))


@dataclass(frozen=True)
class Requirement:
    id: str
    kind: str
    native_required: bool
    artifact_required: bool
    position: int


@dataclass
class Cell:
    id: str
    axes: Axes
    checks: dict[str, Requirement]
    position: int


@dataclass
class Contract:
    matrix_id: str
    cells: dict[str, Cell]


@dataclass
class Candidate:
    commit: str
    tree: Optional[str]
    artifacts: dict[tuple[str, str], str]


@dataclass(frozen=True)
class Observation:
    axes: Axes
    execution: str
    source: str


@dataclass(frozen=True)
class Reuse:
    from_commit: str
    to_commit: str
    tree: str


@dataclass(frozen=True)
class Record:
    cell_id: str
    check_id: str
    state: str
    commit: Optional[str]
    tree: Optional[str]
    build_id: Optional[str]
    artifact_produced: Optional[bool]
    observation: Optional[Observation]
    reuse: Optional[Reuse]
    source: str
    position: int


@dataclass
class Results:
    matrix_id: str
    candidate: Candidate
    records: dict[tuple[str, str], Record]
    complete: bool
    github_scope: Optional[dict[str, Any]]


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise InputError(message)


def _object(value: Any, required: set[str], optional: Optional[set[str]] = None) -> dict[str, Any]:
    if not isinstance(value, dict) or not required <= set(value) <= required | (optional or set()):
        raise InputError("Unexpected matrix contract or result object fields.")
    return value


def _label(value: Any) -> str:
    if not isinstance(value, str) or not value.strip() or len(value)>MAX_NAME_BYTES or any(
        ord(c)<32 or ord(c)==127 or 0xD800<=ord(c)<=0xDFFF or ord(c) in (0x2028,0x2029,0x202e) for c in value
    ):
        raise InputError("Identifiers/versions must be bounded nonblank text without controls.")
    if len(value.encode("utf-8"))>MAX_NAME_BYTES:
        raise InputError("Identifier/version exceeds byte limit.")
    return value


def _boolean(value: Any) -> bool:
    if type(value) is not bool:
        raise InputError("Expected explicit boolean evidence declaration.")
    return value


def _version(value: Any) -> None:
    _require(type(value) is int and value==1, "Expected matrix schema version 1.")


def _revision(value: Any, optional: bool = False) -> Optional[str]:
    if value is None and optional:
        return None
    if not isinstance(value,str) or not _REVISION.fullmatch(value):
        raise InputError("Use full lowercase Git commit/tree object IDs, not short labels.")
    return value


def _digest(value: Any, optional: bool = False) -> Optional[str]:
    if value is None and optional:
        return None
    if not isinstance(value,str) or not _DIGEST.fullmatch(value):
        raise InputError("Artifact identity must be a full lowercase SHA-256 digest.")
    return value


def _enum(value: Any, choices: set[str], message: str, optional: bool=False) -> Optional[str]:
    if value is None and optional:
        return None
    if not isinstance(value,str) or value not in choices:
        raise InputError(message)
    return value


def _known_version_label(value: Any) -> str:
    label=_label(value)
    if label.casefold().strip() in {"unknown","unavailable","none","n/a","null"}:
        raise InputError("Use explicit null for unreported observed versions, not an unknown label.")
    return label


def _parse_axes(value: Any, observed: bool=False) -> Axes:
    obj = _object(value, {"os","architecture","runtime","tools"})
    platform = _enum(obj["os"],_OS,"Unsupported platform axis.",observed)
    architecture = _enum(obj["architecture"],_ARCH,"Unsupported architecture axis.",observed)
    runtime = _object(obj["runtime"],{"name","version"})
    name = None if observed and runtime["name"] is None else _known_version_label(runtime["name"])
    version = None if observed and runtime["version"] is None else _known_version_label(runtime["version"])
    tools = obj["tools"]
    if not isinstance(tools,dict) or len(tools)>MAX_TOOLS:
        raise InputError("Tool-version map exceeds limit or is not an object.")
    mapped = {_known_version_label(k):(None if observed and v is None else _known_version_label(v)) for k,v in tools.items()}
    return Axes(platform,architecture,name,version,mapped)


def parse_contract(value: Any) -> Contract:
    obj = _object(value,{"version","matrix_id","cells"})
    _version(obj["version"])
    matrix_id = _label(obj["matrix_id"])
    rows = obj["cells"]
    _require(isinstance(rows,list) and 1<=len(rows)<=MAX_CELLS,"Declare between 1 and 128 expected platform cells.")
    cells = {}
    identities = set()
    total = 0
    for pos,raw in enumerate(rows,1):
        row = _object(raw,{"cell_id","axes","checks"})
        identity = _label(row["cell_id"])
        _require(identity not in cells,"Duplicate expected cell identity.")
        axes = _parse_axes(row["axes"])
        _require(axes.identity() not in identities,"Duplicate exact platform/tool/runtime axis cell.")
        identities.add(axes.identity())
        checks = row["checks"]
        _require(isinstance(checks,list) and 1<=len(checks)<=MAX_CHECKS_PER_CELL,"Expected 1 to 32 checks in each cell.")
        parsed = {}
        for index,item in enumerate(checks,1):
            required = _object(item,{"check_id","kind","native_required"},{"artifact_required"})
            check_id = _label(required["check_id"])
            _require(check_id not in parsed,"Duplicate required check identity in one cell.")
            kind = _enum(required["kind"],set(_CHECK_KINDS),"Unsupported required check kind.")
            assert kind is not None
            native = _boolean(required["native_required"])
            artifact = _boolean(required.get("artifact_required",kind in {"packaging","install"}))
            parsed[check_id] = Requirement(check_id,kind,native,artifact,index)
            total += 1
            _require(total<=MAX_CHECKS,"Expected check count exceeds 2048.")
        cells[identity]=Cell(identity,axes,parsed,pos)
    return Contract(matrix_id,cells)


def _candidate(value: Any) -> Candidate:
    obj = _object(value,{"commit"},{"tree","artifacts"})
    commit = _revision(obj["commit"])
    assert commit is not None
    tree = _revision(obj.get("tree"),True)
    if tree is not None:
        _require(len(tree)==len(commit),"Candidate commit and tree must use the same Git object ID width.")
    rows = obj.get("artifacts",[])
    _require(isinstance(rows,list) and len(rows)<=MAX_CHECKS,"Candidate artifact map exceeds limit.")
    artifacts={}
    for raw in rows:
        row=_object(raw,{"cell_id","check_id","build_id"})
        key=(_label(row["cell_id"]),_label(row["check_id"]))
        _require(key not in artifacts,"Duplicate expected candidate artifact mapping.")
        digest=_digest(row["build_id"])
        assert digest is not None
        artifacts[key]=digest
    return Candidate(commit,tree,artifacts)


def _parse_record(raw: Any,position: int) -> Record:
    row=_object(raw,{"cell_id","check_id","status"},{"commit","tree","build_id","artifact_produced","observed","identical_tree_attestation"})
    cell,check=_label(row["cell_id"]),_label(row["check_id"])
    state=_enum(row["status"],set(_STATES),"Unsupported explicit check state.")
    assert state is not None
    commit=_revision(row.get("commit"),True)
    tree=_revision(row.get("tree"),True)
    if commit is not None and tree is not None:
        _require(len(commit)==len(tree),"Record commit and tree must use the same Git object ID width.")
    build_id=_digest(row.get("build_id"),True)
    produced=_boolean(row["artifact_produced"]) if "artifact_produced" in row else None
    if produced is not None:
        _require(produced==(build_id is not None),"Explicit artifact production declaration conflicts with build digest.")
    observation=None
    if row.get("observed") is not None:
        data=_object(row["observed"],{"axes","execution","source"})
        execution=_enum(data["execution"],_EXECUTION,"Unsupported execution kind.")
        source=_enum(data["source"],_PROBE,"Unsupported recorded observation source.")
        assert execution is not None and source is not None
        observation=Observation(_parse_axes(data["axes"],True),execution,source)
    reuse=None
    if "identical_tree_attestation" in row:
        data=_object(row["identical_tree_attestation"],{"from_commit","to_commit","tree"})
        first,second,attested_tree=(_revision(data[name]) for name in ("from_commit","to_commit","tree"))
        assert first is not None and second is not None and attested_tree is not None
        _require(first!=second and len(first)==len(second)==len(attested_tree) and first==commit and attested_tree==tree,
                 "Identical-tree attestation must exactly identify this record's distinct source commit and tree.")
        reuse=Reuse(first,second,attested_tree)
    return Record(cell,check,state,commit,tree,build_id,produced,observation,reuse,"normalized_record",position)


def _parse_github(value: Any, records: dict[tuple[str,str],Record]) -> dict[str,Any]:
    obj=_object(value,{"jobs","mapping"})
    snapshot=job_health.parse_snapshot(obj["jobs"],"github")
    raw_rows=obj["jobs"]["jobs"]
    mapping=obj["mapping"]
    _require(isinstance(mapping,list) and len(mapping)<=MAX_CHECKS,"Explicit GitHub job mapping exceeds limit.")
    name_index: dict[str,list[int]]={}
    for pos,row in enumerate(raw_rows,1):
        name_index.setdefault(row["name"],[]).append(pos)
    used_names:set[str]=set()
    mapped_keys=set(records)
    absent=ambiguous=0
    used_positions=set()
    for mapping_position,row in enumerate(mapping,1):
        row=_object(row,{"name","cell_id","check_id"})
        name=_label(row["name"])
        cell,check=_label(row["cell_id"]),_label(row["check_id"])
        key=(cell,check)
        _require(name not in used_names and key not in mapped_keys,"Duplicate/overlapping explicit GitHub job mapping.")
        used_names.add(name)
        mapped_keys.add(key)
        matches=name_index.get(name,[])
        if not matches:
            absent+=1
            records[key]=Record(cell,check,"unknown",None,None,None,None,None,None,
                                "github_mapping_unobserved",mapping_position)
            continue
        if len(matches)>1:
            ambiguous+=1
            records[key]=Record(cell,check,"unknown",None,None,None,None,None,None,
                                "github_mapping_ambiguous",mapping_position)
            continue
        pos=matches[0]
        used_positions.add(pos)
        raw=raw_rows[pos-1]
        job=snapshot.jobs[pos-1]
        # A workflow job's status is only provider metadata. It does not
        # establish that a test or packaging command ran on a physical host.
        state={"success":"passed","failure":"failed"}.get(job.state,job.state)
        _require(state in _STATES,"Unsupported normalized provider state.")
        commit=_revision(raw.get("head_sha"),True)
        records[key]=Record(cell,check,state,commit,None,None,None,None,None,"github_job_status_only",pos)
    return {"listed_jobs":len(snapshot.jobs),"declared_total":snapshot.declared_total,
            "pagination_complete_by_reported_count":snapshot.complete,
            "single_run_attempt_scope_reported":snapshot.single_scope_verified,
            "explicit_mappings":len(mapping),"matched_unique_job_names":len(used_positions),
            "unobserved_mapped_job_names":absent,"ambiguous_mapped_job_names":ambiguous,
            "unmapped_listed_job_rows":len(snapshot.jobs)-len(used_positions),
            "basis":"Saved provider status and exact caller name mapping only; runner labels and job names are not a runtime probe."}


def parse_results(value: Any) -> Results:
    obj=_object(value,{"version","matrix_id","candidate","records","records_complete"},{"github"})
    _version(obj["version"])
    matrix=_label(obj["matrix_id"])
    candidate=_candidate(obj["candidate"])
    complete=_boolean(obj["records_complete"])
    rows=obj["records"]
    _require(isinstance(rows,list) and len(rows)<=MAX_RECORDS,"Result record count exceeds limit.")
    records={}
    for pos,raw in enumerate(rows,1):
        record=_parse_record(raw,pos)
        key=(record.cell_id,record.check_id)
        _require(key not in records,"Duplicate selected result for one cell/check; select an explicit attempt first.")
        if record.reuse is not None:
            _require(record.reuse.to_commit==candidate.commit and candidate.tree is not None and record.reuse.tree==candidate.tree,
                     "Identical-tree attestation does not identify this candidate and exact declared tree.")
        records[key]=record
    scope=_parse_github(obj["github"],records) if "github" in obj else None
    _require(len(records)<=MAX_RECORDS,"Combined result record count exceeds limit.")
    return Results(matrix,candidate,records,complete,scope)


def _revision_relation(record: Record,candidate: Candidate) -> str:
    if record.commit is None:
        return "record_commit_unreported"
    if record.commit==candidate.commit:
        if record.tree is not None and candidate.tree is not None and record.tree!=candidate.tree:
            return "record_tree_conflict"
        return "exact_candidate_commit"
    if record.reuse is not None and record.reuse.from_commit==record.commit and record.reuse.to_commit==candidate.commit and (
        candidate.tree is not None and record.tree==candidate.tree==record.reuse.tree
    ):
        return "attested_identical_tree_reuse"
    return "record_commit_conflict"


def _artifact_relation(record: Record,candidate: Candidate,check: Requirement) -> str:
    expected=candidate.artifacts.get((record.cell_id,record.check_id))
    if check.kind=="packaging" and record.state=="failed" and record.artifact_produced is False:
        return "explicit_packaging_failure_no_artifact_produced"
    if expected is None:
        return "expected_artifact_identity_unreported" if check.artifact_required else "artifact_identity_not_required_or_declared"
    if record.build_id is None:
        return "record_artifact_identity_unreported"
    return "exact_declared_artifact_identity" if record.build_id==expected else "record_artifact_identity_conflict"


def _axis_relation(expected: Axes, observed: Optional[Observation]) -> dict[str,Any]:
    if observed is None:
        return {"status":"runtime_axes_unreported","mismatched_dimensions":[],
                "unreported_dimensions":["os","architecture","runtime_name","runtime_version","required_tools"],
                "mismatched_required_tool_count":None,"unreported_required_tool_count":None}
    actual=observed.axes
    mismatch=[]
    missing=[]
    for field in ("os","architecture","runtime_name","runtime_version"):
        value=getattr(actual,field)
        if value is None: missing.append(field)
        elif value!=getattr(expected,field): mismatch.append(field)
    missing_tools=sum(actual.tools.get(name) is None for name in expected.tools)
    wrong_tools=sum(actual.tools.get(name) is not None and actual.tools[name]!=version
                    for name,version in expected.tools.items())
    if missing_tools: missing.append("required_tool_versions")
    if wrong_tools: mismatch.append("required_tool_versions")
    status="recorded_axes_conflict" if mismatch else "recorded_axes_incomplete" if missing else "expected_recorded_axes_agree"
    return {"status":status,"mismatched_dimensions":mismatch,"unreported_dimensions":missing,
            "mismatched_required_tool_count":wrong_tools,"unreported_required_tool_count":missing_tools,
            "additional_unrequired_tool_count":len(set(actual.tools)-set(expected.tools))}


def _axes_private(axes: Axes) -> dict[str,Any]:
    return {"os":axes.os,"architecture":axes.architecture,"runtime":{"name":axes.runtime_name,"version":axes.runtime_version},
            "tools":axes.tools}


def _evaluation(cell: Cell, check: Requirement, record: Optional[Record], candidate: Candidate,
                local: bool) -> dict[str,Any]:
    base:dict[str,Any]={"check_position":check.position,"kind":check.kind,"native_required":check.native_required,
                       "artifact_required":check.artifact_required,"record_position":None,"record_source":None,
                       "recorded_status":None,"evidence_state":"required_check_not_observed","requirement_satisfied":False,
                       "revision_relation":None,"artifact_relation":None,"axes_relation":None,
                       "recorded_execution_kind":None,"observation_source":None}
    if local:
        base["check_id"]=check.id
        base["expected_build_id"]=candidate.artifacts.get((cell.id,check.id))
    if record is None:
        return base
    revision=_revision_relation(record,candidate)
    artifact=_artifact_relation(record,candidate,check)
    axes=_axis_relation(cell.axes,record.observation)
    execution=record.observation.execution if record.observation is not None else None
    source=record.observation.source if record.observation is not None else None
    base.update(record_position=record.position,record_source=record.source,recorded_status=record.state if not record.source.startswith("github_mapping_") else None,
                revision_relation=revision,artifact_relation=artifact,axes_relation=axes,
                recorded_execution_kind=execution,observation_source=source)
    if local:
        base["recorded_commit"]=record.commit
        base["recorded_tree"]=record.tree
        base["recorded_build_id"]=record.build_id
        base["recorded_axes"]=_axes_private(record.observation.axes) if record.observation is not None else None
        base["identical_tree_attestation"]={"from_commit":record.reuse.from_commit,"to_commit":record.reuse.to_commit,
                                             "tree":record.reuse.tree} if record.reuse is not None else None
    if record.source in {"github_mapping_unobserved","github_mapping_ambiguous"}:
        state=record.source
    elif record.state not in {"passed","failed"}:
        state=record.state+"_not_native_pass_or_failure"
    elif record.source=="github_job_status_only":
        state="provider_job_status_only"
    elif revision not in {"exact_candidate_commit","attested_identical_tree_reuse"}:
        state=revision
    elif artifact not in {"exact_declared_artifact_identity","artifact_identity_not_required_or_declared","explicit_packaging_failure_no_artifact_produced"}:
        state=artifact
    elif axes["status"]!="expected_recorded_axes_agree":
        state=axes["status"]
    elif execution is None or execution=="unknown":
        state="execution_kind_unreported"
    elif source!="runtime_probe":
        state="caller_attested_execution_only"
    elif revision=="attested_identical_tree_reuse":
        state="attested_tree_reuse_"+("pass_recorded" if record.state=="passed" else "failure_recorded")
    elif execution=="native":
        state="native_pass_recorded" if record.state=="passed" else "native_failure_recorded"
    elif record.state=="failed":
        state="non_native_failure_recorded"
    elif check.native_required:
        state="non_native_pass_needs_native"
    else:
        state="permitted_non_native_pass_recorded"
    base["evidence_state"]=state
    base["requirement_satisfied"]=state in _SATISFIED
    return base


def _action(evaluation: dict[str,Any]) -> str:
    state=evaluation["evidence_state"]
    if state=="required_check_not_observed":
        return "Obtain the exact required check result on this platform and candidate."
    if state=="native_failure_recorded":
        return "Investigate the recorded native failure on this exact platform/candidate; verify the corrected result."
    if state=="non_native_failure_recorded":
        return "Investigate the recorded non-native failure separately; obtain the required native result if applicable."
    if state=="github_mapping_unobserved":
        return "Obtain the exact mapped job record and all needed saved API pages; absence is not a completed job."
    if state=="github_mapping_ambiguous":
        return "Select an unambiguous saved job attempt; duplicate exact job names are not guessed."
    if state=="provider_job_status_only":
        return "Retrieve the check-specific execution record and actual OS/architecture/runtime/tool probe; provider labels are insufficient."
    if state=="attested_tree_reuse_pass_recorded" or state=="attested_tree_reuse_failure_recorded":
        return "Keep the explicit tree-equivalence attestation separate; obtain fresh exact-commit verification."
    if state.startswith("record_commit") or state=="record_tree_conflict":
        return "Obtain evidence from the exact candidate commit (and consistent tree), not another revision."
    if "artifact_identity" in state:
        return "Identify the exact expected build digest for this cell/check and verify the artifact actually tested."
    if state in {"recorded_axes_conflict","recorded_axes_incomplete","runtime_axes_unreported"}:
        return "Capture the actual expected OS, architecture, runtime and required tool versions in the execution record."
    if state in {"caller_attested_execution_only","execution_kind_unreported","non_native_pass_needs_native"}:
        return "Obtain an actual runtime probe with declared native/execution mode as required, not a label or emulation assumption."
    if state=="runner_unavailable_not_native_pass_or_failure":
        return "Arrange an available compatible native runner; runner unavailability is not a code failure."
    if state.endswith("_not_native_pass_or_failure"):
        return "Obtain a completed check-specific result and actual runtime evidence; the saved noncompletion state is not a native pass or failure."
    return "Review the missing compatibility evidence for the exact requirement."


def evaluate(contract: Contract,results: Results,*,local_identifiers: bool=False) -> dict[str,Any]:
    _require(contract.matrix_id==results.matrix_id,"Result matrix identity differs from expected contract.")
    required_keys={(cell.id,check.id) for cell in contract.cells.values() for check in cell.checks.values()}
    rows=[]
    checklist=[]
    by_kind={kind:Counter({"expected":0,"satisfied":0,"native_pass_recorded":0,"native_failure_recorded":0,
                           "missing":0,"unverified":0,"recorded_failure":0}) for kind in _CHECK_KINDS}
    evidence_counts:Counter[str]=Counter()
    recorded_counts:Counter[str]=Counter({state:0 for state in _STATES})
    cells_with_any_execution=cells_with_exact_native_execution=cells_with_any_probe=0
    cells_satisfied=0
    cells_with_native_failure=0
    for cell in contract.cells.values():
        evaluations=[]
        for check in cell.checks.values():
            record=results.records.get((cell.id,check.id))
            ev=_evaluation(cell,check,record,results.candidate,local_identifiers)
            evaluations.append(ev)
            state=ev["evidence_state"]
            evidence_counts[state]+=1
            row=by_kind[check.kind]
            row["expected"]+=1
            if ev["recorded_status"] is not None: recorded_counts[ev["recorded_status"]]+=1
            if ev["requirement_satisfied"]: row["satisfied"]+=1
            elif state in _FAILURE: row["recorded_failure"]+=1
            else: row["unverified"]+=1
            if state=="native_pass_recorded": row["native_pass_recorded"]+=1
            if state=="native_failure_recorded": row["native_failure_recorded"]+=1
            if state in {"required_check_not_observed","github_mapping_unobserved"}: row["missing"]+=1
            if not ev["requirement_satisfied"]:
                item={"cell_position":cell.position,"check_position":check.position,"os":cell.axes.os,
                      "architecture":cell.axes.architecture,"kind":check.kind,"evidence_state":state,
                      "recorded_status":ev["recorded_status"],"action":_action(ev)}
                if local_identifiers:
                    item.update(cell_id=cell.id,check_id=check.id,expected_axes=_axes_private(cell.axes),
                                expected_build_id=results.candidate.artifacts.get((cell.id,check.id)))
                checklist.append(item)
        states={ev["evidence_state"] for ev in evaluations}
        satisfied=all(ev["requirement_satisfied"] for ev in evaluations)
        native_failure="native_failure_recorded" in states
        state="all_required_checks_report_satisfied" if satisfied else (
            "required_native_failure_recorded" if native_failure else
            "required_non_native_failure_recorded" if "non_native_failure_recorded" in states else "required_check_gaps")
        cells_satisfied+=satisfied
        cells_with_native_failure+=native_failure
        # A provider conclusion alone does not count as observed check execution.
        executed=any(ev["recorded_status"] in {"passed","failed"} and
                     ev["observation_source"]=="runtime_probe" and
                     ev["recorded_execution_kind"] in {"native","emulated","cross_compile"} for ev in evaluations)
        exact_native=any(ev["evidence_state"] in {"native_pass_recorded","native_failure_recorded"} for ev in evaluations)
        cells_with_any_execution+=executed
        cells_with_any_probe+=any(ev["observation_source"]=="runtime_probe" for ev in evaluations)
        cells_with_exact_native_execution+=exact_native
        row_data:dict[str,Any]={"cell_position":cell.position,"os":cell.axes.os,"architecture":cell.axes.architecture,
                                "required_tool_version_count":len(cell.axes.tools),"state":state,
                                "required_checks":len(evaluations),"satisfied_checks":sum(ev["requirement_satisfied"] for ev in evaluations),
                                "native_pass_checks":sum(ev["evidence_state"]=="native_pass_recorded" for ev in evaluations),
                                "native_failure_checks":sum(ev["evidence_state"]=="native_failure_recorded" for ev in evaluations),
                                "checks":evaluations}
        if local_identifiers: row_data.update(cell_id=cell.id,expected_axes=_axes_private(cell.axes))
        rows.append(row_data)
    # Unsupported extras never silently satisfy another axis or required check.
    extras=sorted((record for key,record in results.records.items() if key not in required_keys),
                  key=lambda record:(record.source,record.position))
    artifact_extras=len(set(results.candidate.artifacts)-required_keys)
    report: dict[str,Any]={
        "schema_version":1,"kind":"coverwhy-compatibility-matrix","advisory_only":True,
        "expected_cells":len(contract.cells),"expected_checks":len(required_keys),
        "cells_with_any_saved_runtime_probe":cells_with_any_probe,
        "cells_with_saved_completed_result_and_runtime_probe":cells_with_any_execution,
        "cells_with_exact_candidate_native_pass_or_failure":cells_with_exact_native_execution,
        "cells_with_all_required_checks_report_satisfied":cells_satisfied,
        "cells_with_recorded_native_failure":cells_with_native_failure,
        "cells_with_required_check_gaps":len(contract.cells)-cells_satisfied,
        "required_evidence_states":dict(evidence_counts),"recorded_required_status_counts":dict(recorded_counts),
        "required_check_kinds":{kind:dict(counts) for kind,counts in by_kind.items()},
        "caller_declared_complete_result_list":results.complete,
        "candidate_identity": {"full_commit_supplied":True,"tree_supplied":results.candidate.tree is not None,
                               "declared_check_artifact_identities":len(results.candidate.artifacts)},
        "unexpected_result_records":{"count":len(extras),"positions":[{"record_position":r.position,"source":r.source} for r in extras[:TOP]]},
        "unexpected_candidate_artifact_mappings":artifact_extras,
        "github_provider_scope":results.github_scope,
        "cells":rows,"verification_checklist":checklist,
        "local_identifiers_included":local_identifiers,"basis":_BASIS,
    }
    if local_identifiers:
        report["matrix_id"]=contract.matrix_id
        report["candidate_identity"].update(commit=results.candidate.commit,tree=results.candidate.tree)
    return report


def compare_candidates(contract: Contract,before: Results,after: Results,*,local_identifiers: bool=False) -> dict[str,Any]:
    a=evaluate(contract,before,local_identifiers=local_identifiers)
    b=evaluate(contract,after,local_identifiers=local_identifiers)
    counts=Counter({name:0 for name in ("native_pass_to_failure","native_failure_to_pass",
                                         "native_pass_newly_unverified","native_failure_newly_unverified",
                                         "new_native_pass_evidence","new_native_failure_evidence",
                                         "required_satisfied_to_unsatisfied","required_unsatisfied_to_satisfied")})
    changes=[]
    for old,new in zip(a["cells"],b["cells"]):
        for x,y in zip(old["checks"],new["checks"]):
            before_state,after_state=x["evidence_state"],y["evidence_state"]
            transitions=[]
            if before_state=="native_pass_recorded" and after_state=="native_failure_recorded":
                transitions.append("native_pass_to_failure")
            elif before_state=="native_failure_recorded" and after_state=="native_pass_recorded":
                transitions.append("native_failure_to_pass")
            elif before_state in {"native_pass_recorded","native_failure_recorded"} and after_state not in {
                "native_pass_recorded","native_failure_recorded"
            }:
                transitions.append("native_pass_newly_unverified" if before_state=="native_pass_recorded" else "native_failure_newly_unverified")
            elif before_state not in {"native_pass_recorded","native_failure_recorded"} and after_state in {
                "native_pass_recorded","native_failure_recorded"
            }:
                transitions.append("new_native_pass_evidence" if after_state=="native_pass_recorded" else "new_native_failure_evidence")
            if x["requirement_satisfied"] and not y["requirement_satisfied"]:
                transitions.append("required_satisfied_to_unsatisfied")
            if not x["requirement_satisfied"] and y["requirement_satisfied"]:
                transitions.append("required_unsatisfied_to_satisfied")
            counts.update(transitions)
            if before_state!=after_state or x["recorded_status"]!=y["recorded_status"]:
                item={"cell_position":old["cell_position"],"check_position":x["check_position"],"os":old["os"],
                      "architecture":old["architecture"],"kind":x["kind"],"before_evidence_state":before_state,
                      "after_evidence_state":after_state,"before_recorded_status":x["recorded_status"],
                      "after_recorded_status":y["recorded_status"],"transitions":transitions}
                if local_identifiers: item.update(cell_id=old["cell_id"],check_id=x["check_id"])
                changes.append(item)
    common_artifacts=before.candidate.artifacts.keys()&after.candidate.artifacts.keys()
    identity={"same_commit":before.candidate.commit==after.candidate.commit,
              "both_trees_declared":before.candidate.tree is not None and after.candidate.tree is not None,
              "declared_trees_equal":before.candidate.tree==after.candidate.tree if before.candidate.tree is not None and after.candidate.tree is not None else None,
              "common_declared_check_artifact_identities":len(common_artifacts),
              "changed_declared_check_artifact_identities":sum(before.candidate.artifacts[k]!=after.candidate.artifacts[k] for k in common_artifacts)}
    return {"schema_version":1,"kind":"coverwhy-compatibility-matrix-comparison","advisory_only":True,
            "candidate_identity_comparison":identity,"before":a,"after":b,"transition_counts":dict(counts),
            "changed_required_checks":changes,
            "basis":"Changes compare the same contract's saved per-cell/check records for each explicitly identified candidate. "
                    "Native pass-to-failure is a recorded compatibility-result change; newly unverified is absent/insufficient evidence, not a regression or a fix. "+_BASIS}


def _safe_label(value: str) -> str:
    # Private opt-in local text still uses JSON escaping; never raw terminal
    # sequences or bidi formatting from caller labels.
    return json.dumps(value,ensure_ascii=True)


def _unverified_failures(checks: list[dict[str,Any]], kind: Optional[str]=None) -> int:
    """Saved 'failed' results that lack the evidence to count as a verified failure."""
    return sum(ev["recorded_status"]=="failed" and ev["evidence_state"] not in _FAILURE
               and kind in (None,ev["kind"]) for ev in checks)


def _text(report: dict[str,Any]) -> str:
    current=report["after"] if report["kind"]=="coverwhy-compatibility-matrix-comparison" else report
    lines=["Release compatibility matrix (saved evidence, advisory only)",
           f"Expected {current['expected_cells']} cells / {current['expected_checks']} checks; "
           f"{current['cells_with_exact_candidate_native_pass_or_failure']} cells have recorded exact-candidate native results; "
           f"{current['cells_with_all_required_checks_report_satisfied']} cells satisfy all declared requirements.",
           f"Cells with required gaps: {current['cells_with_required_check_gaps']}; "
           f"recorded native failure cells: {current['cells_with_recorded_native_failure']}.",
           f"Saved runtime probe observed in {current['cells_with_any_saved_runtime_probe']} cells; "
           f"completed result plus probe in {current['cells_with_saved_completed_result_and_runtime_probe']}."]
    if current["local_identifiers_included"]:
        lines.append("Local identifiers included; do not share without review. Candidate commit "+current["candidate_identity"]["commit"])
        if current["candidate_identity"]["tree"] is not None:
            lines.append("Declared candidate tree "+current["candidate_identity"]["tree"])
    all_checks=[ev for cell in current["cells"] for ev in cell["checks"]]
    for kind,counts in current["required_check_kinds"].items():
        if counts["expected"]:
            unverified_failed=_unverified_failures(all_checks,kind)
            lines.append(f"{kind}: {counts['satisfied']}/{counts['expected']} required checks satisfied; "
                         f"{counts['missing']} missing; {counts['recorded_failure']} verified failures; "
                         f"{counts['unverified']} unverified (including missing"
                         +(f"; {unverified_failed} of them recorded as failed" if unverified_failed else "")+").")
    unlisted=current["unexpected_result_records"]["count"]
    if unlisted:
        lines.append(f"Supplied results outside the contract, not assessed: {unlisted}. Their outcomes are not in the counts here; "
                     "see unexpected_result_records in --json.")
    lines.append("Platform cells (saved required-check evidence):")
    for cell in current["cells"][:TOP]:
        name=f"cell {cell['cell_position']} {cell['os']}/{cell['architecture']}"
        if current["local_identifiers_included"]:
            name+=" "+_safe_label(cell["cell_id"])
        unverified_failed=_unverified_failures(cell["checks"])
        lines.append(f"- {name}: {cell['satisfied_checks']}/{cell['required_checks']} satisfied; "
                     f"native pass {cell['native_pass_checks']}, native failure {cell['native_failure_checks']}"
                     +(f", unverified results recorded as failed {unverified_failed}" if unverified_failed else "")+".")
    if len(current["cells"])>TOP:
        lines.append("More platform cells in --json.")
    if report["kind"]=="coverwhy-compatibility-matrix-comparison":
        c=report["transition_counts"]
        lines.append(f"Recorded native pass-to-failure: {c['native_pass_to_failure']}; failure-to-pass: {c['native_failure_to_pass']}; "
                     f"previous native results newly unverified: {c['native_pass_newly_unverified']+c['native_failure_newly_unverified']}.")
        unlisted=report["before"]["unexpected_result_records"]["count"]
        if unlisted:
            lines.append(f"Earlier supplied results outside the contract, not assessed: {unlisted}.")
    if current["verification_checklist"]:
        lines.append("Verification checklist (required gaps, not automatic retries):")
        for item in current["verification_checklist"][:TOP]:
            cell=f"cell {item['cell_position']} {item['os']}/{item['architecture']}"
            check=f"check {item['check_position']} {item['kind']}"
            if current["local_identifiers_included"]:
                cell+=" "+_safe_label(item["cell_id"])
                check+=" "+_safe_label(item["check_id"])
            failed=" (result recorded as failed)" if item["recorded_status"]=="failed" and item["evidence_state"] not in _FAILURE else ""
            lines.append(f"- {cell}, {check}: {item['evidence_state'].replace('_',' ')}{failed}. {item['action']}")
        if len(current["verification_checklist"])>TOP:
            lines.append("More required checks in --json.")
    else:
        lines.append("All declared requirements report satisfied in supplied records; not a release gate.")
    if current["github_provider_scope"] is not None:
        lines.append("Saved GitHub provider jobs are status-only; job names/runner labels are not native verification.")
    lines.append("Use --local-identifiers --json for exact private cell/check IDs, expected axes and declared candidate/artifact identities.")
    lines.append(current["basis"])
    return "\n".join(lines)


class Parser(argparse.ArgumentParser):
    def error(self,message: str) -> NoReturn:
        super().error("invalid arguments; see --help (input values withheld)")


def main(argv: Optional[Sequence[str]]=None) -> int:
    parser=Parser(description=__doc__.split("\n\n",1)[0],allow_abbrev=False)
    parser.add_argument("contract")
    parser.add_argument("results")
    parser.add_argument("--before",help="prior candidate's explicitly saved results")
    parser.add_argument("--local-identifiers",action="store_true",help="include private exact identities and versions")
    parser.add_argument("--json",action="store_true")
    args=parser.parse_args(argv)
    sources=[args.contract,args.results,args.before]
    if sources.count("-")>1 or "-" in sources and sys.stdin.isatty():
        parser.error("at most one redirected saved JSON input")
    try:
        contract=parse_contract(job_health.load_json(args.contract))
        result=parse_results(job_health.load_json(args.results))
        report=compare_candidates(contract,parse_results(job_health.load_json(args.before)),result,
                                  local_identifiers=args.local_identifiers) if args.before is not None else evaluate(
                                      contract,result,local_identifiers=args.local_identifiers)
        output=json.dumps(report,indent=2,ensure_ascii=True,allow_nan=False) if args.json else _text(report)
        pipe=_stdout_is_pipe()
        try:
            print(output,flush=True)
        except OSError as exc:
            _discard_failed_stdout()
            if not _broken_stdout_error(exc,pipe):
                print("Compatibility matrix: cannot write report output",file=sys.stderr)
                return 2
        return 0
    except (InputError,job_health.InputError) as exc:
        print("Compatibility matrix: "+str(exc),file=sys.stderr)
        return 2
    except (OSError,ValueError,TypeError,OverflowError):
        print("Compatibility matrix: selected saved evidence could not be processed",file=sys.stderr)
        return 2


if __name__=="__main__":
    raise SystemExit(main())
