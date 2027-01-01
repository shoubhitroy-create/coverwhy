"""Preview one pull-request check locally; never contact a forge or modify a file."""
from __future__ import annotations

import argparse
from collections import Counter
from fractions import Fraction
import hashlib
import json
import re
import sys
from typing import Any, Optional

from coverwhy import parse_threshold
from coverwhy_evidence_io import EvidenceArgumentParser, emit_stdout, read_selected_bytes

MAX_REPORT = 4 * 1024 * 1024
MAX_GATES = 4096
ERROR = "Unable to bind a consistent strict policy result to the requested head. No check preview emitted."
STATUSES = ("pass", "fail", "inconclusive", "not_applicable")
METRIC_ROWS = {
    ("branches", "project"): "branch_project", ("branches", "patch"): "branch_patch",
    ("functions", "project"): "function_project", ("functions", "patch"): "function_patch",
}
RULES = ({("project", "min"), ("project", "max_drop_pp"), ("patch", "min"), ("indirect", "max_lost_lines")}
         | {(kind, "min") for kind in METRIC_ROWS.values()})
MAX_RENDERED_OUTPUT = 4096


def _need(ok: bool) -> None:
    if not ok:
        raise ValueError(ERROR)


def _pairs(items: list) -> dict:
    result: dict = {}
    for key, value in items:
        _need(key not in result)
        result[key] = value
    return result


def _invalid(_: str) -> Any:
    raise ValueError(ERROR)


def _exit(raw: str) -> int:
    _need(bool(re.fullmatch(r"0|[1-9][0-9]{0,2}", raw)) and int(raw) <= 255)
    return int(raw)


class _Once(argparse.Action):
    """Conflicting producer metadata is a syntax error, not last-value-wins."""
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest) is not None:
            parser.error("duplicate metadata")
        setattr(namespace, self.dest, values)


def _minimum(scope: dict, kind: str, item: dict) -> None:
    # A determinate minimum must agree with the producer's exact aggregate
    # counts, not just the rounded two-place display or the claimed status.
    row = scope if kind == "project" else scope.get("patch")
    if type(row) is not dict or row.get("status") != "observed":
        raise ValueError(ERROR)
    covered, measured = row.get("covered"), row.get("measured")
    if type(covered) is not int or type(measured) is not int or not 0 <= covered <= measured or measured <= 0:
        raise ValueError(ERROR)
    hundredths = covered * 10000 // measured
    display = f"{hundredths // 100}.{hundredths % 100:02d}"
    _need(row.get("percent") == display == item["actual"])
    limit = parse_threshold(item["threshold"], name="min", maximum=Fraction(100))
    _need((covered * 100 >= limit * measured) == (item["status"] == "pass"))



def _maximum_drop(row: dict, item: dict) -> None:
    """Reject impossible drop receipts, without inferring exact baseline counts.

    The current percentage is exact, but the baseline display has only two
    floor-rounded places and the drop display has three. A claimed gate must
    be possible in the *intersection* of those intervals, not merely possible
    in either interval separately. A 100.00% baseline is a singleton.
    """
    limit = parse_threshold(item["threshold"], name="max_drop_pp")
    status, actual = item["status"], item["actual"]
    _need("baseline" in item)
    before = item["baseline"]
    if before is not None:
        _need(type(before) is str and bool(re.fullmatch(r"[0-9]{1,3}\.[0-9]{2}", before)))
        baseline = Fraction(before)
        _need(0 <= baseline <= 100)
    if status not in ("pass", "fail"):
        _need(actual is None and (status != "not_applicable" or before is None))
        return
    _need(before is not None and type(actual) is str and bool(re.fullmatch(r"-?[0-9]{1,3}\.[0-9]{3}", actual)))
    _need(type(row) is dict and row.get("status") == "observed")
    covered, measured = row.get("covered"), row.get("measured")
    if type(covered) is not int or type(measured) is not int or not 0 <= covered <= measured or measured <= 0:
        raise ValueError(ERROR)
    current = Fraction(covered * 100, measured)
    hundredths = covered * 10000 // measured
    _need(row.get("percent") == f"{hundredths // 100}.{hundredths % 100:02d}")
    drop = Fraction(actual)
    earliest = baseline - current
    displayed_upper = drop + Fraction(1, 1000)
    if baseline == 100:
        _need(drop <= earliest < displayed_upper)
        _need((earliest <= limit) == (status == "pass"))
        return
    lower = max(drop, earliest)
    upper = min(displayed_upper, earliest + Fraction(1, 100))
    _need(lower < upper)
    _need(lower <= limit if status == "pass" else upper > limit)


def _no_patch(scope: dict, item: dict) -> None:
    """A waived patch minimum must describe a real empty measured patch."""
    row = scope.get("patch")
    if type(row) is not dict or row.get("status") != "not_applicable":
        raise ValueError(ERROR)
    _need(all(type(row.get(key)) is int and row[key] == 0
              for key in ("measured", "covered", "uncovered", "partial"))
          and type(row.get("unmeasured")) is int and row["unmeasured"] >= 0
          and "percent" in row and row["percent"] is None and item["actual"] is None)
    parse_threshold(item["threshold"], name="min", maximum=Fraction(100))


def _lost_line_gate(report: dict, item: dict) -> None:
    """A determinate lost-line count must match the disclosed loss inventory."""
    _need(item["scope"] == "total" and item["status"] != "not_applicable")
    threshold = item["threshold"]
    _need(bool(re.fullmatch(r"0|[1-9][0-9]*", threshold)))
    if item["status"] == "inconclusive":
        _need(item["actual"] is None)
        return
    indirect = report.get("indirect")
    if type(indirect) is not dict or type(indirect.get("lost")) is not dict:
        raise ValueError(ERROR)
    lost = indirect["lost"]
    for lines in lost.values():
        _need(type(lines) is list and all(type(n) is int and n > 0 for n in lines)
              and len(set(lines)) == len(lines))
    count = sum(map(len, lost.values()))
    _need(item["actual"] == str(count))
    # Comparing length and then lexical order avoids converting an attacker-
    # controlled multi-megabyte integer into an arbitrary-precision number.
    actual = str(count)
    passes = (len(actual), actual) <= (len(threshold), threshold)
    _need(passes == (item["status"] == "pass"))


def _metric_rows(scopes: dict) -> dict:
    """Bind opt-in metric check identities to their distinct scope rows."""
    rows = {}
    for scope_name, scope in scopes.items():
        if type(scope) is not dict or "metrics" not in scope:
            continue
        metrics = scope["metrics"]
        _need(type(metrics) is dict and bool(metrics))
        for metric, modes in metrics.items():
            _need(type(modes) is dict and bool(modes))
            for mode, row in modes.items():
                key = (metric, mode)
                _need(key in METRIC_ROWS)
                rows[(scope_name, METRIC_ROWS[key], "min")] = row
                _need(len(rows) <= MAX_GATES)
    return rows


def _metric_minimum(row: Any, item: dict) -> None:
    # The policy reports distinct per-metric project/patch rows. Never use
    # the line denominator, or a declared status without the matching row.
    status = item["status"]
    _need(type(row) is dict and row.get("status") == status)
    covered, measured = row.get("covered"), row.get("measured")
    _need(type(covered) is int and type(measured) is int and 0 <= covered <= measured)
    limit = parse_threshold(item["threshold"], name="min", maximum=Fraction(100))
    if status in ("pass", "fail"):
        _need(measured > 0)
        hundredths = covered * 10000 // measured
        display = f"{hundredths // 100}.{hundredths % 100:02d}"
        _need(row.get("percent") == display == item["actual"])
        _need((covered * 100 >= limit * measured) == (status == "pass"))
    else:
        _need("percent" in row and row["percent"] is None and item["actual"] is None)
        if status == "not_applicable":
            _need(measured == 0)


def _counts(data: bytes, expected_digest: str, head: str, policy_exit: int) -> tuple:
    _need(bool(re.fullmatch(r"[0-9a-f]{64}", expected_digest)) and
          hashlib.sha256(data).hexdigest() == expected_digest)
    report = json.loads(data.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_invalid)
    _need(type(report) is dict and report.get("tool") == "coverwhy-check" and
          type(report.get("schema_version")) is int and report["schema_version"] == 1 and
          report.get("commit") == head and type(report.get("version")) is str and bool(report["version"]))
    scopes, flags = report.get("scopes"), report.get("flags")
    _need(type(scopes) is dict and "total" in scopes and type(flags) is dict and bool(flags))
    checks, problems, gates = report.get("checks"), report.get("problems"), report.get("gates_configured")
    _need(type(checks) is list and type(problems) is list and type(gates) is int
          and len(checks) == gates <= MAX_GATES)
    metric_rows = _metric_rows(scopes)
    seen: set = set()
    counts: Counter = Counter()
    for item in checks:
        _need(type(item) is dict)
        key = (item.get("scope"), item.get("kind"), item.get("rule"))
        _need(all(type(field) is str for field in key) and key[1:] in RULES and key[0] in scopes and key not in seen)
        status = item.get("status")
        _need(status in STATUSES and "actual" in item and type(item.get("threshold")) is str)
        if key[1] in METRIC_ROWS.values():
            _need(key in metric_rows)
            _metric_minimum(metric_rows.pop(key), item)
        else:
            scope = scopes[key[0]]
            _need(type(scope) is dict)
            if key[2] == "max_drop_pp":
                _maximum_drop(scope, item)
            elif key[2] == "max_lost_lines":
                _lost_line_gate(report, item)
            elif status == "not_applicable":
                _need(key[1] == "patch")
                _no_patch(scope, item)
            elif status in ("pass", "fail"):
                _need(type(item["actual"]) is str and bool(item["actual"]))
                _minimum(scope, key[1], item)
        seen.add(key)
        counts[status] += 1
    # An unlisted metric row is not a waiver for that declared gate.
    _need(not metric_rows)
    _need(all(type(p) is dict and type(p.get("reason")) is str and bool(p["reason"]) for p in problems))
    verdict = "fail" if counts["fail"] else "inconclusive" if problems or counts["inconclusive"] else "pass"
    _need(report.get("verdict") == verdict and type(report.get("exit_code")) is int and
          policy_exit == report["exit_code"] == int(verdict != "pass"))
    return verdict, {s: counts[s] for s in STATUSES}, len(problems)


_REASONS = {
    "passed": "Native tests and applicable policy gates passed.",
    "native_failed": "The native test exit code takes precedence over the policy result.",
    "failed_policy": "At least one configured coverage gate failed.",
    "inconclusive": "Available evidence cannot establish a passing policy.",
    "no_applicable_gate": "No applicable gate passed; an evidence-only run is not a green check.",
    "policy_execution_error": "The policy process did not produce a usable result.",
}


def _summary(plan: dict) -> str:
    # Project only the already-validated plan's fixed enums and bounded counts.
    # No report text, source paths, gate labels, thresholds or issue markup.
    lines = [
        f"## CoverWhy check: {plan['conclusion']}",
        "",
        f"Head: `{plan['head_sha']}`",
        f"Outcome: `{plan['reason']}`. {_REASONS[plan['reason']]}",
        "",
        f"- Native test exit code: {plan['native_exit']}",
        f"- Policy process exit code: {plan['policy_exit']}",
        f"- Policy result: `{plan['policy_result']}`",
    ]
    counts = plan["gates"]
    if counts is None:
        lines += ["", "Gate counts and problem count: unavailable."]
    else:
        lines += ["", "| Gate status | Count |", "| --- | ---: |"]
        for status, label in (("pass", "Passed"), ("fail", "Failed"), ("inconclusive", "Inconclusive"),
                              ("not_applicable", "Not applicable")):
            lines.append(f"| {label} | {counts[status]} |")
        lines += ["", f"Reported policy problems: {plan['problem_count']}"]
    return "\n".join(lines)


def _github_check_run(plan: dict) -> dict:
    # A create-request body, not a published run or an authenticated receipt.
    return {"name": plan["name"], "head_sha": plan["head_sha"], "status": "completed",
            "conclusion": plan["conclusion"],
            "output": {"title": f"CoverWhy check: {plan['conclusion']}", "summary": _summary(plan)}}


def main(argv: Optional[list[str]] = None) -> int:
    parser = EvidenceArgumentParser(description=__doc__)
    parser.add_argument("--head", required=True, action=_Once, help="trusted expected PR head (full lowercase Git object ID)")
    parser.add_argument("--native-exit", required=True, type=_exit, action=_Once, help="actual native test process exit code")
    parser.add_argument("--policy-exit", required=True, type=_exit, action=_Once, help="actual non-advisory coverwhy-check exit code")
    parser.add_argument("--report", action=_Once, help="explicit, private JSON output of that policy run")
    parser.add_argument("--report-sha256", action=_Once, help="digest captured by the trusted producer at the same time")
    parser.add_argument("--format", choices=("plan", "github-check-run", "summary"), action=_Once,
                        help="offline output: default plan JSON, GitHub Checks create-body JSON, or Markdown summary")
    args = parser.parse_args(argv)
    native, policy = args.native_exit, args.policy_exit
    try:
        _need(bool(re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", args.head)))
        counts = None
        problems = None
        if policy > 1:
            # A crashed/interrupted process cannot supply a trustworthy report.
            verdict, result = "unavailable", "policy_execution_error"
        else:
            _need(args.report is not None and args.report_sha256 is not None)
            verdict, counts, problems = _counts(read_selected_bytes(args.report, MAX_REPORT),
                                               args.report_sha256, args.head, policy)
            result = ("failed_policy" if verdict == "fail" else "inconclusive" if verdict == "inconclusive"
                      else "no_applicable_gate" if counts["pass"] == 0 else "passed")
        reason = "native_failed" if native else result
        exit_code = native or policy or int(result != "passed")
        plan = {
            "schema_version": 1, "kind": "coverwhy-pr-check-preview", "head_sha": args.head,
            "name": "CoverWhy / native tests and coverage policy", "conclusion": "failure" if exit_code else "success",
            "reason": reason, "native_exit": native, "policy_exit": policy, "policy_verdict": verdict,
            "policy_result": result, "gates": counts, "problem_count": problems, "exit_code": exit_code,
        }
        if args.format == "github-check-run":
            output_error = emit_stdout(json.dumps(_github_check_run(plan), sort_keys=True),
                                       limit_bytes=MAX_RENDERED_OUTPUT)
        elif args.format == "summary":
            output_error = emit_stdout(_summary(plan), limit_bytes=MAX_RENDERED_OUTPUT)
        else:
            output_error = emit_stdout(json.dumps(plan, sort_keys=True))
        return native or output_error or exit_code
    except (ValueError, KeyError, TypeError, OSError, RecursionError, OverflowError):
        print(ERROR, file=sys.stderr)
        return native or 2


if __name__ == "__main__":
    raise SystemExit(main())
