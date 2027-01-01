"""Aggregate evidence contract v1 for the experimental local CoverWhy service.

Builds and validates one small JSON object per CI run. It holds aggregate
counts, identities and digests only: no paths, test names or report text.
Identity, time, native outcome and shard counts are caller assertions. Scope
counts, policy and tests are read from ``coverwhy-check --json`` output and
JUnit XML. Digests show equality of bytes; they never authenticate a run.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime
from fractions import Fraction
import hashlib
import json
import re
from typing import Any, Iterable, NoReturn, Optional
from xml.parsers import expat

from coverwhy import parse_threshold
import coverwhy_pr_check_preview as preview
import testhealth

KIND = "coverwhy-aggregate-evidence"
SCHEMA_VERSION = 1
MAX_BYTES = 1024 * 1024
MAX_SCOPES = 512
MAX_COUNT = 10 ** 15
MAX_DEPTH = 8
MAX_POLICY_DEPTH = 64

UNITS = ("lines", "statements")
SCOPE_STATES = ("observed", "incomplete", "missing", "carried")
NATIVE_STATES = ("passed", "failed", "skipped", "unknown")
SHARD_STATES = ("complete", "partial", "unknown")
MODES = ("strict", "advisory")
VERDICTS = ("pass", "fail", "inconclusive")
CHECKS = preview.STATUSES
TEST_STATES = ("observed", "incomplete")
OUTCOMES = ("passed", "failed", "error", "skipped", "unknown")
ROLES = ("junit-report", "policy-report")
GATES = ("native_failed", "native_unverified", "skipped", "tests_contradict_native", "policy_unavailable",
         "advisory_only", "policy_failed", "policy_inconclusive", "no_applicable_gate", "tests_incomplete", "passed")

_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}")
_SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_TIME = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})Z")
_VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9.+_-]{0,63}")
# An unterminated string matches to the end, so a hostile input stays linear.
_NESTING = re.compile(r'"(?:[^"\\]|\\.)*(?:"|\\?\Z)|[\[{]|[\]}]', re.S)

BAD_JSON = "Evidence is not one bounded, unambiguous UTF-8 JSON object."
BAD_IDENTITY = "Evidence identity is invalid: use bounded labels and a full lowercase commit ID."
BAD_TIME = "Evidence observed_at must be a real UTC time written as YYYY-MM-DDTHH:MM:SSZ."
BAD_NATIVE = "Native status and exit code are invalid or disagree."
BAD_SHARDS = "Shard state and counts are invalid or disagree."
BAD_SCOPES = "Coverage scopes are invalid, unsorted, duplicated or disagree with the rest of the evidence."
BAD_POLICY = "Policy summary is invalid or disagrees with its own counts."
BAD_TESTS = "Test summary is invalid or disagrees with its own counts."
BAD_SOURCES = "Evidence sources are invalid, unsorted, duplicated or disagree with the evidence."
BAD_SHAPE = "Evidence has unknown, missing or unsupported fields."
BAD_SKIPPED = "A skipped native job cannot carry coverage, policy or test evidence."
BAD_REPORT = "Policy report is unusable or disagrees with its counts, commit, mode or exit code."
BAD_NAME = "A flag or component name is not a label: it must start with a letter or digit."
BAD_EXIT = "Policy exit code and policy report do not describe one completed evaluation."
BAD_JUNIT = "A JUnit report is unusable or was supplied twice."
BAD_FACTS = "Gate facts are invalid or incomplete."
BAD_COUNTS = "Counts must be integers with 0 <= covered <= measured."


class ContractError(ValueError):
    """Evidence was rejected. Messages are fixed and never contain input."""


def _need(ok: bool, message: str) -> None:
    if not ok:
        raise ContractError(message)


# ------------------------------------------------------------------ strict JSON

def _pairs(items: list) -> dict:
    result = dict(items)
    if len(result) != len(items):
        raise ValueError
    return result


def _refuse(_: str) -> NoReturn:
    raise ValueError


def _integer(raw: str) -> int:
    # Bound the text first: int() on a huge literal is slow before 3.11.
    if len(raw) > 17:
        raise ValueError
    return int(raw)


def _load(data: Any, limit: int, depth: int, message: str) -> dict:
    """Decode one JSON object with no duplicate, float, BOM or surrogate ambiguity."""
    _need(type(data) is bytes and len(data) <= limit, message)
    try:
        text = data.decode("utf-8")
        level = 0
        for token in _NESTING.finditer(text):
            if token[0] in "[{":
                level += 1
                if level > depth:
                    raise ValueError
            elif token[0] in "]}":
                level -= 1
        value = json.loads(text, object_pairs_hook=_pairs, parse_constant=_refuse,
                           parse_float=_refuse, parse_int=_integer)
        # A lone \ud800 escape decodes to text that cannot be written as UTF-8.
        json.dumps(value, ensure_ascii=False).encode("utf-8")
    except (ValueError, RecursionError, OverflowError):
        raise ContractError(message) from None
    _need(type(value) is dict, message)
    return value


# ------------------------------------------------------------------- validation

def _object(value: Any, keys: str, message: str) -> dict:
    _need(type(value) is dict and set(value) == set(keys.split()), message)
    return value


def _is_count(value: Any) -> bool:
    return type(value) is int and 0 <= value <= MAX_COUNT


def _text(value: Any, pattern: re.Pattern) -> bool:
    return type(value) is str and pattern.fullmatch(value) is not None


def _one_of(value: Any, allowed: Iterable[str]) -> bool:
    return type(value) is str and value in allowed


def _identity(value: Any) -> dict:
    row = _object(value, "project repository branch commit run_id", BAD_IDENTITY)
    _need(all(_text(row[key], _LABEL) for key in ("project", "repository", "branch", "run_id"))
          and _text(row["commit"], _SHA), BAD_IDENTITY)
    return dict(row)


def _time(value: Any) -> str:
    match = _TIME.fullmatch(value) if type(value) is str else None
    if match is None:
        raise ContractError(BAD_TIME)
    try:
        datetime(*(int(part) for part in match.groups()))  # type: ignore[arg-type]
    except ValueError:
        raise ContractError(BAD_TIME) from None
    return value


def _native(value: Any) -> dict:
    row = _object(value, "status exit_code", BAD_NATIVE)
    status, code = row["status"], row["exit_code"]
    _need(_one_of(status, NATIVE_STATES) and (code is None or type(code) is int and 0 <= code <= 255), BAD_NATIVE)
    _need(code == 0 if status == "passed" else code != 0 if status == "failed" else code is None, BAD_NATIVE)
    return dict(row)


def _shards(value: Any) -> dict:
    row = _object(value, "state expected received", BAD_SHARDS)
    state, expected, received = row["state"], row["expected"], row["received"]
    _need(_one_of(state, SHARD_STATES) and _is_count(received), BAD_SHARDS)
    if state == "unknown":
        _need(expected is None, BAD_SHARDS)
    else:
        _need(_is_count(expected), BAD_SHARDS)
        _need(expected == received > 0 if state == "complete" else received < expected, BAD_SHARDS)
    return dict(row)


def _scope_name(name: Any) -> bool:
    if type(name) is not str:
        return False
    prefix, colon, label = name.partition(":")
    return name == "total" or bool(colon) and prefix in ("flag", "component") and _text(label, _LABEL)


def _scope(value: Any) -> dict:
    row = _object(value, "name unit state covered measured carried_from", BAD_SCOPES)
    state, covered, measured, origin = row["state"], row["covered"], row["measured"], row["carried_from"]
    _need(_scope_name(row["name"]) and _one_of(state, SCOPE_STATES)
          and (row["unit"] is None or _one_of(row["unit"], UNITS)), BAD_SCOPES)
    if state == "observed":
        _need(row["unit"] is not None and _is_count(covered) and _is_count(measured) and covered <= measured,
              BAD_SCOPES)
    else:
        _need(covered is None and measured is None, BAD_SCOPES)
    if state == "missing":
        _need(row["unit"] is None, BAD_SCOPES)
    if state == "carried":
        _need(row["name"].startswith("flag:") and _text(origin, _SHA), BAD_SCOPES)
    else:
        _need(origin is None, BAD_SCOPES)
    return dict(row)


def _verdict(checks: dict, problems: int) -> str:
    return "fail" if checks["fail"] else "inconclusive" if problems or checks["inconclusive"] else "pass"


def _policy(value: Any) -> Optional[dict]:
    if value is None:
        return None
    row = _object(value, "mode verdict exit_code checks problems baseline_commit tool_version", BAD_POLICY)
    checks = _object(row["checks"], " ".join(CHECKS), BAD_POLICY)
    _need(all(_is_count(n) for n in checks.values()) and sum(checks.values()) <= preview.MAX_GATES
          and _is_count(row["problems"]), BAD_POLICY)
    _need(_one_of(row["mode"], MODES) and _one_of(row["verdict"], VERDICTS) and type(row["exit_code"]) is int
          and row["verdict"] == _verdict(checks, row["problems"])
          and row["exit_code"] == int(row["verdict"] != "pass"), BAD_POLICY)
    _need((row["baseline_commit"] is None or _text(row["baseline_commit"], _SHA))
          and _text(row["tool_version"], _VERSION), BAD_POLICY)
    return {**row, "checks": dict(checks)}


def _tests(value: Any) -> Optional[dict]:
    if value is None:
        return None
    row = _object(value, "state records " + " ".join(OUTCOMES), BAD_TESTS)
    _need(_one_of(row["state"], TEST_STATES) and _is_count(row["records"])
          and all(_is_count(row[name]) for name in OUTCOMES), BAD_TESTS)
    _need(row["records"] == sum(row[name] for name in OUTCOMES), BAD_TESTS)
    return dict(row)


def _sources(value: Any) -> list:
    _need(type(value) is list, BAD_SOURCES)
    rows = []
    for item in value:
        row = _object(item, "role sha256 bytes", BAD_SOURCES)
        _need(_one_of(row["role"], ROLES) and _text(row["sha256"], _SHA256) and _is_count(row["bytes"])
              and row["bytes"] > 0, BAD_SOURCES)
        rows.append(dict(row))
    keys = [(row["role"], row["sha256"]) for row in rows]
    _need(keys == sorted(keys) and len({digest for _, digest in keys}) == len(keys), BAD_SOURCES)
    return rows


def validate_evidence(obj: object) -> dict:
    """Return a fresh, fully checked evidence object, or raise ContractError."""
    top = _object(obj, "kind schema_version identity observed_at native shards scopes policy tests sources", BAD_SHAPE)
    _need(type(top["kind"]) is str and top["kind"] == KIND
          and type(top["schema_version"]) is int and top["schema_version"] == SCHEMA_VERSION, BAD_SHAPE)
    raw = top["scopes"]
    _need(type(raw) is list and 0 < len(raw) <= MAX_SCOPES, BAD_SCOPES)
    result: dict = {
        "kind": KIND, "schema_version": SCHEMA_VERSION,
        "identity": _identity(top["identity"]), "observed_at": _time(top["observed_at"]),
        "native": _native(top["native"]), "shards": _shards(top["shards"]),
        "scopes": [_scope(row) for row in raw],
        "policy": _policy(top["policy"]), "tests": _tests(top["tests"]), "sources": _sources(top["sources"]),
    }
    scopes, policy, tests = result["scopes"], result["policy"], result["tests"]
    names = [row["name"] for row in scopes]
    states = {row["state"] for row in scopes}
    _need(names == sorted(set(names)) and "total" in names, BAD_SCOPES)
    if result["native"]["status"] == "skipped":
        _need(states == {"missing"} and policy is None and tests is None, BAD_SKIPPED)
    if policy is None:
        _need(states == {"missing"}, BAD_SCOPES)  # scope counts come only from a policy report
    elif states & {"missing", "carried"}:
        # The policy engine records a problem for every report that did not arrive.
        _need(policy["problems"] > 0 and ("carried" not in states or policy["baseline_commit"] is not None), BAD_SCOPES)
    if result["shards"]["state"] == "partial":
        _need("observed" not in states, BAD_SCOPES)
        _need(tests is None or tests["state"] == "incomplete", BAD_TESTS)
    roles = Counter(row["role"] for row in result["sources"])
    _need(roles["policy-report"] == int(policy is not None)
          and (roles["junit-report"] > 0) == (tests is not None), BAD_SOURCES)
    _need(len(canonical(result)) <= MAX_BYTES, BAD_JSON)
    return result


def parse_evidence(data: bytes) -> dict:
    """Decode and validate UTF-8 JSON bytes. Whitespace and key order do not matter."""
    return validate_evidence(_load(data, MAX_BYTES, MAX_DEPTH, BAD_JSON))


def canonical(obj: object) -> bytes:
    """Canonical JSON bytes: sorted keys, no spaces, ASCII, no trailing newline."""
    try:
        return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                          allow_nan=False).encode("ascii")
    except (ValueError, TypeError, RecursionError):
        raise ContractError(BAD_JSON) from None


def evidence_digest(obj: dict) -> str:
    """SHA-256 of the canonical bytes of valid evidence."""
    return hashlib.sha256(canonical(validate_evidence(obj))).hexdigest()


def gate_from_facts(native_status: str, policy_mode: Optional[str], policy_verdict: Optional[str],
                    policy_passes: Optional[int], shards_state: str, test_failures: Optional[int],
                    tests_incomplete: bool = False) -> str:
    """The only gate precedence. Policy facts are all None when no policy report exists.

    test_failures counts failed and error records, None without a JUnit report.
    tests_incomplete is true for a supplied incomplete test summary or any
    unresolved outcome. Absence of JUnit is still permitted by this contract.

    Facts outside the contract raise ContractError instead of falling through to a pass.
    """
    _need(_one_of(native_status, NATIVE_STATES) and _one_of(shards_state, SHARD_STATES)
          and (test_failures is None or _is_count(test_failures))
          and type(tests_incomplete) is bool and (not tests_incomplete or test_failures is not None), BAD_FACTS)
    if policy_mode is None:
        _need(policy_verdict is None and policy_passes is None, BAD_FACTS)
    else:
        _need(_one_of(policy_mode, MODES) and _one_of(policy_verdict, VERDICTS) and _is_count(policy_passes), BAD_FACTS)
    if native_status != "passed":
        return {"failed": "native_failed", "unknown": "native_unverified", "skipped": "skipped"}[native_status]
    # A claimed success beside observed failures is a contradiction, whichever side is wrong.
    if test_failures:
        return "tests_contradict_native"
    if policy_mode is None:
        return "policy_unavailable"
    if policy_mode == "advisory":
        return "advisory_only"
    if policy_verdict != "pass":
        return "policy_failed" if policy_verdict == "fail" else "policy_inconclusive"
    if not policy_passes:
        return "no_applicable_gate"
    # Thresholds met by some of the shards say nothing about the ones that did not arrive.
    if shards_state == "partial":
        return "policy_inconclusive"
    # No failed record is not evidence of success when a supplied report
    # disagrees with its own totals, duplicates identities, or leaves outcomes
    # unresolved (which can account for a declared failure or error).
    return "tests_incomplete" if tests_incomplete else "passed"


def has_incomplete_tests(tests: Optional[dict]) -> bool:
    """Certainty of an already validated, optionally supplied test summary."""
    return tests is not None and (tests["state"] == "incomplete" or tests["unknown"] > 0)


def gate(evidence: dict) -> str:
    """Validate evidence and derive its overall gate. Only "passed" is a pass."""
    row = validate_evidence(evidence)
    native, policy, shards = row["native"]["status"], row["policy"], row["shards"]["state"]
    tests = row["tests"]
    failures = None if tests is None else tests["failed"] + tests["error"]
    incomplete = has_incomplete_tests(tests)
    if policy is None:
        return gate_from_facts(native, None, None, None, shards, failures, incomplete)
    return gate_from_facts(native, policy["mode"], policy["verdict"], policy["checks"]["pass"], shards, failures, incomplete)


def percent(covered: int, measured: int) -> Optional[str]:
    """Percent rounded down to two places; None for a zero denominator."""
    _need(_is_count(covered) and _is_count(measured) and covered <= measured, BAD_COUNTS)
    if not measured:
        return None
    hundredths = covered * 10000 // measured
    return f"{hundredths // 100}.{hundredths % 100:02d}"


# ---------------------------------------------------------- policy report input

def _agree(ok: Any) -> None:
    _need(bool(ok), BAD_REPORT)


def _check_row(row: Any) -> None:
    """The displayed status and percent of a scope must follow from its counts."""
    _agree(type(row) is dict)
    unit, status, covered, measured = (row.get(key) for key in ("unit", "status", "covered", "measured"))
    if unit is None:
        _agree(covered is None and measured is None and row.get("percent") is None
                       and status in ("mixed_units", "inconclusive"))
        return
    _agree(_one_of(unit, UNITS) and _is_count(covered) and _is_count(measured) and covered <= measured)
    if status == "observed":
        _agree(measured > 0 and row.get("percent") == percent(covered, measured))
    else:
        _agree(status == "inconclusive" and row.get("percent") is None)


def _check_drop(row: dict, item: dict) -> None:
    """A drop gate must fit the current counts and the displayed baseline."""
    status, actual, before = item["status"], item["actual"], item.get("baseline")
    if status == "not_applicable":
        _agree(actual is None and before is None)
    if status not in ("pass", "fail"):
        return
    _agree(row["status"] == "observed" and _text(actual, re.compile(r"-?[0-9]{1,3}\.[0-9]{3}"))
                   and _text(before, re.compile(r"[0-9]{1,3}\.[0-9]{2}")))
    # The two floor-rounded displays describe intervals, not independent
    # facts: intersect the possible exact drop values *before* testing the
    # threshold. A baseline of 100.00 is a singleton, not [100, 100.01).
    covered, measured = row.get("covered"), row.get("measured")
    _agree(_is_count(covered) and _is_count(measured) and 0 <= covered <= measured and measured > 0)
    drop, unit = Fraction(str(actual)), Fraction(1, 1000)
    baseline, current = Fraction(str(before)), Fraction(covered * 100, measured)
    _agree(0 <= baseline <= 100)
    limit = parse_threshold(item["threshold"], name="max_drop_pp")
    earliest = baseline - current
    if baseline == 100:
        _agree(drop <= earliest < drop + unit)
        _agree((earliest <= limit) == (status == "pass"))
    else:
        lower = max(drop, earliest)
        upper = min(drop + unit, earliest + Fraction(1, 100))
        _agree(lower < upper)
        _agree(lower <= limit if status == "pass" else upper > limit)


def _check_lost(report: dict, item: dict) -> None:
    _agree(item["status"] != "not_applicable")
    if item["status"] not in ("pass", "fail"):
        return
    lost = report["indirect"]["lost"]
    _agree(type(lost) is dict and all(type(lines) is list for lines in lost.values()))
    count = sum(map(len, lost.values()))
    _agree(item["actual"] == str(count) and _text(item["threshold"], re.compile(r"[0-9]{1,16}")))
    _agree((count <= int(item["threshold"])) == (item["status"] == "pass"))


def _recheck(report: dict) -> None:
    """Check what ``coverwhy_pr_check_preview._counts`` takes on trust.

    That validator recalculates determinate line, branch and function minimums.
    It does not recalculate drop or lost-line gates, or test whether a line gate
    was really not applicable.
    """
    for item in report["checks"]:
        _agree(type(item) is dict and type(item.get("scope")) is str and item["scope"] in report["scopes"])
        kind, rule, status = item.get("kind"), item.get("rule"), item.get("status")
        _agree(type(kind) is str and _one_of(status, CHECKS) and "actual" in item)
        row = report["scopes"][item["scope"]]
        if (kind, rule) == ("project", "min"):
            _agree(status != "not_applicable" and (status != "inconclusive" or row["status"] != "observed"))
        elif (kind, rule) == ("patch", "min"):
            if status == "not_applicable":
                patch = row["patch"]
                _agree(patch["status"] == "not_applicable" and patch["percent"] is None
                       and item["actual"] is None
                       and all(type(patch[key]) is int and patch[key] == 0
                               for key in ("measured", "covered", "uncovered", "partial")))
        elif (kind, rule) == ("project", "max_drop_pp"):
            _check_drop(row, item)
        elif (kind, rule) == ("indirect", "max_lost_lines"):
            _check_lost(report, item)


def _read_scopes(report: dict, partial: bool) -> list:
    flags, problems = report["flags"], report["problems"]
    received = {}
    origins = {}
    for name, flag in flags.items():
        _agree(type(flag) is dict and type(flag["reports"]) is list and f"flag:{name}" in report["scopes"])
        carried = flag["carried"]
        if carried is not None:
            _agree(type(carried) is dict and _text(carried.get("from_commit"), _SHA) and not flag["reports"])
            origins[f"flag:{name}"] = carried["from_commit"]
        received[f"flag:{name}"] = bool(flag["reports"])
    result = []
    for name, row in report["scopes"].items():
        # The policy engine also allows names such as "_unit"; labels do not.
        _need(_scope_name(name), BAD_NAME)
        _agree(not name.startswith("flag:") or name in received)
        _check_row(row)
        arrived = received[name] if name in received else any(received.values())
        entry: dict = {"name": name, "unit": row["unit"], "state": "incomplete", "covered": None, "measured": None,
                       "carried_from": origins.get(name)}
        _agree(arrived or row["status"] != "observed")
        # A component can truly contain nothing measured. The engine labels that
        # "inconclusive" too, so accept it only when no problem was reported.
        zero = row["unit"] is not None and row["measured"] == 0 and not problems
        if name in origins:
            entry["state"] = "carried"
        elif not arrived:
            entry.update(state="missing", unit=None)
        elif (row["status"] == "observed" or zero) and not partial:
            entry.update(state="observed", covered=row["covered"], measured=row["measured"])
        result.append(entry)
    return sorted(result, key=lambda entry: entry["name"])


def _read_policy(data: bytes, code: int, mode: str, commit: str, partial: bool) -> tuple:
    """(scopes, policy) recomputed from one ``coverwhy-check --json`` report."""
    report = _load(data, preview.MAX_REPORT, MAX_POLICY_DEPTH, BAD_REPORT)
    try:
        # An advisory process exits 0 whatever it found; the report keeps the real decision.
        _need(type(code) is int and (mode == "strict" or code == 0), BAD_EXIT)
        _recheck(report)
        verdict, checks, problems = preview._counts(
            data, hashlib.sha256(data).hexdigest(), commit,
            code if mode == "strict" else report["exit_code"])
        policy = {"mode": mode, "verdict": verdict, "exit_code": report["exit_code"], "checks": checks,
                  "problems": problems, "baseline_commit": report["baseline_commit"],
                  "tool_version": report["version"]}
        return _read_scopes(report, partial), policy
    except ContractError:
        raise
    except (ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError, OverflowError):
        raise ContractError(BAD_REPORT) from None


# ----------------------------------------------------------------- JUnit input

def _read_tests(reports: list, partial: bool) -> Optional[dict]:
    if not reports:
        return None
    counts: Counter = Counter()
    identities: set = set()
    records = 0
    incomplete = partial
    for data in reports:
        _need(type(data) is bytes and 0 < len(data) <= testhealth.MAX_BYTES, BAD_JUNIT)
        # Same parser as testhealth.read_report, without writing a private report to disk.
        reader = testhealth._Reader(None, strict_totals=False)
        try:
            reader.parser.Parse(data, True)
        except (expat.ExpatError, LookupError, ValueError):
            raise ContractError(BAD_JUNIT) from None
        # No records is a real zero only if the producer declared a zero total.
        if reader.summary_mismatches or not reader.cases and not reader.aggregate_checks:
            incomplete = True
        records += len(reader.cases)
        for case in reader.cases:
            counts[case.status] += 1
            identities.add(case.identity)
    # A repeated identity may be a retry or a second environment; the total is then not a test count.
    incomplete = incomplete or len(identities) != records
    return {"state": "incomplete" if incomplete else "observed", "records": records, "passed": counts["passed"],
            "failed": counts["failure"], "error": counts["error"], "skipped": counts["skipped"],
            "unknown": counts["unknown"]}


def build_evidence(*, policy_report: Optional[bytes], policy_exit: Optional[int], mode: str,
                   junit_reports: list, identity: dict, observed_at: str, native: dict, shards: dict) -> dict:
    """Build validated evidence from actual report bytes and the caller's assertions.

    ``policy_exit`` is the exit code of the coverwhy-check process. Without a
    report it must be None (never run) or above 1 (the run produced none).
    """
    identity, native, shards = _identity(identity), _native(native), _shards(shards)
    observed_at = _time(observed_at)
    _need(_one_of(mode, MODES), BAD_POLICY)
    _need(type(junit_reports) in (list, tuple), BAD_JUNIT)
    if native["status"] == "skipped":
        _need(policy_report is None and policy_exit is None and not junit_reports, BAD_SKIPPED)
    partial = shards["state"] == "partial"
    scopes: list = [{"name": "total", "unit": None, "state": "missing", "covered": None, "measured": None,
                     "carried_from": None}]
    policy = None
    sources = []
    if policy_report is None:
        _need(policy_exit is None or type(policy_exit) is int and 1 < policy_exit <= 255, BAD_EXIT)
    else:
        _need(type(policy_exit) is int and policy_exit in (0, 1), BAD_EXIT)
        assert policy_exit is not None
        scopes, policy = _read_policy(policy_report, policy_exit, mode, identity["commit"], partial)
        sources.append(("policy-report", policy_report))
    tests = _read_tests(list(junit_reports), partial)
    sources.extend(("junit-report", data) for data in junit_reports)
    rows = [{"role": role, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)} for role, data in sources]
    _need(len({row["sha256"] for row in rows}) == len(rows), BAD_JUNIT)
    return validate_evidence({
        "kind": KIND, "schema_version": SCHEMA_VERSION, "identity": identity, "observed_at": observed_at,
        "native": native, "shards": shards, "scopes": scopes, "policy": policy, "tests": tests,
        "sources": sorted(rows, key=lambda row: (row["role"], row["sha256"])),
    })
