"""Compare two local JUnit-style reports without requiring coverage data.

Strict, bounded interchange subset. XML does not establish run completeness,
configuration equality, retries, or source-level test identity.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from fractions import Fraction
import json
import os
from pathlib import Path
import re
import stat
import sys
from typing import NoReturn, Optional, Union
from xml.parsers import expat

MAX_BYTES = 32 * 1024 * 1024
MAX_DEPTH = 32
MAX_ELEMENTS = 500_000
MAX_CASES = 100_000
MAX_IDENTITY = 2048
# Suite names repeat in every record written out, so bound their sum, not just the input.
MAX_IDENTITY_TOTAL = 32 * 1024 * 1024
SCALE = 10**12
MIN_SHIFT_NAMES = 2
MAX_SHIFT_ROWS = 100
MAX_COUNT_MISMATCH_EXAMPLES = 20
STATUSES = ("passed", "failure", "error", "skipped", "unknown")
COUNT_FIELDS = {"tests": None, "failures": "failure", "errors": "error", "skipped": "skipped"}
OUTCOMES = {"failure", "error", "skipped"}
OPAQUE = {"properties", "system-out", "system-err"}
# Explicitly unclassified retry dialects; never infer a final result.
RETRY = {"rerunFailure", "rerunError", "flakyFailure", "flakyError"}
NUMBER = re.compile(r"(?:[0-9]{1,10}(?:\.[0-9]{1,40})?|\.[0-9]{1,40})(?:[eE]-[0-9]{1,2})?\Z")

# C0, DEL and C1.
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")

Suite = tuple[tuple[str, str, str], ...]
Identity = tuple[Suite, str, str, str]


def _identifiable(suites: Suite, classname: str, file: str, attrs: dict[str, str]) -> bool:
    if not (classname.strip() or file.strip()):
        return False
    if all(name.strip() or package.strip() for _, name, package in suites):
        return True
    # PHPUnit/ParaTest can emit an anonymous top-level grouping suite.
    # Require corroborating producer-shaped evidence and a named class
    # subtree. Keep the wrapper in the identity; never match across it.
    php_class = attrs.get("class", "")
    return (
        len(suites) >= 2
        and suites[0] == ("testsuite", "", "")
        and suites[1][1] == php_class
        and "\\" in php_class
        and classname == attrs.get("classname") == php_class.replace("\\", ".")
        and not CONTROL.search(php_class)
        and not CONTROL.search(attrs.get("file", ""))
        and file.lower().endswith(".php")
        and attrs.get("file", "").lower().endswith(".php")
        and bool(re.fullmatch(r"[0-9]{1,10}", attrs.get("assertions", "")))
        and all(name.strip() or package.strip() for _, name, package in suites[1:])
    )


class ReportError(ValueError):
    """A report could not safely be interpreted."""


class RootMappingError(ReportError):
    """An explicitly requested identity path mapping is unsafe or ambiguous."""


def _number(value: str, label: str) -> int:
    """Fixed-point seconds (or percent), rounded to 12 fractional digits; no float overflow."""
    if not NUMBER.fullmatch(value):
        raise ReportError(f"{label} must be a nonnegative decimal")
    return round(Fraction(value) * SCALE)


def _decimal(value: int) -> str:
    sign = "-" if value < 0 else ""
    whole, fraction = divmod(abs(value), SCALE)
    return sign + str(whole) + (("." + f"{fraction:012d}".rstrip("0")) if fraction else "")


def _pct(delta: int, before: int) -> Optional[str]:
    if not before:
        return None
    # Display to 3 decimal places (half-up); policy uses exact integer ratios.
    rounded = (abs(delta) * 200_000 + before) // (2 * before)
    return ("-" if delta < 0 and rounded else "") + f"{rounded // 1000}.{rounded % 1000:03d}"


def _identity_text(value: str, label: str) -> str:
    if len(value) > MAX_IDENTITY or CONTROL.search(value):
        raise ReportError(f"{label} contains control characters or exceeds the identity limit")
    return value


def _root(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    value = _identity_text(value, "file root")
    if not value.startswith("/") or value == "/" or any(p in ("", ".", "..") for p in value[1:].split("/")):
        raise ReportError("file root must be a canonical absolute POSIX path (no trailing slash)")
    return value


def _map_file_path(value: str, root: Optional[str], paths: dict[str, str]) -> str:
    """Apply explicit lexical identity mapping, never access the named path."""
    try:
        value = _identity_text(value, "testcase file")
    except ReportError as error:
        if root is not None:
            raise RootMappingError(str(error)) from error
        raise
    normalized = value
    if root and value.startswith(root + "/"):
        normalized = value[len(root) + 1:]
        if any(part in ("", ".", "..") for part in normalized.split("/")):
            raise RootMappingError("file path under declared root is not canonical")
    old = paths.setdefault(normalized, value)
    if old != value:
        raise RootMappingError("distinct file paths collide after explicit root mapping")
    return normalized


@dataclass(frozen=True)
class Case:
    identity: Identity
    status: str
    duration: Optional[int]
    identifiable: bool
    retry_marked: bool = False


@dataclass(frozen=True)
class Report:
    cases: tuple[Case, ...]
    aggregate_checks: int
    suite_count: int
    suites_without_tests_count: int = 0
    # Suites whose own totals disagree with their records (only with strict_totals=False).
    summary_mismatches: int = 0
    # Explicit caller assertion for the strict two-file comparison.
    suite_hostname_is_project: bool = False
    # A bounded sample of container-level test count differences; nested
    # containers can describe the same records, so these are not additive.
    test_total_mismatches: tuple[tuple[str, int, int], ...] = ()
    test_total_mismatches_omitted: int = 0


@dataclass
class _Frame:
    kind: str
    suites: Suite = ()
    declared: dict[str, int] = field(default_factory=dict)
    counts: Counter[str] = field(default_factory=Counter)
    identity: Optional[Identity] = None
    status: Optional[str] = None
    explicit: Optional[str] = None
    duration: Optional[int] = None
    retry: bool = False
    flaky: bool = False
    attribute_outcomes: tuple[str, ...] = ()
    opaque: bool = False
    identifiable: bool = True


class _Reader:
    """Expat event parser: retain bounded records, not a text/DOM tree."""

    def __init__(self, file_root: Optional[str], strict_totals: bool = True, *,
                 suite_hostname_is_project: bool = False):
        self.strict_totals = strict_totals
        self.suite_hostname_is_project = suite_hostname_is_project
        self.summary_mismatches = 0
        self.test_total_mismatches: list[tuple[str, int, int]] = []
        self.test_total_mismatches_omitted = 0
        self.root = _root(file_root)
        self.stack: list[_Frame] = []
        self.cases: list[Case] = []
        self.paths: dict[str, str] = {}
        self.elements = 0
        self.identity_chars = 0
        self.suites = 0
        self.unchecked_suites = 0
        self.aggregate_checks = 0
        self.parser = expat.ParserCreate()
        self.parser.StartElementHandler = self.start
        self.parser.EndElementHandler = self.end
        self.parser.StartDoctypeDeclHandler = self.forbidden
        self.parser.EntityDeclHandler = self.forbidden
        self.parser.ExternalEntityRefHandler = self.forbidden
        self.parser.SkippedEntityHandler = self.forbidden
        self.parser.ProcessingInstructionHandler = self.forbidden
        self.parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
        self.parser.CharacterDataHandler = self.data

    @staticmethod
    def forbidden(*_args: object) -> NoReturn:
        raise ReportError("DTD, custom entities, and processing instructions are not supported")

    def data(self, data: str) -> None:
        if self.stack and not self.stack[-1].opaque and data.strip():
            raise ReportError("unexpected text in report structure")

    def file(self, value: str) -> str:
        return _map_file_path(value, self.root, self.paths)

    @staticmethod
    def counts(attrs: dict[str, str]) -> dict[str, int]:
        result = {}
        for key in COUNT_FIELDS:
            if key in attrs:
                value = attrs[key]
                if not re.fullmatch(r"[0-9]{1,6}", value) or int(value) > MAX_CASES:
                    raise ReportError(f"invalid aggregate {key} count")
                result[key] = int(value)
        if "disabled" in attrs and not re.fullmatch(r"0{1,6}", attrs["disabled"]):
            raise ReportError("nonzero or invalid disabled aggregate is unsupported")
        if "time" in attrs:
            _number(attrs["time"], "suite time")
        return result

    def start(self, name: str, attrs: dict[str, str]) -> None:
        self.elements += 1
        if self.elements > MAX_ELEMENTS or len(self.stack) >= MAX_DEPTH:
            raise ReportError("XML element/depth limit exceeded")
        parent = self.stack[-1] if self.stack else None
        if parent is not None and parent.opaque:
            self.stack.append(_Frame(name, opaque=True))
            return
        if attrs.get('xmlns'):
            raise ReportError('namespaced JUnit structures are unsupported')
        if parent is None:
            if name == "coverage":
                raise ReportError("expected JUnit test results, not a coverage report (<coverage>); "
                                  "use JUnit XML from your test runner")
            if name not in ("testsuites", "testsuite"):
                raise ReportError("expected an unnamespaced testsuites or testsuite root (not TRX)")
        elif parent.kind == "testcase":
            if name in OUTCOMES:
                # Vitest writes one <failure> per retry or soft assertion.
                if parent.status not in (None, name) or parent.status == "skipped":
                    raise ReportError("testcase has conflicting outcome elements")
                parent.status = parent.status or name
                self.stack.append(_Frame(name, opaque=True))
                return
            if name in RETRY:
                parent.retry = True
                parent.flaky = parent.flaky or name.startswith("flaky")
                self.stack.append(_Frame(name, opaque=True))
                return
            if name not in OPAQUE:
                raise ReportError("unsupported testcase child element")
        elif name not in ("testsuite", "testcase") and name not in OPAQUE:
            raise ReportError("unsupported report structure")

        if name in OPAQUE:
            self.stack.append(_Frame(name, opaque=True))
            return
        if name in ("testsuite", "testsuites"):
            if parent and parent.kind not in ("testsuite", "testsuites"):
                raise ReportError("invalid suite nesting")
            if name == "testsuites" and parent:
                raise ReportError("nested testsuites container is unsupported")
            suites = parent.suites if parent else ()
            suite_name = _identity_text(attrs.get("name", ""), "suite name")
            package = _identity_text(attrs.get("package", ""), "suite package")
            if self.suite_hostname_is_project and name == "testsuite":
                # Playwright's unnamed-project JUnit layout records its project
                # in hostname. Never assume generic JUnit hostnames are projects.
                if parent is not None and parent.kind != "testsuites":
                    raise ReportError("project-qualified comparison requires flat testsuites")
                project = _identity_text(attrs.get("hostname", ""), "suite project")
                if not project.strip():
                    raise ReportError("project-qualified comparison requires nonempty suite hostname")
                suites += (("project", project, ""),)
            if name == "testsuite" or suite_name or package:
                suites += ((name, suite_name, package),)
            if name == "testsuite":
                self.suites += 1
                if "tests" not in attrs:
                    self.unchecked_suites += 1
            self.stack.append(_Frame(name, suites, self.counts(attrs)))
            return
        if name != "testcase" or parent is None or parent.kind not in ("testsuite", "testsuites"):
            raise ReportError("testcase must belong to a suite or root container")
        if self.suite_hostname_is_project and parent.kind != "testsuite":
            raise ReportError("project-qualified comparison requires every testcase to belong to a suite")
        if len(self.cases) >= MAX_CASES:
            raise ReportError("testcase count limit exceeded")
        case_name = _identity_text(attrs.get("name", ""), "testcase name")
        if not case_name.strip():
            raise ReportError("testcase name is required")
        classname = _identity_text(attrs.get("classname", ""), "classname")
        file = self.file(attrs.get("file", ""))
        identifiable = _identifiable(parent.suites, classname, file, attrs)
        self.identity_chars += len(case_name) + len(classname) + len(file) + sum(
            len(suite_name) + len(package) for _, suite_name, package in parent.suites
        )
        if self.identity_chars > MAX_IDENTITY_TOTAL:
            raise ReportError("total testcase identity size limit exceeded")
        explicit = attrs.get("status")
        if "result" in attrs:
            raise ReportError("unsupported explicit testcase result attribute")
        if explicit is not None:
            if explicit == "failed":
                explicit = "failure"
            if explicit not in STATUSES:
                raise ReportError("unsupported explicit testcase status")
        duration = _number(attrs["time"], "testcase time") if "time" in attrs else None
        self.stack.append(_Frame(
            name, identity=(parent.suites, classname, file, case_name),
            explicit=explicit, duration=duration, identifiable=identifiable,
            attribute_outcomes=tuple(outcome for outcome in sorted(OUTCOMES) if outcome in attrs)
        ))

    def end(self, _name: str) -> None:
        frame = self.stack.pop()
        if frame.opaque:
            return
        if frame.kind == "testcase":
            status = frame.status or "passed"
            if frame.explicit is not None and frame.explicit != status:
                # An explicit "unknown" is not evidence of success.
                if frame.explicit == "unknown" and frame.status is None:
                    status = "unknown"
                else:
                    raise ReportError("explicit testcase status conflicts with outcome elements")
            if any(outcome != frame.status for outcome in frame.attribute_outcomes):
                raise ReportError("testcase outcome attribute lacks matching outcome element")
            # <failure> plus only rerun* children means every attempt failed.
            if frame.retry and (frame.flaky or status not in ("failure", "error")):
                status = "unknown"
            assert frame.identity is not None
            self.cases.append(Case(frame.identity, status, frame.duration, frame.identifiable, frame.retry))
            self.stack[-1].counts[status] += 1
            return
        try:
            self.check_totals(frame)
        except ReportError:
            if self.strict_totals:
                raise
            self.summary_mismatches += 1
            recorded = sum(frame.counts.values())
            declared = frame.declared.get("tests")
            if declared is not None and declared != recorded:
                if len(self.test_total_mismatches) < MAX_COUNT_MISMATCH_EXAMPLES:
                    self.test_total_mismatches.append((frame.kind, declared, recorded))
                else:
                    self.test_total_mismatches_omitted += 1
        if self.stack:
            self.stack[-1].counts.update(frame.counts)

    def check_totals(self, frame: _Frame) -> None:
        total = sum(frame.counts.values())
        for attr, expected in frame.declared.items():
            status_key = COUNT_FIELDS[attr]
            actual = total if status_key is None else frame.counts[status_key]
            if status_key is not None and frame.counts["unknown"]:
                # Unknown outcomes can account for a declared count, but cannot
                # establish it. Reject impossible ranges; don't count as checked.
                if not actual <= expected <= actual + frame.counts["unknown"]:
                    raise ReportError(f"aggregate {attr} inconsistent with testcase records")
            else:
                if expected != actual:
                    raise ReportError(f"aggregate {attr} inconsistent with testcase records")
                self.aggregate_checks += 1
        additional = sum(max(0, frame.declared.get(k, 0) - frame.counts[status])
                         for k, status in (("failures", "failure"), ("errors", "error"), ("skipped", "skipped")))
        if additional > frame.counts["unknown"]:
            raise ReportError("aggregate non-passing counts require more unknown records than exist")


def read_report(path: Union[str, Path], *, file_root: Optional[str] = None,
                strict_totals: bool = True, suite_hostname_is_project: bool = False) -> Report:
    """Parse a local file; never open paths referenced by report content.

    strict_totals=False counts suites whose totals disagree with their records
    instead of rejecting the report. Several real tools count differently.
    suite_hostname_is_project is an explicit opt-in for flat reports whose
    hostname attribute denotes a project, not an execution machine.
    """
    source = Path(path)
    if not source.is_file():
        raise ReportError("report is missing or is not a regular file")
    reader = _Reader(file_root, strict_totals, suite_hostname_is_project=suite_hostname_is_project)
    size = 0
    try:
        with source.open("rb") as f:
            # Check the actual file descriptor as well as the path.
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                raise ReportError("report is not a regular file")
            while True:
                chunk = f.read(65536)
                size += len(chunk)
                if size > MAX_BYTES:
                    raise ReportError("report byte limit exceeded")
                reader.parser.Parse(chunk, not chunk)
                if not chunk:
                    break
    except ReportError:
        raise
    except (expat.ExpatError, LookupError, ValueError) as exc:  # ValueError: a multi-byte encoding
        raise ReportError("malformed or unsupported XML encoding/structure") from exc
    return Report(tuple(reader.cases), reader.aggregate_checks, reader.suites,
                  reader.unchecked_suites, reader.summary_mismatches, suite_hostname_is_project,
                  tuple(reader.test_total_mismatches), reader.test_total_mismatches_omitted)


@dataclass(frozen=True)
class TimingPolicy:
    min_base: int = SCALE // 10
    min_change: int = SCALE // 10
    change_pct: int = 50 * SCALE

    def __post_init__(self) -> None:
        for value in (self.min_base, self.min_change, self.change_pct):
            if type(value) is not int or not 0 <= value <= 10**22 - 1:
                raise ReportError("timing policy requires bounded nonnegative fixed-point integers")

    def eligible(self, baseline: int) -> bool:
        return baseline > 0 and baseline >= self.min_base

    def eligible_pair(self, baseline: int, candidate: int) -> bool:
        # A zero may reflect timer resolution, including fixed-point rounding.
        return self.eligible(baseline) and candidate > 0


def _key_json(key: Identity) -> dict:
    suites, classname, file, name = key
    return {
        "suite": [{"kind": kind, "name": label, "package": package} for kind, label, package in suites],
        "classname": classname or None, "file": file or None, "name": name
    }


def _case_json(case: Case) -> dict:
    return {"status": case.status, "duration_seconds": None if case.duration is None else _decimal(case.duration)}


def _report_json(report: Report, *, include_count_details: bool = False) -> dict:
    counts = Counter(case.status for case in report.cases)
    repeated = [n for n in Counter(case.identity for case in report.cases).values() if n > 1]
    extra: dict[str, object] = {"summary_mismatches": report.summary_mismatches} if report.summary_mismatches else {}
    if include_count_details and report.test_total_mismatches:
        extra["test_total_mismatch_examples"] = [
            {"container": kind, "declared_tests": declared, "recorded_tests": recorded}
            for kind, declared, recorded in report.test_total_mismatches
        ]
        extra["test_total_mismatch_examples_omitted"] = report.test_total_mismatches_omitted
    return {**extra, "records": len(report.cases), "outcomes": {s: counts[s] for s in STATUSES},
            "aggregate_checks": report.aggregate_checks, "suite_count": report.suite_count,
            # "executed" means a reported pass/failure/error, not proof of what ran.
            "executed_records": counts["passed"] + counts["failure"] + counts["error"],
            "retry_marked_records": sum(case.retry_marked for case in report.cases),
            "duplicate_identities": len(repeated), "duplicate_records": sum(repeated),
            "suites_without_tests_count": report.suites_without_tests_count}


def _group(report: Report) -> dict[Identity, list[Case]]:
    groups: dict[Identity, list[Case]] = defaultdict(list)
    for case in report.cases:
        groups[case.identity].append(case)
    return groups


def _identity_shifts(absent: list[Identity], new: list[Identity]) -> tuple[list[dict], int]:
    """Hints that one-sided records may be the same tests under another scope.

    Linear-time and advisory: never pairs records or alters change counts.
    """
    def by_scope(keys: list[Identity]) -> dict[tuple[Suite, str, str], set[str]]:
        scopes: dict[tuple[Suite, str, str], set[str]] = defaultdict(set)
        for suites, classname, file, name in keys:
            scopes[suites, classname, file].add(name)
        return scopes

    left, right = by_scope(absent), by_scope(new)
    pairs: Counter[tuple] = Counter()
    # First: whole scopes whose one-sided name sets are identical and unique.
    sets_left: dict[frozenset[str], list] = defaultdict(list)
    sets_right: dict[frozenset[str], list] = defaultdict(list)
    for scopes, index in ((left, sets_left), (right, sets_right)):
        for scope, names in scopes.items():
            index[frozenset(names)].append(scope)
    used_left, used_right = set(), set()
    for name_set, sources in sets_left.items():
        targets = sets_right.get(name_set, [])
        if len(sources) == 1 and len(targets) == 1 and len(name_set) >= MIN_SHIFT_NAMES:
            pairs[sources[0], targets[0]] += len(name_set)
            used_left.add(sources[0])
            used_right.add(targets[0])
    # Then: names occurring exactly once on each side among the remaining scopes.
    names_left: dict[str, list] = defaultdict(list)
    names_right: dict[str, list] = defaultdict(list)
    for scopes, used, by_name in ((left, used_left, names_left), (right, used_right, names_right)):
        for scope, names in scopes.items():
            if scope not in used:
                for name in names:
                    by_name[name].append(scope)
    for name, sources in names_left.items():
        targets = names_right.get(name, [])
        if len(sources) == 1 and len(targets) == 1:
            pairs[sources[0], targets[0]] += 1

    def scope_json(scope: tuple[Suite, str, str]) -> dict:
        data = _key_json((*scope, ""))
        del data["name"]
        return data

    found = sorted(((-n, source, target) for (source, target), n in pairs.items() if n >= MIN_SHIFT_NAMES))
    rows = [{"assessment": "possible_identity_change",
             "differs": [label for label, a, b in zip(("suite", "classname", "file"), source, target) if a != b],
             "baseline_scope": scope_json(source), "candidate_scope": scope_json(target),
             "matching_names": -negated,
             "baseline_only_in_scope": len(left[source]), "candidate_only_in_scope": len(right[target])}
            for negated, source, target in found[:MAX_SHIFT_ROWS]]
    return rows, max(0, len(found) - MAX_SHIFT_ROWS)


def _transition(before: str, after: str) -> str:
    if before == "unknown" or after == "unknown":
        return "unknown_outcome"
    if before == after:
        return "persistent_failure" if before in ("failure", "error") else "unchanged"
    if before == "passed" and after in ("failure", "error"):
        return "regression"
    if before in ("failure", "error") and after == "passed":
        return "recovered"
    if after == "skipped":
        return "newly_skipped"
    if before == "skipped":
        return "resumed"
    return "failure_kind_changed"


def compare_reports(base: Report, head: Report, *, comparable: bool = False,
                    comparable_timing: bool = False, timing: TimingPolicy = TimingPolicy(),
                    base_revision: Optional[str] = None, head_revision: Optional[str] = None,
                    scope_label: Optional[str] = None, explain_count_mismatch: bool = False) -> dict:
    """Compare exact report identities; completeness is a caller assertion only."""
    if base.suite_hostname_is_project != head.suite_hostname_is_project:
        raise ReportError("both reports must use the same project-qualified identity mode")
    if comparable_timing and not comparable:
        raise ReportError("comparable timing requires explicit comparable report scope")
    labels = {key: (_identity_text(value, key) if value is not None else None)
              for key, value in (("baseline_revision", base_revision), ("candidate_revision", head_revision),
                                 ("scope_label", scope_label))}
    left, right = _group(base), _group(head)
    changes: list[dict] = []
    timings: list[dict] = []
    counts: Counter[str] = Counter()
    matched = timing_measured = timing_unknown = timing_eligible = 0
    for key in sorted(left.keys() | right.keys()):
        b, h = left.get(key, []), right.get(key, [])
        identity = _key_json(key)
        if len(b) > 1 or len(h) > 1 or any(not c.identifiable for c in b + h):
            counts["ambiguous_identity"] += 1
            # Order independent, preserve outcome/duration multiplicity.
            def records(items: list[Case]) -> list[dict]:
                return [_case_json(c) for c in sorted(items, key=lambda c: (c.status, c.duration is not None, c.duration or 0))]
            changes.append({"identity": identity, "category": "ambiguous_identity",
                            "base_records": records(b), "head_records": records(h)})
            continue
        if not b or not h:
            category = "baseline_only" if b else "candidate_only"
            counts[category] += 1
            changes.append({"identity": identity, "category": category,
                            "base": _case_json(b[0]) if b else None,
                            "head": _case_json(h[0]) if h else None})
            continue
        matched += 1
        x, y = b[0], h[0]
        category = _transition(x.status, y.status)
        counts[category] += 1
        if category != "unchanged":
            changes.append({"identity": identity, "category": category, "base": _case_json(x), "head": _case_json(y)})
        if x.status != "passed" or y.status != "passed":
            continue
        if x.duration is None or y.duration is None:
            timing_unknown += 1
            continue
        timing_measured += 1
        if not timing.eligible_pair(x.duration, y.duration):
            continue
        timing_eligible += 1
        delta = y.duration - x.duration
        if (delta and abs(delta) >= timing.min_change
                and abs(delta) * 100 * SCALE >= x.duration * timing.change_pct):
            timings.append({"identity": identity, "category": "slower" if delta > 0 else "faster",
                            "base_seconds": _decimal(x.duration), "head_seconds": _decimal(y.duration),
                            "delta_seconds": _decimal(delta), "change_pct": _pct(delta, x.duration)})
    absent, new = left.keys() - right.keys(), right.keys() - left.keys()

    def singletons(keys: set, groups: dict[Identity, list[Case]]) -> list[Identity]:
        return [k for k in keys if len(groups[k]) == 1 and groups[k][0].identifiable]

    shifts, shifts_omitted = _identity_shifts(singletons(absent, left), singletons(new, right))
    absent_statuses = Counter(c.status for k in absent for c in left[k])
    reasons = []
    if not comparable:
        reasons.append("comparable completed run scope not asserted")
    if not base.cases or not head.cases:
        reasons.append("one or both reports contain zero testcase records")
    if not matched:
        reasons.append("no unambiguous matched identities")
    if counts["ambiguous_identity"]:
        reasons.append("ambiguous test identities")
    if any(c.status == "unknown" for c in base.cases + head.cases):
        reasons.append("unknown testcase outcomes")
    if explain_count_mismatch and (base.summary_mismatches or head.summary_mismatches):
        reasons.append("declared aggregate counts disagree with testcase records; observed changes only")
    failing = ("failure", "error")
    passed_scopes = {key[:3] for key in absent if any(c.status == "passed" for c in left[key])}
    hidden = {key[:3] for key in new if any(c.status in failing for c in right[key])} & passed_scopes
    # Without the suite: XMLRunner moves a skipped subTest to a suite of its own.
    def place(key: Identity) -> tuple:
        return key[1:3] if key[2] else key[:3]

    passed_places = {place(key) for key in absent if any(c.status == "passed" for c in left[key])}
    skipped = {place(key) for key in new if any(c.status == "skipped" for c in right[key])} & passed_places
    # A test kept its report name but may have moved to a different module,
    # class or suite. This is a possible move, never an inferred identity.
    # Only one-sided identifiable records count. Multiple destinations
    # remain uncertain; unrelated new names do not block the narrow gate.
    passed_names = {key[3] for key in singletons(absent, left) if left[key][0].status == "passed"}
    new_singletons = singletons(new, right)
    moved_failures = {key[3] for key in new_singletons
                      if key[:3] not in passed_scopes and right[key][0].status in failing} & passed_names
    moved_skips = {key[3] for key in new_singletons
                   if place(key) not in passed_places and right[key][0].status == "skipped"} & passed_names
    return {
        "schema_version": 1, "format": "junit-xml", "caller_labels": labels,
        "scope": {"comparable_asserted": comparable, "timing_comparable_asserted": comparable_timing,
                  "gate_uncertainty": reasons, "matched_identities": matched,
                  **({"suite_hostname_is_project": True} if base.suite_hostname_is_project else {}),
                  **({"count_mismatch_diagnostic": True} if explain_count_mismatch else {})},
        "baseline": _report_json(base, include_count_details=explain_count_mismatch),
        "candidate": _report_json(head, include_count_details=explain_count_mismatch),
        "change_counts": {k: counts[k] for k in (
            "regression", "recovered", "newly_skipped", "resumed", "persistent_failure",
            "failure_kind_changed", "baseline_only", "candidate_only", "ambiguous_identity",
            "unknown_outcome", "unchanged")},
        "changes": changes,
        # Includes ambiguous identities, which change_counts classifies separately.
        "presence": {"newly_absent_identities": len(absent), "new_identities": len(new),
                     "newly_absent_by_baseline_outcome": {s: absent_statuses[s] for s in STATUSES},
                     # Scopes where a passing record is gone and an unmatched one fails.
                     "unmatched_failure_scopes": len(hidden),
                     "unmatched_skip_scopes": len(skipped),
                     # Distinct names with potential moves outside those tracked scopes.
                     "unmatched_failure_names": len(moved_failures),
                     "unmatched_skip_names": len(moved_skips),
                     "record_count_changed_identities": sum(
                         len(left[k]) != len(right[k]) for k in left.keys() & right.keys())},
        "possible_identity_changes": shifts,
        "possible_identity_changes_omitted": shifts_omitted,
        "timing": {"policy": {"min_base_seconds": _decimal(timing.min_base),
                              "min_change_seconds": _decimal(timing.min_change),
                              "min_change_pct": _decimal(timing.change_pct)},
                   "matched_passing_with_durations": timing_measured,
                   "eligible_matched_passing": timing_eligible,
                   "matched_passing_missing_duration": timing_unknown,
                   "changes": timings}
    }


def gate_result(report: dict, *, fail_on_regression: bool = False,
                fail_on_skip: bool = False, fail_on_slowdown: bool = False,
                fail_on_missing: bool = False) -> tuple[int, list[str]]:
    if not (fail_on_regression or fail_on_skip or fail_on_slowdown or fail_on_missing):
        return 0, ["advisory only; not a passing-test verdict"]
    reasons = list(report["scope"]["gate_uncertainty"])
    if fail_on_slowdown:
        if not report["scope"]["timing_comparable_asserted"]:
            reasons.append("comparable timing not asserted")
        if report["timing"]["matched_passing_missing_duration"]:
            reasons.append("missing durations for matched passing tests")
        if not report["timing"]["matched_passing_with_durations"]:
            reasons.append("no measured matched passing tests")
        elif not report["timing"].get("eligible_matched_passing"):
            reasons.append("no positive duration pair meeting the baseline minimum")
    hidden = []
    if fail_on_regression and report["presence"].get("unmatched_failure_scopes"):
        hidden.append("a previously passing record is absent and a new record fails in the same "
                      "suite, class and file; this may be a regression under a changed test name")
    if fail_on_skip and report["presence"].get("unmatched_skip_scopes"):
        hidden.append("a previously passing record is absent and a new record is skipped in the same "
                      "class and file; this may be a newly skipped test under a changed name")
    if fail_on_regression and report["presence"].get("unmatched_failure_names"):
        hidden.append("a previously passing record is absent and a new record with the same test name "
                      "fails in another scope; this may be a regression after moving the test")
    if fail_on_skip and report["presence"].get("unmatched_skip_names"):
        hidden.append("a previously passing record is absent and a new record with the same test name "
                      "is skipped in another scope; this may be a newly skipped test after moving it")
    if reasons:
        count_diagnostic = report["scope"].get("count_mismatch_diagnostic") and (
            report["baseline"].get("summary_mismatches") or report["candidate"].get("summary_mismatches"))
        if (hidden or count_diagnostic) and report["change_counts"]["regression"]:
            hidden.append("previously passing test regressed")
        return 2, reasons + hidden
    violations = []
    if fail_on_missing and report["change_counts"]["baseline_only"]:
        violations.append("baseline test identity absent from candidate report (possibly renamed)")
    if fail_on_regression and report["change_counts"]["regression"]:
        violations.append("previously passing test regressed")
    if fail_on_skip and report["change_counts"]["newly_skipped"]:
        violations.append("test newly skipped")
    if fail_on_slowdown and any(row["category"] == "slower" for row in report["timing"]["changes"]):
        violations.append("reported duration increase exceeded policy")
    # A proven violation stands; the unmatched records only stop an otherwise passing gate.
    if violations:
        return 1, violations + hidden
    if hidden:
        return 2, hidden
    return 0, ["selected gates satisfied; not a passing-test verdict"]


def _render(report: dict, code: int, messages: list[str]) -> str:
    lines = ["JUnit test-health comparison (reported records; not source-level identity)"]
    for label in ("baseline", "candidate"):
        r = report[label]
        lines.append(f"{label}: {r['records']} records; " + ", ".join(f"{k} {v}" for k, v in r["outcomes"].items()))
    for label in ("baseline", "candidate"):
        r = report[label]
        lines.append(f"{label} executed (reported pass/failure/error): {r['executed_records']} of {r['records']} records")
        for key in ("retry_marked_records", "duplicate_records", "suites_without_tests_count"):
            if r[key]:
                lines.append(f"  {label} {key}: {r[key]}")
        for example in r.get("test_total_mismatch_examples", []):
            lines.append(f"  {label} {example['container']}: {example['declared_tests']} declared tests, "
                         f"{example['recorded_tests']} recorded (container examples are not additive)")
        if r.get("test_total_mismatch_examples_omitted"):
            lines.append(f"  {label} more count differences omitted: {r['test_total_mismatch_examples_omitted']}")
    p = report["presence"]
    lines.append(f"Newly absent identities: {p['newly_absent_identities']}; new: {p['new_identities']}")
    for row in report["possible_identity_changes"]:
        lines.append("possible_identity_change (unverified): " + json.dumps(row, ensure_ascii=True, sort_keys=True))
    if report["possible_identity_changes_omitted"]:
        lines.append(f"  further possible identity changes omitted: {report['possible_identity_changes_omitted']}")
    if report["scope"].get("suite_hostname_is_project"):
        lines.append("Suite hostnames treated as project labels (caller assertion, not machine identity).")
    lines.append("Matched identities: " + str(report["scope"]["matched_identities"]))
    lines += [f"  {k}: {v}" for k, v in report["change_counts"].items() if v]
    lines.append("Baseline/candidate-only means observed in one report, not proven source removal/addition.")
    lines += ["Uncertainty: " + r for r in report["scope"]["gate_uncertainty"]]
    for row in report["changes"]:
        # JSON escapes control characters (including bidi/ANSI) for terminal display.
        lines.append(f"{row['category']}: " + json.dumps(row, ensure_ascii=True, sort_keys=True))
    lines.append("Timing: single reported observations; no statistical or causal claim." +
                 ("" if report["scope"]["timing_comparable_asserted"] else " Timing comparability unverified."))
    lines.append(f"Matched passing durations: {report['timing']['matched_passing_with_durations']}; "
                 f"missing: {report['timing']['matched_passing_missing_duration']}; "
                 f"eligible positive pairs: {report['timing']['eligible_matched_passing']}")
    for row in report["timing"]["changes"]:
        lines.append("  " + json.dumps(row, ensure_ascii=True, sort_keys=True))
    lines += [f"Decision ({code}): {m}" for m in messages]
    return "\n".join(lines)


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        # Arguments may be file names that the log reader would obey as commands.
        text = "".join(c if c.isprintable() else repr(c)[1:-1] for c in message)
        if text == "the following arguments are required: candidate":
            text += ". To explain one report, use: coverwhy-tests diagnose REPORT.xml"
        super().error(text.replace("##[", "#\\x23["))


# Explained in coverwhy_tests_cli. A file of the same name keeps the older meaning: BASELINE CANDIDATE.
COMMANDS = ("diagnose", "compare", "history", "changes", "demo")


def main(argv: Optional[list[str]] = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    if arguments and arguments[0] in COMMANDS and not os.path.isfile(arguments[0]):
        import coverwhy_tests_cli

        return coverwhy_tests_cli.main(arguments)
    parser = _Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, epilog="""\
Advisory commands (do not gate test outcomes):
  Exit 0 when a result is produced, even if tests failed.
  Exit 2 when a report cannot be analyzed. This can still fail a CI step.
  coverwhy-tests demo                          an example, no files needed
  coverwhy-tests diagnose results.xml          one test run
  coverwhy-tests compare old.xml new.xml       two test runs
  coverwhy-tests history a.xml b.xml c.xml     several runs, oldest first
  coverwhy-tests changes --tests OLD NEW --coverage OLD NEW
Add --help after a command for its options.""")
    parser.add_argument("baseline")
    parser.add_argument("candidate")
    parser.add_argument("--json", action="store_true", help="emit versioned JSON")
    parser.add_argument("--explain-count-mismatch", action="store_true",
                        help="show observed records even when declared counts disagree; incomplete reports cannot pass")
    parser.add_argument("--comparable", action="store_true", help="assert both runs completed with matching collection/configuration")
    parser.add_argument("--comparable-timing", action="store_true", help="also assert comparable timing method and environment")
    parser.add_argument("--suite-hostname-is-project", action="store_true",
                        help="explicitly treat each flat suite hostname as a stable project label (e.g. Playwright), not a machine")
    parser.add_argument("--base-file-root", help="explicit absolute POSIX prefix to strip from baseline testcase files")
    parser.add_argument("--head-file-root", help="explicit absolute POSIX prefix to strip from candidate testcase files")
    parser.add_argument("--base-revision", help="optional caller-supplied baseline revision label")
    parser.add_argument("--head-revision", help="optional caller-supplied candidate revision label")
    parser.add_argument("--scope-label", help="optional caller-supplied common scope label (not proof)")
    parser.add_argument("--fail-on-missing", action="store_true",
                        help="gate baseline identities absent from the candidate, including renames")
    parser.add_argument("--fail-on-regression", action="store_true", help="gate pass to failure/error")
    parser.add_argument("--fail-on-skip", action="store_true", help="gate known non-skipped to skipped")
    parser.add_argument("--fail-on-slowdown", action="store_true", help="gate matched passing reported timing increases")
    parser.add_argument("--min-base-seconds", default="0.1")
    parser.add_argument("--min-change-seconds", default="0.1")
    parser.add_argument("--change-pct", default="50")
    args = parser.parse_args(argv)
    try:
        policy = TimingPolicy(_number(args.min_base_seconds, "minimum baseline duration"),
                              _number(args.min_change_seconds, "minimum duration change"),
                              _number(args.change_pct, "percentage change"))
        base = read_report(args.baseline, file_root=args.base_file_root,
                           strict_totals=not args.explain_count_mismatch,
                           suite_hostname_is_project=args.suite_hostname_is_project)
        head = read_report(args.candidate, file_root=args.head_file_root,
                           strict_totals=not args.explain_count_mismatch,
                           suite_hostname_is_project=args.suite_hostname_is_project)
        result = compare_reports(base, head, comparable=args.comparable,
                                 comparable_timing=args.comparable_timing, timing=policy, base_revision=args.base_revision,
                                 head_revision=args.head_revision, scope_label=args.scope_label,
                                 explain_count_mismatch=args.explain_count_mismatch)
        code, messages = gate_result(result, fail_on_regression=args.fail_on_regression,
                                     fail_on_missing=args.fail_on_missing,
                                     fail_on_skip=args.fail_on_skip, fail_on_slowdown=args.fail_on_slowdown)
        if args.explain_count_mismatch and (base.summary_mismatches or head.summary_mismatches) and code == 0:
            # Preserve the strict command's incomplete-evidence exit status even
            # when the caller only requests a diagnostic, not a quality gate.
            code = 2
            messages = ["declared aggregate counts disagree with testcase records; observed changes only"]
        result["decision"] = {"exit_code": code, "messages": messages}
        output = (json.dumps(result, ensure_ascii=True, sort_keys=True, indent=2) if args.json
                  else _render(result, code, messages))
        # GitHub's log reader obeys "##[command]" anywhere in a line. Names only appear inside
        # JSON strings here, where the escape decodes to the same text.
        print(output.replace("##[", "#\\u0023["), flush=True)
        return code
    except BrokenPipeError:
        # Avoid a second flush traceback from interpreter shutdown.
        try:
            with open(os.devnull, "w", encoding="utf-8") as sink:
                os.dup2(sink.fileno(), sys.stdout.fileno())
        except (OSError, ValueError):
            pass
        return 2
    except (OSError, ReportError) as exc:
        # OSError can contain private/untrusted paths. Avoid echoing them.
        message = str(exc) if isinstance(exc, ReportError) else "unable to read local report"
        print("coverwhy-tests: " + message.replace("##[", "#\\x23["), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
