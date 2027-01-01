"""Offline portfolio endpoint counts for explicitly selected local histories.

One caller-declared project per member; no repository discovery, source coverage
union, hosted collaboration, or inference of synchronized CI snapshots.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any, Iterable, Optional

import coverwhy_history as history
import coverwhy_history_exchange as exchange
import testhealth
from coverwhy_evidence_io import EvidenceArgumentParser, _fixed_error, emit_stdout, read_selected_bytes

SCHEMA = "coverwhy-portfolio-endpoints-v1"
INPUT_SCHEMA = "coverwhy-history-endpoint-comparison-v1"
MAX_MEMBERS = 16
MAX_INPUT_BYTES = 1024 * 1024
MAX_TOTAL_BYTES = 8 * 1024 * 1024
UNITS = {"go": "statements", "lcov": "lines", "cobertura": "lines", "coverage-py": "lines",
         "gcov-json": "gcov-source-lines", "jacoco-grouped": "jacoco-group-lines"}
COVERAGE_UNITS = ("lines", "statements", "gcov-source-lines", "jacoco-group-lines")
LIMITS = (
    "Caller-selected project labels, branches, scopes, flags and endpoints are not authenticated repository identities. One label per actual distinct repository is required.",
    "Each unit's base and head must cover exactly the same explicitly selected repository cohort. Unavailable or incompatible members withhold the whole unit aggregate.",
    "Coverage uses summed observed counts, not the mean of percentages or a source-line union. Generic lines, Go weighted statements, GCOV v2 reported physical source lines, and JaCoCo group-qualified reported lines remain separate; collector scopes must be comparable within each member.",
    "Endpoint observation windows must not overlap for a portfolio delta. Even disjoint windows are not synchronized CI or a continuous history.",
    "Complete attestations, tests and CI states are caller/producer evidence, not independently verified execution. Test totals count report records, not unique tests or users.",
    "No hosted service, account, source/test identities, raw reports, input paths or deployment. Project labels and aggregate metadata may remain private.",
)


class PortfolioError(ValueError):
    """Fixed portfolio contract error."""


def _need(ok: bool, message: str = "invalid portfolio member") -> None:
    if not ok:
        raise PortfolioError(message)


def _unit_scope(unit: str, ctx: dict[str, Any]) -> None:
    if unit == "jacoco-group-lines":
        _need(ctx["flag"] is None and history._GROUPED_SCOPE.fullmatch(ctx["scope"]) is not None,
              "grouped JaCoCo portfolio requires the derived whole-report mapping/member scope")


@dataclass(frozen=True)
class Member:
    project: str
    branch: str
    scope: str
    flag: Optional[str]
    unit: str
    base_id: str
    head_id: str

    def context(self) -> dict[str, Any]:
        ctx = exchange._series(self.project, self.branch, self.scope, self.flag)
        _unit_scope(self.unit, ctx)
        return ctx


def _observation(raw: Any, member: Member, run: str) -> Optional[dict[str, Any]]:
    if raw is None:
        return None
    observation = exchange._observation(raw, member.context(), trend=False)
    _need(observation["run_id"] == run, "selected endpoint ID mismatch")
    return observation


def _member(member: Member, data: bytes) -> dict[str, Any]:
    ctx = member.context()
    base_id, head_id = history._label(member.base_id), history._label(member.head_id)
    _need(base_id != head_id and member.unit in COVERAGE_UNITS,
          "select two distinct run IDs and explicit coverage unit")
    _need(type(data) is bytes and 0 < len(data) <= MAX_INPUT_BYTES, "portfolio member byte limit")
    doc = exchange._shape(exchange._json_input(data), {
        "schema", "project", "branch", "scope", "flag", "base_run_id", "head_run_id",
        "base_observation", "head_observation", "intervening_record_count", "limits", "status", "deltas"})
    _need(doc["schema"] == INPUT_SCHEMA and all(doc[k] == v for k, v in ctx.items())
          and doc["base_run_id"] == base_id and doc["head_run_id"] == head_id,
          "endpoint export differs from explicit selection")
    exchange._limits(doc["limits"])
    exchange._advisory(doc["deltas"])
    base = _observation(doc["base_observation"], member, base_id)
    head = _observation(doc["head_observation"], member, head_id)
    if base is None or head is None:
        reason = "missing_endpoint"
    elif base["observed_at"] == head["observed_at"]:
        reason = "ambiguous_time"
    elif base["observed_at"] > head["observed_at"]:
        reason = "reverse_time_order"
    else:
        reason = None
    _need(doc["status"] == (reason or "selected_endpoints"), "endpoint status disagrees with selected observations")
    intermediate = doc["intervening_record_count"]
    _need((intermediate is None if reason else type(intermediate) is int and intermediate >= 0),
          "endpoint count metadata mismatch")
    # Input deltas and intervening-row count are not authoritative evidence;
    # recompute the endpoint delta from the saved aggregate observations.
    deltas = ({f: {"status": reason} for f in ("coverage", "tests")} if reason else
              {f: history._delta(base, head, f) for f in ("coverage", "tests")})
    if not reason and any(obs["coverage"]["state"] != "not_collected"
                          and UNITS.get(obs["coverage"]["format"]) != member.unit for obs in (base, head)):
        deltas["coverage"] = {"status": "declared_coverage_unit_mismatch"}
    return {**ctx, "unit": member.unit, "base_run_id": base_id, "head_run_id": head_id,
            "base_observation": base, "head_observation": head,
            "selection_status": reason or "selected_endpoints", "deltas": deltas}


def _windows(rows: list[dict[str, Any]]) -> Optional[dict[str, dict[str, str]]]:
    if any(row[f"{side}_observation"] is None for row in rows for side in ("base", "head")):
        return None
    return {side: {"earliest": min(row[f"{side}_observation"]["observed_at"] for row in rows),
                   "latest": max(row[f"{side}_observation"]["observed_at"] for row in rows)}
            for side in ("base", "head")}


def _cohort(rows: list[dict[str, Any]], family: str) -> dict[str, Any]:
    unavailable = [{"project": row["project"], "status": row["deltas"][family]["status"]}
                   for row in rows if row["deltas"][family]["status"] != "observed_delta"]
    windows = _windows(rows)
    if unavailable:
        status = "incomplete_cohort"
    elif windows is None or windows["base"]["latest"] >= windows["head"]["earliest"]:
        status = "overlapping_endpoint_windows"
    else:
        status = "observed_delta"
    return {"status": status, "expected_members": len(rows),
            "comparable_members": len(rows) - len(unavailable), "unavailable_members": unavailable,
            "endpoint_windows": windows, "base": None, "head": None, "delta": None}


def _coverage_totals(rows: list[dict[str, Any]], side: str) -> dict[str, Any]:
    covered = sum(row[f"{side}_observation"]["coverage"]["covered"] for row in rows)
    measured = sum(row[f"{side}_observation"]["coverage"]["measured"] for row in rows)
    return {"covered": covered, "measured": measured,
            "percentage_display": history._percentage(covered, measured)}


def _coverage_cohort(rows: list[dict[str, Any]], unit: str) -> dict[str, Any]:
    result = {**_cohort(rows, "coverage"), "unit": unit}
    if result["status"] != "observed_delta":
        return result
    old, new = (_coverage_totals(rows, side) for side in ("base", "head"))
    # Subtract exact weighted fractions and round once to six decimal
    # percentage points, with half ties rounded to even.
    numerator = new["covered"] * old["measured"] - old["covered"] * new["measured"]
    denominator = old["measured"] * new["measured"]
    quotient, remainder = divmod(abs(numerator) * 100_000_000, denominator)
    if 2 * remainder > denominator or (2 * remainder == denominator and quotient % 2):
        quotient += 1
    sign = "-" if numerator < 0 and quotient else ""
    delta = {"status": "observed_delta",
             "covered": new["covered"] - old["covered"],
             "measured": new["measured"] - old["measured"],
             "percentage_points_display": f"{sign}{quotient//1_000_000}.{quotient%1_000_000:06d}",
             "denominator_shrank": new["measured"] < old["measured"],
             "coverage_fraction_direction": ("up" if numerator > 0 else "down" if numerator < 0 else "unchanged")}
    result.update(base=old, head=new, delta=delta)
    return result


def _test_cohort(rows: list[dict[str, Any]]) -> dict[str, Any]:
    result = {**_cohort(rows, "tests"), "unit": "reported_test_records"}
    if result["status"] != "observed_delta":
        return result
    metrics = ("records", *testhealth.STATUSES)
    old, new = ({metric: sum(row[f"{side}_observation"]["tests"][metric] for row in rows)
                 for metric in metrics} for side in ("base", "head"))
    result.update(base=old, head=new, delta={"status": "observed_delta",
                                           **{metric: new[metric] - old[metric] for metric in metrics}})
    return result


def compare_portfolio(inputs: Iterable[tuple[Member, bytes]]) -> dict[str, Any]:
    """Validate explicit endpoint pairs and compute complete fixed cohorts."""
    rows: list[dict[str, Any]] = []
    projects: set[str] = set()
    total = 0
    for member, data in inputs:
        _need(len(rows) < MAX_MEMBERS, "portfolio member count limit")
        _need(type(data) is bytes, "invalid endpoint input")
        total += len(data)
        _need(total <= MAX_TOTAL_BYTES, "combined portfolio input byte limit")
        row = _member(member, data)
        _need(row["project"] not in projects, "select exactly one series per project")
        projects.add(row["project"])
        rows.append(row)
    _need(len(rows) >= 2, "select at least two distinct project labels")
    rows.sort(key=lambda row: row["project"])
    cohorts = [_coverage_cohort([row for row in rows if row["unit"] == unit], unit)
               for unit in COVERAGE_UNITS if any(row["unit"] == unit for row in rows)]
    return {"schema": SCHEMA, "member_count": len(rows), "members": rows,
            "coverage_cohorts": cohorts, "test_cohort": _test_cohort(rows), "limits": list(LIMITS)}


def _selected(entries):
    _need(2 <= len(entries) <= MAX_MEMBERS, "select 2–16 explicit members")
    remaining = MAX_TOTAL_BYTES
    for p, b, s, f, unit, base, head, file in entries:
        _need(remaining > 0, "combined portfolio input byte limit")
        data = read_selected_bytes(Path(file), min(MAX_INPUT_BYTES, remaining))
        remaining -= len(data)
        yield Member(p, b, s, None if f == "-" else f, unit, base, head), data


def main(argv=None) -> int:
    parser = EvidenceArgumentParser(description=__doc__)
    parser.add_argument("--member", action="append", nargs=8, required=True,
                        metavar=("PROJECT", "BRANCH", "SCOPE", "FLAG", "UNIT", "BASE_RUN", "HEAD_RUN", "FILE"),
                        help="one selected endpoint comparison per project; use - for unflagged history")
    args = parser.parse_args(argv)
    try:
        result = compare_portfolio(_selected(args.member))
        return emit_stdout(json.dumps(result, sort_keys=True, indent=2, ensure_ascii=True, allow_nan=False))
    except (PortfolioError, exchange.ExchangeError, history.HistoryError,
            ValueError, OSError, OverflowError, RecursionError, TypeError, KeyError):
        _fixed_error("coverwhy-portfolio-analytics: invalid, incompatible or over-limit portfolio selection")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
