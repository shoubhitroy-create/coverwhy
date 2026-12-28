"""Plain-language diagnosis of a coverage comparison. Pure functions, advisory only."""
from __future__ import annotations

from fractions import Fraction
import re
import unicodedata
from typing import List, Optional

MAX_NAMES = 3
MAX_NAME = 160


def _clean(value) -> str:
    """Drop control, bidi/format, surrogate and line-separator characters."""
    return "".join(
        c for c in str(value)
        if unicodedata.category(c)[0] != "C" and unicodedata.category(c) not in ("Zl", "Zp")
    )


def _short(value) -> str:
    text = _clean(value)
    return text if len(text) <= MAX_NAME else "..." + text[-(MAX_NAME - 3):]


def _names(names: List[str]) -> str:
    shown = ", ".join(names[:MAX_NAMES])
    extra = len(names) - MAX_NAMES
    return f"{shown}, and {extra} more" if extra > 0 else shown


def _fixed(value: Fraction, places: int) -> str:
    scale = 10 ** places
    scaled = (value.numerator * scale * 2 + value.denominator) // (2 * value.denominator)
    whole, part = divmod(scaled, scale)
    return f"{whole}.{part:0{places}d}" if places else str(whole)


def _percentages(before: Fraction, after: Fraction):
    """Format two percentages so rounding never hides a change or fakes 0%/100%."""
    if before.denominator == 1 and after.denominator == 1:
        return f"{before.numerator}%", f"{after.numerator}%"
    places = 2
    while places < 12:
        a, b = _fixed(before, places), _fixed(after, places)
        faithful = all(
            value in (0, 100) or Fraction(text) not in (0, 100)
            for value, text in ((before, a), (after, b))
        )
        if faithful and (before == after or a != b):
            break
        places += 1
    return f"{_fixed(before, places)}%", f"{_fixed(after, places)}%"


def _noun(count: int, unit: str) -> str:
    return unit[:-1] if count == 1 else unit


def _tests(count: int) -> str:
    return "1 test" if count == 1 else f"{count} tests"


def _change(label: str, before: int, after: int) -> str:
    delta = f"{after - before:+d}" if after != before else "no change"
    return f"{label}: {before} -> {after} ({delta})."


def _coverage_headline(x, n, y, m, unit, pct, files_differ, counts_differ):
    """Return (code, headline) from exact counts."""
    old, new = Fraction(x, n), Fraction(y, m)
    before_pct, after_pct = pct
    covered = f"covered {unit}"
    if new > old:
        if y <= x:
            tail = "did not increase" if y == x else "went down"
            return "pct_up_no_more_covered", (
                "The percentage increased because less code was measured. "
                f"The number of {covered} {tail}."
            )
        if m < n:
            why = f"More {unit} are covered and less code was measured; both raised the percentage."
        elif m > n:
            why = f"More {unit} are covered, even though more code was measured."
        else:
            why = f"More {unit} are covered ({x} -> {y})."
        return "coverage_up", f"Coverage increased. {why}"
    if new < old:
        if y >= x:
            tail = "did not decrease" if y == x else "went up"
            return "pct_down_no_fewer_covered", (
                "The percentage decreased because more code was measured. "
                f"The number of {covered} {tail}."
            )
        if m > n:
            why = f"Fewer {unit} are covered and more code was measured; both lowered the percentage."
        elif m < n:
            why = (f"Fewer {unit} are covered. Less code was also measured, "
                   "but that did not offset the loss.")
        else:
            why = f"Fewer {unit} are covered ({x} -> {y})."
        return "coverage_down", f"Coverage decreased. {why}"
    if (x, n) != (y, m):
        direction = "more" if m > n else "less"
        if x == y:
            detail = f"{direction} code was measured; the number of {covered} did not change"
        else:
            detail = (f"{'more' if y > x else 'fewer'} {unit} are covered and "
                      f"{direction} code was measured")
        return "unchanged", f"The percentage stayed at {after_pct}, but the counts changed: {detail}."
    if files_differ:
        return "unchanged", "Total coverage did not change, but the list of measured files did."
    if counts_differ:
        return "unchanged", "Total coverage did not change, but counts within files did."
    subject = "Coverage counts" if unit in ("executable lines", "lines") else "Coverage"
    return "unchanged", f"{subject} did not change ({after_pct})."


def _case_name(row) -> str:
    identity = row["identity"]
    prefix = identity.get("classname") or identity.get("file")
    return _short(f"{prefix}::{identity['name']}" if prefix else identity["name"])


def _read_tests(test_report: dict):
    """Return (facts, checks, headline sentences, concern, outcomes changed)."""
    base, head = test_report["baseline"], test_report["candidate"]
    counts = test_report["change_counts"]
    rows = test_report["changes"]
    before, after = base["outcomes"], head["outcomes"]
    failing = after["failure"] + after["error"]

    def named(category):
        return [_case_name(r) for r in rows if r["category"] == category]

    facts = [_change("Test records", base["records"], head["records"])]
    checks: List[str] = []
    sentences: List[str] = []

    def add(category, text):
        if counts[category]:
            facts.append(f"{text}: {counts[category]} ({_names(named(category))}).")

    add("regression", "Passed before, now failing")
    add("newly_skipped", "Newly skipped")
    add("baseline_only", "Only in the older test report")
    add("candidate_only", "Only in the newer test report")
    add("persistent_failure", "Failing in both")
    add("failure_kind_changed", "Changed between failure and error")
    add("recovered", "Failing before, now passing")
    add("resumed", "Skipped before, not skipped now")
    add("ambiguous_identity", "Could not be matched reliably (duplicate or incomplete identity)")

    def add_newer(text, statuses, categories=None):
        """Name newer-run records with these outcomes, one entry per record."""
        names = []
        for r in rows:
            if categories is None or r["category"] in categories:
                records = r["head_records"] if "head_records" in r else [r["head"]]
                names += [_case_name(r)] * sum(bool(x) and x["status"] in statuses for x in records)
        if names:
            facts.append(f"{text}: {len(names)} ({_names(names)}).")

    failed = ("failure", "error")
    add_newer("Failing in the newer run without a matched older result", failed,
              ("candidate_only", "ambiguous_identity"))
    add_newer("Failing in the newer run, older outcome unknown", failed, ("unknown_outcome",))
    add_newer("Outcome unknown in the newer run (for example retried)", ("unknown",))
    facts.append(f"Newer test run: {after['passed']} passed, {failing} failing, "
                 f"{after['skipped']} skipped, {after['unknown']} unknown.")

    mismatched = bool(base.get("summary_mismatches") or head.get("summary_mismatches"))
    if mismatched:
        facts.append("A test report's own totals disagree with the tests it lists; the listed tests are used.")
        checks.append("Some test tools count retries, subtests or skipped tests differently. "
                      "Check the test log if the numbers matter.")
    if not head["records"]:
        sentences.append("The newer test report contains no tests.")
        checks.append("Confirm the tests actually ran and the right report file was given.")
    if not base["records"]:
        checks.append("The older test report contains no tests, so test changes cannot be judged.")
    if counts["regression"]:
        n = counts["regression"]
        sentences.append(f"{_tests(n)} that passed before now {'fails' if n == 1 else 'fail'}.")
    elif failing:
        sentences.append(f"{_tests(failing)} {'fails' if failing == 1 else 'fail'} in the newer run.")
    if failing:
        checks.append("Look at the failing tests first; a failing run may give incomplete coverage.")
    skipped_up = after["skipped"] > before["skipped"]
    if counts["newly_skipped"]:
        n = counts["newly_skipped"]
        sentences.append(f"{_tests(n)} {'is' if n == 1 else 'are'} newly skipped.")
    elif skipped_up:
        n = after["skipped"] - before["skipped"]
        sentences.append(f"The newer run has {n} more skipped test record{'' if n == 1 else 's'}.")
    if counts["newly_skipped"] or skipped_up:
        checks.append("Confirm the additional skipped tests are intended.")
    if counts["ambiguous_identity"]:
        checks.append("Some tests share a name or lack a class or file, so their changes cannot be matched; "
                      "compare them by hand.")
    absent = counts["baseline_only"]
    if absent and head["records"]:
        sentences.append(f"{_tests(absent)} from the older report "
                         f"{'is' if absent == 1 else 'are'} not in the newer one.")
    if absent:
        checks.append("Check whether tests missing from the newer report were renamed, moved or not run.")
    if after["unknown"]:
        checks.append("Some test outcomes are unknown (for example retries); check the test logs.")

    matched = test_report["scope"]["matched_identities"]
    old, new = (r["records"] - r["duplicate_records"] + r["duplicate_identities"] for r in (base, head))
    smaller = min(old, new)
    # Measured against the smaller report, so added tests alone do not count as a mismatch.
    # A single unmatched test is already fully described by the other sentences.
    unreliable = smaller >= 2 and 2 * matched < smaller
    if unreliable:
        checks.append("Make both test reports name tests the same way before relying on test changes.")
        parts = {"suite": "suite names", "classname": "class names", "file": "file paths"}
        differs = {part for r in test_report["possible_identity_changes"] for part in r["differs"]}
        if differs:
            hint = " and ".join(text for part, text in parts.items() if part in differs)
            checks.append(f"Hint only: {hint} differ between some unmatched tests that share names. "
                          "This does not show they are the same tests.")

    def timestamped(category):
        return any(re.search(r"-[0-9]{14}\Z", suite["name"])
                   for r in rows if r["category"] == category for suite in r["identity"]["suite"])

    if timestamped("baseline_only") and timestamped("candidate_only"):
        checks.append("Unmatched suite names end in 14 digits, which may be a run time. With "
                      "unittest-xml-reporting, use --outsuffix ci on both runs.")

    new_bad = any(
        r["category"] == "candidate_only" and r["head"]["status"] != "passed" for r in rows
    )
    concern = bool(
        failing or after["unknown"] or skipped_up or new_bad or absent
        or counts["newly_skipped"] or not head["records"] or not base["records"]
        or head["records"] < base["records"] or counts["ambiguous_identity"]
        or unreliable
        # Equal mismatch counts do not establish equal declared outcomes.
        # The testcase list can hide a skip/failure even in both reports.
        or mismatched
    )
    changed = before != after or any(counts[k] for k in (
        "regression", "recovered", "newly_skipped", "resumed", "failure_kind_changed",
        "baseline_only", "candidate_only"))
    if not (changed or concern or mismatched or counts["ambiguous_identity"]):
        facts = [f"Test outcomes: no changes seen across {head['records']} records."]
    facts.append(f"Tests matched between the two test reports: {matched} "
                 f"(older report: {old}, newer report: {new}).")
    sentences = sentences[:2]
    if unreliable:
        count = f"Only {matched} of {smaller}" if matched else "None of the"
        sentences = [f"{count} tests could be matched between the two test reports, "
                     "so test changes are not reliable."] + sentences[:1]
    if mismatched:
        sentences.append("Test-report totals disagree with listed records; test changes are uncertain.")
    return facts, checks, sentences, concern, changed


# The parser's typed incomplete reasons are authoritative. Recognise only
# explicit ambiguity/contradiction notes; benign notes (for example a legacy
# empty module, or separate same-named paths reconciled to the report totals)
# do not in themselves invalidate the reported counts.
_UNCERTAIN_COVERAGE_NOTES = (
    "disagrees with line records",
    "but line records give",
    "classes were merged by filename, though they could be different files",
    "records may come from different source versions",
    "been joined mid-line, so lines can be lost or counted under the wrong file",
    "report-level counters disagree with recorded source evidence",
    "grouped modules have unresolved source-root identity",
)
COVERAGE_EVIDENCE_WARNING = (
    "Coverage evidence is incomplete or inconsistent; observed counts do not "
    "establish a reliable coverage change."
)


def coverage_evidence_uncertain(report: dict) -> bool:
    return bool(any(report.get("incomplete", {}).values()) or
                any(phrase in note for note in report.get("notes", ()) for phrase in _UNCERTAIN_COVERAGE_NOTES))


def diagnose(report: dict, test_report: Optional[dict] = None) -> dict:
    """Diagnose a pair report from coverwhy.compare(), optionally with test changes."""
    if report.get("mode") is not None or "before" not in report or "after" not in report:
        raise ValueError("diagnosis needs a comparison of one base and one head report")
    x, n = report["before"]
    y, m = report["after"]
    unit = report.get("unit", "statements")
    rows = report.get("files", [])
    base_only = [r for r in rows if r["scope"] == "base-only"]
    head_only = [r for r in rows if r["scope"] == "head-only"]
    both = [r for r in rows if r["scope"] == "both"]
    excluded = report.get("excluded_before", 0), report.get("excluded_after", 0)
    files_differ = bool(report.get("scope_changed") or base_only or head_only)
    moved = any(r["before"][1] != r["after"][1] for r in both)
    scope_changed = files_differ or n != m or moved or excluded[0] != excluded[1]

    pct = _percentages(Fraction(100 * x, n), Fraction(100 * y, m))
    code, headline = _coverage_headline(x, n, y, m, unit, pct, files_differ, bool(rows))
    uncertain = coverage_evidence_uncertain(report)
    if uncertain:
        headline = COVERAGE_EVIDENCE_WARNING
    facts = [
        f"{'Observed coverage' if uncertain else 'Coverage'}: {pct[0]} -> {pct[1]}.",
        _change(f"Covered {unit}", x, y),
        _change(f"Measured {unit}", n, m),
    ]
    checks: List[str] = []

    for group, side, key in ((base_only, "base", "before"), (head_only, "head", "after")):
        if group:
            covered = sum(r[key][0] for r in group)
            total = sum(r[key][1] for r in group)
            facts.append(
                f"Files only in the {side} report: {len(group)}, with {covered} of {total} "
                f"{_noun(total, unit)} covered ({_names([_short(r['file']) for r in group])})."
            )
    lower = [r for r in both if r["after"][0] < r["before"][0]]
    if lower:
        facts.append(f"Files in both reports with fewer covered {unit}: {len(lower)} "
                     f"({_names([_short(r['file']) for r in lower])}).")
    if excluded[0] != excluded[1]:
        facts.append(_change("Excluded lines", *excluded))
        checks.append("Review changes to exclusion settings and markers.")
    if files_differ or n != m:
        where = {
            "go": "build tags and package filters",
            "coverage-py": "--source, --omit and exclusion settings",
        }.get(report.get("format", "go"), "include/exclude settings and CI shards")
        checks.append(f"Check that both runs used the same test selection, {where}.")
        checks.append("Check whether the test runner or coverage tool changed version between the runs; "
                      "that can change what is counted.")
    if base_only or head_only:
        checks.append("Check whether files listed on one side only were added, removed, renamed "
                      "or left out of a run.")
    if any(r["after"][0] == 0 for r in lower):
        checks.append("Some files had covered code before and have none now. "
                      "Check that every CI shard and test ran.")
    if lower or y < x:
        checks.append(f"Review the files with fewer covered {unit} in the list below.")
    if uncertain:
        checks.append("Regenerate complete, comparable coverage reports before relying on the observed changes.")
    if report.get("notes"):
        facts.append(f"Report consistency notes: {len(report['notes'])}.")
        checks.append("Read the Note lines in the coverage output.")

    limits = ("Based only on counts in the two coverage reports. It cannot show which code was "
              "added, removed or moved, why the counts differ, or whether the change is safe to merge. "
              "Matching file lists do not show that every CI shard or test ran.")
    if report.get("branch_data_ignored"):
        limits += " Branch coverage is not counted."

    concern = False
    if test_report is None:
        limits += " Test results were not compared."
    else:
        test_facts, test_checks, sentences, concern, changed = _read_tests(test_report)
        facts += test_facts
        checks += test_checks
        if changed and not rows and (x, n) == (y, m) and not scope_changed and not uncertain:
            subject = "Coverage counts" if unit in ("executable lines", "lines") else "Coverage"
            code, headline = "tests_changed_only", f"{subject} did not change, but test results did."
        if sentences:
            headline = " ".join([headline] + sentences)
        limits += (" Test results are shown alongside coverage; they do not show what caused any "
                   "coverage change. A test missing from a report is not proof it was deleted.")

    if uncertain:
        severity = "caution"
    elif code == "coverage_down" and not scope_changed:
        severity = "worse"
    elif scope_changed or concern:
        severity = "caution"
    elif code == "coverage_up":
        severity = "better"
    else:
        severity = "neutral"

    if unit in ("executable lines", "lines") and (x, n) == (y, m) and not rows and not uncertain:
        checks.append("Check the line reports to see whether the same lines ran. Equal counts alone cannot establish that.")
    return {
        "version": 1,
        "code": code,
        "severity": severity,
        "headline": _clean(headline),
        "facts": [_clean(f) for f in facts],
        "checks": [_clean(c) for c in checks],
        "limits": limits,
    }


def render_text(diagnosis: dict) -> str:
    """Render a diagnosis for a terminal; the headline comes first."""
    lines = [f"Diagnosis [{_clean(diagnosis['severity'])}]: {_clean(diagnosis['headline'])}"]
    lines += [f"  {_clean(fact)}" for fact in diagnosis["facts"]]
    if diagnosis["checks"]:
        lines.append("Next checks:")
        lines += [f"  - {_clean(check)}" for check in diagnosis["checks"]]
    lines.append(f"Limits: {_clean(diagnosis['limits'])}")
    return "\n".join(lines)
