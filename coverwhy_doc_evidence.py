"""Offline documentation evidence review: explicit normalized saved inputs only.

No link fetch, source/workspace discovery, help invocation or snippet execution.
The schemas are caller-declared interchange formats, not native checker imports.
"""
from __future__ import annotations

import argparse
import errno
import heapq
import json
import os
import re
import stat
import sys
from collections import Counter
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any, NoReturn, Optional, Sequence

MAX_BYTES = 4 * 1024 * 1024
MAX_DEPTH = 16
MAX_NODES = 350_000
MAX_RECORDS = 20_000
MAX_DETAILS = 250
MAX_STRING = 2_048
_URL = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")
_COMMAND = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.+-]{0,63}\Z", re.ASCII)
_OPTION = re.compile(r"(?:--[A-Za-z0-9][A-Za-z0-9_-]{0,63}|-[A-Za-z0-9])\Z", re.ASCII)
_HASH = re.compile(r"[a-f0-9]{64}\Z", re.ASCII)
_LINK_OBS = ("http_response", "local_file_present", "local_file_missing", "timeout", "blocked",
             "network_error", "excluded", "unsupported", "not_checked", "redirect_loop", "unknown")
_FRAGMENT = ("present", "missing", "unknown", "not_applicable")
_BROKEN = frozenset({"not_found_observed", "local_file_missing_observed", "fragment_missing_observed"})
_EXAMPLE_STATUS = ("passed", "failed", "skipped", "timeout", "not_run", "unknown")
_LIMITS = [
    "Only explicitly selected, caller-normalized saved evidence is assessed. No native link-checker ingestion, network requests, documentation scanning, command execution or snippet execution.",
    "Scope, completeness, producer settings and snippet fingerprints are supplied by the caller; origins, runtime behavior and report freshness are not independently verified.",
    "Results are advisory observations, never a documentation, link-health, release or merge gate.",
    "Raw documents, URLs, commands, option names, fingerprints, versions and snippet IDs are withheld. Record positions refer to the original saved input arrays; review even aggregate counts before sharing.",
]


class EvidenceError(ValueError):
    """Curated errors only: never include input text, identifiers or paths."""


def _read(path: str) -> bytes:
    if not path or _URL.match(path) or path.replace("\\", "/").startswith(("//", "/??/")):
        raise EvidenceError("Select an explicit local regular JSON file.")
    try:
        before = os.lstat(path)
        if not stat.S_ISREG(before.st_mode) or getattr(before, "st_file_attributes", 0) & getattr(
            stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0
        ):
            raise EvidenceError("Select a regular file, not a link or device.")
        if before.st_size > MAX_BYTES:
            raise EvidenceError("Input exceeds byte limit.")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(before, opened):
                raise EvidenceError("Selected input changed while opening.")
            data = stream.read(MAX_BYTES + 1)
            end = os.fstat(stream.fileno())
            if (opened.st_size, opened.st_mtime_ns, opened.st_ctime_ns) != (end.st_size, end.st_mtime_ns, end.st_ctime_ns):
                raise EvidenceError("Selected input changed while reading.")
    except EvidenceError:
        raise
    except (OSError, ValueError):
        raise EvidenceError("Cannot read selected local input.") from None
    if len(data) > MAX_BYTES:
        raise EvidenceError("Input exceeds byte limit.")
    return data


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise EvidenceError("Duplicate JSON object key.")
        result[key] = value
    return result


def _number(text: str) -> int:
    if len(text) > 10:
        raise EvidenceError("JSON integer exceeds supported range.")
    return int(text)


def _bad_number(_text: str) -> NoReturn:
    raise EvidenceError("Use bounded integer fields, not floating-point numbers.")


def _decode(data: bytes) -> Any:
    if len(data) > MAX_BYTES:
        raise EvidenceError("Input exceeds byte limit.")
    # Bound structural allocation before parsing, including arrays and objects.
    depth = nodes = 0
    quoted = escaped = False
    for byte in data:
        if quoted:
            if escaped:
                escaped = False
            elif byte == 92:
                escaped = True
            elif byte == 34:
                quoted = False
        elif byte == 34:
            quoted = True
            nodes += 1
        elif byte in (91, 123):
            depth += 1
            nodes += 1
        elif byte in (93, 125):
            depth -= 1
        elif byte in (44, 58):
            nodes += 1
        if depth > MAX_DEPTH or depth < 0 or nodes > MAX_NODES:
            raise EvidenceError("JSON structure exceeds limits or is malformed.")
    try:
        return json.loads(data.decode("utf-8-sig"), object_pairs_hook=_pairs,
                          parse_int=_number, parse_float=_bad_number, parse_constant=_bad_number)
    except (UnicodeError, json.JSONDecodeError, RecursionError, OverflowError):
        raise EvidenceError("Expected valid UTF-8 JSON.") from None


def _object(value: Any, required: set[str], optional: Optional[set[str]] = None) -> dict[str, Any]:
    if not isinstance(value, dict) or not required <= value.keys() or set(value) - required - (optional or set()):
        raise EvidenceError("Unsupported evidence object fields or shape.")
    return value


def _list(value: Any, limit: Optional[int] = None) -> list[Any]:
    bound = MAX_RECORDS if limit is None else limit
    if not isinstance(value, list) or len(value) > bound:
        raise EvidenceError("Expected a bounded evidence array.")
    return value


def _text(value: Any, bound: int = MAX_STRING) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > bound or any(
        ord(ch) < 32 or 127 <= ord(ch) <= 159 or 0xd800 <= ord(ch) <= 0xdfff for ch in value
    ):
        raise EvidenceError("Invalid or oversized private identifier.")
    return value


def _bool(value: Any) -> bool:
    if type(value) is not bool:
        raise EvidenceError("Expected an explicit boolean declaration.")
    return value


def _integer(value: Any, low: int, high: int) -> int:
    if type(value) is not int or not low <= value <= high:
        raise EvidenceError("Invalid or out-of-range integer field.")
    return value


def _choice(value: Any, allowed: Sequence[str]) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise EvidenceError("Unknown evidence vocabulary.")
    return value


def _producer(value: Any) -> tuple[str, str, str]:
    obj = _object(value, {"name", "version", "configuration"})
    return (_text(obj["name"], 256), _text(obj["version"], 256), _text(obj["configuration"], 256))


def _summary(mode: str, review: bool, incomplete: bool, body: dict[str, Any], limits: list[str]) -> dict[str, Any]:
    return {
        "schema": "coverwhy-doc-evidence-report-v1", "mode": mode,
        "advisory_only": True,
        "status": "review_observations_present" if review else "evidence_incomplete" if incomplete else "selected_observations_only",
        "evidence_incomplete": incomplete, **body, "limits": [*_LIMITS, *limits],
    }


class Detail:
    """Bounded deterministic details, preserving review observations before scope-only rows."""
    def __init__(self) -> None:
        self.heap: list[tuple[int, int, dict[str, Any]]] = []
        self.total = 0

    def add(self, row: dict[str, Any], priority: int = 1) -> None:
        self.total += 1
        item = (-priority, -self.total, row)
        if len(self.heap) < MAX_DETAILS:
            heapq.heappush(self.heap, item)
        elif item[:2] > self.heap[0][:2]:
            heapq.heapreplace(self.heap, item)

    def output(self) -> dict[str, Any]:
        return {"details": [row for _, _, row in sorted(self.heap, reverse=True)],
                "omitted_detail_rows": self.total - len(self.heap)}


LinkKey = tuple[str, str]


@dataclass(frozen=True)
class Link:
    record: int
    document: str = field(repr=False)
    target: str = field(repr=False)
    kind: str
    observation: str
    state: str
    http_status: Optional[int]
    fragment: str
    redirect: Optional[tuple[int, Optional[str]]] = field(repr=False)
    line: Optional[int]
    column: Optional[int]


@dataclass(frozen=True)
class LinkReport:
    scope: str = field(repr=False)
    producer: tuple[str, str, str] = field(repr=False)
    complete: bool
    links: dict[LinkKey, Link] = field(repr=False)


def _link_state(kind: str, observation: str, status: Optional[int], fragment: str) -> str:
    if observation == "local_file_missing":
        return "local_file_missing_observed"
    if observation == "local_file_present" or (observation == "http_response" and status is not None and 200 <= status <= 299):
        if fragment == "missing":
            return "fragment_missing_observed"
        if fragment == "unknown":
            return "fragment_unverified"
        return "reachable_observed"
    if observation == "http_response" and status is not None:
        if status in (404, 410):
            return "not_found_observed"
        if status in (401, 403, 407, 429, 451):
            return "access_limited_or_rate_limited"
        if 500 <= status <= 599:
            return "server_response_unconfirmed"
        if 300 <= status <= 399:
            return "http_3xx_response_unconfirmed"
        return "other_http_response_unconfirmed"
    return observation


def parse_links(data: bytes) -> LinkReport:
    root = _object(_decode(data), {"schema", "scope", "producer", "complete", "links"})
    if root["schema"] != "coverwhy-doc-links-v1":
        raise EvidenceError("Expected normalized documentation link evidence v1.")
    scope, producer, complete = _text(root["scope"], 256), _producer(root["producer"]), _bool(root["complete"])
    result: dict[LinkKey, Link] = {}
    for index, item in enumerate(_list(root["links"]), 1):
        row = _object(item, {"document", "target", "kind", "observation", "fragment"}, {"http_status", "redirect", "line", "column"})
        document, target = _text(row["document"]), _text(row["target"])
        kind = _choice(row["kind"], ("http", "local"))
        obs = _choice(row["observation"], _LINK_OBS)
        fragment = _choice(row["fragment"], _FRAGMENT)
        code = _integer(row["http_status"], 100, 599) if "http_status" in row else None
        if (obs == "http_response") != (code is not None) or (obs == "http_response" and kind != "http"):
            raise EvidenceError("HTTP response evidence requires explicit HTTP kind and status.")
        if obs in ("local_file_present", "local_file_missing") and kind != "local":
            raise EvidenceError("Local file observation requires local kind.")
        if obs == "redirect_loop" and kind != "http":
            raise EvidenceError("Redirect observation requires HTTP kind.")
        parent_reached = obs == "local_file_present" or (obs == "http_response" and code is not None and 200 <= code <= 299)
        if fragment in ("present", "missing") and not parent_reached:
            raise EvidenceError("Explicit fragment checks require reachable parent evidence.")
        redirect: Optional[tuple[int, Optional[str]]] = None
        if "redirect" in row:
            if kind != "http" or obs != "http_response":
                raise EvidenceError("Redirect detail requires an HTTP response.")
            detail = _object(row["redirect"], {"hops"}, {"final_target"})
            hops = _integer(detail["hops"], 0, 100)
            if (hops > 0) != ("final_target" in detail):
                raise EvidenceError("Positive redirect hops require an explicit final target.")
            redirect = (hops, _text(detail["final_target"]) if hops else None)
        line = _integer(row["line"], 1, 1_000_000_000) if "line" in row else None
        column = _integer(row["column"], 1, 1_000_000_000) if "column" in row else None
        if column is not None and line is None:
            raise EvidenceError("Recorded column requires a line.")
        key = (document, target)
        if key in result:
            raise EvidenceError("Duplicate document-target identity; normalize explicitly without guessing.")
        result[key] = Link(index, document, target, kind, obs, _link_state(kind, obs, code, fragment), code,
                           fragment, redirect, line, column)
    return LinkReport(scope, producer, complete, result)


def _link_snapshot(report: LinkReport) -> dict[str, Any]:
    counts = Counter(row.state for row in report.links.values())
    broken = sum(counts[k] for k in _BROKEN)
    reached = counts["reachable_observed"]
    return {"recorded_links": len(report.links), "caller_declared_complete": report.complete,
            "states": dict(sorted(counts.items())), "broken_evidence_observations": broken,
            "reachable_observations": reached, "unknown_or_unchecked": len(report.links) - broken - reached}


def _link_view(row: Optional[Link], documents: dict[str, int]) -> Optional[dict[str, Any]]:
    if row is None:
        return None
    return {"record": row.record, "document_slot": documents[row.document], "line": row.line, "column": row.column,
            "kind": row.kind, "state": row.state, "http_status": row.http_status, "fragment": row.fragment,
            "redirect_hops": row.redirect[0] if row.redirect is not None else None}


def compare_links(base: LinkReport, candidate: LinkReport, comparable: bool = False) -> dict[str, Any]:
    before, after = _link_snapshot(base), _link_snapshot(candidate)
    same_scope, same_producer = base.scope == candidate.scope, base.producer == candidate.producer
    comp = same_scope and same_producer and base.complete and candidate.complete and comparable
    docs = {name: i for i, name in enumerate(sorted({r.document for r in (*base.links.values(), *candidate.links.values())}), 1)}
    counts: Counter[str] = Counter()
    transitions: Counter[str] = Counter()
    details = Detail()
    if same_scope:
        for key in sorted(base.links.keys() | candidate.links.keys()):
            a, b = base.links.get(key), candidate.links.get(key)
            events: list[str] = []
            if a is None:
                counts["candidate_only"] += 1
                if b is not None and b.state in _BROKEN:
                    counts["candidate_only_broken_observations"] += 1
                events.append("candidate_only_not_previously_observed")
            elif b is None:
                counts["baseline_only"] += 1
                if a.state in _BROKEN:
                    counts["baseline_only_broken_not_proven_fixed"] += 1
                events.append("baseline_only_not_proven_removed_or_fixed")
            else:
                counts["matched_exact_document_target"] += 1
                if a.kind != b.kind:
                    counts["incompatible_kind"] += 1
                    events.append("kind_changed_incomparable")
                else:
                    transitions[a.state + "_to_" + b.state] += 1
                    if a.state != b.state:
                        counts["changed_observed_state"] += 1
                        events.append("observed_state_changed")
                    if a.state == "reachable_observed" and b.state in _BROKEN:
                        counts["reachable_to_broken_observed"] += 1
                        events.append("candidate_broken_after_reachable_observation")
                    if a.state in _BROKEN and b.state in _BROKEN:
                        counts["preexisting_broken_on_both"] += 1
                        events.append("preexisting_broken_observed_on_both")
                    if a.state in _BROKEN and b.state == "reachable_observed":
                        counts["broken_to_reachable_observed"] += 1
                        events.append("reachable_after_broken_not_proven_fixed")
                    if b.state in _BROKEN and a.state not in _BROKEN and a.state != "reachable_observed":
                        counts["broken_after_unknown_baseline"] += 1
                        events.append("candidate_broken_baseline_unknown")
                    if a.http_status != b.http_status and a.http_status is not None and b.http_status is not None:
                        counts["explicit_http_status_changed"] += 1
                        events.append("explicit_http_status_changed")
                    if a.fragment != "unknown" and b.fragment != "unknown":
                        counts["fragment_state_pairs_declared"] += 1
                        if a.fragment != b.fragment:
                            counts["explicit_fragment_changed"] += 1
                            events.append("explicit_fragment_changed")
                    else:
                        counts["fragment_state_pairs_unavailable"] += 1
                        if a.fragment != b.fragment:
                            counts["fragment_evidence_availability_changed"] += 1
                            events.append("fragment_evidence_availability_changed")
                    if a.redirect is not None and b.redirect is not None:
                        counts["redirect_pairs_observed"] += 1
                        if a.redirect != b.redirect:
                            counts["redirect_changed"] += 1
                            events.append("explicit_redirect_hops_or_destination_changed")
                    elif a.kind == "http":
                        counts["http_redirect_pairs_unavailable"] += 1
                        if (a.redirect is None) != (b.redirect is None):
                            counts["redirect_evidence_availability_changed"] += 1
                            events.append("redirect_evidence_availability_changed")
                    if a.observation in ("local_file_present", "local_file_missing") and b.observation in ("local_file_present", "local_file_missing"):
                        counts["local_file_pairs_observed"] += 1
                        if a.observation != b.observation:
                            counts["explicit_local_file_outcome_changed"] += 1
                            events.append("explicit_local_file_outcome_changed")
            if b is not None and b.state not in _BROKEN and b.state != "reachable_observed" and not events:
                events.append("candidate_unknown_or_unchecked")
            if events:
                priority = 0 if b is not None and b.state in _BROKEN else 1 if b is not None and b.state != "reachable_observed" else 2
                details.add({"events": events, "baseline": _link_view(a, docs), "candidate": _link_view(b, docs)}, priority)
    else:
        for b in candidate.links.values():
            if b.state != "reachable_observed":
                details.add({"events": ["candidate_observation_scope_mismatch"], "baseline": None, "candidate": _link_view(b, docs)},
                            0 if b.state in _BROKEN else 1)
    names = ("candidate_only", "baseline_only", "candidate_only_broken_observations", "baseline_only_broken_not_proven_fixed",
             "matched_exact_document_target", "incompatible_kind", "changed_observed_state", "reachable_to_broken_observed",
             "preexisting_broken_on_both", "broken_to_reachable_observed", "broken_after_unknown_baseline",
             "explicit_http_status_changed", "explicit_fragment_changed", "fragment_evidence_availability_changed",
             "redirect_pairs_observed", "http_redirect_pairs_unavailable", "redirect_changed", "redirect_evidence_availability_changed",
             "fragment_state_pairs_declared", "fragment_state_pairs_unavailable", "local_file_pairs_observed", "explicit_local_file_outcome_changed")
    incomplete = (not comp or before["unknown_or_unchecked"] > 0 or after["unknown_or_unchecked"] > 0
                  or counts["incompatible_kind"] > 0 or counts["redirect_evidence_availability_changed"] > 0
                  or counts["baseline_only_broken_not_proven_fixed"] > 0)
    scope = "scope_mismatch" if not same_scope else "comparable_caller_declared" if comp else "matched_scope_descriptive_only"
    review = after["broken_evidence_observations"] > 0 or counts["redirect_changed"] > 0 or counts["explicit_fragment_changed"] > 0
    return _summary("links", review, incomplete, {
        "comparison_status": scope, "same_producer_and_configuration": same_producer,
        "caller_asserted_comparable": comparable, "baseline": before, "candidate": after,
        "comparison_counts": {k: counts[k] for k in names} if same_scope else None,
        "newly_broken_candidates_after_reachable_observation": counts["reachable_to_broken_observed"] if comp else None,
        "matched_observed_state_transitions": dict(sorted(transitions.items())) if same_scope else None, **details.output(),
    }, [
        "HTTP 404/410, explicit local missing files and explicit missing fragments are broken-evidence observations at check time, not guaranteed permanent defects. 429, access restrictions, timeouts, network/server errors, redirect loops and unchecked fragments are unknown, not broken/healthy.",
        "Exact document and target identity; duplicates rejected. Missing links in later saved evidence are not fixed. New target references are separate scope additions; no guessed URL/path normalization or redirect identities.",
        "Only explicitly recorded redirect pairs can establish changed hops/destination; lack of redirect evidence does not mean no redirect. Local/fragment outcomes require explicit saved observations.",
    ])


CommandKey = tuple[str, tuple[str, ...], str]


@dataclass(frozen=True)
class Inventory:
    role: str
    scope: str = field(repr=False)
    complete: bool
    entries: dict[CommandKey, int] = field(repr=False)
    pins: dict[str, tuple[int, str]] = field(repr=False)


def _command(value: Any) -> tuple[str, ...]:
    values = _list(value, 16)
    if not values or any(not isinstance(v, str) or not _COMMAND.fullmatch(v) for v in values):
        raise EvidenceError("Command identities must be explicit literal token arrays.")
    return tuple(values)


def parse_inventory(data: bytes) -> Inventory:
    root = _object(_decode(data), {"schema", "role", "scope", "complete", "entries", "pins"})
    if root["schema"] != "coverwhy-doc-interface-v1":
        raise EvidenceError("Expected normalized documentation interface v1.")
    role = _choice(root["role"], ("documentation", "implementation"))
    scope, complete = _text(root["scope"], 256), _bool(root["complete"])
    entries: dict[CommandKey, int] = {}
    for index, item in enumerate(_list(root["entries"]), 1):
        row = _object(item, {"kind", "command"}, {"token"})
        kind = _choice(row["kind"], ("command", "option", "example"))
        command = _command(row["command"])
        if (kind == "command") == ("token" in row):
            raise EvidenceError("Options and examples require a token; commands do not.")
        token = _text(row["token"], 256) if "token" in row else ""
        if kind == "option" and not _OPTION.fullmatch(token):
            raise EvidenceError("Option identity must be a literal option spelling.")
        key = (kind, command, token)
        if key in entries:
            raise EvidenceError("Duplicate interface identity.")
        entries[key] = index
    if complete and any(kind != "command" and ("command", command, "") not in entries for kind, command, _ in entries):
        raise EvidenceError("Complete interface inventory must list each child entry's command.")
    pins: dict[str, tuple[int, str]] = {}
    for index, item in enumerate(_list(root["pins"]), 1):
        row = _object(item, {"name", "value"})
        name, value = _text(row["name"], 256), _text(row["value"], 256)
        if name in pins:
            raise EvidenceError("Duplicate version/pin identity.")
        pins[name] = (index, value)
    return Inventory(role, scope, complete, entries, pins)


def _inventory_counts(report: Inventory) -> dict[str, Any]:
    counts = Counter(key[0] for key in report.entries)
    return {"caller_declared_complete": report.complete, "entries": {key: counts[key] for key in ("command", "option", "example")},
            "pins": len(report.pins)}


def compare_inventory(doc: Inventory, impl: Inventory, previous: Optional[Inventory] = None) -> dict[str, Any]:
    if doc.role != "documentation" or impl.role != "implementation" or previous is not None and previous.role != "implementation":
        raise EvidenceError("Select documentation then implementation inventory; prior inventory must be implementation.")
    same_scope = doc.scope == impl.scope
    complete = same_scope and doc.complete and impl.complete
    counters: dict[str, Counter[str]] = {kind: Counter() for kind in ("command", "option", "example")}
    pins: Counter[str] = Counter()
    history: Counter[str] = Counter()
    details = Detail()
    if same_scope:
        for key in sorted(doc.entries.keys() | impl.entries.keys()):
            d, i = doc.entries.get(key), impl.entries.get(key)
            state = "matched" if d is not None and i is not None else "documentation_only" if d is not None else "implementation_only"
            counters[key[0]][state] += 1
            if state != "matched":
                details.add({"kind": key[0], "state": state, "documentation_record": d, "implementation_record": i})
        for pin in sorted(doc.pins.keys() | impl.pins.keys()):
            dp, ip = doc.pins.get(pin), impl.pins.get(pin)
            state = "documentation_only" if ip is None else "implementation_only" if dp is None else "equal" if dp[1] == ip[1] else "different"
            pins[state] += 1
            if state != "equal":
                details.add({"kind": "version_pin", "state": state,
                             "documentation_record": dp[0] if dp else None, "implementation_record": ip[0] if ip else None})
    prior_comparable = previous is not None and previous.scope == impl.scope and previous.complete and impl.complete
    prior_scope = previous is not None and previous.scope == impl.scope
    if previous is not None and prior_scope:
        for key in sorted(previous.entries.keys() | impl.entries.keys()):
            p, i = previous.entries.get(key), impl.entries.get(key)
            if p is not None and i is not None:
                history["matched"] += 1
                continue
            state = "previous_only" if p is not None else "current_only"
            history[state] += 1
            history[state + "_" + key[0]] += 1
            if p is not None and key in doc.entries and same_scope:
                history["previous_only_still_documented"] += 1
            details.add({"kind": key[0], "state": state, "previous_implementation_record": p, "implementation_record": i})
        for pin in sorted(previous.pins.keys() | impl.pins.keys()):
            p_pin, i_pin = previous.pins.get(pin), impl.pins.get(pin)
            state = "previous_only" if i_pin is None else "current_only" if p_pin is None else "equal" if p_pin[1] == i_pin[1] else "different"
            history["implementation_pin_" + state] += 1
            if state != "equal":
                details.add({"kind": "version_pin", "state": "implementation_pin_" + state,
                             "previous_implementation_record": p_pin[0] if p_pin else None,
                             "implementation_record": i_pin[0] if i_pin else None})
    counts = {kind: {state: counters[kind][state] for state in ("matched", "documentation_only", "implementation_only")}
              for kind in counters}
    review = same_scope and (any(r["documentation_only"] or r["implementation_only"] for r in counts.values())
                             or any(pins[k] for k in ("different", "documentation_only", "implementation_only")))
    return _summary("inventory", review, not complete or (previous is not None and not prior_comparable), {
        "comparison_status": "scope_mismatch" if not same_scope else "complete_caller_declared" if complete else "partial_descriptive_only",
        "documentation": _inventory_counts(doc), "implementation": _inventory_counts(impl),
        "entry_counts": counts if same_scope else None,
        "version_pin_counts": {k: pins[k] for k in ("equal", "different", "documentation_only", "implementation_only")} if same_scope else None,
        "previous_implementation_status": "not_supplied" if previous is None else "scope_mismatch" if not prior_scope else "complete_caller_declared" if prior_comparable else "partial_descriptive_only",
        "previous_implementation_counts": dict(sorted(history.items())) if prior_scope else None, **details.output(),
    }, [
        "Only exact documented vs implementation command-token/option/example identities and named version-pin values are compared. No source scanning, help invocation, argument behavior or semantic version interpretation.",
        "Documentation-only and implementation-only indicate absent entries in the selected inventory, not proof commands are broken or undocumented everywhere. Partial inventories never establish absence in the entire product.",
        "Prior implementation inventory, if selected, shows previously listed versus currently listed entries and named pin changes; no removed behavior or application compatibility claim.",
    ])


@dataclass(frozen=True)
class Snippet:
    record: int
    fingerprint: str = field(repr=False)
    required: bool


@dataclass(frozen=True)
class SnippetOutcome:
    record: int
    fingerprint: str = field(repr=False)
    outcome: str


@dataclass(frozen=True)
class SnippetManifest:
    scope: str = field(repr=False)
    complete: bool
    snippets: dict[str, Snippet] = field(repr=False)


@dataclass(frozen=True)
class SnippetResults:
    scope: str = field(repr=False)
    producer: tuple[str, str, str] = field(repr=False)
    complete: bool
    outcomes: dict[str, SnippetOutcome] = field(repr=False)


def _fingerprint(value: Any) -> str:
    if not isinstance(value, str) or not _HASH.fullmatch(value):
        raise EvidenceError("Expected an explicit lowercase SHA-256 snippet fingerprint.")
    return value


def parse_snippets(data: bytes) -> SnippetManifest:
    root = _object(_decode(data), {"schema", "scope", "complete", "snippets"})
    if root["schema"] != "coverwhy-doc-snippets-v1":
        raise EvidenceError("Expected normalized declared snippet inventory v1.")
    declared: dict[str, Snippet] = {}
    for index, item in enumerate(_list(root["snippets"]), 1):
        row = _object(item, {"id", "fingerprint", "required"})
        key = _text(row["id"], 256)
        if key in declared:
            raise EvidenceError("Duplicate snippet declaration identity.")
        declared[key] = Snippet(index, _fingerprint(row["fingerprint"]), _bool(row["required"]))
    return SnippetManifest(_text(root["scope"], 256), _bool(root["complete"]), declared)


def parse_snippet_results(data: bytes) -> SnippetResults:
    root = _object(_decode(data), {"schema", "scope", "producer", "complete", "results"})
    if root["schema"] != "coverwhy-doc-snippet-results-v1":
        raise EvidenceError("Expected normalized saved snippet results v1.")
    results: dict[str, SnippetOutcome] = {}
    for index, item in enumerate(_list(root["results"]), 1):
        row = _object(item, {"id", "fingerprint", "outcome"})
        key = _text(row["id"], 256)
        if key in results:
            raise EvidenceError("Duplicate snippet outcome identity.")
        results[key] = SnippetOutcome(index, _fingerprint(row["fingerprint"]), _choice(row["outcome"], _EXAMPLE_STATUS))
    return SnippetResults(_text(root["scope"], 256), _producer(root["producer"]), _bool(root["complete"]), results)


def _snippet_state(declared: Snippet, outcome: Optional[SnippetOutcome]) -> str:
    if outcome is None:
        return "missing_result"
    if declared.fingerprint != outcome.fingerprint:
        return "stale_or_different_fingerprint"
    return outcome.outcome


def review_snippets(manifest: SnippetManifest, results: SnippetResults, previous: Optional[SnippetResults] = None,
                    comparable: bool = False) -> dict[str, Any]:
    scope_matches = manifest.scope == results.scope
    comp = (scope_matches and previous is not None and previous.scope == results.scope and previous.producer == results.producer
            and previous.complete and results.complete and manifest.complete and comparable)
    previous_scope = previous is not None and scope_matches and previous.scope == results.scope
    counts: Counter[str] = Counter()
    required_counts: Counter[str] = Counter()
    history: Counter[str] = Counter()
    details = Detail()
    if scope_matches:
        for key, declared in manifest.snippets.items():
            outcome = results.outcomes.get(key)
            state = _snippet_state(declared, outcome)
            counts[state] += 1
            if declared.required:
                required_counts[state] += 1
            old = previous.outcomes.get(key) if previous_scope and previous is not None else None
            previous_state = _snippet_state(declared, old) if previous_scope else None
            events: list[str] = []
            if previous_state is not None:
                history[previous_state + "_to_" + state] += 1
                if previous_state == "passed" and state == "failed":
                    events.append("failed_after_recorded_pass_same_declared_fingerprint")
                if previous_state == "failed" and state == "passed":
                    events.append("passed_after_recorded_failure_same_declared_fingerprint")
            if state != "passed" or events:
                details.add({"state": state, "required": declared.required, "declaration_record": declared.record,
                             "result_record": outcome.record if outcome else None, "previous_result_record": old.record if old else None,
                             "previous_state": previous_state, "events": events}, 0 if state == "failed" else 1)
        for key in sorted(results.outcomes.keys() - manifest.snippets.keys()):
            counts["result_only_undeclared"] += 1
            details.add({"state": "result_only_undeclared", "required": None, "declaration_record": None,
                         "result_record": results.outcomes[key].record, "previous_result_record": None, "previous_state": None,
                         "events": []})
    unknown = sum(counts[k] for k in (*_EXAMPLE_STATUS[2:], "missing_result", "stale_or_different_fingerprint", "result_only_undeclared"))
    review = counts["failed"] > 0
    incomplete = not scope_matches or not manifest.complete or not results.complete or unknown > 0 or (previous is not None and not comp)
    all_states = (*_EXAMPLE_STATUS, "missing_result", "stale_or_different_fingerprint", "result_only_undeclared")
    return _summary("examples", review, incomplete, {
        "comparison_status": "scope_mismatch" if not scope_matches else "linked_saved_evidence",
        "declared_snippets": len(manifest.snippets), "declared_required": sum(s.required for s in manifest.snippets.values()),
        "recorded_results": len(results.outcomes), "manifest_complete_declared": manifest.complete,
        "results_complete_declared": results.complete,
        "outcome_counts": {k: counts[k] for k in all_states} if scope_matches else None,
        "required_outcome_counts": {k: required_counts[k] for k in all_states if k != "result_only_undeclared"} if scope_matches else None,
        "prior_result_status": "not_supplied" if previous is None else "scope_mismatch" if not previous_scope else "comparable_caller_declared" if comp else "descriptive_only",
        "newly_failed_candidates": history["passed_to_failed"] if comp else None,
        "prior_observed_state_transitions": dict(sorted(history.items())) if previous_scope else None,
        **details.output(),
    }, [
        "Exact snippet ID and caller-supplied SHA-256 fingerprint link a declared example to a saved result. No snippet contents read or executed; fingerprint authenticity or intended environment is not independently verified.",
        "A stale/different fingerprint, missing result, skipped, timeout, unknown, not run or undeclared result is not a passed or failed current example. Prior comparisons require same declared snippet fingerprint and comparable submitted evidence.",
    ])


def _render(report: dict[str, Any]) -> str:
    lines = ["Documentation evidence review: " + report["mode"], "Status: " + report["status"],
             "Evidence incomplete: " + ("yes" if report["evidence_incomplete"] else "not indicated by selected declarations")]
    for key, value in report.items():
        if key not in {"schema", "mode", "status", "advisory_only", "evidence_incomplete", "limits", "details", "omitted_detail_rows"}:
            lines.append(key.replace("_", " ") + ": " + json.dumps(value, ensure_ascii=True, sort_keys=True))
    lines.extend(json.dumps(row, ensure_ascii=True, sort_keys=True) for row in report["details"][:12])
    hidden = max(0, len(report["details"]) - 12) + report["omitted_detail_rows"]
    if hidden:
        lines.append(f"{hidden} detail row(s) not shown in text; JSON retains at most {MAX_DETAILS} rows.")
    lines.extend(report["limits"])
    return "\n".join(lines)


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(2, "coverwhy-doc-evidence: invalid arguments; use --help.\n")


def _stdout_is_pipe() -> bool:
    try:
        return stat.S_ISFIFO(os.fstat(sys.stdout.fileno()).st_mode)
    except (AttributeError, OSError, ValueError):
        return False


def _broken_stdout_error(error: OSError, pipe: bool) -> bool:
    return (isinstance(error, BrokenPipeError) or error.errno == errno.EPIPE or
            os.name == "nt" and pipe and (error.errno == errno.EINVAL or getattr(error, "winerror", None) in (109, 232, 233)))


def _discard_failed_stdout() -> None:
    old = sys.stdout
    try:
        sink = open(os.devnull, "w", encoding="utf-8")
    except OSError:
        return
    with suppress(AttributeError, OSError, ValueError):
        os.dup2(sink.fileno(), old.fileno())
    with suppress(OSError, ValueError):
        old.flush()
    sys.stdout = sink
    if sys.__stdout__ is old:
        sys.__stdout__ = sink  # type: ignore[misc]
    with suppress(OSError, ValueError):
        old.close()


def _emit(output: str, status: int) -> int:
    pipe = _stdout_is_pipe()
    try:
        print(output, flush=True)
    except OSError as exc:
        _discard_failed_stdout()
        if not _broken_stdout_error(exc, pipe):
            with suppress(OSError, ValueError):
                print("Cannot write documentation evidence output.", file=sys.stderr, flush=True)
            return 2
    return status


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _Parser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    links = sub.add_parser("links", help="Compare explicit saved link observations")
    links.add_argument("baseline")
    links.add_argument("candidate")
    links.add_argument("--confirm-comparable", action="store_true", help="Assert comparable completed check scope/selection")
    inventory = sub.add_parser("inventory", help="Review documented vs saved implementation inventory")
    inventory.add_argument("documentation")
    inventory.add_argument("implementation")
    inventory.add_argument("--previous-implementation")
    examples = sub.add_parser("examples", help="Link declared snippets to saved validation outcomes")
    examples.add_argument("manifest")
    examples.add_argument("results")
    examples.add_argument("--previous-results")
    examples.add_argument("--confirm-comparable", action="store_true", help="Assert comparable completed example-validation runs")
    for command in (links, inventory, examples):
        command.add_argument("--json", action="store_true", help="Output bounded advisory JSON")
    args = parser.parse_args(argv)
    try:
        if args.mode == "links":
            result = compare_links(parse_links(_read(args.baseline)), parse_links(_read(args.candidate)), args.confirm_comparable)
        elif args.mode == "inventory":
            result = compare_inventory(parse_inventory(_read(args.documentation)), parse_inventory(_read(args.implementation)),
                                       parse_inventory(_read(args.previous_implementation)) if args.previous_implementation else None)
        else:
            result = review_snippets(parse_snippets(_read(args.manifest)), parse_snippet_results(_read(args.results)),
                                     parse_snippet_results(_read(args.previous_results)) if args.previous_results else None,
                                     args.confirm_comparable)
    except EvidenceError as exc:
        if args.json:
            return _emit(json.dumps({"schema": "coverwhy-doc-evidence-report-v1", "status": "inconclusive",
                                     "advisory_only": True, "error": str(exc)}, ensure_ascii=True), 2)
        print("coverwhy-doc-evidence: " + str(exc), file=sys.stderr)
        return 2
    return _emit(json.dumps(result, ensure_ascii=True, sort_keys=True, indent=2) if args.json else _render(result), 0)


if __name__ == "__main__":
    raise SystemExit(main())
