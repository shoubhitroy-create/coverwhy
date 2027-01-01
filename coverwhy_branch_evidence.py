"""Native branch evidence: taken branch outcomes / reported branch outcomes.

This is not line coverage and not "fully covered" lines. What one "outcome" is
depends on the producer (gcov jumps, coverage.py line-to-line arcs, JaCoCo
bytecode jumps, Istanbul operands, V8 blocks), so numbers from different
producers are not comparable.

Each file gets one status:

* ``measured``: the counts can be used. Both dictionaries empty means the
  report positively shows that the file has no branches.
* ``unavailable``: the report gives no way to know.
* ``invalid``: the report contradicts itself about this file.

Unknown is never zero, complete or passing: ``branch_totals`` refuses anything
that is not ``measured``.

``# pragma: no branch`` in coverage.py counts an exit it did not record as
covered, so its JSON and LCOV summaries exceed the listed arcs. Such files are
``invalid`` here.
"""
from __future__ import annotations

from fractions import Fraction
import hashlib
from typing import Any, Optional

import cobertura
import coverwhy
import lcov
import pydiff
from coverwhy_branch_diff import _BLOCK, _canonical_branch_id
from coverwhy_cobertura_branch import _CONDITION, _branch_pair
from coverwhy_java_line_profiles import parse_java_line_profile
from coverwhy_python_branch import _arcs

FORMATS = ("lcov", "coverage-py", "cobertura", "jacoco", "jacoco-grouped")
MEASURED, UNAVAILABLE, INVALID = "measured", "unavailable", "invalid"

Evidence = dict[str, Any]

_PRAGMA_HINT = " (coverage.py does this for '# pragma: no branch' lines; truncation looks the same)"


def _measured(outcomes: Optional[dict] = None, aggregates: Optional[dict] = None) -> Evidence:
    return {"status": MEASURED, "reason": None, "outcomes": outcomes or {}, "aggregates": aggregates or {}}


def _refused(status: str, reason: str) -> Evidence:
    return {"status": status, "reason": reason, "outcomes": {}, "aggregates": {}}


# LCOV

class _Section:
    def __init__(self) -> None:
        self.ids: dict[tuple[int, str], bool] = {}
        self.summary: dict[str, int] = {}
        self.error: Optional[str] = None

    def brda(self, value: str) -> None:
        fields = value.split(",")
        if len(fields) < 4:
            self.error = "malformed BRDA record"
            return
        number = lcov._line_number(fields[0])
        block = _BLOCK.fullmatch(fields[1])
        taken = fields[-1]
        if number is None or block is None or (taken != "-" and not lcov._is_number(taken)):
            self.error = "invalid BRDA line, block or count"
            return
        try:
            branch = _canonical_branch_id(",".join(fields[2:-1]))
        except ValueError:
            self.error = "unsupported BRDA branch identifier"
            return
        key = (number, f"{block[1]}{int(block[2])},{branch}")
        if key in self.ids:
            self.error = f"duplicate BRDA identity on line {number}"
        self.ids[key] = taken != "-" and int(taken) > 0

    def count(self, tag: str, value: str) -> None:
        if tag in self.summary or not lcov._is_number(value):
            self.error = f"repeated or invalid {tag} record"
        else:
            self.summary[tag] = int(value)

    def evidence(self) -> Evidence:
        if self.error:
            return _refused(INVALID, self.error)
        actual = {"BRF": len(self.ids), "BRH": sum(self.ids.values())}
        for tag, claimed in self.summary.items():
            if claimed != actual[tag]:
                return _refused(INVALID, f"{tag} says {claimed} but BRDA records give {actual[tag]}" + _PRAGMA_HINT)
        if self.ids and len(self.summary) != 2:
            return _refused(UNAVAILABLE, "BRDA records without BRF and BRH; completeness cannot be checked")
        if not self.ids and "BRF" not in self.summary:
            return _refused(UNAVAILABLE, "no BRDA or BRF records for this file")
        return _measured(dict(self.ids))


def _lcov(data: bytes) -> dict[str, Evidence]:
    text = data.decode("utf-8-sig")
    checksums: dict = {}
    profile, lines, uncertain = lcov.parse_lcov_lines(text, check_source_versions=True, line_checksums=checksums)
    return _validated_lcov_metrics(text, profile, lines, uncertain, checksums)


def _validated_lcov_metrics(text: str, profile: coverwhy.Profile, lines: dict,
                            uncertain: frozenset, checksums: dict) -> dict[str, Evidence]:
    """Consume only exact text, lines and checksums from successful LCOV validation."""
    checksum_tokens: dict[str, dict[int, str]] = {}
    aliases: dict[tuple[str, int], str] = {}
    checksum_conflicts: set[str] = set()
    for (raw, number), checksum in checksums.items():
        alias = raw.replace("\\", "/")
        token = hashlib.sha256(checksum.encode("utf-8")).hexdigest()
        checksum_tokens.setdefault(raw, {})[number] = token
        if aliases.setdefault((alias, number), token) != token:
            checksum_conflicts.add(alias)
    sections: dict[str, list[_Section]] = {}
    versions: dict[str, str] = {}
    literal_version_tokens: dict[str, str] = {}
    version_conflicts: set[str] = set()
    path = ""
    section = _Section()
    section_lines: dict[int, bool] = {}
    for raw in text.lstrip("\ufeff").split("\n"):
        line = raw.rstrip("\r")
        if line.startswith("#"):
            continue
        tag, colon, value = line.partition(":")
        if tag == "SF" and colon:
            path, section, section_lines = value, _Section(), {}
        elif tag == "VER" and path and value.strip():
            # Match the line parser's conservative slash-alias conflict check.
            # An explicit version is producer metadata, not source authentication.
            key, declared = path.replace("\\", "/"), value.rstrip(" \t")
            if versions.setdefault(key, declared) != declared:
                version_conflicts.add(key)
            if path not in literal_version_tokens:
                # Do not borrow a version from a different literal path.
                # Keep only a comparison token, not the raw metadata.
                literal_version_tokens[path] = hashlib.sha256(declared.encode("utf-8")).hexdigest()
        elif tag == "DA":
            # The line parser has validated the records. Keep hit evidence
            # only for this section so another shard cannot hide a conflict.
            fields = value.rstrip(" \t").split(",")
            number = lcov._line_number(fields[0])
            if number is not None:
                section_lines[number] = section_lines.get(number, False) or int(fields[1]) > 0
        elif tag == "BRDA":
            section.brda(value.rstrip(" \t"))
        elif tag in ("BRF", "BRH"):
            section.count(tag, value.rstrip(" \t"))
        elif not colon and line.rstrip(" \t") == "end_of_record":
            missed = sorted({number for (number, _), hit in section.ids.items()
                             if hit and section_lines.get(number) is False})
            if missed and section.error is None:
                section.error = f"branch taken on line {missed[0]}, which DA records as not executed in this section"
            sections.setdefault(path, []).append(section)
            path = ""
            section_lines = {}

    incomplete = dict(profile.incomplete)
    result = {}
    for path in lines:
        found = [s.evidence() for s in sections[path]]
        bad = [e for e in found if e["status"] == INVALID] or [e for e in found if e["status"] != MEASURED]
        if path.replace("\\", "/") in version_conflicts:
            ev = _refused(INVALID, "conflicting declared LCOV source versions")
        elif path.replace("\\", "/") in checksum_conflicts:
            ev = _refused(INVALID, "conflicting line checksums for possible aliases of the same source")
        elif bad:
            ev = bad[0]
        elif path in incomplete:
            ev = _refused(INVALID, "line records are missing (LF disagrees with DA)")
        elif path in uncertain:
            if len(found) > 1 and lcov._source_path_style(path) == "relative":
                ev = _refused(UNAVAILABLE, "relative path repeats; it may name different files")
            else:
                ev = _refused(INVALID, "conflicting line checksums; records come from different sources")
        elif any(e["outcomes"].keys() != found[0]["outcomes"].keys() for e in found):
            ev = _refused(UNAVAILABLE, "repeated sections list different branch identities")
        else:
            outcomes = {key: any(e["outcomes"][key] for e in found) for key in found[0]["outcomes"]}
            missed = sorted({number for (number, _), hit in outcomes.items()
                             if hit and lines[path].get(number) is False})
            if missed:
                ev = _refused(INVALID, f"branch taken on line {missed[0]}, which DA records as not executed")
            elif not outcomes:
                # Zero-only LCOV sections are also emitted without branch
                # instrumentation. BRDA in another source does not establish
                # that every source (possibly from another input) was measured.
                ev = _refused(UNAVAILABLE, "no BRDA for this source; branch collection may have been off")
            else:
                ev = _measured(outcomes)
                if path in literal_version_tokens:
                    ev["source_version_sha256"] = literal_version_tokens[path]
                if path in checksum_tokens:
                    ev["line_checksum_sha256"] = checksum_tokens[path]
        result[path] = ev
    return result


# coverage.py JSON

def _counts(summary: Any) -> Optional[tuple[int, int, int]]:
    if not isinstance(summary, dict):
        return None
    found = [summary.get(key) for key in ("num_branches", "covered_branches", "missing_branches")]
    if any(type(n) is not int or n < 0 for n in found):
        return None
    return found[0], found[1], found[2]  # type: ignore[return-value]


def _branch_percent_matches(summary: dict, counts: tuple[int, int, int]) -> bool:
    # The optional raw branch-only percentage is separate from the blended
    # percent_covered and rounded display string. It corroborates the native
    # arc counts; it must not override them or prove branch instrumentation.
    field = "percent_branches_covered"
    if field not in summary:
        return True
    actual = summary[field]
    if type(actual) not in (int, float) or not 0 <= actual <= 100:
        return False
    reported, covered, _ = counts
    # coverage.py uses 100.0 for a zero denominator; policy still reports
    # not_applicable rather than converting this convention into a score.
    expected = (100.0 * covered) / reported if reported else 100.0
    return abs(actual - expected) <= 1e-9


def _python_file(entry: dict, known: Any) -> Evidence:
    if "executed_branches" not in entry or "missing_branches" not in entry:
        return _refused(UNAVAILABLE, "branch arc lists are absent")
    try:
        hit, miss = _arcs(entry["executed_branches"]), _arcs(entry["missing_branches"])
    except ValueError as error:
        return _refused(INVALID, str(error))
    if hit & miss:
        return _refused(INVALID, "an arc is listed as both executed and missing")
    for start, _end in hit | miss:
        if start not in known.executed and start not in known.missing:
            return _refused(INVALID, f"branch arc starts on line {start}, which is not a measured line")
    for start, end in hit:
        if start in known.missing or end in known.missing:
            return _refused(INVALID, f"executed arc {start}->{end} touches a line recorded as not executed")
    counts = _counts(entry.get("summary"))
    if counts is None:
        return _refused(UNAVAILABLE, "file summary has no branch counts; completeness cannot be checked")
    if counts != (len(hit) + len(miss), len(hit), len(miss)):
        return _refused(INVALID, "file summary disagrees with the branch arc lists" + _PRAGMA_HINT)
    if not _branch_percent_matches(entry["summary"], counts):
        return _refused(INVALID, "file summary.percent_branches_covered disagrees with branch counts or is invalid")
    outcomes = {(start, str(end)): True for start, end in hit}
    outcomes.update({(start, str(end)): False for start, end in miss})
    return _measured(outcomes)


def _coverage_py(data: bytes) -> dict[str, Evidence]:
    text = data.decode("utf-8-sig")
    lines = pydiff.parse_coverage_py_lines(text)
    raw = coverwhy._decode_json(text)
    files = raw["files"]
    if raw["meta"].get("branch_coverage") is not True:
        return {path: _refused(UNAVAILABLE, "branch measurement was not enabled") for path in files}
    result = {path: _python_file(entry, lines.files[path]) for path, entry in files.items()}
    # Compare producer totals with producer file summaries: this detects omitted files.
    totals = _counts(raw.get("totals"))
    summaries = [_counts(entry.get("summary")) for entry in files.values()]
    known = [s for s in summaries if s is not None]
    if totals is None or len(known) != len(summaries):
        refusal = _refused(UNAVAILABLE, "report totals cannot be checked against file summaries")
    elif totals != tuple(map(sum, zip(*known))):
        refusal = _refused(INVALID, "report totals disagree with file summaries (files may be omitted)")
    elif not _branch_percent_matches(raw["totals"], totals):
        refusal = _refused(INVALID, "report totals.percent_branches_covered disagrees with branch counts or is invalid")
    else:
        return result
    return {path: ev if ev["status"] == INVALID else refusal for path, ev in result.items()}


# Cobertura

class _Cobertura(cobertura._Reader):
    """The line reader, also keeping class-level condition counts."""

    def __init__(self, data: bytes) -> None:
        super().__init__(data)
        self.totals: dict[str, str] = {}
        self.pairs: dict[str, dict[int, tuple[int, int]]] = {}
        self.flagged: dict[str, set[int]] = {}
        self.invalid: dict[str, str] = {}
        self.ambiguous: dict[str, str] = {}
        self.covered = self.total = 0
        self.uncounted = False
        self.current: dict[int, tuple[int, int]] = {}
        self.current_seen: set[int] = set()
        self.methods: dict[int, tuple[int, int]] = {}

    def start(self, name: str, attrs: dict[str, str]) -> None:
        if not self.stack:
            self.totals = {key: attrs[key] for key in ("branches-covered", "branches-valid", "branch-rate")
                           if key in attrs}
        super().start(name, attrs)

    def begin_class(self, attrs: dict[str, str]) -> None:
        super().begin_class(attrs)
        self.current, self.methods, self.current_seen = {}, {}, set()

    def line(self, attrs: dict[str, str]) -> None:
        super().line(attrs)
        number = int(attrs["number"])
        found: Optional[tuple[int, int]] = None
        try:
            pair = _branch_pair(attrs)  # (covered, missed)
            if pair is not None:
                found = pair[0], pair[0] + pair[1]
        except ValueError as error:
            self.invalid[self.filename] = f"line {number}: {error}"
            # Keep the stated counts so the report-level sum can still be checked.
            match = _CONDITION.fullmatch(attrs.get("condition-coverage", ""))
            if match and int(match[2]) <= int(match[3]):
                found = int(match[2]), int(match[3])
            else:
                self.uncounted = True
        if self.stack[-3] != "class":
            if found is not None:
                # Method lines mirror class coverage, not extra outcomes.
                # Each method's covered AND missed counts bound the class.
                # A later mirror must never erase an earlier stronger bound.
                covered, total = found
                prior = self.methods.get(number, (0, 0))
                self.methods[number] = max(prior[0], covered), max(prior[1], total - covered)
            return
        if number in self.current_seen and (found is not None or number in self.current):
            self.invalid[self.filename] = f"line {number}: duplicate branch records in one class"
        self.current_seen.add(number)
        if found is not None:
            self.covered += found[0]
            self.total += found[1]
            self.current[number] = found

    def end(self, name: str) -> None:
        if self.stack[-1] == "class":
            path = self.filename
            if self.method_lines and not self.class_lines:
                self.ambiguous[path] = "only method-level line records; no class-level branch evidence"
            for number, (covered, missed) in self.methods.items():
                pair = self.current.get(number)
                if pair is None or pair[0] < covered or pair[1] - pair[0] < missed:
                    self.invalid[path] = f"line {number}: method branch records exceed class records"
            merged = self.pairs.setdefault(path, {})
            flagged = self.flagged.setdefault(path, set())
            for number in self.class_lines:
                if (number in merged and number in flagged) or (number in self.current and number in flagged):
                    self.ambiguous[path] = f"line {number}: branch counts in several classes cannot be combined"
            merged.update(self.current)
            flagged.update(self.class_lines)
        super().end(name)


def _cobertura_report_error(reader: _Cobertura) -> Optional[tuple[str, str]]:
    """Return (status, reason) if the report-level counts cannot vouch for any file."""
    covered = reader.totals.get("branches-covered", "")
    total = reader.totals.get("branches-valid", "")
    if not cobertura._DIGITS.match(covered) or not cobertura._DIGITS.match(total):
        return UNAVAILABLE, "no report-level branch counts"
    if reader.uncounted:
        return UNAVAILABLE, "another file has unreadable branch counts, so report totals cannot be checked"
    if (int(covered), int(total)) != (reader.covered, reader.total):
        return INVALID, "report-level branch counts disagree with line records"
    if not reader.total:
        return UNAVAILABLE, "no branches anywhere in the report; branch measurement may have been off"
    rate = reader.totals.get("branch-rate")
    if rate is not None and (not cobertura._RATE.match(rate)
                             or abs(Fraction(rate) - Fraction(reader.covered, reader.total))
                             > cobertura._RATE_TOLERANCE):
        return INVALID, "report-level branch-rate disagrees with branch counts"
    return None


def _cobertura(data: bytes) -> dict[str, Evidence]:
    reader = _Cobertura(data)
    profile, lines, uncertain = cobertura._parse_cobertura(data, reader)
    report = _cobertura_report_error(reader)
    incomplete = dict(profile.incomplete)
    result = {}
    for path in lines:
        if path in reader.invalid:
            ev = _refused(INVALID, reader.invalid[path])
        elif path in incomplete:
            ev = _refused(INVALID, incomplete[path])
        elif report:
            ev = _refused(*report)
        elif path in uncertain or path in reader.ambiguous:
            ev = _refused(UNAVAILABLE, reader.ambiguous.get(path, "path may name files under different source roots"))
        else:
            ev = _measured(aggregates=dict(reader.pairs.get(path, {})))
        result[path] = ev
    return result


# JaCoCo

def _jacoco(data: bytes, *, grouped_paths: bool = False) -> dict[str, Evidence]:
    parsed = parse_java_line_profile(data, "jacoco", grouped_paths=grouped_paths)
    mismatch = any(note.startswith(("report-level counters disagree", "group-level counters disagree"))
                   for note in parsed.profile.notes)
    incomplete = dict(parsed.profile.incomplete)
    result = {}
    for path, lines in parsed.lines.items():
        branches = parsed.branches[path]
        missed = sorted(number for number, (covered, _) in branches.items() if covered and not lines.get(number))
        if mismatch:
            ev = _refused(INVALID, "report-level counters disagree with sourcefile records")
        elif path in incomplete:
            ev = _refused(INVALID, incomplete[path])
        elif missed:
            ev = _refused(INVALID, f"line {missed[0]}: branch covered but no instruction executed")
        elif path in parsed.uncertain:
            ev = _refused(UNAVAILABLE, "grouped modules leave the source file identity unresolved")
        elif (path in parsed.branch_incomplete or not parsed.instruction_scope_complete
              or (grouped_paths and not parsed.grouped_branch_scope_complete)):
            ev = _refused(UNAVAILABLE, "summary counters are missing; completeness cannot be checked")
        elif not lines:
            ev = _refused(UNAVAILABLE, "no line records for this source file")
        else:
            ev = _measured(aggregates={nr: (c, c + m) for nr, (c, m) in branches.items()})
        result[path] = ev
    return result


def parse_branches(data: bytes, fmt: str) -> dict[str, dict[str, Evidence]]:
    """Return ``{"files": {report path: evidence}}``.

    Paths are exactly the keys of the matching line parser. Raises ValueError
    if the report as a whole is malformed, truncated or not of this format.
    """
    parsers = {"lcov": _lcov, "coverage-py": _coverage_py, "cobertura": _cobertura, "jacoco": _jacoco,
               "jacoco-grouped": lambda raw: _jacoco(raw, grouped_paths=True)}
    if fmt not in parsers:
        raise ValueError(f"unsupported branch format {fmt!r}; expected one of {', '.join(FORMATS)}")
    if not isinstance(data, bytes) or len(data) > coverwhy.MAX_REPORT_BYTES:
        raise ValueError("branch report must be bytes within the report size limit")
    return {"files": parsers[fmt](data)}


def merge_branches(a: Evidence, b: Evidence) -> tuple[Evidence, Optional[str]]:
    """OR two shards of one file. A returned reason means they cannot be combined.

    The caller must know that both shards measured the same source with the
    same tool and settings; equal identities do not prove it. Conflicting known
    LCOV source declarations or line checksums refuse OR; absent versions or checksums do not authenticate a
    source. Folding three or
    more aggregate shards can depend on order, but only between a result and
    "cannot combine", never between two different results.
    """
    for status in (INVALID, UNAVAILABLE):
        for ev in (a, b):
            if ev["status"] == status:
                reason = ev["reason"] or f"a shard is {status}"
                return _refused(status, reason), reason
    a_version, b_version = a.get("source_version_sha256"), b.get("source_version_sha256")
    if a_version and b_version and a_version != b_version:
        reason = "conflicting declared LCOV source versions"
        return _refused(INVALID, reason), reason

    a_checksum, b_checksum = a.get("line_checksum_sha256", {}), b.get("line_checksum_sha256", {})
    if any(a_checksum[n] != b_checksum[n] for n in a_checksum.keys() & b_checksum.keys()):
        reason = "conflicting LCOV line checksums"
        return _refused(INVALID, reason), reason

    def cannot(reason: str) -> tuple[Evidence, str]:
        return _refused(UNAVAILABLE, reason), reason

    if a["outcomes"].keys() != b["outcomes"].keys():
        return cannot("shards report different branch identities")
    if a["aggregates"].keys() != b["aggregates"].keys():
        return cannot("shards report different branch lines")
    aggregates = {}
    for number, (covered, total) in a["aggregates"].items():
        other, other_total = b["aggregates"][number]
        if total != other_total:
            return cannot(f"line {number}: shards report different branch totals")
        if min(covered, other) != 0 and max(covered, other) != total:
            return cannot(f"line {number}: two partial counts do not say which outcomes were taken")
        aggregates[number] = (max(covered, other), total)
    outcomes = {key: hit or b["outcomes"][key] for key, hit in a["outcomes"].items()}
    merged = _measured(outcomes, aggregates)
    if a_version or b_version:
        # An unversioned shard cannot erase a known comparison token.
        merged["source_version_sha256"] = a_version or b_version
    if a_checksum or b_checksum:
        merged["line_checksum_sha256"] = {**a_checksum, **b_checksum}
    return merged, None


def branch_totals(ev: Evidence, lines: Optional[set[int]] = None) -> tuple[int, int]:
    """Return (taken, reported) outcomes, optionally only for branches on ``lines``.

    Raises ValueError unless the evidence is measured, so that unknown cannot
    be read as (0, 0).
    """
    if ev["status"] != MEASURED:
        raise ValueError(f"branch evidence is {ev['status']}: {ev['reason']}")
    covered = total = 0
    for (number, _), hit in ev["outcomes"].items():
        if lines is None or number in lines:
            covered += hit
            total += 1
    for number, (taken, reported) in ev["aggregates"].items():
        if lines is None or number in lines:
            covered += taken
            total += reported
    return covered, total
