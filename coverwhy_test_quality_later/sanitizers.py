"""Read explicit saved sanitizer reports; no raw messages, addresses, or stack paths."""
from __future__ import annotations

from collections import Counter
import re

from .core import MAX_INT, InputError, Report, need

MAX_RAW = 4 * 1024 * 1024
MAX_LINES = 30000
MAX_REPORTS = 1000
ASAN = re.compile(r"^==[0-9]{1,12}==ERROR: AddressSanitizer: (.+)$")
ASAN_TYPES = {
    "heap-use-after-free": "heap_use_after_free", "heap-buffer-overflow": "heap_buffer_overflow",
    "stack-buffer-overflow": "stack_buffer_overflow", "stack-use-after-return": "stack_use_after_return",
    "stack-use-after-scope": "stack_use_after_scope", "global-buffer-overflow": "global_buffer_overflow",
    "attempting double-free": "double_free", "alloc-dealloc-mismatch": "allocation_deallocation_mismatch",
    "attempting free on address which was not malloc()-ed": "invalid_free", "SEGV": "segmentation_signal",
}
# For these two the producer's SUMMARY uses a shorter name than its header.
ASAN_SUMMARIES = {"attempting double-free": "double-free",
                  "attempting free on address which was not malloc()-ed": "bad-free"}
LSAN = re.compile(r"^==[0-9]{1,12}==ERROR: LeakSanitizer: detected memory leaks\s*$")
LEAK_LINE = re.compile(r"^(Direct|Indirect) leak of ([0-9]{1,16}) byte\(s\) in ([0-9]{1,16}) object\(s\) allocated from:\s*$")
LEAK_TOTAL = re.compile(r"^SUMMARY: (?:AddressSanitizer|LeakSanitizer): ([0-9]{1,16}) byte\(s\) leaked in ([0-9]{1,16}) allocation\(s\)\.\s*$")


def lines(raw: bytes) -> list[str]:
    need(len(raw) <= MAX_RAW)
    try:
        text = raw.decode("utf-8", "strict")
    except UnicodeError:
        raise InputError("Invalid or unsupported selected sanitizer report.") from None
    # No terminal interpretation or ANSI stripping; colored report text is
    # deliberately unsupported. CRLF is accepted as line ending only.
    text = text.replace("\r\n", "\n")
    need(not any(ord(x) < 32 and x not in "\n\t" or ord(x) == 127 for x in text))
    rows = text.split("\n")
    need(len(rows) <= MAX_LINES and all(len(x) <= 8192 for x in rows))
    return rows


def _blocks(rows: list[str], marker: re.Pattern[str]) -> list[tuple[re.Match[str], list[str]]]:
    found = [(i, m) for i, line in enumerate(rows) if (m := marker.fullmatch(line)) is not None]
    need(len(found) <= MAX_REPORTS)
    return [(m, rows[i + 1:(found[k + 1][0] if k + 1 < len(found) else len(rows))])
            for k, (i, m) in enumerate(found)]


def asan(raw: bytes, r: Report) -> None:
    blocks = _blocks(lines(raw), ASAN)
    counts: Counter[str] = Counter()
    records = []
    for slot, (head, body) in enumerate(blocks, 1):
        payload = head[1]
        available = [v for k, v in ASAN_TYPES.items() if payload == k or payload.startswith(k + " ") or payload.startswith(k + " (") or payload.startswith(k + ": ")]
        category = available[0] if len(available) == 1 else "unsupported_address_sanitizer_category"
        counts[category] += 1
        access = [m for line in body if (m := re.fullmatch(r"(READ|WRITE) of size ([0-9]{1,8}) at .+", line)) is not None]
        summaries = [line for line in body if line.startswith("SUMMARY: AddressSanitizer:")]
        # Require a summary and known header classification. Stack references
        # are only section evidence, not a verified allocation history.
        names = [ASAN_SUMMARIES.get(k, k) for k, v in ASAN_TYPES.items() if v == category]
        summary_match = any(any(line == "SUMMARY: AddressSanitizer: " + k or line.startswith("SUMMARY: AddressSanitizer: " + k + " ") for k in names) for line in summaries)
        frees = any(re.match(r"^freed by thread .+:\s*$", line) for line in body)
        allocations = any(re.match(r"^(?:previously )?allocated by thread .+:\s*$", line) for line in body)
        known = category != "unsupported_address_sanitizer_category" and len(summaries) == 1 and summary_match
        if category == "heap_use_after_free":
            known = known and frees and allocations and len(access) == 1 and int(access[0][2]) > 0
        if category in ("heap_buffer_overflow", "stack_buffer_overflow", "global_buffer_overflow", "stack_use_after_scope", "stack_use_after_return"):
            known = known and len(access) == 1 and int(access[0][2]) > 0
        r.add("address_sanitizer_reported_memory_error" if category != "unsupported_address_sanitizer_category" else "address_sanitizer_category_unsupported", slot,
              uncertain=category == "unsupported_address_sanitizer_category")
        if not known:
            r.add("address_sanitizer_report_structure_incomplete_or_ambiguous", slot, uncertain=True)
        records.append({"slot": slot, "reported_category": category,
                        "access_kind": access[0][1].lower() if len(access) == 1 else None,
                        "access_size_bytes": int(access[0][2]) if len(access) == 1 and int(access[0][2]) > 0 else None,
                        "free_section_observed": frees, "allocation_section_observed": allocations,
                        "matching_summary_observed": summary_match, "supported_structure_complete": known})
    if not blocks:
        r.add("no_recognized_address_sanitizer_report", uncertain=True)
    r.metrics.update(recognized_reports=len(blocks), reported_categories=dict(sorted(counts.items())), records=records)


def lsan(raw: bytes, r: Report) -> None:
    blocks = _blocks(lines(raw), LSAN)
    reports = []
    for slot, (_, body) in enumerate(blocks, 1):
        counts: Counter[str] = Counter()
        summaries = []
        unsupported = 0
        for line in body:
            m = LEAK_LINE.fullmatch(line)
            if m is not None:
                kind = m[1].lower()
                n, objects = int(m[2]), int(m[3])
                need(0 < n <= MAX_INT and 0 < objects <= MAX_INT)
                counts[kind + "_bytes"] += n
                counts[kind + "_objects"] += objects
                need(counts[kind + "_bytes"] <= MAX_INT and counts[kind + "_objects"] <= MAX_INT)
            elif (m := LEAK_TOTAL.fullmatch(line)) is not None:
                summaries.append((int(m[1]), int(m[2])))
            elif " leak of " in line and "allocated from:" in line:
                unsupported += 1
        total_bytes = counts["direct_bytes"] + counts["indirect_bytes"]
        total_objects = counts["direct_objects"] + counts["indirect_objects"]
        need(total_bytes <= MAX_INT and total_objects <= MAX_INT)
        complete = total_bytes > 0 and len(summaries) == 1 and not unsupported and summaries[0] == (total_bytes, total_objects)
        r.add("leak_sanitizer_reported_leak", slot)
        if not complete:
            r.add("leak_sanitizer_totals_unreconciled_or_incomplete", slot, uncertain=True)
        reports.append({"slot": slot, "listed_direct_bytes": counts["direct_bytes"],
                        "listed_indirect_bytes": counts["indirect_bytes"],
                        "listed_direct_objects": counts["direct_objects"],
                        "listed_indirect_objects": counts["indirect_objects"],
                        "reconciled_leaked_bytes": total_bytes if complete else None,
                        "reconciled_leaked_objects": total_objects if complete else None})
    if not blocks:
        r.add("no_recognized_leak_sanitizer_report", uncertain=True)
    r.metrics.update(recognized_reports=len(blocks), records=reports)


GO_ACCESS = re.compile(r"^(?P<previous>Previous )?(?P<kind>[Rr]ead|[Ww]rite) at 0x[0-9a-fA-F]+ by (?:goroutine [0-9]{1,12}|main goroutine):\s*$")
TSAN_ACCESS = re.compile(r"^\s{2}(?P<previous>Previous )?(?:(?:Atomic|atomic) )?(?P<kind>[Rr]ead|[Ww]rite) of size [0-9]{1,8} at 0x[0-9a-fA-F]+ by (?:thread T[0-9]{1,12}|main thread).*$")

def race(raw: bytes, r: Report) -> None:
    rows = lines(raw)
    records = []
    # Go's delimited native race records; a standalone echoed warning is not
    # accepted as a complete record. GCC TSan reports have a distinct header.
    markers = [(i, "go") for i, line in enumerate(rows) if line == "WARNING: DATA RACE" and i and rows[i - 1] == "=================="]
    markers.extend((i, "thread_sanitizer") for i, line in enumerate(rows) if re.fullmatch(r"WARNING: ThreadSanitizer: data race \(pid=[0-9]{1,12}\)", line))
    markers.sort()
    need(len(markers) <= MAX_REPORTS)
    for slot, (start, producer) in enumerate(markers, 1):
        stop = markers[slot][0] if slot < len(markers) else len(rows)
        body = rows[start + 1:stop]
        if producer == "go":
            terminator = next((i for i, line in enumerate(body) if line == "=================="), None)
            closed = terminator is not None
            if terminator is not None:
                body = body[:terminator]
            pattern = GO_ACCESS
        else:
            summary = [i for i, line in enumerate(body) if line.startswith("SUMMARY: ThreadSanitizer: data race")]
            closed = len(summary) == 1
            if closed:
                body = body[:summary[0]]
            pattern = TSAN_ACCESS
        first: list[str] = []
        previous: list[str] = []
        for line in body:
            m = pattern.fullmatch(line)
            if m is not None:
                (previous if m["previous"] else first).append(m["kind"].lower())
        known = len(first) == len(previous) == 1 and "write" in (first + previous) and closed
        r.add("producer_reported_data_race", slot)
        if not known:
            r.add("race_access_pair_or_report_boundary_unverified", slot, uncertain=True)
        records.append({"slot": slot, "producer": producer, "current_access_kind": first[0] if len(first) == 1 else None,
                        "previous_access_kind": previous[0] if len(previous) == 1 else None,
                        "report_terminated": closed, "conflicting_access_categories_observed": known})
    if not markers:
        r.add("no_recognized_data_race_report", uncertain=True)
    r.metrics.update(recognized_reports=len(markers), records=records)
