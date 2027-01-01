"""Offline fixed-cohort weighted counts over explicitly selected checkpoints.

Checkpoint order is caller-defined. Saved history observations are not
synchronized CI snapshots or a continuous repository timeline.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any, Iterable, Optional

import coverwhy_history as history
import coverwhy_history_exchange as exchange
import coverwhy_portfolio_analytics as portfolio
import testhealth
from coverwhy_evidence_io import EvidenceArgumentParser, _fixed_error, emit_stdout, read_selected_bytes

SCHEMA = "coverwhy-portfolio-checkpoints-v1"
MAX_CHECKPOINTS = 16
MAX_MANIFEST_BYTES = 64 * 1024
LIMITS = (
    "The selected project, branch, scope, flag, expected unit/format and checkpoint run IDs are caller declarations; actual repository identities are not verified.",
    "Each selected checkpoint uses exactly the same declared membership. Coverage requires compatible observed counts in each unit; no incomplete subset score or mean of percentages.",
    "Line and Go weighted statement cohorts are separate. JUnit totals count report records, not unique tests or independent executions.",
    "Checkpoint totals summarize explicitly selected observations; their timestamp ranges are shown, not assumed synchronized. Only adjacent complete selected checkpoints with disjoint forward time windows can yield a delta.",
    "No interpolation, carried observation, gap bridge, automatic ancestry or continuous-history claim. Unselected or unknown runs cannot be inferred from selected exports.",
    "No hosted collaboration, account, source/test identities or input paths. Saved aggregate metadata may remain private.",
)


@dataclass(frozen=True)
class Member:
    project: str
    branch: str
    scope: str
    flag: Optional[str]
    unit: str
    format: str

    def context(self):
        ctx = exchange._series(self.project, self.branch, self.scope, self.flag)
        portfolio._need(self.format in portfolio.UNITS and portfolio.UNITS[self.format] == self.unit,
                        "explicit coverage format and unit must agree")
        portfolio._unit_scope(self.unit, ctx)
        return ctx


def _load_members(inputs: Iterable[tuple[Member, bytes]]) -> list[dict[str, Any]]:
    loaded = []
    total = 0
    projects = set()
    for member, data in inputs:
        portfolio._need(len(loaded) < portfolio.MAX_MEMBERS, "portfolio member count limit")
        portfolio._need(type(data) is bytes and 0 < len(data) <= portfolio.MAX_INPUT_BYTES,
                        "history selection byte limit")
        total += len(data)
        portfolio._need(total <= portfolio.MAX_TOTAL_BYTES, "total history selection byte limit")
        ctx = member.context()
        portfolio._need(ctx["project"] not in projects, "select one series per project")
        projects.add(ctx["project"])
        parsed = exchange._parse(data, ctx)
        by_run: dict[str, list[exchange._Claim]] = {}
        for claim in parsed.claims:
            by_run.setdefault(claim.run_id, []).append(claim)
        loaded.append({**ctx, "unit": member.unit, "format": member.format,
                       "export_kind": parsed.kind, "export_limited": parsed.limited, "by_run": by_run})
    portfolio._need(len(loaded) >= 2, "select at least two distinct project labels")
    return sorted(loaded, key=lambda row: row["project"])


def _checkpoints(raw: Any, project_names: set[str]):
    portfolio._need(type(raw) is list and 2 <= len(raw) <= MAX_CHECKPOINTS,
                    "select 2–16 ordered checkpoints")
    labels = set()
    used = {name: set() for name in project_names}
    checkpoints = []
    for raw_point in raw:
        point = exchange._shape(raw_point, {"label", "runs"})
        label = history._label(point["label"])
        portfolio._need(label not in labels and type(point["runs"]) is dict
                        and set(point["runs"]) == project_names,
                        "checkpoint labels must be unique; every project must be selected explicitly")
        labels.add(label)
        runs = {}
        for name, raw_run in point["runs"].items():
            run = None if raw_run is None else history._label(raw_run)
            if run is not None:
                portfolio._need(run not in used[name], "a recorded run may be selected only once per project")
                used[name].add(run)
            runs[name] = run
        checkpoints.append((label, runs))
    return checkpoints


def _family_status(row, family):
    observation = row["selected_observation"]
    if observation is None:
        return row["selection_status"]
    metric = observation[family]
    if metric["state"] != "observed":
        return metric["state"]
    if not observation["complete"]:
        return "completeness_not_attested"
    if family == "coverage" and metric["format"] != row["format"]:
        return "declared_coverage_format_mismatch"
    return "observed"


def _selection(member, run):
    if run is None:
        reason, observation = "not_selected", None
    elif run not in member["by_run"]:
        reason, observation = "run_not_in_export", None
    else:
        _, reason, observation, _ = exchange._run_state(member["by_run"][run])
    row = {k: v for k, v in member.items() if k != "by_run"}
    row.update(requested_run_id=run, selection_status=reason, selected_observation=observation)
    row["metric_status"] = {family: _family_status(row, family) for family in ("coverage", "tests")}
    return row


def _time_range(rows):
    if any(row["selected_observation"] is None for row in rows):
        return None
    times = [row["selected_observation"]["observed_at"] for row in rows]
    return {"earliest": min(times), "latest": max(times)}


def _snapshot(rows, family, unit):
    unavailable = [{"project": row["project"], "status": row["metric_status"][family]}
                   for row in rows if row["metric_status"][family] != "observed"]
    result = {"unit": unit, "status": "incomplete_cohort" if unavailable else "observed_checkpoint",
              "expected_members": len(rows), "observed_members": len(rows) - len(unavailable),
              "unavailable_members": unavailable, "observation_window": _time_range(rows),
              "totals": None}
    if not unavailable:
        if family == "coverage":
            result["totals"] = portfolio._coverage_totals(rows, "selected")
        else:
            result["totals"] = {metric: sum(row["selected_observation"]["tests"][metric] for row in rows)
                                for metric in ("records", *testhealth.STATUSES)}
    return result


def _adjacent_delta(previous, current, old_metric, new_metric, family, unit):
    if previous is None:
        return {"status": "no_prior_checkpoint"}
    if old_metric["status"] != "observed_checkpoint" or new_metric["status"] != "observed_checkpoint":
        return {"status": "adjacent_checkpoint_incomplete"}
    old_by_project = {row["project"]: row for row in previous}
    # Both checkpoint aggregates are full fixed cohorts. Delegate the adjacent
    # pair's exact rational arithmetic and disjoint time-window check to the
    # reviewed endpoint helper instead of rounding or inventing continuity.
    paired = []
    for current_row in current:
        project = current_row["project"]
        old = old_by_project[project]["selected_observation"]
        new = current_row["selected_observation"]
        paired.append({"project": project, "base_observation": old, "head_observation": new,
                       "deltas": {family: history._delta(old, new, family)}})
    result = (portfolio._coverage_cohort(paired, unit) if family == "coverage"
              else portfolio._test_cohort(paired))
    return result["delta"] if result["status"] == "observed_delta" else {"status": result["status"]}


def build_trend(inputs: Iterable[tuple[Member, bytes]], checkpoints: Any) -> dict[str, Any]:
    loaded = _load_members(inputs)
    points = _checkpoints(checkpoints, {row["project"] for row in loaded})
    units = [unit for unit in portfolio.COVERAGE_UNITS if any(row["unit"] == unit for row in loaded)]
    rows = []
    for ordinal, (label, runs) in enumerate(points, 1):
        selected = [_selection(member, runs[member["project"]]) for member in loaded]
        prev = rows[-1] if rows else None
        cohorts = []
        for unit in units:
            current = [row for row in selected if row["unit"] == unit]
            metric = _snapshot(current, "coverage", unit)
            previous = [row for row in prev["members"] if row["unit"] == unit] if prev else None
            old = next((c for c in prev["coverage_cohorts"] if c["unit"] == unit), None) if prev else None
            metric["delta_from_previous"] = _adjacent_delta(previous, current, old, metric, "coverage", unit)
            cohorts.append(metric)
        tests = _snapshot(selected, "tests", "reported_test_records")
        tests["delta_from_previous"] = _adjacent_delta(prev["members"] if prev else None, selected,
                                                       prev["test_cohort"] if prev else None, tests,
                                                       "tests", "reported_test_records")
        rows.append({"ordinal": ordinal, "label": label, "previous_checkpoint": prev["label"] if prev else None,
                     "members": selected, "coverage_cohorts": cohorts, "test_cohort": tests})
    complete = all(metric["status"] == "observed_checkpoint"
                   and metric["delta_from_previous"]["status"] in ("observed_delta", "no_prior_checkpoint")
                   for point in rows for metric in (*point["coverage_cohorts"], point["test_cohort"]))
    return {"schema": SCHEMA, "status": "observations" if complete else "evidence_incomplete",
            "advisory_only": True, "members": [{k: v for k, v in row.items() if k != "by_run"} for row in loaded],
            "checkpoints": rows, "limits": list(LIMITS)}


def _manifest(path: Path):
    value = exchange._shape(exchange._json_input(read_selected_bytes(path, MAX_MANIFEST_BYTES)),
                            {"members", "checkpoints"})
    entries = value["members"]
    portfolio._need(type(entries) is list and 2 <= len(entries) <= portfolio.MAX_MEMBERS,
                    "select 2–16 explicit project series")
    remaining = portfolio.MAX_TOTAL_BYTES
    selected = []
    for raw in entries:
        entry = exchange._shape(raw, {"project", "branch", "scope", "flag", "unit", "format", "history"})
        member = Member(*(entry[key] for key in ("project", "branch", "scope", "flag", "unit", "format")))
        portfolio._need(type(entry["history"]) is str and bool(entry["history"].strip())
                        and remaining > 0, "explicit local history export required")
        data = read_selected_bytes(path.parent / entry["history"], min(portfolio.MAX_INPUT_BYTES, remaining))
        remaining -= len(data)
        selected.append((member, data))
    return selected, value["checkpoints"]


def render_markdown(report: dict[str, Any]) -> str:
    """Render the exact already-calculated checkpoint result; no new metrics."""
    from coverwhy_portfolio_review_markdown import (
        _cell, _table, _status, _coverage_total, _coverage_delta,
        _junit_counts, _junit_delta, _unavailable,
    )

    def window(metric):
        times = metric["observation_window"]
        return "Unavailable" if times is None else f"{times['earliest']} to {times['latest']}"

    def adjacent(metric, formatter):
        delta = metric["delta_from_previous"]
        if delta["status"] == "no_prior_checkpoint":
            return "No prior checkpoint"
        if delta["status"] != "observed_delta":
            return f"Withheld: {_status(delta['status'])}"
        return formatter(delta)

    def label(point):
        return f"{point['ordinal']}. {point['label']}"

    lines = ["# Local portfolio checkpoints", "",
             f"**Status:** {_cell(_status(report['status']))}", "",
             "Advisory, local report over explicitly selected fixed-cohort checkpoints. "
             "Review project labels, timestamps and aggregate evidence before sharing.", "",
             "Checkpoint order is caller-declared; observation windows are not synchronized CI snapshots. "
             "No combined score, interpolation, carried observation or gap-bridging delta.", "",
             "## Declared member series", ""]
    lines.extend(_table(("Project / branch / scope / flag", "Expected format", "Unit", "History export"),
                        [(f"{m['project']} / {m['branch']} / {m['scope']} / {m['flag'] or 'unflagged'}",
                          m["format"], m["unit"], f"{m['export_kind']}; limited" if m["export_limited"]
                          else m["export_kind"]) for m in report["members"]]))
    lines.extend(["## Coverage checkpoints (weighted counts)", ""])
    lines.extend(_table(("Checkpoint", "Prior checkpoint", "Unit", "State", "Observed / expected",
                         "Observation window (UTC)", "Covered / measured", "Adjacent delta"),
                        [(label(point), point["previous_checkpoint"] or "None", metric["unit"],
                          _status(metric["status"]), f"{metric['observed_members']}/{metric['expected_members']}",
                          window(metric), _coverage_total(metric["totals"]), adjacent(metric, _coverage_delta))
                         for point in report["checkpoints"] for metric in point["coverage_cohorts"]]))
    for point in report["checkpoints"]:
        for metric in point["coverage_cohorts"]:
            lines.extend(_unavailable(metric, f"{point['label']} / {metric['unit']}"))
    lines.extend(["", "Generic line, Go weighted statement, GCOV v2 reported physical source-line and JaCoCo group-qualified reported line cohorts remain separate. Incomplete cohorts "
                  "never publish an available-subset score.", "",
                  "## Independent JUnit checkpoint records", ""])
    lines.extend(_table(("Checkpoint", "Prior checkpoint", "State", "Observed / expected",
                         "Observation window (UTC)", "Reported test records", "Adjacent delta"),
                        [(label(point), point["previous_checkpoint"] or "None", _status(metric["status"]),
                          f"{metric['observed_members']}/{metric['expected_members']}", window(metric),
                          _junit_counts(metric["totals"]) if metric["totals"] is not None else "Withheld",
                          adjacent(metric, _junit_delta))
                         for point in report["checkpoints"] for metric in (point["test_cohort"],)]))
    for point in report["checkpoints"]:
        lines.extend(_unavailable(point["test_cohort"], f"{point['label']} / JUnit"))
    lines.extend(["", "Withheld JUnit totals are unavailable evidence, not zero test records. "
                  "These are report-record counts, not unique tests or timing-window outcomes.", "",
                  "## Explicit member selections", ""])

    def selection(row):
        observation = row["selected_observation"]
        requested = row["requested_run_id"] or "Not selected"
        if observation is None:
            return requested, "No saved observation"
        complete = "complete attested" if observation["complete"] else "unattested"
        return requested, (f"{observation['observed_at']}; reported CI: {observation['ci_state']}; "
                           f"{complete}")

    lines.extend(_table(("Checkpoint", "Project", "Requested run", "Saved observation", "Selection",
                         "Coverage evidence", "JUnit evidence"),
                        [(label(point), row["project"], *selection(row), _status(row["selection_status"]),
                          _status(row["metric_status"]["coverage"]), _status(row["metric_status"]["tests"]))
                         for point in report["checkpoints"] for row in point["members"]]))
    lines.extend(["## Evidence limitations", "",
                  *[f"- {_cell(limit)}" for limit in report["limits"]], "",
                  "Use default JSON for the full selected observations, commitments, states and recorded counts."])
    return "\n".join(lines)


def main(argv=None):
    parser = EvidenceArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path, help="explicit fixed cohort and ordered checkpoint run selections")
    parser.add_argument("--markdown", action="store_true",
                        help="render the same advisory checkpoint report as Markdown instead of JSON")
    args = parser.parse_args(argv)
    try:
        report = build_trend(*_manifest(args.manifest))
        rendered = render_markdown(report) if args.markdown else json.dumps(
            report, sort_keys=True, indent=2, ensure_ascii=True, allow_nan=False)
        return emit_stdout(rendered)
    except (ValueError, OSError, TypeError, KeyError, OverflowError, RecursionError):
        _fixed_error("coverwhy-portfolio-trend: invalid, incompatible or over-limit checkpoint selection")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
