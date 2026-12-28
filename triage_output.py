"""Offline report views for CoverWhy CI log report schema v1.

All renderers project onto the fixed marker catalog and bounded integers, never
interpolating arbitrary report text, paths, tool names or log excerpts. Accepts
structured report data only. The command reads JSON from stdin and writes to
stdout; it does not open or create output files, post comments or run checks.
"""
from __future__ import annotations

import argparse
import html
import json
import os
import sys
from dataclasses import dataclass
from typing import Any, NoReturn, Optional, Sequence

from log_classify import MARKERS

MAX_REPORT_BYTES = 512 * 1024
MAX_LINES = 100_000
MAX_REFS = 8
MAX_MARKDOWN_ROWS = 8

_FACT_LIMIT = ("Matching lines are not unique test failures. Job outcome and cause are unknown; "
               "read the corresponding local log and CI result.")
_COMPARE_LIMIT = ("Different marker counts do not prove a change in test outcomes. "
                  "Compare the same job, steps and verbosity; scope has not been verified.")
_SHARE_LIMIT = ("Review before sharing. Names and raw text are withheld, but categories and counts "
                "can reveal internal activity. Redaction is best effort, not anonymization.")
_SUPPORT_SCHEMA = "coverwhy-ci-log-support"
_FORMATS = ("card", "markdown", "html", "checks", "support", "preview-support")

_CHECKS = {
    "dependency": "Check the missing package or module against the declared dependencies and lockfile; "
                  "verify the job used the intended interpreter or toolchain environment.",
    "build": "Inspect the first concrete diagnostic in the build step before the generic build summary; "
             "check the configured build task and compare inputs with the last known run.",
    "permission": "Check which operation was denied and the job identity, path access or token scope. "
                  "Do not broaden permissions without understanding the required access.",
    "timeout": "Compare the affected operation and timeout setting with a comparable run; distinguish "
               "a job deadline from a network operation timeout.",
    "resource": "Check runner storage, memory and resource-limit evidence around the marker; "
                "distinguish process exhaustion from an externally terminated job.",
    "compile": "Inspect the first compiler diagnostic in context; compare source, compiler version "
               "and build configuration with the expected inputs.",
    "network": "Check whether DNS, service availability or runner network policy explains the recorded "
               "error; verify the endpoint privately without exposing credentials.",
    "test": "Open the actual test report and inspect the failing test, retries and skip/error status; "
            "do not infer the number of failing tests from log line counts.",
    "runtime": "Inspect the exception or panic context and relevant inputs; check whether a retry "
               "changed the outcome.",
    "exit": "Identify the process associated with the nonzero exit marker and inspect its earlier "
            "diagnostics; the code alone does not explain the failure.",
    "annotation": "Read the annotation alongside the step output; confirm whether it reports a "
                  "tool error, a deliberate negative test or another diagnostic.",
}
_FALLBACK_CHECK = ("Check the final job status and obtain the full local step log. "
                   "A missing recognized marker does not mean the run passed.")
_OTHER_CHECK = ("Inspect the corresponding local log context and confirm the actual job result; "
                "this marker alone cannot establish the reason.")


class ReportError(ValueError):
    """Only fixed descriptions, suitable for displaying without input data."""


def _require(condition: bool) -> None:
    if not condition:
        raise ReportError("Invalid or unsupported CI log report structure.")


def _object(value: Any) -> dict[str, Any]:
    _require(isinstance(value, dict))
    return value


def _array(value: Any, maximum: int) -> list[Any]:
    _require(isinstance(value, list) and len(value) <= maximum)
    return value


def _count(value: Any, maximum: int = MAX_LINES, minimum: int = 0) -> int:
    _require(type(value) is int and minimum <= value <= maximum)
    return value


def _sig(value: Any) -> str:
    _require(isinstance(value, str) and value in MARKERS)
    return value


def _refs(value: Any, count: int, lines: int) -> tuple[int, ...]:
    refs = tuple(_count(n, lines, 1) for n in _array(value, MAX_REFS))
    _require(len(refs) == min(MAX_REFS, count) and sorted(set(refs)) == list(refs))
    return refs


def _check_unique_lines(refs: list[int]) -> None:
    _require(len(set(refs)) == len(refs))


@dataclass(frozen=True)
class Marker:
    signature: str
    candidate: int
    candidate_refs: tuple[int, ...]
    base: Optional[int] = None
    base_refs: tuple[int, ...] = ()

    @property
    def category(self) -> str:
        return MARKERS[self.signature][0]

    @property
    def description(self) -> str:
        return MARKERS[self.signature][1]


@dataclass(frozen=True)
class Slot:
    lines: int
    uninspected: int
    matching: int


@dataclass(frozen=True)
class Facts:
    mode: str
    slots: tuple[Slot, ...]
    markers: tuple[Marker, ...]

    @property
    def comparison(self) -> bool:
        return self.mode == "compare"

    @property
    def partial(self) -> bool:
        return any(slot.uninspected > 0 for slot in self.slots)


def _diagnostic(data: dict[str, Any]) -> Facts:
    lines = _count(data.get("line_count"), minimum=1)
    signals = _object(data.get("signals"))
    missing = _count(signals.get("uninspected_lines"), lines)
    matching = _count(signals.get("matched_lines"), lines - missing)
    unmatched = _count(signals.get("unmatched_lines"), lines - missing - matching)
    _require(unmatched + missing + matching == lines and signals.get("limited") is bool(missing))
    markers = []
    seen = set()
    refs: list[int] = []
    for source in _array(signals.get("clusters"), len(MARKERS)):
        row = _object(source)
        sig = _sig(row.get("signature"))
        _require(sig not in seen and row.get("category") == MARKERS[sig][0])
        seen.add(sig)
        count = _count(row.get("count"), matching, 1)
        pointers = _refs(row.get("line_numbers"), count, lines)
        markers.append(Marker(sig, count, pointers))
        refs.extend(pointers)
    _require(sum(r.candidate for r in markers) == matching)
    _check_unique_lines(refs)
    return Facts("diagnose", (Slot(lines, missing, matching),), tuple(markers))


def _comparison(data: dict[str, Any]) -> Facts:
    base = _count(data.get("base_line_count"), minimum=1)
    candidate = _count(data.get("candidate_line_count"), minimum=1)
    missing_base = _count(data.get("base_uninspected_lines"), base)
    missing_head = _count(data.get("candidate_uninspected_lines"), candidate)
    comparison = _object(data.get("comparison"))
    _require(comparison.get("scope_verified") is False and
             comparison.get("partial") is bool(missing_base or missing_head))
    seen = set()
    markers = []
    base_refs: list[int] = []
    head_refs: list[int] = []
    for source in _array(comparison.get("changes"), len(MARKERS)):
        row = _object(source)
        sig = _sig(row.get("signature"))
        _require(sig not in seen and row.get("category") == MARKERS[sig][0])
        seen.add(sig)
        old = _count(row.get("base_count"), base - missing_base)
        new = _count(row.get("candidate_count"), candidate - missing_head)
        _require(old + new > 0)
        status = ("only_in_candidate" if not old else "only_in_base" if not new else
                  "count_increased" if new > old else "count_decreased" if new < old else "same_count")
        _require(type(row.get("delta")) is int and row["delta"] == new - old and row.get("status") == status)
        b = _refs(row.get("base_line_numbers"), old, base)
        c = _refs(row.get("candidate_line_numbers"), new, candidate)
        markers.append(Marker(sig, new, c, old, b))
        base_refs.extend(b)
        head_refs.extend(c)
    _check_unique_lines(base_refs)
    _check_unique_lines(head_refs)
    bsum = sum(row.base or 0 for row in markers)
    csum = sum(row.candidate for row in markers)
    _require(bsum <= base - missing_base and csum <= candidate - missing_head)
    return Facts("compare", (Slot(base, missing_base, bsum), Slot(candidate, missing_head, csum)), tuple(markers))


def _facts(report: Any) -> Facts:
    data = _object(report)
    _require(type(data.get("schema_version")) is int and data["schema_version"] == 1
             and data.get("advisory_only") is True)
    if data.get("mode") == "diagnose":
        return _diagnostic(data)
    _require(data.get("mode") == "compare")
    return _comparison(data)


def _rank(facts: Facts, changes_only: bool = False) -> list[Marker]:
    rows = list(facts.markers)
    if facts.comparison:
        if changes_only:
            rows = [row for row in rows if row.base != row.candidate]
        return sorted(rows, key=lambda r: (r.base == r.candidate, -abs(r.candidate - (r.base or 0)),
                                           r.candidate == 0, r.signature))
    return sorted(rows, key=lambda r: (-r.candidate, r.signature))


def _slot_line(facts: Facts) -> str:
    if facts.comparison:
        b, c = facts.slots
        return f"Matching lines: {b.matching} base -> {c.matching} candidate; log sizes: {b.lines} -> {c.lines} lines."
    one = facts.slots[0]
    if not one.matching:
        inspected = one.lines - one.uninspected
        return f"No recognized problem markers in {inspected} inspected {'line' if inspected == 1 else 'lines'}."
    line_word = "line" if one.matching == 1 else "lines"
    type_word = "type" if len(facts.markers) == 1 else "types"
    return f"{one.matching} matching {line_word} across {len(facts.markers)} marker {type_word} in a {one.lines}-line log."


def _scope_line(facts: Facts) -> str:
    if facts.comparison:
        b, c = facts.slots
        return f"Uninspected lines: {b.uninspected} base, {c.uninspected} candidate."
    return f"Uninspected lines: {facts.slots[0].uninspected}."


def _quantity(row: Marker) -> str:
    if row.base is None:
        return str(row.candidate)
    return f"{row.base} -> {row.candidate}"


def _location(row: Marker) -> str:
    def numbers(values: tuple[int, ...]) -> str:
        return ", ".join(str(i) for i in values) if values else "none observed"
    if row.base is None:
        return "Log lines " + numbers(row.candidate_refs)
    return "Base lines " + numbers(row.base_refs) + "; candidate lines " + numbers(row.candidate_refs)


def _checks(facts: Facts) -> list[str]:
    # Prioritize categories observed in the candidate, not a guess at causality.
    rows = _rank(facts)
    seen = set()
    answers = []
    for row in rows:
        if row.candidate == 0 or row.category in seen:
            continue
        seen.add(row.category)
        answers.append(f"{row.category}: {_CHECKS.get(row.category, _OTHER_CHECK)}")
    if not answers:
        answers.append(_FALLBACK_CHECK)
    return answers


def _card(facts: Facts) -> str:
    rows = _rank(facts, changes_only=True)
    top = "; ".join(f"{row.signature} ({_quantity(row)})" for row in rows[:2])
    evidence = f"First changes to inspect: {top}." if facts.comparison and top else (
        f"Most observed markers: {top}." if top else
        "No marker count changes observed." if facts.comparison else "No marker evidence to prioritize.")
    if len(rows) > 2:
        evidence += f" {len(rows) - 2} more types in the detailed report."
    return "\n".join((_slot_line(facts), evidence + " " + _scope_line(facts),
                       "Next check: " + _checks(facts)[0],
                       "Advisory only: job outcome, scope and cause are unverified. Review before sharing."))


def _markdown(facts: Facts) -> str:
    # All dynamic inputs are canonical vocabulary or bounded integers. References
    # cannot inject @mentions, GitHub workflow commands, table separators or HTML.
    def esc(value: str) -> str:
        # Explicit conservative character escaping beyond the allowlist boundary.
        return "".join(f"&#{ord(ch)};" if ch in '&<>@#|`*_[]\\' else ch for ch in value)

    rows = _rank(facts)
    output = ["## CI log triage (advisory)", "", esc(_slot_line(facts)), esc(_scope_line(facts)), "",
              "| Observed marker | Matching lines | Example references |",
              "| --- | ---: | --- |"]
    output.extend(f"| {esc(r.signature)} | {esc(_quantity(r))} | {esc(_location(r))} |"
                  for r in rows[:MAX_MARKDOWN_ROWS])
    if not rows:
        output.append("| None recognized | 0 | none observed |")
    if len(rows) > MAX_MARKDOWN_ROWS:
        output.extend(("", f"Showing {MAX_MARKDOWN_ROWS} of {len(rows)} types."))
    output.extend(("", "### Checks to consider", ""))
    output.extend("- " + esc(check) for check in _checks(facts)[:3])
    output.extend(("", esc(_FACT_LIMIT)))
    if facts.comparison:
        output.append(esc(_COMPARE_LIMIT))
    output.extend(("", esc(_SHARE_LIMIT), "", "Confirm final job status and include only reviewer-approved context before posting."))
    return "\n".join(output)


def _html(facts: Facts) -> str:
    esc = html.escape
    rows = _rank(facts)
    rendered = "".join(
        f'<tr><th scope="row">{esc(row.signature)}</th><td>{esc(row.description)}</td>'
        f'<td>{esc(row.category)}</td><td>{esc(_quantity(row))}</td><td>{esc(_location(row))}</td></tr>'
        for row in rows)
    if not rows:
        rendered = '<tr><td colspan="5">No recognized markers. Job status is unverified.</td></tr>'
    advice = "".join(f"<li>{esc(check)}</li>" for check in _checks(facts))
    compare = f"<p>{esc(_COMPARE_LIMIT)}</p>" if facts.comparison else ""
    # Standalone, no remote resources, scripts, forms or editable fields.
    # CSP provides defense in depth. User data is not interpolated in CSS or attributes.
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>CoverWhy CI log triage</title>
<style>
body{{margin:auto;max-width:72rem;padding:1rem;color:#202733;background:#fff;font:1rem/1.6 system-ui,sans-serif}}
header{{border-bottom:2px solid #26394f}} h1,h2{{line-height:1.3}} a{{color:#153f89}}
a:focus-visible,section:focus-visible{{outline:3px solid #1955a0;outline-offset:3px}}
nav a{{display:inline-block;margin:0.2rem 1rem 0.2rem 0}}
.scroll{{overflow:auto}} table{{width:100%;border-collapse:collapse}}
caption{{text-align:left;font-weight:bold}} th,td{{text-align:left;vertical-align:top;padding:.6rem;border:1px solid #66778b;overflow-wrap:anywhere}}
thead th{{background:#e6edf7}} .notice{{border-left:4px solid #785400;padding-left:.8rem;background:#fff4d6}}
@media print{{nav,.skip{{display:none}}body{{max-width:none}}}}
</style></head><body>
<a class="skip" href="#main">Skip to results</a>
<header><h1>CoverWhy CI log triage</h1><p class="notice">Advisory only. Job outcome and cause are unknown.</p></header>
<nav aria-label="Report sections"><a href="#markers">Observed markers</a>
<a href="#checks">Next checks</a><a href="#limits">Limits and privacy</a></nav>
<main id="main" tabindex="-1"><h2>Observed facts</h2><p>{esc(_slot_line(facts))}</p><p>{esc(_scope_line(facts))}</p>
<section id="markers"><h2>Recognized markers</h2><div class="scroll" role="region" aria-label="Marker evidence table" tabindex="0">
<table><caption>Matching log lines, not unique failures</caption><thead><tr>
<th scope="col">Marker</th><th scope="col">Description</th><th scope="col">Category</th>
<th scope="col">Matching lines</th><th scope="col">Example references</th>
</tr></thead><tbody>{rendered}</tbody></table></div></section>
<section id="checks"><h2>Next checks to consider</h2><ul>{advice}</ul></section>
<section id="limits"><h2>Limits and privacy</h2><p>{esc(_FACT_LIMIT)}</p>{compare}<p>{esc(_SHARE_LIMIT)}</p></section>
</main><footer><p>Local report. No automatic upload or posting.</p></footer></body></html>"""


def _support(facts: Facts) -> dict[str, Any]:
    slot_names = ("base", "candidate") if facts.comparison else ("log",)
    slots = {name: {"lines": slot.lines, "uninspected": slot.uninspected, "matching": slot.matching}
             for name, slot in zip(slot_names, facts.slots)}
    markers = [{"signature": row.signature, "counts": {"base": row.base, "candidate": row.candidate}
                if facts.comparison else {"log": row.candidate}}
               for row in sorted(facts.markers, key=lambda r: r.signature)]
    return {"schema": _SUPPORT_SCHEMA, "schema_version": 1, "advisory_only": True, "scope_verified": False,
            "mode": facts.mode, "slots": slots, "markers": markers,
            "interpretation": _FACT_LIMIT,
            "privacy": _SHARE_LIMIT + " This minimized report also omits line references and timings."}


def validate_support(data: Any) -> dict[str, Any]:
    """Validate the exact minimal support schema, not the facts' authenticity.

    No free-text fields or unregistered slots are accepted. Returns a canonical
    copy, not the caller's object. Numeric and marker data can still be sensitive.
    """
    root = _object(data)
    _require(set(root) == {"schema", "schema_version", "advisory_only", "scope_verified", "mode", "slots", "markers",
                           "interpretation", "privacy"})
    _require(root.get("schema") == _SUPPORT_SCHEMA and type(root.get("schema_version")) is int
             and root["schema_version"] == 1 and root.get("advisory_only") is True
             and root.get("scope_verified") is False and root.get("interpretation") == _FACT_LIMIT
             and root.get("privacy") == _SHARE_LIMIT + " This minimized report also omits line references and timings.")
    _require(root.get("mode") in ("diagnose", "compare"))
    mode = root["mode"]
    names = ("base", "candidate") if mode == "compare" else ("log",)
    slots = _object(root.get("slots"))
    _require(set(slots) == set(names))
    views = []
    for name in names:
        slot = _object(slots[name])
        _require(set(slot) == {"lines", "uninspected", "matching"})
        lines = _count(slot.get("lines"), minimum=1)
        unseen = _count(slot.get("uninspected"), lines)
        views.append(Slot(lines, unseen, _count(slot.get("matching"), lines - unseen)))
    seen = set()
    sums = dict.fromkeys(names, 0)
    markers = []
    for source in _array(root.get("markers"), len(MARKERS)):
        row = _object(source)
        _require(set(row) == {"signature", "counts"})
        sig = _sig(row.get("signature"))
        _require(sig not in seen)
        seen.add(sig)
        counts = _object(row.get("counts"))
        _require(set(counts) == set(names))
        for i, name in enumerate(names):
            sums[name] += _count(counts[name], views[i].matching)
        _require(sum(counts.values()) > 0)
        if mode == "compare":
            markers.append(Marker(sig, counts["candidate"], (), counts["base"]))
        else:
            markers.append(Marker(sig, counts["log"], ()))
    _require(all(sums[name] == views[i].matching for i, name in enumerate(names)))
    return _support(Facts(mode, tuple(views), tuple(markers)))


def _preview(data: Any) -> str:
    safe = validate_support(data)
    lines = ["Support report schema valid (structure only; source and accuracy unverified).",
             "Review the exact data below before sharing; this is not an anonymization guarantee.",
             "No file names, raw lines, line references, timestamps or timings are included."]
    for name, slot in safe["slots"].items():
        lines.append(f"{name}: {slot['matching']} matching / {slot['lines']} total lines; "
                     f"{slot['uninspected']} uninspected.")
    lines.extend(f"{row['signature']}: " + ", ".join(f"{name}={count}" for name, count in row["counts"].items())
                 for row in safe["markers"])
    return "\n".join(lines)


def render_report(report: Any, format: str) -> str:
    """Render an existing schema-v1 diagnostic or comparison report as one view.

    The preview-support format accepts only the distinct minimal support schema.
    Malformed or incompatible inputs produce a safe ReportError, never raw text.
    """
    if format == "preview-support":
        return _preview(report)
    facts = _facts(report)
    if format == "card":
        return _card(facts)
    if format == "markdown":
        return _markdown(facts)
    if format == "html":
        return _html(facts)
    if format == "checks":
        text = ["Possible next checks (not confirmed causes):", *(" - " + row for row in _checks(facts)),
                _FACT_LIMIT]
        if facts.comparison:
            text.append(_COMPARE_LIMIT)
        text.append(_scope_line(facts))
        return "\n".join(text)
    if format == "support":
        return json.dumps(_support(facts), indent=2, sort_keys=True, allow_nan=False)
    raise ReportError("Unsupported report output format.")


def _pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in items:
        if key in result:
            raise ReportError("Duplicate JSON object key.")
        result[key] = value
    return result


def _integer(value: str) -> int:
    if len(value.lstrip("-")) > 16:
        raise ReportError("JSON integer exceeds the supported limit.")
    return int(value)


def _no_float(value: str) -> Any:
    raise ReportError("Expected integer-only schema-v1 JSON.")


def _stdin() -> Any:
    if sys.stdin.isatty():
        raise ReportError("Pipe or redirect a structured CI log report JSON to standard input.")
    try:
        raw = getattr(sys.stdin, "buffer", sys.stdin).read(MAX_REPORT_BYTES + 1)
        if isinstance(raw, str):
            raw = raw.encode("utf-8")
        if len(raw) > MAX_REPORT_BYTES:
            raise ReportError("Report JSON exceeds 512 KiB.")
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs, parse_int=_integer,
                          parse_float=_no_float, parse_constant=_no_float)
    except ReportError:
        raise
    except (OSError, ValueError, RecursionError):
        raise ReportError("Expected valid UTF-8 report JSON on standard input.") from None


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        # Avoid echoing user-supplied arbitrary CLI arguments to stderr.
        self.print_usage(sys.stderr)
        self.exit(2, "triage-output: invalid arguments; see --help.\n")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _Parser(prog="triage-output", description=__doc__)
    parser.add_argument("format", choices=_FORMATS, help="output view, or validate and preview a support report")
    args = parser.parse_args(argv)
    try:
        text = render_report(_stdin(), args.format)
        print(text)
        sys.stdout.flush()
    except ReportError as exc:
        print("triage-output: " + str(exc), file=sys.stderr)
        return 2
    except BrokenPipeError:
        with open(os.devnull, "w") as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
