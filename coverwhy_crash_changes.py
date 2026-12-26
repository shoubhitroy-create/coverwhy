"""Compare explicitly saved, sanitized error event captures offline.

This narrow interchange is not a native crash SDK or Sentry export parser.
No log fetching, runtime code execution, PII, root-cause or alert inference.
"""
from __future__ import annotations

import argparse
import contextlib
import errno
import json
import os
import re
import stat
import sys
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from typing import AbstractSet, Any, NoReturn, Optional

MAX_FILE = 6 * 1024 * 1024
MAX_NODES = 300_000
MAX_DEPTH = 32
MAX_EVENTS = 50_000
MAX_FAMILIES = 10_000
MAX_ENVS = 64
MAX_ASSOCIATIONS = 32
MAX_ROWS = 250
MAX_COUNT = (1 << 53) - 1
TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
SEVERITIES = ("fatal", "error", "warning", "info", "debug", "unknown")
KINDS = ("issue", "fingerprint")
Identity = tuple[str, str]
Cohort = tuple[Optional[str], str, str]


class CrashError(ValueError):
    """Fixed diagnostic without supplied values."""


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.exit(2, "Invalid arguments; use --help.\n")


def _read(path: str) -> str:
    if "://" in path or (os.name == "nt" and path.replace(chr(92), "/").startswith("//")):
        raise CrashError("Only saved local files are supported.")
    if not stat.S_ISREG(os.lstat(path).st_mode):
        raise CrashError("Input must be a saved regular file, not a link.")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    with os.fdopen(fd, "rb") as f:
        meta = os.fstat(f.fileno())
        if not stat.S_ISREG(meta.st_mode):
            raise CrashError("Input must be a saved regular file.")
        if meta.st_size > MAX_FILE:
            raise CrashError("Input exceeds the file-size limit.")
        raw = f.read(MAX_FILE + 1)
    if len(raw) > MAX_FILE:
        raise CrashError("Input exceeds the file-size limit.")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CrashError("Input must be valid UTF-8.") from exc


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise CrashError("Duplicate JSON object key.")
        result[key] = value
    return result


def _number(token: str) -> Decimal:
    if len(token) > 80:
        raise CrashError("Numeric literal exceeds the supported precision.")
    try:
        n = Decimal(token)
    except InvalidOperation as exc:
        raise CrashError("Invalid numeric literal.") from exc
    t = n.as_tuple()
    if (not n.is_finite() or len(t.digits) > 32 or not isinstance(t.exponent, int)
            or abs(t.exponent) > 64):
        raise CrashError("Numeric literal exceeds the supported precision.")
    return n


def _no_constant(token: str) -> NoReturn:
    raise CrashError("Non-finite JSON numeric value is unsupported.")


def _decode(text: str) -> Any:
    if len(text) > MAX_FILE:
        raise CrashError("Input exceeds the file-size limit.")
    depth = nodes = 0
    quoted = escaped = False
    for c in text:
        if quoted:
            if escaped:
                escaped = False
            elif c == "\\":
                escaped = True
            elif c == '"':
                quoted = False
        elif c == '"':
            quoted = True
        elif c in "{[":
            depth += 1
            nodes += 1
            if depth > MAX_DEPTH or nodes > MAX_NODES:
                raise CrashError("JSON structure exceeds supported limits.")
        elif c in "]}":
            depth -= 1
        elif c == ",":
            nodes += 1
            if nodes > MAX_NODES:
                raise CrashError("JSON structure exceeds supported limits.")
    try:
        return json.loads(text, object_pairs_hook=_pairs, parse_int=_number,
                          parse_float=_number, parse_constant=_no_constant)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise CrashError("Invalid JSON capture.") from exc


def _object(x: Any, required: AbstractSet[str], optional: AbstractSet[str] = frozenset()) -> dict[str, Any]:
    if not isinstance(x, dict) or not required <= x.keys() <= required | optional:
        raise CrashError("Unsupported or unexpected capture fields.")
    return x


def _array(x: Any, maximum: int) -> list[Any]:
    if not isinstance(x, list) or len(x) > maximum:
        raise CrashError("Invalid or excessive capture list.")
    return x


def _token(x: Any) -> str:
    if not isinstance(x, str) or not TOKEN.fullmatch(x):
        raise CrashError("Expected a bounded opaque token, not raw text or a path.")
    return x


def _enum(x: Any, allowed: tuple[str, ...]) -> str:
    if not isinstance(x, str) or x not in allowed:
        raise CrashError("Unsupported explicit capture value.")
    return x


def _bool(x: Any) -> bool:
    if type(x) is not bool:
        raise CrashError("Expected explicit boolean.")
    return x


def _count(x: Any) -> int:
    if not isinstance(x, Decimal) or x < 0 or x > MAX_COUNT or x != x.to_integral_value():
        raise CrashError("Expected bounded nonnegative integer count.")
    return int(x)


def _tokens(x: Any, maximum: int) -> tuple[str, ...]:
    values = tuple(_token(v) for v in _array(x, maximum))
    if len(set(values)) != len(values):
        raise CrashError("Duplicate token within an explicit identity set.")
    return values


@dataclass(frozen=True)
class Population:
    total: int
    affected: int


@dataclass(frozen=True)
class Aggregates:
    attested: bool
    sessions: Optional[Population]
    users: Optional[Population]


@dataclass(frozen=True)
class Event:
    id: str
    release_identity: Optional[Identity]
    environment: Optional[str]
    severity: str
    handling: str
    frames: Optional[tuple[str, ...]]
    contexts: Optional[tuple[str, ...]]


@dataclass(frozen=True)
class Snapshot:
    scope: str
    release: str
    environments: tuple[str, ...]
    complete: bool
    sampling: str
    window: Optional[Decimal]
    events: tuple[Event, ...]
    aggregates: Optional[Aggregates]


def _population(value: Any) -> Population:
    item = _object(value, {"total", "affected"})
    total, affected = _count(item["total"]), _count(item["affected"])
    if affected > total:
        raise CrashError("Affected aggregate exceeds its recorded denominator.")
    return Population(total, affected)


def parse_snapshot(text: str) -> Snapshot:
    doc = _object(_decode(text), {"schema", "scope", "release", "environments", "capture", "events"},
                  {"population"})
    if doc["schema"] != "coverwhy-crash-events-v1":
        raise CrashError("Unsupported saved error-event interchange schema.")
    scope, release = _token(doc["scope"]), _token(doc["release"])
    environments = tuple(sorted(_tokens(doc["environments"], MAX_ENVS)))
    if not environments:
        raise CrashError("Declare at least one selected environment.")
    capture = _object(doc["capture"], {"complete", "sampling"}, {"window_seconds"})
    complete = _bool(capture["complete"])
    sampling = _enum(capture["sampling"], ("unsampled", "sampled", "unknown"))
    window = None
    if "window_seconds" in capture:
        candidate = capture["window_seconds"]
        if not isinstance(candidate, Decimal) or candidate <= 0:
            raise CrashError("Recorded capture window must be positive and finite.")
        window = candidate
    aggregates = None
    if "population" in doc:
        item = _object(doc["population"], {"attested_by_caller"}, {"sessions", "users"})
        attested = _bool(item["attested_by_caller"])
        sessions = _population(item["sessions"]) if "sessions" in item else None
        users = _population(item["users"]) if "users" in item else None
        aggregates = Aggregates(attested, sessions, users)
    ids: set[str] = set()
    identities: set[Identity] = set()
    events = []
    for raw in _array(doc["events"], MAX_EVENTS):
        item = _object(raw, {"event_id"}, {"identity", "environment", "severity", "handled", "frame_keys", "context_keys"})
        event_id = _token(item["event_id"])
        if event_id in ids:
            raise CrashError("Duplicate saved event identity.")
        ids.add(event_id)
        identity = None
        if item.get("identity") is not None:
            ident = _object(item["identity"], {"kind", "key"})
            identity = (_enum(ident["kind"], KINDS), _token(ident["key"]))
            identities.add(identity)
            if len(identities) > MAX_FAMILIES:
                raise CrashError("Excessive distinct error family identities.")
        environment = None
        if item.get("environment") is not None:
            environment = _token(item["environment"])
            if environment not in environments:
                raise CrashError("Recorded environment lies outside declared capture scope.")
        severity = _enum(item.get("severity", "unknown"), SEVERITIES)
        handled = item.get("handled")
        handling = "unknown" if handled is None else "handled" if _bool(handled) else "unhandled"
        frames = _tokens(item["frame_keys"], MAX_ASSOCIATIONS) if "frame_keys" in item else None
        contexts = _tokens(item["context_keys"], MAX_ASSOCIATIONS) if "context_keys" in item else None
        events.append(Event(event_id, identity, environment, severity, handling, frames, contexts))
    return Snapshot(scope, release, environments, complete, sampling, window, tuple(events), aggregates)


@dataclass
class Family:
    event_count: int = 0
    frame_records: int = 0
    context_records: int = 0
    frames: Optional[Counter[str]] = None
    contexts: Optional[Counter[str]] = None

    def add(self, event: Event) -> None:
        self.event_count += 1
        if event.frames is not None:
            self.frame_records += 1
            if self.frames is None:
                self.frames = Counter()
            self.frames.update(event.frames)
        if event.contexts is not None:
            self.context_records += 1
            if self.contexts is None:
                self.contexts = Counter()
            self.contexts.update(event.contexts)


@dataclass(frozen=True)
class Observations:
    total: int
    unidentified: int
    environment_unknown: int
    unidentified_with_frames: int
    unidentified_with_contexts: int
    severity: dict[str, int]
    handling: dict[str, int]
    cohorts: dict[Cohort, int]
    families: dict[Identity, Family]


def _observations(snapshot: Snapshot) -> Observations:
    families: dict[Identity, Family] = {}
    cohorts: Counter[Cohort] = Counter()
    sev: Counter[str] = Counter()
    handling: Counter[str] = Counter()
    unidentified = env_unknown = unknown_frames = unknown_contexts = 0
    for event in snapshot.events:
        sev[event.severity] += 1
        handling[event.handling] += 1
        cohorts[(event.environment,event.severity,event.handling)] += 1
        if event.environment is None:
            env_unknown += 1
        if event.release_identity is None:
            unidentified += 1
            unknown_frames += event.frames is not None
            unknown_contexts += event.contexts is not None
        else:
            families.setdefault(event.release_identity, Family()).add(event)
    return Observations(len(snapshot.events), unidentified, env_unknown, unknown_frames, unknown_contexts,
                        dict(sev), dict(handling), dict(cohorts), families)


def _snapshot_view(snapshot: Snapshot, obs: Observations) -> dict[str, Any]:
    return {"capture": {"complete_declared": snapshot.complete, "sampling": snapshot.sampling,
                        # Window lengths need not be revealed to establish
                        # presence/comparability; expose only known/unknown.
                        "window_recorded": snapshot.window is not None},
            "declared_environment_count": len(snapshot.environments),
            "observed_events": obs.total,
            "events_without_family_identity": obs.unidentified,
            "events_without_environment_identity": obs.environment_unknown,
            "unidentified_events_with_frame_records": obs.unidentified_with_frames,
            "unidentified_events_with_context_records": obs.unidentified_with_contexts,
            "observed_families": len(obs.families),
            "families_repeated_in_capture": sum(f.event_count > 1 for f in obs.families.values()),
            "severity_counts": {s: obs.severity.get(s, 0) for s in SEVERITIES},
            "handling_counts": {s: obs.handling.get(s, 0) for s in ("handled","unhandled","unknown")}}


def _comparability(base: Snapshot, candidate: Snapshot, *, same_scope: bool) -> tuple[list[str], int]:
    reasons = []
    if not same_scope:
        reasons.append("caller_scope_unattested")
    if base.scope != candidate.scope:
        reasons.append("declared_scope_changed")
    if base.environments != candidate.environments:
        reasons.append("declared_environment_scope_changed")
    if not base.complete or not candidate.complete:
        reasons.append("capture_completeness_not_declared")
    if base.sampling != "unsampled" or candidate.sampling != "unsampled":
        reasons.append("sampling_not_declared_unsampled")
    if base.window is None or candidate.window is None:
        reasons.append("capture_window_unrecorded")
    elif base.window != candidate.window:
        reasons.append("recorded_window_changed")
    overlap = len({e.id for e in base.events} & {e.id for e in candidate.events})
    if overlap:
        reasons.append("overlapping_event_ids_observed")
    return reasons, overlap


def _family_view(f: Family) -> dict[str, int]:
    return {"observed_events": f.event_count,
            "events_with_frame_records": f.frame_records,
            "events_with_context_records": f.context_records}


def _family_status(a: Optional[Family], b: Optional[Family], comparable: bool) -> str:
    if a is not None and b is not None:
        if comparable:
            return "matched_observations"
        return "observed_in_both_comparison_inconclusive"
    if comparable:
        return "only_in_base_observations" if a else "only_in_candidate_observations"
    return "observed_in_base_other_capture_unknown" if a else "observed_in_candidate_other_capture_unknown"


def _family_rows(a: Optional[Observations], b: Observations, comparable: bool,
                 selected: Optional[Identity]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, int], int, int, bool]:
    before = a.families if a else {}
    after = b.families
    all_keys = sorted(set(before) | set(after))
    keys = all_keys if selected is None else [k for k in all_keys if k == selected]
    rows: list[dict[str, Any]] = []
    associations: list[dict[str, Any]] = []
    total_assoc = 0
    status_counts: Counter[str] = Counter()
    # A missing family identity could conceal presence in the other capture;
    # withheld/different attribution does not establish absence.
    family_comparable = comparable and a is not None and not a.unidentified and not b.unidentified
    for index, identity in enumerate(keys, 1):
        old, new = before.get(identity), after.get(identity)
        row: dict[str, Any] = {"family_slot": index, "identity_kind": identity[0]}
        if a is None:
            assert new is not None
            row.update(status="observed_in_capture", candidate=_family_view(new))
        else:
            row["status"] = _family_status(old,new,family_comparable)
            if old is not None:
                row["base"] = _family_view(old)
            if new is not None:
                row["candidate"] = _family_view(new)
            if family_comparable:
                row["observed_event_count_change"] = (new.event_count if new else 0) - (old.event_count if old else 0)
        status_counts[row["status"]] += 1
        if len(rows) < MAX_ROWS:
            rows.append(row)
        for category, attr, attr_records in (("frame","frames","frame_records"),
                                              ("context","contexts","context_records")):
            prior: Counter[str] = getattr(old,attr,None) or Counter()
            current: Counter[str] = getattr(new,attr,None) or Counter()
            assoc_keys = sorted(set(prior) | set(current))
            total_assoc += len(assoc_keys)
            can_compare = (family_comparable and old is not None and new is not None and
                           getattr(old,attr_records) == old.event_count and
                           getattr(new,attr_records) == new.event_count)
            for slot, key in enumerate(assoc_keys,1):
                if len(associations) >= MAX_ROWS:
                    break
                association: dict[str, Any] = {"family_slot":index,"association_kind":category,
                                               "association_slot":slot}
                if old is not None:
                    records = getattr(old,attr_records)
                    association["base_event_observations"] = prior[key] if records else None
                    association["base_records_supplied"] = records
                if new is not None:
                    records = getattr(new,attr_records)
                    association["candidate_event_observations"] = current[key] if records else None
                    association["candidate_records_supplied"] = records
                if can_compare:
                    association["status"] = "matched_association_observations"
                    association["observed_event_count_change"] = current[key]-prior[key]
                else:
                    association["status"] = "observations_only_association_evidence_unverified"
                associations.append(association)
    return (rows, associations, dict(sorted(status_counts.items())),
            max(0,len(keys)-len(rows)), max(0,total_assoc-len(associations)),
            selected is not None and not keys)


def _cohort_order(k: Cohort) -> tuple[Any, ...]:
    return k[0] is None, k[0] or "", k[1], k[2]


def _cohorts(base: Optional[Snapshot], candidate: Snapshot, a: Optional[Observations],
             b: Observations, comparable: bool) -> tuple[list[dict[str, Any]], int, bool]:
    envs = sorted(set(candidate.environments) | (set(base.environments) if base else set()))
    slots = {e:i for i,e in enumerate(envs,1)}
    left = a.cohorts if a else {}
    right = b.cohorts
    keys = sorted(set(left) | set(right), key=_cohort_order)
    changed = False
    rows: list[dict[str, Any]] = []
    for env,severity,handling in keys:
        x, y = left.get((env,severity,handling),0), right.get((env,severity,handling),0)
        row: dict[str, Any] = {"environment_slot":slots[env] if env is not None else None,
                                "severity":severity,"handling":handling,
                                "candidate_observations":y if env is None or env in candidate.environments else None}
        if base is not None:
            row["base_observations"] = x if env is None or env in base.environments else None
            if comparable:
                row["observed_count_change"] = y-x
                if x != y:
                    changed = True
        if len(rows) < MAX_ROWS:
            rows.append(row)
    return rows, max(0,len(keys)-len(rows)), changed


def _fraction(value: Fraction) -> dict[str, str]:
    return {"numerator":str(value.numerator),"denominator":str(value.denominator)}


def _population_view(snapshot: Snapshot, name: str) -> tuple[dict[str, Any], Optional[Population]]:
    if snapshot.aggregates is None:
        return {"status":"not_provided"}, None
    if not snapshot.aggregates.attested:
        return {"status":"caller_aggregate_attestation_missing"}, None
    population = getattr(snapshot.aggregates,name)
    if population is None:
        return {"status":"not_provided"}, None
    row: dict[str, Any] = {"status":"attested_aggregate_observed",
                            "recorded_denominator":population.total,
                            "recorded_affected":population.affected,
                            "affected_fraction":_fraction(Fraction(population.affected,population.total))
                            if population.total else None}
    if not population.total:
        row["status"] = "zero_denominator_fraction_unknown"
    return row,population


def _populations(base: Optional[Snapshot], candidate: Snapshot,
                 comparable: bool, same_population_definition: bool) -> dict[str, Any]:
    result = {}
    for name in ("sessions","users"):
        current, new = _population_view(candidate,name)
        row: dict[str, Any] = {"candidate":current}
        if base is not None:
            prior, old = _population_view(base,name)
            row["base"] = prior
            row["comparison_status"] = "population_definition_or_capture_unverified"
            if comparable and same_population_definition:
                if old is None or new is None:
                    row["comparison_status"] = "attested_aggregate_missing"
                else:
                    row["recorded_denominator_change"] = new.total-old.total
                    row["recorded_affected_count_change"] = new.affected-old.affected
                    if old.total and new.total:
                        change = Fraction(new.affected,new.total)-Fraction(old.affected,old.total)
                        row["comparison_status"] = "matched_attested_population_observations"
                        row["affected_fraction_change"] = _fraction(change)
                        row["fraction_moved_with_same_affected_count"] = bool(change and old.affected==new.affected)
                    else:
                        row["comparison_status"] = "zero_denominator_fraction_unknown"
        result[name] = row
    return result


def _limits() -> list[str]:
    return [
        "Saved sanitized event interchange only; not native Sentry, a runtime crash collector, or a monitoring system.",
        "Captures and scope are caller claims. Even complete-looking unsampled exports may omit relevant events.",
        "Counts are distinct recorded event IDs within each export, not unique users, sessions, incidents or confirmed crashes.",
        "Explicit issue and fingerprint identities are matched only by exact kind and key; no inferred family or root cause.",
        "Only-in-one-export and repeated-family observations are not proof of a new, recurring, resolved or fixed underlying defect.",
        "Anonymous frames/context keys are associations with events, not stack reconstruction, culprit attribution or causes.",
        "Affected session/user fractions use distinct caller-attested aggregate denominators, never inferred from events.",
        "Comparison-local numbered slots and numeric counts can still reveal internal activity; review before sharing.",
    ]


def inspect(snapshot: Snapshot, *, selected: Optional[Identity] = None) -> dict[str, Any]:
    obs = _observations(snapshot)
    rows, associations, statuses, omitted, omitted_assoc, missing_selection = _family_rows(None,obs,False,selected)
    cohorts, omitted_cohorts, _ = _cohorts(None,snapshot,None,obs,False)
    return {"schema":"coverwhy-crash-changes-report-v1","kind":"inspect","advisory_only":True,
            "status":"observations_only","capture":_snapshot_view(snapshot,obs),
            "selection_applied":selected is not None,"selected_family_not_observed":missing_selection,
            "family_status_counts":statuses,"families":rows,"associations":associations,"cohorts":cohorts,
            "omitted_family_rows":omitted,"omitted_association_rows":omitted_assoc,
            "omitted_cohort_rows":omitted_cohorts,
            "population":_populations(None,snapshot,False,False),
            "review_checks":[
                "Confirm the capture's release, environment selection, window and sampling before comparing.",
                "Inspect recorded repeated family observations in the original private evidence; do not infer a cause.",
                "Use distinct attested population denominators, not event counts, for affected fractions.",
            ],
            "limits":_limits() + (["Family selection narrows family/association rows only; capture and population totals remain whole-capture observations."]
                                   if selected is not None else [])}


def compare(base: Snapshot, candidate: Snapshot, *, same_scope: bool = False,
            same_population_definition: bool = False, selected: Optional[Identity] = None) -> dict[str, Any]:
    reasons, overlap = _comparability(base,candidate,same_scope=same_scope)
    comparable = not reasons
    a,b = _observations(base),_observations(candidate)
    rows, associations, statuses, omitted, omitted_assoc, missing_selection = _family_rows(a,b,comparable,selected)
    cohorts, omitted_cohorts, cohort_changed = _cohorts(base,candidate,a,b,comparable)
    result: dict[str, Any] = {"schema":"coverwhy-crash-changes-report-v1","kind":"compare","advisory_only":True,
        "status":"comparable_observed_captures" if comparable else "comparison_inconclusive",
        "scope_attested_by_caller":same_scope,"population_definition_attested_by_caller":same_population_definition,
        "release_label_relation":"different" if base.release!=candidate.release else "same",
        "comparability_reasons":reasons,"overlapping_event_id_count":overlap,
        "base":_snapshot_view(base,a),"candidate":_snapshot_view(candidate,b),
        "family_identity_comparable":comparable and not a.unidentified and not b.unidentified,
        "selection_applied":selected is not None,"selected_family_not_observed":missing_selection,
        "family_status_counts":statuses,"families":rows,"associations":associations,"cohorts":cohorts,
        "omitted_family_rows":omitted,"omitted_association_rows":omitted_assoc,
        "omitted_cohort_rows":omitted_cohorts,
        "population":_populations(base,candidate,comparable,same_population_definition),"limits":_limits()}
    if comparable:
        result["observed_event_count_change"] = b.total-a.total
        result["same_total_different_recorded_cohorts"] = a.total==b.total and cohort_changed
        result["severity_count_changes"] = {s:b.severity.get(s,0)-a.severity.get(s,0) for s in SEVERITIES}
        result["handling_count_changes"] = {s:b.handling.get(s,0)-a.handling.get(s,0)
                                            for s in ("handled","unhandled","unknown")}
    if a.unidentified or b.unidentified:
        result["limits"].append("Unidentified recorded events could conceal family presence; family comparison is inconclusive.")
    if a.environment_unknown or b.environment_unknown:
        result["limits"].append("Missing environment identities remain an unknown cohort, never assigned to a known environment.")
    if selected is not None:
        result["limits"].append("Family selection narrows family/association rows only; capture and population totals remain whole-capture observations.")
    checks = [
        "Review comparable recorded environment, severity and handling observations rather than interpreting event totals alone.",
        "Inspect matching or one-sided explicit families and their original private records before inferring a defect.",
        "Inspect anonymous frame/context associations privately; they are not a culprit or stack-order result.",
        "Review absolute affected-session/user counts and their independently attested denominators together.",
    ]
    if reasons:
        checks.insert(0,"Resolve the stated capture, scope, sampling, timing or overlap uncertainty before interpreting numerical changes.")
    if a.unidentified or b.unidentified:
        checks.append("Obtain explicit consistent family identities; do not manufacture fingerprints from unknown cases.")
    result["review_checks"] = checks
    return result


def render_text(report: dict[str, Any]) -> str:
    lines = ["CoverWhy saved error-event evidence (advisory only)",
             "Status: " + report["status"].replace("_"," ")]
    captures = ("capture",) if report["kind"]=="inspect" else ("base","candidate")
    for label in captures:
        c = report[label]
        lines.append(f"{label}: {c['observed_events']} recorded events, {c['observed_families']} observed families "
                     f"({c['families_repeated_in_capture']} repeated), "
                     f"{c['events_without_family_identity']} unidentified; "
                     f"{c['events_without_environment_identity']} without environment")
        lines.append("  Severity: " + ", ".join(f"{k}={v}" for k,v in c["severity_counts"].items()))
        lines.append("  Handling: " + ", ".join(f"{k}={v}" for k,v in c["handling_counts"].items()))
        lines.append("  Capture declared complete: " + ("yes" if c["capture"]["complete_declared"] else "no") +
                     "; sampling: " + c["capture"]["sampling"] +
                     "; window recorded: " + ("yes" if c["capture"]["window_recorded"] else "no"))
    if report["kind"]=="compare":
        lines.append("Recorded release label relation: "+report["release_label_relation"])
        if report["comparability_reasons"]:
            lines.append("Comparison withheld: " + "; ".join(s.replace("_"," ") for s in report["comparability_reasons"]))
        else:
            lines.append(f"Observed event-count change: {report['observed_event_count_change']:+d}")
            if report["same_total_different_recorded_cohorts"]:
                lines.append("Total recorded events unchanged, but recorded severity/handling/environment composition changed.")
        if report["overlapping_event_id_count"]:
            lines.append(f"Overlapping saved event IDs observed: {report['overlapping_event_id_count']}")
    for status,value in report["family_status_counts"].items():
        lines.append(f"Families {status.replace('_',' ')}: {value}")
    for row in report["families"][:12]:
        line=f"Family slot {row['family_slot']} ({row['identity_kind']}): {row['status'].replace('_',' ')}"
        for side in ("base","candidate"):
            if side in row:
                line+=f"; {side} {row[side]['observed_events']} recorded events"
        if "observed_event_count_change" in row:
            line+=f"; observed count change {row['observed_event_count_change']:+d}"
        lines.append(line)
    for row in report["cohorts"][:12]:
        env="unknown environment" if row["environment_slot"] is None else f"environment slot {row['environment_slot']}"
        line=f"Cohort {env}, {row['severity']}, {row['handling']}: "
        if "base_observations" in row:
            line+=(str(row["base_observations"]) if row["base_observations"] is not None else "not declared")+" -> "
        line+=str(row["candidate_observations"]) if row["candidate_observations"] is not None else "not declared"
        if "observed_count_change" in row:
            line+=f" ({row['observed_count_change']:+d})"
        lines.append(line)
    for row in report["associations"][:12]:
        line=f"Family {row['family_slot']}, {row['association_kind']} slot {row['association_slot']}: {row['status'].replace('_',' ')}"
        for side in ("base","candidate"):
            field=side+"_event_observations"
            if field in row:
                if row[field] is None:
                    line+=f"; {side} association evidence unrecorded"
                else:
                    line+=f"; {side} {row[field]} event observations among {row[side+'_records_supplied']} supplied records"
        lines.append(line)
    extra = sum(report["omitted_"+kind+"_rows"]+max(0,len(report[plural])-12) for kind,plural in (
        ("family","families"),("cohort","cohorts"),("association","associations")))
    if extra:
        lines.append(f"{extra} further family/cohort/association detail rows omitted from text.")
    if report["selected_family_not_observed"]:
        lines.append("Selected family was not recorded in the supplied captures.")
    for name,pop in report["population"].items():
        for side in ("base","candidate"):
            if side not in pop:
                continue
            data=pop[side]
            line=f"Affected {name} ({side}): {data['status'].replace('_',' ')}"
            if "recorded_denominator" in data:
                line+=f"; {data['recorded_affected']} / {data['recorded_denominator']} reported"
            lines.append(line)
        if "comparison_status" in pop:
            lines.append(f"{name.title()} comparison: {pop['comparison_status'].replace('_',' ')}")
            if "affected_fraction_change" in pop:
                f=pop["affected_fraction_change"]
                lines.append(f"  Exact affected-fraction change: {f['numerator']}/{f['denominator']}")
                if pop["fraction_moved_with_same_affected_count"]:
                    lines.append("  The recorded affected count is unchanged while the denominator/fraction moved.")
    lines.extend("Next check: "+v for v in report["review_checks"])
    lines.extend("Limit: "+v for v in report["limits"])
    return "\n".join(lines)


def _stdout_is_pipe() -> bool:
    try:
        return stat.S_ISFIFO(os.fstat(sys.stdout.fileno()).st_mode)
    except (AttributeError, OSError, ValueError):
        return False


def _broken_stdout_error(error: OSError, pipe: bool) -> bool:
    # Windows CRT writes to an anonymous pipe whose reader closed can raise
    # EINVAL rather than BrokenPipeError. Restrict that mapping to pipe
    # handles so real file/device output errors are not reported as success.
    return (isinstance(error, BrokenPipeError) or error.errno == errno.EPIPE
            or os.name == "nt" and pipe and (
                error.errno == errno.EINVAL or getattr(error, "winerror", None) in (109, 232, 233)))


def _discard_failed_stdout() -> None:
    """Quarantine a failed buffered stream before interpreter shutdown.

    Merely dup2'ing fd 1 may leave a Windows TextIOWrapper/BufferedWriter
    with an unwritten buffer or an unusable handle. Drain/close the original
    if possible, and replace the interpreter's stdout reference with a live
    null stream so the shutdown flush cannot turn the intended exit into 120.
    """
    old = sys.stdout
    sink = open(os.devnull, "w", encoding="utf-8")
    with contextlib.suppress(AttributeError, OSError, ValueError):
        os.dup2(sink.fileno(), old.fileno())
    with contextlib.suppress(OSError, ValueError):
        old.flush()
    # Keep sink alive through interpreter finalization, even when close or
    # flush of the old wrapper fails. Do not let its destructor retry via
    # sys.stdout/sys.__stdout__.
    sys.stdout = sink
    if sys.__stdout__ is old:
        sys.__stdout__ = sink  # type: ignore[misc]  # intentionally replace broken original stream
    with contextlib.suppress(OSError, ValueError):
        old.close()


def main(argv: Optional[list[str]] = None) -> int:
    parser = _Parser(description="Review explicitly saved sanitized error events locally.")
    sub=parser.add_subparsers(dest="command",required=True,parser_class=_Parser)
    one=sub.add_parser("inspect",help="summarize a single saved release capture")
    two=sub.add_parser("compare",help="compare two saved release captures")
    one.add_argument("capture")
    two.add_argument("base")
    two.add_argument("candidate")
    two.add_argument("--same-scope",action="store_true",
                     help="attest comparable collection, workload, identity definitions and capture scope")
    two.add_argument("--same-population-definition",action="store_true",
                     help="attest same distinct affected session/user population definitions")
    for p in (one,two):
        p.add_argument("--identity",nargs=2,metavar=("KIND","KEY"),
                       help="select one exact recorded family locally; totals remain capture-wide")
        p.add_argument("--json",action="store_true",help="bounded private structured evidence")
    args=parser.parse_args(argv)
    try:
        selected=None
        if args.identity is not None:
            selected=(_enum(args.identity[0],KINDS),_token(args.identity[1]))
        if args.command=="inspect":
            report=inspect(parse_snapshot(_read(args.capture)),selected=selected)
        else:
            report=compare(parse_snapshot(_read(args.base)),parse_snapshot(_read(args.candidate)),
                           same_scope=args.same_scope,same_population_definition=args.same_population_definition,
                           selected=selected)
        output=json.dumps(report,ensure_ascii=True,allow_nan=False,sort_keys=True) if args.json else render_text(report)
        pipe=_stdout_is_pipe()
        try:
            print(output,flush=True)
        except OSError as exc:
            _discard_failed_stdout()
            if not _broken_stdout_error(exc,pipe):
                print("Cannot write saved error-event report output.",file=sys.stderr)
                return 2
        return 0
    except CrashError as exc:
        print(str(exc),file=sys.stderr)
        return 2
    except (OSError,UnicodeError,ValueError,OverflowError):
        print("Unable to read or interpret the saved error-event capture.",file=sys.stderr)
        return 2


if __name__=="__main__":
    raise SystemExit(main())
