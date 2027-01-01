"""Experimental offline reconciliation of caller-selected aggregate history exports.

No raw reports, databases, automatic discovery, upload, authentication or source
coverage union. Run labels and aggregate observations are caller assertions.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from typing import Any, Iterable, Optional

import coverwhy
import coverwhy_history as history
from coverwhy_evidence_io import EvidenceArgumentParser, _fixed_error, emit_stdout, read_selected_bytes

SCHEMA = "coverwhy-history-exchange-v1"
FAMILY_SCHEMA = "coverwhy-history-exchange-v2"
AUDIT_SCHEMA = "coverwhy-history-inventory-trend-v1"
MAX_EXPORTS = 16
MAX_EXPORT_BYTES = 8 * 1024 * 1024
MAX_TOTAL_BYTES = 16 * 1024 * 1024
MAX_JSON_MARKERS = 500_000
MAX_CLAIMS = 4_000
MAX_RUNS = history.MAX_ROWS
LIMITS = (
    "Caller-selected aggregate history exports only; no independent authorship, provenance or scope authentication.",
    "One explicitly named project, branch, scope and optional flag. Distinct flags/scopes are never combined.",
    "Identical normalized exports and observations are deduplicated; export counts are not distinct people or CI runs.",
    "A matching observed run may resolve an explicit missing claim; conflicting identities or observations are withheld, not OR-merged.",
    "Only adjacent known, uniquely ordered, compatible complete observations can yield aggregate deltas. Unknown unrecorded runs cannot be inferred.",
    "Input advisory deltas and free-text limits are not trusted or copied. No raw reports, database paths, credentials or source/test identities are retained.",
    "Opaque caller labels, commit hashes, dates and aggregate counts may remain private. Inspect before sharing; no CI gate or reference authentication.",
)


class ExchangeError(ValueError):
    """Fixed diagnostic; never exposes raw input paths or unexpected contents."""


def _need(condition: bool, message: str = "invalid aggregate history export") -> None:
    if not condition:
        raise ExchangeError(message)


def _object(value: Any) -> dict[str, Any]:
    _need(type(value) is dict)
    return value


def _label(value: Any) -> str:
    return history._label(value)


def _number(text: str) -> int:
    # History stores bounded integers, including negative display deltas.
    # Refuse arbitrary huge integers before conversion on Python 3.9.
    _need(len(text) <= 17, "invalid aggregate history number")
    return int(text)


def _no_number(_text: str) -> Any:
    raise ExchangeError("history export contains a non-integer JSON number")


def _json_input(data: bytes) -> dict[str, Any]:
    _need(type(data) is bytes and 0 < len(data) <= MAX_EXPORT_BYTES, "history export byte limit")
    try:
        text = data.decode("utf-8-sig")
        # Bound allocation from dense arrays/objects before JSON decoding.
        _need(sum(text.count(c) for c in ",{[") <= MAX_JSON_MARKERS, "history export structure limit")
        value = json.loads(text, object_pairs_hook=coverwhy._reject_duplicate_json_keys,
                           parse_int=_number, parse_float=_no_number, parse_constant=_no_number)
    except (ValueError, UnicodeError, RecursionError, OverflowError):
        raise ExchangeError("invalid or over-limit aggregate history JSON") from None
    return _object(value)


def _hash(value: Any) -> str:
    return hashlib.sha256(history._json(value).encode("ascii")).hexdigest()


def _when(value: Any) -> str:
    return history._time(value)


def _commit(value: Any) -> str:
    return history._sha(value)


def _series(project: str, branch: str, scope: str, flag: Optional[str]) -> dict[str, Any]:
    return {"project": _label(project), "branch": _label(branch), "scope": _label(scope),
            "flag": None if flag is None else _label(flag)}


def _shape(value: Any, fields: set[str]) -> dict[str, Any]:
    obj = _object(value)
    _need(set(obj) == fields)
    return obj


def _advisory(value: Any) -> None:
    # Exported derived deltas are deliberately ignored, not used as evidence.
    obj = _shape(value, {"coverage", "tests"})
    _need(all(type(item) is dict for item in obj.values()), "invalid history delta shape")


def _limits(value: Any) -> None:
    # Do not reproduce arbitrary caller-provided advisory text.
    _need(type(value) is list and len(value) <= 16
          and all(type(item) is str and len(item) <= 512 for item in value))


def _observation(raw: Any, series: dict[str, Any], *, trend: bool) -> dict[str, Any]:
    columns = history.FLAG_COLUMNS if series["flag"] is not None else history.COLUMNS
    expected = set(columns) | ({"deltas"} if trend else set())
    obj = _shape(raw, expected)
    _need(all(obj[k] == series[k] for k in ("project", "branch", "scope")),
          "history observation does not belong to the explicitly selected series")
    if series["flag"] is not None:
        _need(obj["flag"] == series["flag"], "named flag does not match the explicitly selected series")
    if trend:
        _advisory(obj["deltas"])
    _need(type(obj["complete"]) is bool and type(obj["reference"]) is bool)
    if series["flag"] is not None:
        _need(type(obj["omitted"]) is bool)

    cov = dict(_object(obj["coverage"]))
    tests = _object(obj["tests"])
    displayed = cov.pop("percentage_display", None)
    if cov.get("state") == "observed":
        _need(type(displayed) is str, "observed history coverage lacks its exact display value")
    else:
        _need("percentage_display" not in obj["coverage"], "unobserved history coverage has a display value")
    # Reconstruct the existing validated aggregate row; do not touch SQLite.
    # Cap and validate each canonical family with the same history decoder.
    row_values = {**obj, "run_id": _label(obj["run_id"]), "commit_sha": _commit(obj["commit_sha"]),
                  "observed_at": _when(obj["observed_at"]), "complete": int(obj["complete"]),
                  "reference": int(obj["reference"]), "coverage": history._json(cov),
                  "tests": history._json(tests)}
    if series["flag"] is not None:
        row_values["omitted"] = int(obj["omitted"])
    result = history._decode(tuple(row_values[k] for k in columns))
    _need(result["coverage"].get("percentage_display") == displayed,
          "history coverage display disagrees with exact aggregate counts")
    return result


@dataclass(frozen=True)
class _Claim:
    kind: str
    run_id: str
    commit: str
    when: str
    digest: Optional[str] = None
    observation: Optional[dict[str, Any]] = None

    def key(self) -> tuple[str, str, str, str, str]:
        return (self.run_id, self.commit, self.when, self.kind, self.digest or "")

    def summary(self) -> dict[str, Any]:
        return {"kind": self.kind, "commit_sha": self.commit, "observed_at": self.when,
                "evidence_sha256": self.digest}


def _claim_from_observation(row: dict[str, Any]) -> _Claim:
    return _Claim("observation", row["run_id"], row["commit_sha"], row["observed_at"], _hash(row), row)


def _metadata(raw: dict[str, Any]) -> tuple[str, str, str]:
    return _label(raw["run_id"]), _commit(raw["commit_sha"]), _when(raw["observed_at"])


def _validate_order(claims: list[_Claim]) -> None:
    keys = [(c.when, c.run_id) for c in claims]
    _need(keys == sorted(keys) and len({c.run_id for c in claims}) == len(claims),
          "history export has duplicate run identity or nonchronological order")


@dataclass(frozen=True)
class _Export:
    kind: str
    limited: bool
    claims: tuple[_Claim, ...]

    def identity(self) -> tuple[str, bool, tuple[tuple[str, str, str, str, str], ...]]:
        return self.kind, self.limited, tuple(sorted(claim.key() for claim in self.claims))


def _trend(obj: dict[str, Any], series: dict[str, Any]) -> _Export:
    _shape(obj, {"schema", "status", "rows", "truncated", "limits"})
    expected_schema = history.FLAG_SCHEMA if series["flag"] is not None else history.SCHEMA
    _need(obj["schema"] == expected_schema, "history trend schema does not match the selected flag series")
    _need(obj["status"] == "observations" and type(obj["truncated"]) is bool)
    _limits(obj["limits"])
    rows = obj["rows"]
    _need(type(rows) is list and len(rows) <= history.MAX_ROWS, "history trend row limit")
    claims = [_claim_from_observation(_observation(raw, series, trend=True)) for raw in rows]
    _validate_order(claims)
    # An empty trend doesn't carry a verifiable series label.
    return _Export("trend", obj["truncated"] or not rows, tuple(claims))


def _audit(obj: dict[str, Any], series: dict[str, Any]) -> _Export:
    _shape(obj, {"schema", "project", "branch", "scope", "flag", "since_inclusive", "through_inclusive",
                 "inventory_status", "rows", "unmatched_in_window", "limits"})
    _need(all(obj[k] == series[k] for k in series),
          "history inventory does not belong to the explicitly selected series")
    _limits(obj["limits"])
    start, end = _when(obj["since_inclusive"]), _when(obj["through_inclusive"])
    rows, unmatched = obj["rows"], obj["unmatched_in_window"]
    _need(start <= end and type(rows) is list and len(rows) <= history.MAX_ROWS
          and type(unmatched) is list and len(unmatched) <= history.MAX_ROWS)
    status = obj["inventory_status"]
    _need(status in ("matched", "discrepancies", "window_over_limit"))
    if status == "window_over_limit":
        _need(not rows and not unmatched, "over-limit inventory cannot contain partial observations")
        return _Export("audit", True, ())
    _need(bool(rows), "history inventory lacks expected runs")
    claims: list[_Claim] = []
    expected: dict[str, tuple[str, str, str]] = {}
    previous: Optional[str] = None
    for raw in rows:
        row = _shape(raw, {"run_id", "commit_sha", "observed_at", "identity_status", "observation",
                           "prior_expected_run_id", "deltas"})
        _advisory(row["deltas"])
        run, commit, when = _metadata(row)
        kind = row["identity_status"]
        _need(kind in ("matched", "missing", "mismatch") and start <= when <= end
              and row["prior_expected_run_id"] == previous and run not in expected,
              "invalid or repeated expected run in history inventory")
        previous = run
        expected[run] = (commit, when, kind)
        if kind == "matched":
            observation = _observation(row["observation"], series, trend=False)
            claim = _claim_from_observation(observation)
            _need((claim.run_id, claim.commit, claim.when) == (run, commit, when),
                  "matched inventory row disagrees with its observation")
        else:
            _need(row["observation"] is None, "unmatched inventory row cannot supply observation")
            claim = _Claim(kind, run, commit, when)
        claims.append(claim)
    _validate_order(claims)
    _need(claims[0].when == start and claims[-1].when == end,
          "inventory bounds disagree with its expected run identities")
    actual: list[_Claim] = []
    for raw in unmatched:
        row = _shape(raw, {"run_id", "commit_sha", "observed_at"})
        run, commit, when = _metadata(row)
        _need(start <= when <= end)
        if run in expected:
            want_commit, want_when, kind = expected[run]
            _need(kind == "mismatch" and (want_commit, want_when) != (commit, when),
                  "unmatched inventory identity contradicts expected row status")
        actual.append(_Claim("unlisted", run, commit, when))
    _validate_order(actual)
    matched = not actual and all(kind == "matched" for _, _, kind in expected.values())
    _need((status == "matched") == matched, "inventory status contradicts its rows")
    return _Export("audit", not matched, tuple([*claims, *actual]))


def _parse(data: bytes, series: dict[str, Any]) -> _Export:
    obj = _json_input(data)
    schema = obj.get("schema")
    if schema in (history.SCHEMA, history.FLAG_SCHEMA):
        return _trend(obj, series)
    if schema == AUDIT_SCHEMA:
        return _audit(obj, series)
    raise ExchangeError("unsupported aggregate history export schema")


def _run_state(claims: list[_Claim]) -> tuple[str, str, Optional[dict[str, Any]], Optional[str]]:
    if len({(c.commit, c.when) for c in claims}) != 1:
        return "inconclusive", "conflicting_run_identity", None, None
    if any(c.kind == "mismatch" for c in claims):
        return "inconclusive", "inventory_identity_mismatch", None, None
    observed = [c for c in claims if c.kind == "observation"]
    if len(observed) > 1:
        return "inconclusive", "conflicting_aggregate_observations", None, None
    if not observed:
        if all(c.kind == "missing" for c in claims):
            return "missing", "expected_run_not_recorded", None, None
        return "inconclusive", "unlisted_run_without_observation", None, None
    selected = observed[0]
    row = selected.observation
    assert row is not None
    states = {row[family]["state"] for family in ("coverage", "tests")}
    if states == {"not_collected"}:
        return "missing", "recorded_no_reports", row, selected.digest
    if not row["complete"] or "incomplete" in states:
        return "inconclusive", "incomplete_or_unattested_observation", row, selected.digest
    reason = ("observed_export_reconciles_gap" if any(c.kind == "missing" for c in claims) else
              "observed_export_supplies_unlisted_run" if any(c.kind == "unlisted" for c in claims) else
              "observed_aggregate")
    return "observed", reason, row, selected.digest


def _timeline(groups: dict[str, dict[tuple[str, str, str, str, str], tuple[_Claim, int]]],
              *, independent_families: bool = False) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    time_sets: dict[str, set[str]] = {}
    for run, entries in groups.items():
        pairs = [entries[key] for key in sorted(entries)]
        claims = [c for c, _ in pairs]
        identities = {(c.commit, c.when) for c in claims}
        times = {c.when for c in claims}
        time_sets[run] = times
        commit, when = next(iter(identities)) if len(identities) == 1 else (None, None)
        state, run_reason, selected, digest = _run_state(claims)
        rows.append({"run_id": run, "commit_sha": commit, "observed_at": when, "order_time": min(times),
                     "state": state, "reason": run_reason, "observation": selected, "evidence_sha256": digest,
                     "claims": [{**c.summary(), "export_count": count} for c, count in pairs]})
    rows.sort(key=lambda row: (row["order_time"], row["run_id"]))
    ambiguous_order = any(len(times) > 1 for times in time_sets.values())
    time_counts = Counter(when for times in time_sets.values() for when in times)
    previous: Optional[dict[str, Any]] = None
    for row in rows:
        reason: Optional[str]
        if previous is None:
            reason = "no_prior_in_timeline"
        elif ambiguous_order:
            # A conflicting run with multiple possible dates could occur
            # between any pair. Do not use one claimed time as actual order.
            reason = "conflicting_run_order"
        elif time_counts[row["order_time"]] > 1 or time_counts[previous["order_time"]] > 1:
            reason = "ambiguous_time"
        elif row["state"] != "observed" or previous["state"] != "observed":
            # v1 intentionally withholds both families for an inconclusive
            # row. In the explicit v2 output, a unique retained observation
            # with complete attestation can still carry one valid family.
            # Preserve overall row state and leave missing/conflicting or
            # unattested observations blocked; let _delta independently
            # check each family's state and coverage format.
            retained = (previous, row)
            if independent_families and all(
                item["state"] != "missing" and item["observation"] is not None
                and item["observation"]["complete"] for item in retained
            ):
                reason = None
            else:
                reason = "missing_or_inconclusive_run"
        else:
            reason = None
        if reason is not None:
            row["deltas"] = {f: {"status": reason} for f in ("coverage", "tests")}
        else:
            assert previous is not None
            row["deltas"] = {f: history._delta(previous["observation"], row["observation"], f)
                             for f in ("coverage", "tests")}
        previous = row
    return rows


def merge_exports(exports: Iterable[bytes], *, project: str, branch: str, scope: str,
                  flag: Optional[str] = None,
                  independent_families: bool = False) -> dict[str, Any]:
    """Reconcile only explicitly selected aggregate exports for one series."""
    series = _series(project, branch, scope, flag)
    seen: dict[str, tuple[tuple, tuple[_Claim, ...]]] = {}
    groups: dict[str, dict[tuple[str, str, str, str, str], tuple[_Claim, int]]] = {}
    total_bytes = total_claims = limited = count = 0
    for count, data in enumerate(exports, 1):
        _need(count <= MAX_EXPORTS, "too many history export inputs")
        _need(type(data) is bytes)
        total_bytes += len(data)
        _need(total_bytes <= MAX_TOTAL_BYTES, "combined history export byte limit")
        exported = _parse(data, series)
        total_claims += len(exported.claims)
        _need(total_claims <= MAX_CLAIMS, "combined history claim limit")
        identity = exported.identity()
        source_digest = _hash(identity)
        canonical_claims = tuple(sorted(exported.claims, key=_Claim.key))
        if source_digest in seen:
            _need(seen[source_digest] == (identity, canonical_claims), "conflicting history export digest")
            continue
        seen[source_digest] = (identity, canonical_claims)
        limited += int(exported.limited)
        for claim in exported.claims:
            bucket = groups.setdefault(claim.run_id, {})
            _need(len(groups) <= MAX_RUNS, "merged history run limit; split the time window")
            key = claim.key()
            old = bucket.get(key)
            if old is not None:
                _need(old[0].observation == claim.observation, "conflicting history evidence digest")
                bucket[key] = (old[0], old[1]+1)
            else:
                bucket[key] = (claim, 1)
    _need(count > 0, "provide at least one explicit history export")
    rows = _timeline(groups, independent_families=independent_families)
    limits = list(LIMITS)
    if independent_families:
        limits.append("V2 computes compatible deltas separately for each observed metric family "
                      "when both selected observations are uniquely ordered and complete-attested; "
                      "overall incomplete rows remain inconclusive. No gap or conflicting identity is bridged.")
    return {"schema": FAMILY_SCHEMA if independent_families else SCHEMA, "series": series,
            "distinct_exports": len(seen), "limited_exports": limited,
            "inventory_truncated_or_inconclusive": bool(limited),
            "runs": rows, "limits": limits}


def _selected(paths: list[Path]) -> Iterable[bytes]:
    _need(1 <= len(paths) <= MAX_EXPORTS, "provide 1–16 explicit history exports")
    remaining = MAX_TOTAL_BYTES
    for path in paths:
        _need(remaining > 0, "combined history export byte limit")
        data = read_selected_bytes(path, min(MAX_EXPORT_BYTES, remaining))
        remaining -= len(data)
        yield data


def main(argv: Optional[list[str]] = None) -> int:
    parser = EvidenceArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, help="opaque project label recorded in exports")
    parser.add_argument("--branch", required=True)
    parser.add_argument("--scope", required=True, help="same collection/settings/suite identity")
    parser.add_argument("--flag", help="one optional named flag; never combine different flags")
    parser.add_argument("--family-deltas", action="store_true",
                        help="opt in to v2 output retaining independently observed metric-family deltas")
    parser.add_argument("exports", nargs="+", type=Path, help="explicit local trend or audit-trend JSON exports")
    args = parser.parse_args(argv)
    try:
        result = merge_exports(_selected(args.exports), project=args.project, branch=args.branch,
                               scope=args.scope, flag=args.flag,
                               independent_families=args.family_deltas)
        output = json.dumps(result, sort_keys=True, indent=2, ensure_ascii=True, allow_nan=False)
        return emit_stdout(output)
    except (ExchangeError, history.HistoryError, ValueError, OSError, OverflowError, RecursionError, TypeError, KeyError):
        # Keep private filenames, invalid values, raw JSON and parser messages
        # out of diagnostics (including unexpected arbitrary fields).
        _fixed_error("coverwhy-history-exchange: invalid, incompatible or over-limit aggregate history export")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
