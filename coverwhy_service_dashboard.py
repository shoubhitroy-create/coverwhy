"""Validate and render a selected, pinned local aggregate service run query.

The saved query and canonical aggregate have different commitments. Neither
pin authenticates the CI runner or the identity asserted by its caller.
"""
from __future__ import annotations

from collections import Counter
import hashlib
from html import escape
import re
from typing import Any

import coverwhy_service_contract as contract
from coverwhy_evidence_io import MAX_OUTPUT_BYTES, read_selected_bytes

_DIGEST = re.compile(r"[0-9a-f]{64}")
_ID = ("project", "repository", "branch", "commit", "run_id")
_BODY = ("observed_at", "native", "shards", "policy", "tests", "sources")
_MAX_REJECTED = 100


class ServiceDashboardError(ValueError):
    """Fixed diagnostic; never quote untrusted records or paths."""


def _need(condition: bool, message: str) -> None:
    if not condition:
        raise ServiceDashboardError(message)


def _fields(obj: Any, names: tuple[str, ...]) -> bool:
    return type(obj) is dict and set(obj) == set(names)


def _digest(value: Any) -> bool:
    return type(value) is str and _DIGEST.fullmatch(value) is not None


def load(values: list[str]) -> dict:
    """One explicitly selected service run, not a history series."""
    project, repository, branch, commit, run_id, scope, evidence_pin, query_pin, path = values
    expected = dict(zip(_ID, (project, repository, branch, commit, run_id)))
    contract._identity(expected)
    _need(contract._scope_name(scope) and _digest(evidence_pin) and _digest(query_pin),
          "Invalid service scope or SHA-256 pin.")
    raw = read_selected_bytes(path, MAX_OUTPUT_BYTES)
    _need(hashlib.sha256(raw).hexdigest() == query_pin, "Saved service query SHA-256 does not match.")
    doc = contract._load(raw, MAX_OUTPUT_BYTES, 12, "Invalid saved service query.")
    _need(_fields(doc, ("kind", "schema_version", "items", "next_cursor", "limits"))
          and doc["kind"] == "coverwhy-service-run" and type(doc["schema_version"]) is int
          and doc["schema_version"] == 1 and doc["next_cursor"] is None
          and type(doc["limits"]) is list and len(doc["limits"]) <= 32
          and all(type(x) is str and len(x) <= 1024 for x in doc["limits"])
          and type(doc["items"]) is list and len(doc["items"]) == 1,
          "Expected exactly one saved service run query result.")
    item = doc["items"][0]
    _need(_fields(item, _ID + _BODY + ("digest", "gate", "conflicts", "shared_sources", "scopes", "rejected")),
          "Unexpected saved service run fields.")
    actual = contract._identity({key: item[key] for key in _ID})
    _need(actual == expected, "Service run identity does not match the selected identity.")
    _need(_digest(item["digest"]) and item["digest"] == evidence_pin,
          "Service aggregate digest does not match the supplied evidence pin.")
    _need(type(item["scopes"]) is list and 0 < len(item["scopes"]) <= contract.MAX_SCOPES,
          "Invalid saved service scope count.")
    scopes = []
    for row in item["scopes"]:
        _need(_fields(row, ("name", "unit", "state", "covered", "measured", "carried_from", "percent")),
              "Invalid saved service scope fields.")
        scopes.append({key: value for key, value in row.items() if key != "percent"})
    evidence = contract.validate_evidence({
        "kind": contract.KIND, "schema_version": contract.SCHEMA_VERSION,
        "identity": actual, "scopes": scopes, **{key: item[key] for key in _BODY},
    })
    _need(contract.evidence_digest(evidence) == evidence_pin,
          "Reconstructed aggregate does not match the supplied evidence pin.")
    _need(item["gate"] == contract.gate(evidence), "Saved service gate disagrees with reconstructed evidence.")
    for original, checked in zip(item["scopes"], evidence["scopes"]):
        pct = (contract.percent(checked["covered"], checked["measured"])
               if checked["state"] == "observed" else None)
        _need(original["percent"] == pct, "Saved service percentage disagrees with aggregate counts.")

    # These fields are query-snapshot metadata rather than canonical aggregate
    # evidence. The independent raw-byte pin binds the saved response bytes;
    # their presence/absence still does not prove the store's current state.
    rejected = item["rejected"]
    _need(type(item["conflicts"]) is int and 0 <= item["conflicts"] <= _MAX_REJECTED
          and type(rejected) is list and len(rejected) == item["conflicts"]
          and type(item["shared_sources"]) is bool, "Invalid service conflict metadata.")
    seen = set()
    order = []
    for row in rejected:
        _need(_fields(row, ("reason", "branch", "commit", "observed_at", "digest"))
              and _digest(row["digest"]) and row["digest"] != evidence_pin
              and row["digest"] not in seen, "Invalid rejected service run metadata.")
        contract._identity({**expected, "branch": row["branch"], "commit": row["commit"]})
        contract._time(row["observed_at"])
        same = (row["branch"], row["commit"]) == (branch, commit)
        _need(row["reason"] == ("content_mismatch" if same else "identity_mismatch"),
              "Rejected service run reason disagrees with identity.")
        seen.add(row["digest"])
        order.append((row["observed_at"], row["digest"]))
    _need(order == sorted(order, reverse=True), "Rejected service runs are not in canonical query order.")
    return {"identity": expected, "scope": scope, "query_pin": query_pin, "evidence_pin": evidence_pin,
            "observed_at": evidence["observed_at"], "scope_record": next(
                (row for row in evidence["scopes"] if row["name"] == scope), None),
            "native": evidence["native"], "shards": evidence["shards"], "policy": evidence["policy"],
            "tests": evidence["tests"], "gate": item["gate"], "conflicts": item["conflicts"],
            "shared_sources": item["shared_sources"],
            "source_commitments": tuple(sorted((source["role"], source["sha256"], source["bytes"])
                                                for source in evidence["sources"]))}


def _carry_origin_note(scope: dict | None, labels: bool) -> str:
    # The selected saved scope has validated origin provenance, not current
    # coverage. Keep the commitment opaque in the default presentation.
    if scope is None or scope["state"] != "carried" or not scope.get("carried_from"):
        return ""
    if labels:
        return f" Saved carried-forward origin commit: {scope['carried_from']}."
    return " Saved carried-forward origin recorded."


def _history_context(row: dict) -> tuple:
    return tuple(row["identity"][key] for key in ("project", "repository", "branch")) + (row["scope"],)


def _history_blocker(row: dict) -> str | None:
    scope = row["scope_record"]
    if row["conflicts"]:
        return "rejected conflicts recorded"
    if scope is None:
        return "scope not recorded (gap)"
    if scope["state"] != "observed":
        return scope["state"] + " coverage (gap)"
    if row["native"]["status"] != "passed":
        return "native job " + row["native"]["status"]
    if row["shards"]["state"] != "complete":
        return "full shard capture not asserted"
    if row["shared_sources"]:
        return "shared sources reported; independent execution unknown"
    if row["gate"] != "passed":
        return "service gate " + row["gate"]
    tests = row["tests"]
    if (tests is None or tests["state"] != "observed" or not tests["passed"]
            or tests["unknown"] or tests["failed"] or tests["error"]):
        return "complete passing JUnit evidence not established"
    if not scope["measured"]:
        return "zero measured denominator"
    return None


def _selected_delta(old: dict, new: dict, old_blocker: str | None, new_blocker: str | None) -> str:
    blockers = [("previous", old_blocker), ("current", new_blocker)]
    reasons = [f"{side}: {reason}" for side, reason in blockers if reason]
    if reasons:
        return "Withheld: " + "; ".join(reasons) + "."
    a, b = old["scope_record"], new["scope_record"]
    if a["unit"] != b["unit"]:
        return "Withheld: coverage unit changed."
    # Compare exact fractions, truncate only display toward zero.
    change = b["covered"] * a["measured"] - a["covered"] * b["measured"]
    size = abs(change) * 10000 // (a["measured"] * b["measured"])
    points = f"{'-' if change < 0 and size else ''}{size // 100}.{size % 100:02d}"
    direction = "up" if change > 0 else "down" if change < 0 else "unchanged"
    return (f"{b['covered'] - a['covered']:+,} covered; {b['measured'] - a['measured']:+,} measured; "
            f"{points} percentage points (truncated toward zero, exact direction {direction}).")


def _count_chart(records: list[dict], blockers: list[str | None], section_id: str,
                 group: int | None) -> str:
    """Plot raw saved counts only where the existing comparison permits them."""
    points = [None if blocker is not None else row["scope_record"]
              for row, blocker in zip(records, blockers)]
    units = {point["unit"] for point in points if point is not None}
    if len(units) > 1:
        return '<p>Count chart unavailable for differing coverage units; see the exact table below.</p>'
    edges = [index for index in range(len(points) - 1)
             if points[index] is not None and points[index + 1] is not None]
    if not edges:
        return '<p>No comparable adjacent selected counts to plot; see the exact table below.</p>'
    # Eligible rows have one observed nonzero denominator and identical units.
    # Integer geometry rounds pixels only; raw values remain in the table.
    maximum = max(point["measured"] for point in points if point is not None)
    left, top, bottom, height = 176, 24, 174, 224
    width = max(480, left + (len(points) - 1) * 70 + 40)
    right = width - 32
    title_id, desc_id = section_id + "-count-title", section_id + "-count-desc"
    region = ("Selected service raw count chart" if group is None else
              f"Portfolio group {group} raw count chart")

    def x(index: int) -> int:
        return left + (right - left) * index // (len(points) - 1)

    def y(count: int) -> int:
        return bottom - count * (bottom - top) // maximum

    axes = (f'<line x1="{left}" y1="{top}" x2="{left}" y2="{bottom}" stroke="#48576b"/>'
            f'<line x1="{left}" y1="{bottom}" x2="{right}" y2="{bottom}" stroke="#48576b"/>'
            f'<text x="{left - 8}" y="{top + 4}" text-anchor="end" font-size="12">{maximum:,}</text>'
            f'<text x="{left - 8}" y="{bottom + 4}" text-anchor="end" font-size="12">0</text>')
    lines = []
    for series, color, dash in (("measured", "#48576b", ' stroke-dasharray="6 4"'),
                                ("covered", "#1553a0", "")):
        for index in edges:
            a, b = points[index], points[index + 1]
            lines.append(f'<line class="{series}-edge" data-from="{index + 1}" data-to="{index + 2}" '
                         f'x1="{x(index)}" y1="{y(a[series])}" x2="{x(index + 1)}" '
                         f'y2="{y(b[series])}" stroke="{color}" stroke-width="2"{dash}/>')
    markers, gaps = [], []
    for index, point in enumerate(points):
        position = index + 1
        markers.append(f'<text x="{x(index)}" y="{bottom + 18}" text-anchor="middle" '
                       f'font-size="12">{position}</text>')
        if point is None:
            gaps.append(str(position))
            markers.append(f'<text class="count-gap" data-position="{position}" x="{x(index)}" '
                           f'y="{bottom + 34}" text-anchor="middle" font-size="11">gap</text>')
        else:
            markers.append(f'<rect class="measured-point" data-position="{position}" '
                           f'data-count="{point["measured"]}" x="{x(index)-5}" y="{y(point["measured"])-5}" '
                           'width="10" height="10" fill="white" stroke="#48576b" stroke-width="2"/>')
            markers.append(f'<circle class="covered-point" data-position="{position}" '
                           f'data-count="{point["covered"]}" cx="{x(index)}" cy="{y(point["covered"])}" '
                           'r="3.5" fill="#1553a0"/>')
    gap_text = "Gap positions: " + ", ".join(gaps) + "." if gaps else "No gap positions."
    unit = escape(str(next(iter(units))), quote=True)
    return ('<figure style="margin:1rem 0"><figcaption>Selected covered and measured counts. '
            'Solid line and circles: covered; dashed line and squares: measured. '
            f'Zero-based scale ({unit}); positions follow table row order, not elapsed time. '
            'Only comparable adjacent positions are connected; isolated points are saved counts, '
            'not a comparison. No value is plotted at gaps. Exact values and limitations are in '
            'the table below; geometry is rounded for display.</figcaption>'
            f'<div class="scroll" tabindex="0" role="region" aria-label="{region}">'
            f'<svg class="service-count-chart" xmlns="http://www.w3.org/2000/svg" role="img" '
            f'aria-labelledby="{title_id}" aria-describedby="{desc_id}" width="{width}" height="{height}" '
            f'viewBox="0 0 {width} {height}"><title id="{title_id}">Selected covered and measured counts</title>'
            f'<desc id="{desc_id}">Selected order, not elapsed time. Covered circles and measured squares. '
            f'{gap_text} Exact saved counts and limitations follow in the table.</desc>'
            + axes + ''.join(lines) + ''.join(markers) + '</svg></div></figure>')


def _history(records: list[dict], labels: bool, indices: list[int] | None = None,
             group: int | None = None) -> str:
    _need(len(records) >= 2, "Service history requires at least two selected runs.")
    context = _history_context(records[0])
    _need(all(_history_context(row) == context for row in records),
          "Service history requires one identical project, repository, branch and scope.")
    times = [row["observed_at"] for row in records]
    _need(times == sorted(times), "Service history requires explicit oldest-to-newest selection order.")

    def esc(value: Any) -> str:
        return escape(str(value), quote=True)

    # A tie blocks both neighboring edges, not just the two tied rows.
    # Independently pinned snapshots can have been saved from different stores;
    # do not rely solely on each snapshot's possibly stale shared-source flag.
    # One repeated report commitment matters even when another report differs.
    # Same-role SHA identifies saved bytes; the asserted byte count is not an
    # independent identity. Overlap does not establish whether bytes were
    # copied or independently reproduced.
    sources = [row["source_commitments"] for row in records]
    source_sets = [set((role, digest) for role, digest, _ in source) for source in sources]
    repeated = Counter(key for source in source_sets for key in source)
    blockers = []
    for index, row in enumerate(records):
        blocker = _history_blocker(row)
        if blocker is None:
            if times.count(row["observed_at"]) > 1:
                blocker = "tied observation times"
            elif row["source_commitments"] and sources.count(row["source_commitments"]) > 1:
                blocker = "identical selected source commitments; independent execution unknown"
            else:
                roles = {role for role, digest in source_sets[index] if repeated[role, digest] > 1}
                if roles == {"policy-report", "junit-report"}:
                    blocker = "overlapping selected policy-report and JUnit-report commitments; independent execution unknown"
                elif "policy-report" in roles:
                    blocker = "overlapping selected policy-report commitment; independent coverage execution unknown"
                elif "junit-report" in roles:
                    blocker = "overlapping selected JUnit-report commitment; independent test execution unknown"
        blockers.append(blocker)
    body = []
    for n, row in enumerate(records, 1):
        scope = row["scope_record"]
        blocker = blockers[n - 1]
        if row["conflicts"] or scope is None or scope["state"] != "observed":
            counts = "No current measured counts."
        else:
            pct = contract.percent(scope["covered"], scope["measured"])
            counts = f"{scope['covered']:,} / {scope['measured']:,} {scope['unit']}"
            counts += f"; {pct}% (rounded down)" if pct is not None else "; percentage undefined"
        counts += _carry_origin_note(scope, labels)
        delta = ("No previous selected observation." if n == 1
                 else _selected_delta(records[n - 2], row, blockers[n - 2], blocker))
        number = n if indices is None else indices[n - 1]
        label = row["identity"]["run_id"] if labels else f"Service run {number}"
        cells = (row["observed_at"], counts, row["gate"], blocker or "eligible for selected count comparison", delta)
        body.append(f'<tr><th scope="row"><a href="#service-run-{number}">{esc(label)}</a></th>'
                    + ''.join(f'<td>{esc(value)}</td>' for value in cells) + '</tr>')
    headings = ("Selected run", "UTC observation", "Saved coverage", "Saved service gate",
                "Comparison limitation", "Change from previous selected run")
    section_id = "service-history" if group is None else f"service-portfolio-history-{group}"
    heading = "Selected service run count comparison" if group is None else f"Portfolio group {group} selected count comparison"
    region = "Selected service run comparisons" if group is None else f"Portfolio group {group} selected service run comparisons"
    return (f'<div id="{section_id}"><h3>{heading}</h3>'
            '<p>Explicit oldest-to-newest selection only; unselected runs may exist between these observations. '
            'This is not a complete history, an adjacent CI-run timeline, an assessment of test quality, '
            'or a CI recommendation. A skipped, missing, incomplete, carried, conflicting or otherwise '
            'ineligible selected observation blocks comparisons on both sides. Repeated source commitments, '
            'including partial overlap, withhold comparison because independent execution is unknown. '
            'Identical saved report bytes may recur in independent executions; this is not proof of copying. '
            'Saved counts remain visible where otherwise available. No matching source, '
            'instrumentation or test configuration is established by these aggregates.</p>'
            + _count_chart(records, blockers, section_id, group)
            + f'<div class="scroll" tabindex="0" role="region" aria-label="{region}">'
            '<table><caption>Selected saved service observations — count movement only</caption><thead><tr>'
            + ''.join(f'<th scope="col">{heading}</th>' for heading in headings)
            + '</tr></thead><tbody>' + ''.join(body) + '</tbody></table></div></div>')


def _portfolio_facts(row: dict, labels: bool) -> tuple[str, str, str, str, str]:
    scope = row["scope_record"]
    if row["conflicts"]:
        coverage = "Conflicting saved run; no current measured counts."
    elif scope is None:
        coverage = "Selected scope missing; no current measured counts."
    elif scope["state"] != "observed":
        coverage = f"{scope['state']}; no current measured counts."
    else:
        pct = contract.percent(scope["covered"], scope["measured"])
        coverage = f"{scope['covered']:,} / {scope['measured']:,} {scope['unit']}"
        coverage += f"; {pct}% (rounded down)" if pct is not None else "; percentage undefined"
    coverage += _carry_origin_note(scope, labels)
    native, tests, shards = row["native"], row["tests"], row["shards"]
    native_text = f"Caller-declared {native['status']}; exit " + (
        str(native["exit_code"]) if native["exit_code"] is not None else "not recorded")
    junit = ("JUnit not collected" if tests is None else
             f"{tests['state']}; {tests['records']} records; " +
             ", ".join(f"{tests[key]} {key}" for key in contract.OUTCOMES))
    gate = row["gate"] + ("; conflicts recorded, current verdict withheld" if row["conflicts"] else "")
    capture = (f"{shards['state']}; {shards['received']} received / "
               + (str(shards["expected"]) if shards["expected"] is not None else "unknown expected")
               + f"; {row['conflicts']} rejected conflicts"
               + ("; shared sources reported" if row["shared_sources"] else ""))
    return coverage, native_text, junit, gate, capture


def _portfolio(records: list[dict], labels: bool) -> str:
    _need(len({(row["identity"]["project"], row["identity"]["repository"]) for row in records}) >= 2,
          "Service portfolio requires at least two selected project/repository identities.")
    groups = {}
    for index, row in enumerate(records, 1):
        groups.setdefault(_history_context(row), []).append((index, row))

    def esc(value: Any) -> str:
        return escape(str(value), quote=True)

    body, histories = [], []
    repositories = {}
    for group, (ctx, entries) in enumerate(groups.items(), 1):
        indices = [index for index, _ in entries]
        selected = [row for _, row in entries]
        times = [row["observed_at"] for row in selected]
        _need(times == sorted(times), "Service portfolio requires oldest-to-newest selection within each group.")
        repo_number = repositories.setdefault(ctx[:2], len(repositories) + 1)
        title = (" / ".join(ctx) if labels else
                 f"Repository {repo_number} / group {group} ({ctx[-1].split(':', 1)[0]} scope)")
        latest = [(index, row) for index, row in entries if row["observed_at"] == times[-1]]
        links = ", ".join(f'<a href="#service-run-{index}">{esc(row["identity"]["run_id"] if labels else f"Service run {index}")}</a>'
                          for index, row in latest)
        if len(latest) != 1:
            facts = ("Ambiguous: tied latest selected observation times; no single latest row chosen.",) + ("Not inferred from tied rows.",) * 4
        else:
            facts = _portfolio_facts(latest[0][1], labels)
        group_link = (f'<a href="#service-portfolio-history-{group}">{esc(title)}</a>' if len(entries) > 1 else esc(title))
        if len(entries) > 1:
            histories.append(_history(selected, labels, indices, group))
        body.append(f'<tr><th scope="row">{group_link}</th><td>{len(entries)}</td><td>{esc(times[-1])}<br>{links}</td>'
                    + ''.join(f'<td>{esc(fact)}</td>' for fact in facts) + '</tr>')
    headings = ("Selected repository / branch / scope", "Selected records", "Latest selected UTC / details",
                "Saved coverage", "Native job", "Saved JUnit", "Saved service gate", "Capture / conflicts")
    return ('<div id="service-portfolio"><h3>Selected repository portfolio</h3>'
            '<p>Only explicitly selected saved query records are included. Groups follow the first selected '
            'project/repository/branch/scope, with caller-supplied oldest-to-newest order within each group. '
            'Latest selected is not latest actual: unselected runs or whole repositories may exist. '
            'Tied latest observations have no single latest fact. No cross-repository total, average, '
            'ranking, CI recommendation, or claim of organizational completeness is computed. '
            'The individual service gates are saved observations, not proof of execution or authorization.</p>'
            '<div class="scroll" tabindex="0" role="region" aria-label="Selected repository portfolio summary">'
            '<table><caption>Latest selected observations per repository / branch / scope</caption><thead><tr>'
            + ''.join(f'<th scope="col">{heading}</th>' for heading in headings)
            + '</tr></thead><tbody>' + ''.join(body) + '</tbody></table></div>' + ''.join(histories) + '</div>')


def render(records: list[dict], labels: bool, history: bool = False, portfolio: bool = False) -> str:
    """Separately pinned local saved-run cards with opt-in selected comparisons."""
    _need(not (history and portfolio), "Choose service history or portfolio, not both.")
    summary_html = _portfolio(records, labels) if portfolio else _history(records, labels) if history else ""
    def esc(value: Any) -> str:
        return escape(str(value), quote=True)

    def cell(label: str, value: Any) -> str:
        return f'<tr><th scope="row">{esc(label)}</th><td>{esc(value)}</td></tr>'

    cards = []
    for n, row in enumerate(records, 1):
        identity = row["identity"]
        label = (" / ".join(identity[key] for key in _ID) + " / " + row["scope"]
                 if labels else f"Service run {n} ({row['scope'].split(':', 1)[0]} scope)")
        scope = row["scope_record"]
        # A conflict must stay visible even though the original aggregate
        # itself passed validation; never make it a current coverage metric.
        if scope is None:
            coverage = "Requested scope not recorded; no counts available."
        elif row["conflicts"]:
            coverage = f"{scope['state']}; counts withheld because saved run has rejected conflicts."
        elif scope["state"] != "observed":
            coverage = f"{scope['state']}; no current measured counts."
        else:
            pct = contract.percent(scope["covered"], scope["measured"])
            coverage = (f"{scope['covered']:,} / {scope['measured']:,} {scope['unit']}; "
                        + (f"{pct}% (rounded down)" if pct is not None else "percentage undefined (zero measured)."))
        coverage += _carry_origin_note(scope, labels)
        native, shards, policy, tests = (row[key] for key in ("native", "shards", "policy", "tests"))
        native_text = f"Caller-declared {native['status']}; exit " + (
            str(native["exit_code"]) if native["exit_code"] is not None else "not recorded")
        shards_text = (f"{shards['state']}; {shards['received']} received / "
                       + (str(shards["expected"]) if shards["expected"] is not None else "unknown expected"))
        policy_text = ("not collected" if policy is None else
                       f"{policy['mode']}; {policy['verdict']}; "
                       + ", ".join(f"{policy['checks'][key]} {key}" for key in contract.CHECKS)
                       + f"; {policy['problems']} problems; exit {policy['exit_code']}")
        tests_text = ("not collected" if tests is None else
                      f"{tests['state']}; {tests['records']} records; "
                      + ", ".join(f"{tests[key]} {key}" for key in contract.OUTCOMES))
        if native["status"] == "passed" and tests and (tests["failed"] or tests["error"]):
            tests_text += "; saved failures/errors contradict declared native success"
        gate = row["gate"] + " (recomputed from saved aggregate, not a CI recommendation)"
        if row["conflicts"]:
            gate += "; withheld as a current verdict: rejected conflicts recorded"
        if shards["state"] != "complete":
            gate += "; full shard capture not asserted"
        if tests is None or tests["state"] != "observed":
            gate += "; complete JUnit evidence not established"
        summary = (cell("Observation time (UTC)", row["observed_at"])
                   + cell("Selected coverage", coverage)
                   + cell("Native job", native_text) + cell("Shard inventory", shards_text)
                   + cell("Saved policy", policy_text) + cell("Saved JUnit", tests_text)
                   + cell("Service gate", gate)
                   + cell("Rejected conflicts in this saved query", row["conflicts"])
                   + cell("Shared sources in this saved query", "reported; may be copied evidence"
                          if row["shared_sources"] else "not reported; independence not established"))
        if labels:
            summary += cell("Canonical aggregate SHA-256", row["evidence_pin"])
            summary += cell("Saved query SHA-256", row["query_pin"])
        anchor = f' id="service-run-{n}"' if history or portfolio else ''
        cards.append(f'<section{anchor}><h3>{esc(label)}</h3><div class="scroll" tabindex="0" role="region" '
                     f'aria-label="{esc(label)}"><table><caption>{esc(label)} — saved service aggregate</caption>'
                     '<thead><tr><th scope="col">Evidence</th><th scope="col">Saved value</th></tr></thead>'
                     f'<tbody>{summary}</tbody></table></div></section>')
    return ('<section id="service-runs"><h2>Selected saved aggregate service runs</h2>'
            '<p>Caller-supplied SHA-256 pins matched both the saved query bytes and reconstructed aggregate. '
            'Neither identifies or authenticates a CI execution or establishes current service authorization. '
            'A saved query may remain available after a capability is revoked. Conflict and shared-source fields describe '
            'the pinned query snapshot only, not a live service. No same-run relation to history rows, file '
            'detail, comparisons or coverage totals across scopes is inferred. Missing, carried, incomplete '
            'or conflicting coverage is not zero.</p>' + summary_html + ''.join(cards) + '</section>')
