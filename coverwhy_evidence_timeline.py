"""Offline cross-run evidence timeline and observed baseline-window locator.

Reads one explicit ordered receipt manifest. Does not visit Git, run tests,
search a workspace, infer causes, decide safety or change a baseline.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, localcontext
import json
import re
import sys
from typing import AbstractSet, Any, NoReturn, Optional, Sequence, Union

import coverwhy_pr_health as health

SCHEMA = "coverwhy-evidence-timeline-v1"
INPUT = "coverwhy-run-receipts-v1"
MAX_RUNS = 120
MAX_SERIES = 32
MAX_VALUE = Decimal(10**15)
_UNITS = ("count", "bytes", "ns", "ms", "seconds", "percent", "percentage_points",
          "ratio", "unitless")
_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z", re.ASCII)
_SHA = re.compile(r"(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})\Z", re.ASCII)
_TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z\Z", re.ASCII)
_NUMBER = re.compile(r"-?(?:0|[1-9][0-9]{0,15})(?:\.[0-9]{1,12})?\Z", re.ASCII)
_COUNT_PAIR = re.compile(r"(0|[1-9][0-9]{0,15}) -> (0|[1-9][0-9]{0,15})\Z", re.ASCII)
_REASON = re.compile(r"[a-z][a-z0-9_]{0,127}\Z", re.ASCII)
_PROVENANCE = ("recorded_match", "recorded_mismatch", "unavailable", "not_requested")
_HEALTH_STATES = ("review_observed", "changes_observed", "no_selected_change_observed")
_EXPLICIT_STATES = ("observed_present", "observed_absent")
_FAMILY_METRICS = {
    "coverage": {"covered", "measured", "coverage_files_with_loss"},
    "tests": {"test_records", "candidate_failed_tests", "new_test_regressions", "new_test_skips", "missing_test_identities"},
    "quality": {"lint_findings", "new_lint_findings"},
    "dependencies": {"dependency_locations", "dependency_added", "dependency_downgraded", "dependency_metadata_changes"},
    "security": {"new_vulnerability_groups", "candidate_high_critical", "vulnerability_groups"},
    "benchmark": {"benchmark_pairs", "benchmark_regressions"},
    "api": {"api_breaking_candidates", "api_additions", "api_unknowns"},
    "terraform": {"destructive_plan_records", "new_destructive_actions"},
    "package": {"package_files", "package_changed_files", "package_added_files", "package_sensitive_paths"},
    "http": {"http_requests", "http_errors", "http_new_errors", "http_new_no_response", "http_slower_pairs"},
    "web-quality": {"axe_violations", "axe_new_violations", "lighthouse_new_a11y_failures", "lighthouse_increased_metrics"},
    "ci-doctor": {"ci_listed_jobs", "ci_failed_jobs", "ci_failed_without_logs", "ci_partial_log_units"},
}
_LIMITS = [
    "Chronology comes only from explicitly ordered saved receipt timestamps; revisions and scopes are caller labels, not authenticated history.",
    "Each series has a declared identity and unit. Equal labels alone do not establish comparable collection, identity or a matching workload.",
    "Unknown, uncollected, omitted, incomplete or incompatible evidence is not zero or observed absence.",
    "Observed change windows are between available records, never the exact onset, a git bisect, a root cause or proof of continued behavior between runs.",
    "A return to the reference observation is not a fix, and repeated observed departures are not a flaky-test classification.",
    "Only caller-marked reference runs may be baseline candidates. The tool cannot certify known-good behavior, release safety or merge readiness.",
    "No unlike metric sum, severity score, inferred alias identity, network, execution, repository search or file writing.",
    "Report-local ordinal run and series references replace input IDs, revision hashes, exact timestamps, scope labels and metric names. Numeric observations can reveal private data.",
]

Value = Union[Decimal, str]


class TimelineError(ValueError):
    """Curated input errors only (never user-supplied strings)."""


def _require(condition: bool, code: str = "invalid_receipt_shape") -> None:
    if not condition:
        raise TimelineError(code)


def _object(value: Any, keys: set[str], optional: AbstractSet[str] = frozenset()) -> dict[str, Any]:
    if not isinstance(value, dict) or not keys <= set(value) <= keys | optional:
        raise TimelineError("invalid_receipt_shape")
    return value


def _list(value: Any, cap: int) -> list[Any]:
    if not isinstance(value, list) or len(value) > cap:
        raise TimelineError("receipt_list_limit_or_shape")
    return value


def _choice(value: Any, options: tuple[str, ...]) -> str:
    if not isinstance(value, str) or value not in options:
        raise TimelineError("unsupported_declared_value")
    return value


def _label(value: Any) -> str:
    if not isinstance(value, str) or not _LABEL.fullmatch(value):
        raise TimelineError("invalid_opaque_label")
    return value


def _bool(value: Any) -> bool:
    if type(value) is not bool:
        raise TimelineError("expected_explicit_boolean")
    return value


def _integer(value: Any, maximum: int = health.MAX_COUNT) -> int:
    if type(value) is not int or not 0 <= value <= maximum:
        raise TimelineError("invalid_bounded_integer")
    return value


def _number(value: Any, unit: str) -> Decimal:
    if not isinstance(value, str) or not _NUMBER.fullmatch(value):
        raise TimelineError("expected_exact_bounded_decimal_string")
    try:
        number = Decimal(value)
    except InvalidOperation:
        raise TimelineError("expected_exact_bounded_decimal_string") from None
    _require(abs(number) <= MAX_VALUE, "number_magnitude_limit")
    if unit in ("count", "bytes"):
        _require(number >= 0 and number == number.to_integral_value(), "discrete_unit_requires_nonnegative_integer")
    if unit in ("ns", "ms", "seconds", "ratio", "percent"):
        _require(number >= 0, "declared_unit_requires_nonnegative_value")
    if unit == "percent":
        _require(number <= 100, "percent_out_of_range")
    return number


def _decimal_string(value: Decimal) -> str:
    if not value:
        return "0"
    s = format(value, "f")
    return s.rstrip("0").rstrip(".") if "." in s else s


def _timestamp(value: Any) -> datetime:
    if not isinstance(value, str) or not _TIME.fullmatch(value):
        raise TimelineError("timestamp_must_be_explicit_utc_seconds")
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        raise TimelineError("invalid_utc_timestamp") from None


@dataclass(frozen=True)
class Series:
    key: str = field(repr=False)
    slot: int
    kind: str
    unit: str
    required: bool
    source: str
    family: Optional[str] = None
    metric: Optional[str] = None
    component: Optional[str] = None


@dataclass(frozen=True)
class Sample:
    status: str
    value: Optional[Value] = field(repr=False)
    comparable: bool = False
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class Run:
    slot: int
    key: str = field(repr=False)
    revision: str = field(repr=False)
    time: datetime = field(repr=False)
    scope: str = field(repr=False)
    complete: bool
    marked_reference: bool
    samples: dict[str, Sample] = field(repr=False)


@dataclass(frozen=True)
class Receipt:
    series: tuple[Series, ...]
    runs: tuple[Run, ...]


def _series(value: Any, slot: int) -> Series:
    root = _object(value, {"id", "kind", "unit", "required", "source"})
    key, kind = _label(root["id"]), _choice(root["kind"], ("number", "observation"))
    unit = _choice(root["unit"], _UNITS if kind == "number" else ("observation",))
    required = _bool(root["required"])
    source = _object(root["source"], {"kind"}, {"family", "metric", "component"})
    source_kind = _choice(source["kind"], ("explicit", "pr-health"))
    if source_kind == "explicit":
        _require(set(source) == {"kind"})
        return Series(key, slot, kind, unit, required, source_kind)
    _require("family" in source and "component" in source)
    family = _choice(source["family"], health.FAMILIES)
    component = _choice(source["component"], ("status", "value", "before", "after"))
    if component == "status":
        _require(kind == "observation" and set(source) == {"kind", "family", "component"})
        return Series(key, slot, kind, unit, required, source_kind, family, component=component)
    _require(kind == "number" and unit == "count" and "metric" in source)
    metric = _choice(source["metric"], tuple(health.METRIC_LABELS))
    _require(metric in _FAMILY_METRICS[family], "pr_health_metric_family_mismatch")
    return Series(key, slot, kind, unit, required, source_kind, family, metric, component)


def _health_summary(value: Any) -> tuple[bool, dict[int, dict[str, Any]]]:
    """Validate only the known fixed PR-health projection; never render its free text."""
    report = _object(value, {"schema", "advisory_only", "scope_attested_by_user", "overall_status", "rows", "counts"})
    _require(report["schema"] == health.SCHEMA and report["advisory_only"] is True, "unsupported_pr_health_schema")
    scope = _bool(report["scope_attested_by_user"])
    overall = _choice(report["overall_status"], ("review_observations_present", "evidence_incomplete", "observations_only"))
    counts = _object(report["counts"], set(health.STATUSES))
    for value in counts.values():
        _integer(value, health.MAX_REPORTS)
    rows: dict[int, dict[str, Any]] = {}
    states: Counter[str] = Counter()
    incomplete = not scope
    for raw in _list(report["rows"], health.MAX_REPORTS):
        row = _object(raw, {"slot", "family", "status", "metrics", "review_reasons", "change_reasons", "uncertainty_reasons", "provenance"})
        slot = _integer(row["slot"], health.MAX_REPORTS)
        _require(slot > 0 and slot not in rows, "duplicate_pr_health_slot")
        _choice(row["family"], health.FAMILIES)
        status = _choice(row["status"], health.STATUSES)
        provenance = _choice(row["provenance"], _PROVENANCE)
        reasons = []
        for key in ("review_reasons", "change_reasons", "uncertainty_reasons"):
            group = _list(row[key], 64)
            _require(all(isinstance(code, str) and _REASON.fullmatch(code) for code in group),
                     "unsupported_pr_health_reason_shape")
            reasons.append(bool(group))
        review, change, unknown = reasons
        _require(not (provenance in ("recorded_mismatch", "unavailable") and not unknown),
                 "contradictory_pr_health_provenance")
        _require(scope or unknown, "contradictory_pr_health_scope")
        metrics = _list(row["metrics"], len(health.METRIC_LABELS))
        seen_codes: set[str] = set()
        for m in metrics:
            item = _object(m, {"code", "label", "value"})
            code = _choice(item["code"], tuple(health.METRIC_LABELS))
            _require(item["label"] == health.METRIC_LABELS[code] and code not in seen_codes
                     and code in _FAMILY_METRICS[row["family"]],
                     "invalid_pr_health_metric_label_or_duplicate")
            seen_codes.add(code)
            v = item["value"]
            if isinstance(v, str):
                match = _COUNT_PAIR.fullmatch(v)
                if not match:
                    raise TimelineError("unsupported_pr_health_metric_value")
                _integer(int(match[1]))
                _integer(int(match[2]))
            else:
                _integer(v)
        if status in ("missing", "invalid"):
            _require(not metrics and not review and not change and unknown, "contradictory_pr_health_state")
        else:
            expected = "review_observed" if review else "needs_evidence" if unknown else (
                "changes_observed" if change else "no_selected_change_observed")
            _require(status == expected and bool(metrics), "contradictory_pr_health_state")
        states[status] += 1
        incomplete |= unknown
        rows[slot] = row
    _require(set(rows) == set(range(1, len(rows) + 1))
             and all(counts[k] == states[k] for k in health.STATUSES), "contradictory_pr_health_counts")
    expected_overall = "review_observations_present" if states["review_observed"] else (
        "evidence_incomplete" if incomplete else "observations_only")
    _require(overall == expected_overall, "contradictory_pr_health_overall")
    return scope, rows


def _project(series: Series, selected_slot: int, report: Optional[tuple[bool, dict[int, dict[str, Any]]]]) -> Sample:
    if report is None:
        return Sample("unknown", None, reasons=("pr_health_report_not_supplied",))
    scope, rows = report
    if selected_slot not in rows or rows[selected_slot]["family"] != series.family:
        raise TimelineError("pr_health_slot_family_mismatch")
    row = rows[selected_slot]
    if row["status"] in ("missing", "invalid"):
        return Sample("unknown", None, reasons=("pr_health_selected_row_missing_or_invalid",))
    reasons = []
    if not scope or row["uncertainty_reasons"] or row["status"] == "needs_evidence":
        reasons.append("pr_health_scope_or_selected_row_uncertain")
    if row["provenance"] in ("recorded_mismatch", "unavailable"):
        reasons.append("pr_health_provenance_limit")
    if series.component == "status":
        if row["status"] not in _HEALTH_STATES:
            return Sample("unknown", None, reasons=tuple(reasons or ["pr_health_selected_state_unknown"]))
        value: Value = row["status"]
    else:
        metrics = [m for m in row["metrics"] if m["code"] == series.metric]
        if not metrics:
            return Sample("unknown", None, reasons=("pr_health_selected_metric_unavailable",))
        raw = metrics[0]["value"]
        if series.component == "value":
            _require(type(raw) is int, "pr_health_projection_component_mismatch")
            value = Decimal(raw)
        else:
            if not isinstance(raw, str):
                raise TimelineError("pr_health_projection_component_mismatch")
            match = _COUNT_PAIR.fullmatch(raw)
            if not match:
                raise TimelineError("pr_health_projection_component_mismatch")
            value = Decimal(match[1] if series.component == "before" else match[2])
        _require(isinstance(value, Decimal) and abs(value) <= MAX_VALUE, "number_magnitude_limit")
    return Sample("incomparable" if reasons else "observed", value, not reasons, tuple(reasons))


def _sample(
    raw: Any, spec: Series, complete: bool,
    report: Optional[tuple[bool, dict[int, dict[str, Any]]]],
) -> Sample:
    value = _object(raw, {"series", "status", "identity_attested", "comparable"}, {"value", "health_slot"})
    state = _choice(value["status"], ("observed", "unknown", "not_collected"))
    identity, comparable = _bool(value["identity_attested"]), _bool(value["comparable"])
    if state != "observed":
        _require(not identity and not comparable and not ({"value", "health_slot"} & set(value)),
                 "unknown_receipt_cannot_assert_comparable_value")
        return Sample(state, None, reasons=("receipt_observation_unknown" if state == "unknown" else
                                            "receipt_explicitly_not_collected",))
    reasons = []
    if not identity:
        reasons.append("series_identity_not_attested")
    if not comparable:
        reasons.append("series_comparability_not_attested")
    if not complete:
        reasons.append("run_declared_incomplete")
    if spec.source == "explicit":
        _require("value" in value and "health_slot" not in value)
        observed: Value = (_number(value["value"], spec.unit) if spec.kind == "number" else
                           _choice(value["value"], _EXPLICIT_STATES))
    else:
        _require("health_slot" in value and "value" not in value)
        selected_slot = _integer(value["health_slot"], health.MAX_REPORTS)
        _require(selected_slot > 0, "invalid_pr_health_slot")
        projected = _project(spec, selected_slot, report)
        reasons.extend(projected.reasons)
        if projected.value is None:
            return Sample("unknown", None, reasons=tuple(reasons))
        observed = projected.value
    return Sample("incomparable" if reasons else "observed", observed, not reasons, tuple(reasons))


def parse_receipt(raw: bytes) -> Receipt:
    try:
        doc = health.parse_json(raw)
    except health.HealthInputError as exc:
        raise TimelineError(str(exc)) from None
    root = _object(doc, {"schema", "series", "runs"})
    _require(root["schema"] == INPUT, "unsupported_run_receipt_schema")
    specs: dict[str, Series] = {}
    for i, value in enumerate(_list(root["series"], MAX_SERIES), 1):
        spec = _series(value, i)
        _require(spec.key not in specs, "duplicate_series_identity")
        specs[spec.key] = spec
    _require(bool(specs) and any(s.required for s in specs.values()), "at_least_one_required_series_needed")
    runs: list[Run] = []
    run_ids: set[str] = set()
    prior_time: Optional[datetime] = None
    for slot, raw_run in enumerate(_list(root["runs"], MAX_RUNS), 1):
        row = _object(raw_run, {"id", "revision", "observed_at", "scope", "complete", "known_good", "observations"},
                      {"pr_health"})
        key, scope = _label(row["id"]), _label(row["scope"])
        revision = row["revision"]
        _require(isinstance(revision, str) and bool(_SHA.fullmatch(revision)), "full_revision_label_required")
        timestamp = _timestamp(row["observed_at"])
        _require(prior_time is None or prior_time < timestamp, "run_capture_times_must_be_strictly_ordered")
        prior_time = timestamp
        _require(key not in run_ids, "duplicate_run_identity")
        run_ids.add(key)
        complete, marked = _bool(row["complete"]), _bool(row["known_good"])
        # A marked reference may still be incomplete, but cannot qualify as a
        # selected baseline. Keep the marker evident rather than silently ignoring it.
        projection = _health_summary(row["pr_health"]) if "pr_health" in row else None
        observed: dict[str, Sample] = {}
        for value in _list(row["observations"], MAX_SERIES):
            if not isinstance(value, dict):
                raise TimelineError("invalid_receipt_shape")
            label = _label(value.get("series"))
            _require(label in specs and label not in observed, "unknown_or_duplicate_observation_series")
            observed[label] = _sample(value, specs[label], complete, projection)
        runs.append(Run(slot, key, revision.lower(), timestamp, scope, complete, marked, observed))
    _require(len(runs) >= 2, "at_least_two_ordered_runs_required")
    return Receipt(tuple(specs.values()), tuple(runs))


def _get(run: Run, spec: Series) -> Sample:
    return run.samples.get(spec.key, Sample("not_supplied", None, reasons=("declared_series_not_supplied",)))


def _public_value(value: Optional[Value]) -> Optional[str]:
    return _decimal_string(value) if isinstance(value, Decimal) else value


def _window(a: Run, b: Run, before: Value, after: Value) -> dict[str, Any]:
    change: Optional[Decimal] = None
    if isinstance(before, Decimal) and isinstance(after, Decimal):
        with localcontext() as ctx:
            ctx.prec = 100
            change = after - before
        direction = "increase" if change > 0 else "decrease" if change < 0 else "same"
    else:
        direction = "same" if before == after else "changed_observation"
    return {"from_run": a.slot, "to_run": b.slot,
            "elapsed_seconds": int((b.time - a.time).total_seconds()),
            "intervening_uncompared_runs": b.slot - a.slot - 1,
            "before": _public_value(before), "after": _public_value(after),
            "direction": direction, "delta": _decimal_string(change) if change is not None else None}


def _baseline(receipt: Receipt) -> dict[str, Any]:
    latest = receipt.runs[-1]
    required = [s for s in receipt.series if s.required]
    last_ready = latest.complete and all(_get(latest, s).comparable for s in required)
    marked = [run for run in receipt.runs[:-1] if run.marked_reference]
    comparable = [run for run in marked if run.scope == latest.scope and run.complete
                  and all(_get(run, s).comparable for s in required)]
    # A genuine prior good marker cannot compensate for missing target evidence.
    chosen = comparable[-1] if comparable and last_ready else None
    return {"status": "caller_marked_comparable_candidate" if chosen else (
        "latest_required_evidence_incomparable" if not last_ready else
        "no_eligible_caller_marked_reference"),
        "latest_run": latest.slot, "selected_prior_run": chosen.slot if chosen else None,
        "prior_marked_reference_runs": len(marked), "compatible_marked_reference_runs": len(comparable),
        "required_series": len(required), "required_series_comparable_in_latest": sum(_get(latest, s).comparable for s in required),
        "known_good_independently_verified": False}


def _series_result(spec: Series, receipt: Receipt, scope_slots: dict[str, int],
                   shared_reference: Optional[int]) -> dict[str, Any]:
    samples = [(run, _get(run, spec)) for run in receipt.runs]
    rows = [{"run": run.slot, "scope": scope_slots[run.scope], "status": sample.status,
             "value": _public_value(sample.value), "comparable": sample.comparable, "reasons": list(sample.reasons)}
            for run, sample in samples]
    # Compare each adjacent *comparable observation* inside one declared scope.
    # Skipped receipt intervals (including other scopes) stay explicit.
    previous: dict[str, tuple[Run, Value]] = {}
    windows: list[dict[str, Any]] = []
    for run, sample in samples:
        if not sample.comparable or sample.value is None:
            continue
        old = previous.get(run.scope)
        if old:
            windows.append(_window(old[0], run, old[1], sample.value))
        previous[run.scope] = (run, sample.value)
    changes = [w for w in windows if w["direction"] != "same"]
    # Rankings compare only within this declared series, never across units.
    biggest = None
    if spec.kind == "number" and changes:
        biggest = max(changes, key=lambda w: (Decimal(w["delta"]).copy_abs(), -w["to_run"]))
    latest = receipt.runs[-1]
    current = [(run, sample.value) for run, sample in samples
               if run.scope == latest.scope and sample.comparable and sample.value is not None]
    reference = None
    basis = "no_comparable_reference"
    if current:
        explicit = [(run, value) for run, value in current if run.slot < latest.slot and run.marked_reference]
        preferred = [entry for entry in explicit if entry[0].slot == shared_reference]
        if preferred or explicit:
            reference = (preferred or explicit)[-1]
            basis = "caller_marked_reference_observation"
        elif current[0][0].slot < latest.slot:
            # The latest run cannot serve as its own reference.
            reference = current[0]
            basis = "first_comparable_observation_not_known_good"
    first_departure = None
    last_return = None
    departures = returns = 0
    reference_state = "reference_unavailable"
    if reference:
        ref_run, ref_value = reference
        prior, prior_value = ref_run, ref_value
        for run, value in current:
            if run.slot <= ref_run.slot:
                continue
            if prior_value == ref_value and value != ref_value:
                point = _window(prior, run, ref_value, value)
                departures += 1
                if first_departure is None:
                    first_departure = point
            elif prior_value != ref_value and value == ref_value:
                returns += 1
                last_return = _window(prior, run, prior_value, value)
            prior, prior_value = run, value
        reference_state = ("latest_observation_unavailable" if prior.slot != latest.slot else
                           "reference_value_observed" if prior_value == ref_value else "different_value_observed")
    return {
        "series": spec.slot, "kind": spec.kind, "unit": spec.unit, "source": spec.source,
        "family": spec.family, "metric": spec.metric, "component": spec.component,
        "required": spec.required, "observations": rows, "comparable_windows": windows,
        "observed_change_windows": len(changes), "largest_numeric_change_window": biggest,
        "reference_basis": basis, "reference_run": reference[0].slot if reference else None,
        "reference_value": _public_value(reference[1]) if reference else None,
        "latest_reference_observation": reference_state,
        "first_observed_departure_window": first_departure,
        "observed_departures_from_reference": departures,
        "observed_returns_to_reference": returns,
        "additional_observed_departures": max(departures - 1, 0),
        "last_observed_return_window": last_return,
        "continuity_independently_verified": False,
    }


def timeline(receipt: Receipt) -> dict[str, Any]:
    scopes: dict[str, int] = {}
    for run in receipt.runs:
        if run.scope not in scopes:
            scopes[run.scope] = len(scopes) + 1
    baseline = _baseline(receipt)
    series = [_series_result(spec, receipt, scopes, baseline["selected_prior_run"]) for spec in receipt.series]
    grouped: dict[tuple[int, int], list[int]] = defaultdict(list)
    for result in series:
        for window in result["comparable_windows"]:
            if window["direction"] != "same":
                grouped[(window["from_run"], window["to_run"])].append(result["series"])
    # This is the number of distinct selected series that changed in an exact
    # comparison window, not a total magnitude or a risk score.
    busiest = [{"from_run": left, "to_run": right, "intervening_uncompared_runs": right - left - 1,
                "changed_series_count": len(ids), "series": sorted(ids)}
               for (left, right), ids in sorted(grouped.items(), key=lambda entry: (
                   -len(entry[1]), entry[0][0], entry[0][1]))]
    states: Counter[str] = Counter()
    for run in receipt.runs:
        for spec in receipt.series:
            states[_get(run, spec).status] += 1
    first = receipt.runs[0].time
    return {
        "schema": SCHEMA, "advisory_only": True, "run_count": len(receipt.runs),
        "series_count": len(receipt.series), "scope_count": len(scopes),
        "observation_counts": dict(sorted(states.items())),
        "status": "observed_with_limits" if len(scopes) > 1 or any(k != "observed" for k in states) else "observations_only",
        "runs": [{"run": run.slot, "scope": scopes[run.scope],
                  "seconds_since_first_receipt": int((run.time - first).total_seconds()),
                  "complete_by_caller": run.complete, "caller_marked_known_good": run.marked_reference,
                  "same_revision_as_previous": (run.revision == receipt.runs[run.slot - 2].revision) if run.slot > 1 else None}
                 for run in receipt.runs],
        "baseline_candidate": baseline, "series": series,
        "top_observed_change_windows": busiest[:20],
        "omitted_grouped_change_windows": max(0, len(busiest) - 20),
        "limits": _LIMITS,
    }


def render(report: dict[str, Any]) -> str:
    base = report["baseline_candidate"]
    lines = [
        "## CoverWhy evidence timeline",
        "",
        f"{report['run_count']} explicit ordered runs; {report['series_count']} declared series; "
        f"{report['scope_count']} caller-labeled scopes.",
        "Recorded observations only. No inferred onset, fix, safety score or merge decision.",
        "Observation states: " + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in report["observation_counts"].items()),
        f"Prior caller-marked baseline candidate: {base['status'].replace('_', ' ')}; "
        f"run {base['selected_prior_run'] if base['selected_prior_run'] is not None else 'unavailable'}.",
        "",
        "| Series | Reference | Latest evidence | First observed departure window | Observed departures / returns |",
        "|---|---|---|---|---|",
    ]
    for row in report["series"][:12]:
        latest = row["observations"][-1]
        point = row["first_observed_departure_window"]
        interval = (f"{point['from_run']} -> {point['to_run']} (uncompared runs: {point['intervening_uncompared_runs']})"
                    if point else "not compared" if row["reference_run"] is None else "not observed")
        text = f"{latest['status'].replace('_', ' ')}"
        if latest["value"] is not None:
            text += f" ({latest['value']})"
        lines.append(f"| Series {row['series']} ({row['unit']}) | run {row['reference_run'] or 'unavailable'} | {text} | {interval} | "
                     f"{row['observed_departures_from_reference']} / {row['observed_returns_to_reference']} |")
    if len(report["series"]) > 12:
        lines.append(f"{len(report['series']) - 12} additional declared series in JSON.")
    if report["top_observed_change_windows"]:
        lines.append("")
        lines.append("Windows with greatest number of observed changed series (not a risk score):")
        for row in report["top_observed_change_windows"][:5]:
            lines.append(f"- Runs {row['from_run']} -> {row['to_run']}: {row['changed_series_count']} selected series changed; "
                         f"{row['intervening_uncompared_runs']} intervening uncompared runs.")
    lines.extend(["", "Run/series slots refer to the supplied manifest. Use --json for full independent evidence.",
                  "Limits: unobserved intervals remain unobserved. Returning to a reference value is not proof of a fix."])
    return "\n".join(lines)


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        super().error("invalid arguments; see --help (input identifiers withheld)")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _Parser(prog="coverwhy-evidence-timeline", description=__doc__)
    parser.add_argument("receipt", help="explicit saved JSON run receipt manifest")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        data, _ = health._read(args.receipt, health.MAX_FILE_BYTES)
        result = timeline(parse_receipt(data))
    except (TimelineError, health.HealthInputError) as exc:
        print(f"coverwhy-evidence-timeline: {exc}", file=sys.stderr)
        return 2
    status = 0
    pipe = health._stdout_is_pipe()
    try:
        print(json.dumps(result, ensure_ascii=True, allow_nan=False, indent=2) if args.json else render(result), flush=True)
    except OSError as exc:
        health._discard_stdout()
        if not health._broken_stdout(exc, pipe):
            print("coverwhy-evidence-timeline: Cannot write report output.", file=sys.stderr)
            status = 2
    return status


if __name__ == "__main__":
    raise SystemExit(main())
