"""Explicit single-report Cobertura condition-outcome aggregate evidence.

The outer class-level line condition-coverage numerator and denominator are
authoritative observations. Nested conditions are not comparable outcome IDs,
and method records are mirrors rather than additional outcomes. The adapter
never unions branch aggregates across classes, reports or source roots.
"""
from __future__ import annotations

from fractions import Fraction
import re
from typing import Optional

from cobertura import _Reader, _parse_cobertura, _DIGITS, _RATE, _RATE_TOLERANCE, _fail
from coverwhy import Profile, MAX_REPORT_BYTES

_CONDITION = re.compile(r"([0-9]{1,3}(?:\.[0-9]{1,8})?)%\s*\(\s*([0-9]{1,20})\s*/\s*([0-9]{1,20})\s*\)\Z")


def _branch_pair(attrs: dict[str, str]) -> Optional[tuple[int, int]]:
    flag = attrs.get("branch")
    if flag is not None and flag.lower() not in ("true", "false"):
        _fail("invalid branch flag")
    marked = flag is not None and flag.lower() == "true"
    raw = attrs.get("condition-coverage")
    if not marked and raw is None:
        return None
    if not marked or raw is None:
        _fail("branch line requires branch=true and explicit condition-coverage counts")
    parsed = _CONDITION.fullmatch(raw)
    if parsed is None:
        _fail("condition-coverage must contain a percentage and explicit covered/total counts")
    percent = Fraction(parsed[1])
    covered, total = int(parsed[2]), int(parsed[3])
    if not total or covered > total or percent > 100:
        _fail("invalid branch condition counts")
    # Real coverage.py truncates to whole percent; other producers round.
    # A discrepancy larger than the stated display precision is contradictory.
    places = len(parsed[1].split(".")[1]) if "." in parsed[1] else 0
    actual = Fraction(100 * covered, total)
    if abs(actual - percent) >= Fraction(1, 10 ** places):
        _fail("condition-coverage percentage contradicts explicit branch counts")
    if covered and attrs.get("hits", "").strip("0") == "":
        _fail("covered branch conflicts with an explicitly missed source line")
    return covered, total - covered


class _BranchReader(_Reader):
    def __init__(self, data: bytes) -> None:
        super().__init__(data)
        self.branch_root: dict[str, str] = {}
        self.branch_files: dict[str, dict[int, tuple[int, int]]] = {}
        self.uncertain: set[str] = set()
        self.class_branches: dict[int, tuple[int, int]] = {}
        self.method_branches: dict[int, tuple[int, int]] = {}
        self.class_line_flags: dict[int, bool] = {}
        self.root_covered = 0
        self.root_missed = 0
        self.explicitly_branchless: dict[str, set[int]] = {}
        self.notes: list[str] = []

    def start(self, name: str, attrs: dict[str, str]) -> None:
        if not self.stack:
            self.branch_root = {key: attrs[key] for key in ("branches-covered", "branches-valid", "branch-rate")
                                if key in attrs}
        super().start(name, attrs)

    def begin_class(self, attrs: dict[str, str]) -> None:
        super().begin_class(attrs)
        self.class_branches = {}
        self.method_branches = {}
        self.class_line_flags = {}

    def line(self, attrs: dict[str, str]) -> None:
        super().line(attrs)  # identical existing line validation and aggregation
        nr = int(attrs["number"])
        pair = _branch_pair(attrs)
        if self.stack[-3] != "class":
            if pair is not None:
                current = self.method_branches.get(nr, (0, 0))
                # Only a bound to detect lost class-side evidence, not a union.
                self.method_branches[nr] = max(current[0], pair[0]), max(current[1], pair[1])
            return
        explicit_false = attrs.get("branch", "").lower() == "false"
        if nr in self.class_line_flags and (pair is not None or nr in self.class_branches):
            self.uncertain.add(self.filename)
        self.class_line_flags[nr] = explicit_false
        if pair is not None:
            self.class_branches[nr] = pair
            self.root_covered += pair[0]
            self.root_missed += pair[1]

    def end(self, name: str) -> None:
        if self.stack[-1] == "class":
            current = self.branch_files.setdefault(self.filename, {})
            explicit = self.explicitly_branchless.setdefault(self.filename, set())
            explicit.update(nr for nr, flag in self.class_line_flags.items() if flag)
            if self.method_lines and not self.class_lines:
                self.uncertain.add(self.filename)  # method-only fallback has no class aggregate evidence
            for nr, bound in self.method_branches.items():
                pair = self.class_branches.get(nr)
                if pair is None or pair[0] < bound[0] or pair[1] < bound[1]:
                    self.uncertain.add(self.filename)
            for nr, pair in self.class_branches.items():
                if nr in current:
                    self.uncertain.add(self.filename)
                    # Never OR or add aggregates with unresolved outcome IDs.
                else:
                    current[nr] = pair
        super().end(name)

    def verify_summary(self) -> None:
        raw_covered = self.branch_root.get("branches-covered")
        raw_total = self.branch_root.get("branches-valid")
        if raw_covered is None or raw_total is None:
            self.uncertain.update(self.files)
            self.notes.append("missing report-level branch counts")
            return
        if not _DIGITS.fullmatch(raw_covered) or not _DIGITS.fullmatch(raw_total):
            _fail("invalid report-level branch counts")
        covered, total = int(raw_covered), int(raw_total)
        if covered > total:
            _fail("report-level covered branches exceed measured branches")
        raw_rate = self.branch_root.get("branch-rate")
        if raw_rate is not None:
            if not _RATE.fullmatch(raw_rate) or not 0 <= Fraction(raw_rate) <= 1:
                _fail("invalid report-level branch rate")
            if total and abs(Fraction(raw_rate) - Fraction(covered, total)) > _RATE_TOLERANCE:
                self.uncertain.update(self.files)
                self.notes.append("report-level branch rate contradicts explicit counts")
        if (covered, total) != (self.root_covered, self.root_covered + self.root_missed):
            self.uncertain.update(self.files)
            self.notes.append("report-level branch counts disagree with class-line records")
        if not total:
            # Coverage.py with branch measurement disabled can emit 0/0; absent
            # per-line branch flags cannot establish explicit branchlessness.
            for path, lines in self.files.items():
                if set(lines) - self.explicitly_branchless.get(path, set()):
                    self.uncertain.add(path)


def parse_cobertura_branch_lines(data: bytes | str) -> tuple[Profile, dict[str, dict[int, bool]],
                                                              dict[str, dict[int, tuple[int, int]]], frozenset[str]]:
    """Read validated line maps and separate condition aggregate pairs."""
    if isinstance(data, str):
        if len(data) > MAX_REPORT_BYTES:
            raise ValueError("Cobertura report exceeds byte limit")
        data = data.encode("utf-8")
    if not isinstance(data, bytes) or len(data) > MAX_REPORT_BYTES:
        raise ValueError("invalid or oversized Cobertura report")
    reader = _BranchReader(data)
    profile, lines, ambiguous = _parse_cobertura(data, reader)
    reader.verify_summary()
    profile = profile._replace(notes=profile.notes + tuple(reader.notes))
    return profile, lines, reader.branch_files, frozenset(reader.uncertain) | ambiguous
