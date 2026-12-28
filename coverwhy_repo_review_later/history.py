"""Strict native saved Git history projections (no Git execution)."""
from __future__ import annotations

from collections import Counter
import re
from .common import (
    ABBREV, OID, Report, integer, lines, need, nul_records, oid_width, path_label,
)

_RANGE = re.compile(rb" *([1-9][0-9]{0,8}|-): +([0-9a-f]{4,64}|-{4,64}) +([= !<>]) +([1-9][0-9]{0,8}|-): +([0-9a-f]{4,64}|-{4,64})(?: .*)?")

def range_series(data: bytes, r: Report) -> None:
    types: Counter[str] = Counter()
    old: set[int] = set()
    new: set[int] = set()
    mapping = {b"=": "paired_equal_patch", b"!": "paired_changed_patch",
               b"<": "before_only_patch", b">": "after_only_patch"}
    for slot, row in enumerate(lines(data), 1):
        m = _RANGE.fullmatch(row)
        need(m is not None)
        assert m is not None
        a, ha, op, b, hb = m.groups()
        need(op in mapping)
        left, right = a != b"-", b != b"-"
        need(left == bool(ABBREV.fullmatch(ha)) and right == bool(ABBREV.fullmatch(hb)))
        need((left and right and op in (b"=", b"!")) or
             (left and not right and op == b"<") or (right and not left and op == b">"))
        i = integer(a, positive=True) if left else None
        j = integer(b, positive=True) if right else None
        need((i is None or i not in old) and (j is None or j not in new))
        if i is not None: old.add(i)
        if j is not None: new.add(j)
        kind = mapping[op]
        types[kind] += 1
        moved = i is not None and j is not None and i != j
        if moved: types["paired_position_changed"] += 1
        if op != b"=" or moved:
            r.detail(kind, review=True, input_line=slot, before_position=i, after_position=j, position_changed=moved)
    need(not old or old == set(range(1, len(old) + 1)))
    need(not new or new == set(range(1, len(new) + 1)))
    r.counts = {k: types[k] for k in (*mapping.values(), "paired_position_changed")}
    if not old and not new: r.detail("no_patch_series_rows_listed", unknown=True)

_BISECT_STATE = re.compile(rb"git bisect (good|bad|skip) ([0-9a-f]{40}|[0-9a-f]{64})")
_BISECT_FIRST = re.compile(rb"# first (?:'bad'|bad) commit: \[([0-9a-f]{40}|[0-9a-f]{64})\](?: .*)?")
def bisect_history(data: bytes, r: Report) -> None:
    rows = lines(data)
    need(bool(rows) and rows[0] == b"git bisect start")
    states: dict[bytes, set[bytes]] = {}
    terminal: list[bytes] = []
    recognized = {b"# good:", b"# bad:", b"# skip:", b"# status:", b"# possible first bad commit:"}
    unrecognized = 0
    for row in rows[1:]:
        m = _BISECT_STATE.fullmatch(row)
        fm = _BISECT_FIRST.fullmatch(row)
        if m:
            state, oid = m.groups()
            states.setdefault(oid, set()).add(state)
        elif fm:
            terminal.append(fm[1])
        elif row.startswith(b"#"):
            # Comment text is producer data, never executable or forwarded.
            if not any(row.startswith(k) for k in recognized): unrecognized += 1
        else:
            need(False)
    oid_width(set(states) | set(terminal))
    for slot, values in enumerate(states.values(), 1):
        if b"good" in values and b"bad" in values:
            r.detail("same_commit_recorded_good_and_bad", review=True, commit_slot=slot)
        elif b"skip" in values and len(values) > 1:
            r.detail("skipped_revision_later_has_other_verdict", unknown=True, commit_slot=slot)
    if len(terminal) != 1:
        r.detail("single_first_bad_result_not_recorded", unknown=True, result_records=len(terminal))
    elif b"bad" not in states.get(terminal[0], set()) or b"good" in states.get(terminal[0], set()):
        r.detail("recorded_first_bad_result_not_consistent_with_listed_verdicts", unknown=True)
    if not any(b"good" in v for v in states.values()) or not any(b"bad" in v for v in states.values()):
        r.detail("good_or_bad_boundary_not_recorded", unknown=True)
    if unrecognized:
        r.detail("additional_bisect_comment_evidence_not_interpreted", unknown=True, comment_rows=unrecognized)
    r.counts = {"listed_unique_commits": len(states), "recorded_good": sum(b"good" in v for v in states.values()),
                "recorded_bad": sum(b"bad" in v for v in states.values()), "recorded_skipped": sum(b"skip" in v for v in states.values()),
                "first_bad_result_records": len(terminal)}

_BLAME_HEADER = re.compile(rb"([0-9a-f]{40}|[0-9a-f]{64}) ([1-9][0-9]{0,8}) ([1-9][0-9]{0,8})(?: ([1-9][0-9]{0,8}))?")
_BLAME_KEYS = {b"author", b"author-mail", b"author-time", b"author-tz", b"committer", b"committer-mail",
               b"committer-time", b"committer-tz", b"summary", b"previous", b"filename", b"encoding",
               b"boundary", b"ignored", b"unblamable"}
def blame_records(data: bytes) -> tuple[dict[bytes, list[tuple[bytes, bytes, int, int, bool]]], int, set[int]]:
    rows = lines(data); out: dict[bytes, list[tuple[bytes, bytes, int, int, bool]]] = {}
    pos = 0; last = 0; scopes: set[int] = set()
    while pos < len(rows):
        m = _BLAME_HEADER.fullmatch(rows[pos])
        need(m is not None)
        assert m is not None
        oid, raw_orig, raw_final, _span = m.groups()
        orig, final = integer(raw_orig, positive=True), integer(raw_final, positive=True)
        need(final > last)
        last = final
        scopes.add(len(oid))
        pos += 1; seen: set[bytes] = set(); uncertain = set(oid) == {48}
        origin = b""
        while pos < len(rows) and not rows[pos].startswith(b"\t"):
            key, sep, val = rows[pos].partition(b" ")
            need(key in _BLAME_KEYS and key not in seen)
            if key in (b"boundary", b"ignored", b"unblamable"):
                need(not sep)
                if key != b"boundary": uncertain = True
            else:
                need(bool(sep))
                if key == b"filename":
                    need(bool(val))
                    origin = val
                    # Preserve exact private unquoted producer spelling. Git
                    # can quote a path differently under core.quotePath; do
                    # not infer equality or difference from C-quoted tokens.
                    if val.startswith(b'"') or val.endswith(b'"') or b"\\" in val or any(c < 32 or c == 127 for c in val):
                        uncertain = True
            seen.add(key); pos += 1
        need(pos < len(rows) and b"filename" in seen and bool(origin))
        out.setdefault(rows[pos][1:], []).append((oid, origin, orig, final, uncertain))
        pos += 1
    need(len(scopes) <= 1)
    return out, last, scopes

def blame_drift(before: bytes, after: bytes, r: Report) -> None:
    a, _a_last, aw = blame_records(before)
    b, _b_last, bw = blame_records(after)
    pa = sum(len(x) for x in a.values()); pb = sum(len(x) for x in b.values())
    common = set(a) & set(b); ambiguous = 0; compared = 0; changed = 0; same = 0; uncertain = 0
    if len(aw | bw) > 1:
        r.detail("object_hash_widths_differ", unknown=True)
    else:
        for key in sorted(common, key=lambda x: a[x][0][3]):
            left, right = a[key], b[key]
            if len(left) != 1 or len(right) != 1:
                ambiguous += 1; continue
            x, path_i, oi, fi, ux = left[0]; y, path_j, oj, fj, uy = right[0]
            if ux or uy:
                uncertain += 1; continue
            compared += 1
            if (x, path_i, oi) != (y, path_j, oj):
                changed += 1
                r.detail("unique_equal_text_recorded_attribution_changed", review=True,
                         before_line=fi, after_line=fj, recorded_object_changed=x != y,
                         recorded_origin_filename_changed=path_i != path_j,recorded_original_line_changed=oi != oj)
            else: same += 1
    unmatched_before = sum(len(a[k]) for k in set(a) - set(b))
    unmatched_after = sum(len(b[k]) for k in set(b) - set(a))
    if ambiguous or uncertain or not compared or unmatched_before or unmatched_after:
        r.detail("ambiguous_uncommitted_or_unmatched_attribution_evidence", unknown=True,
                 repeated_common_text_groups=ambiguous, unresolved_unique_matches=uncertain,
                 before_unmatched_text_lines=unmatched_before, after_unmatched_text_lines=unmatched_after)
    r.counts = {"before_listed_lines": pa, "after_listed_lines": pb, "unique_common_text_lines_compared": compared,
                "attribution_changed": changed, "attribution_same": same,
                "before_unmatched_text_lines": unmatched_before,
                "after_unmatched_text_lines": unmatched_after,
                "ambiguous_common_text_groups": ambiguous, "unresolved_unique_matches": uncertain}

def numstat(data: bytes) -> list[list[bytes]]:
    records = nul_records(data)
    commits: list[list[bytes]] = []
    ids: set[bytes] = set(); seen: set[bytes] = set()
    first = False
    for record in records:
        if OID.fullmatch(record):
            need(record not in ids)
            ids.add(record); commits.append([]); seen = set(); first = True
            need(len(commits) <= 2000)
            continue
        need(bool(commits))
        if first:
            need(record.startswith(b"\n")); record = record[1:]; first = False
        fields = record.split(b"\t", 2)
        need(len(fields) == 3)
        added, removed, path = fields
        if added != b"-" or removed != b"-":
            integer(added); integer(removed)
        path = path_label(path); need(path not in seen); seen.add(path)
        commits[-1].append(path)
    oid_width(ids)
    return commits

def cochange(history: bytes, selected: bytes, r: Report) -> None:
    commits = numstat(history); focus_rows = nul_records(selected)
    focus = {path_label(p) for p in focus_rows}
    need(len(focus) == len(focus_rows) and 0 < len(focus) <= 256)
    appearances: Counter[bytes] = Counter(); co: Counter[bytes] = Counter()
    loc: dict[bytes, tuple[int, int]] = {}
    matched_focus: set[bytes] = set(); matched_commits = 0
    for commit_slot, paths in enumerate(commits, 1):
        matched = set(paths) & focus
        matched_focus.update(matched)
        if matched: matched_commits += 1
        for file_slot, p in enumerate(paths, 1):
            appearances[p] += 1
            loc.setdefault(p, (commit_slot, file_slot))
            if matched and p not in focus: co[p] += 1
    for p, n in sorted(co.items(), key=lambda item: (-item[1], loc[item[0]])):
        commit_slot, file_slot = loc[p]
        r.detail("recorded_cochanged_path", first_commit_slot=commit_slot, first_file_slot=file_slot,
                 selected_focus_commit_count=n, all_listed_commit_count=appearances[p])
    if matched_focus != focus or not matched_commits:
        r.detail("focus_paths_not_all_observed_in_selected_history", unknown=True)
    r.counts = {"listed_commits": len(commits), "selected_focus_paths": len(focus),
                "observed_focus_paths": len(matched_focus), "commits_touching_focus": matched_commits,
                "other_paths_with_observed_cochange": len(co)}
