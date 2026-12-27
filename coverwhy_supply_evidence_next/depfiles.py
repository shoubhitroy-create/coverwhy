"""Bounded GCC/Clang Make-style dependency evidence (no Make evaluation)."""

from __future__ import annotations

from typing import Any

from .common import MAX_ROWS, EvidenceError, Report, bounded_lines, scalar, text

MAX_TOKENS = 50_000


def _row(line: str) -> tuple[list[str], list[str]]:
    targets: list[str] = []
    deps: list[str] = []
    seen_colon = False
    token: list[str] = []

    def flush() -> None:
        if token:
            name = scalar("".join(token))
            (deps if seen_colon else targets).append(name)
            token.clear()

    i = 0
    while i < len(line):
        c = line[i]
        i += 1
        if c in " \t":
            flush()
        elif c == "\\":
            # GCC's Make escaping of spaces, '#', and backslashes.
            if i == len(line) or line[i] not in " \t#\\":
                raise EvidenceError("unsupported depfile escape")
            token.append(line[i])
            i += 1
        elif c == "$":
            if i == len(line) or line[i] != "$":
                raise EvidenceError("unresolved Make variable")
            token.append("$")
            i += 1
        elif c == ":":
            if seen_colon:
                raise EvidenceError("unsupported colon in dependency")
            flush()
            seen_colon = True
        elif c in "#;|%*?[]=":
            # No comments, recipes, wildcard/order-only/pattern rules or
            # assignments. "=" may be a filename, but its Make role is ambiguous.
            raise EvidenceError("unsupported Make syntax")
        else:
            token.append(c)
    flush()
    if not seen_colon or not targets:
        raise EvidenceError("missing target delimiter")
    if len(set(targets)) != len(targets) or len(set(deps)) != len(deps):
        raise EvidenceError("duplicate identities within depfile rule")
    return targets, deps


def parse(raw: bytes) -> dict[str, set[str]]:
    value = text(raw)
    # GCC emits backslash newline continuation. Refuse unrepresentable
    # embedded CR rather than silently invent a second line.
    value = value.replace("\r\n", "\n")
    if "\r" in value or not value.endswith("\n") or value.endswith("\\\n"):
        raise EvidenceError("unsupported depfile newline")
    value = value.replace("\\\n", " ")
    entries: dict[str, set[str]] = {}
    empty: set[str] = set()
    token_count = 0
    edge_count = 0
    for line in bounded_lines(value):
        if not line.strip():
            continue
        if len(line) > MAX_TOKENS * 256:
            raise EvidenceError("line budget")
        targets, deps = _row(line)
        token_count += len(targets) + len(deps)
        edge_count += len(targets) * len(deps)
        if (
            edge_count > MAX_TOKENS
            or token_count > MAX_TOKENS
            or len(targets) + len(deps) > MAX_ROWS
        ):
            raise EvidenceError("dependency token budget")
        for target in targets:
            if target in entries or target in empty:
                raise EvidenceError("ambiguous duplicate target rule")
            if deps:
                entries[target] = set(deps)
            else:
                empty.add(target)
    # -MP produces empty phony rules for dependencies; no evaluator needed.
    actual_deps = set().union(*entries.values()) if entries else set()
    if not entries or empty - actual_deps:
        raise EvidenceError("unsupported empty target outside header dependencies")
    return entries


def analyze(
    current_raw: bytes, before_raw: bytes | None, changed: list[str], same_scope: bool
) -> dict[str, Any]:
    current = parse(current_raw)
    before = parse(before_raw) if before_raw is not None else None
    if len(changed) > MAX_ROWS:
        raise EvidenceError("changed input limit")
    changes = {scalar(item) for item in changed}
    if len(changes) != len(changed):
        raise EvidenceError("duplicate changed input")
    r = Report("depfiles")
    current_slots = {key: i for i, key in enumerate(current, 1)}
    observed = set()
    # Work proportional to explicit dependency edges; no recursive build graph.
    for key, deps in current.items():
        relevant = deps & changes
        if relevant:
            observed.update(relevant)
            r.add(
                "target_records_dependency_on_selected_changed_input",
                current_slots[key],
            )
    for slot, label in enumerate(changed, 1):
        if label not in observed:
            r.add(
                "selected_changed_input_not_in_saved_dependency_edges",
                slot,
                uncertain=True,
            )
    if before is not None:
        before_slots = {key: i for i, key in enumerate(before, 1)}
        for key in before:
            if key not in current:
                r.add(
                    "prior_target_not_observed_in_candidate_depfile",
                    before_slots[key],
                    uncertain=True,
                )
                continue
            if not same_scope:
                r.add(
                    "same_target_dependency_scope_unattested",
                    before_slots[key],
                    current_slots[key],
                    uncertain=True,
                )
                continue
            if before[key] - current[key]:
                r.add(
                    "recorded_target_lost_dependency_edges",
                    before_slots[key],
                    current_slots[key],
                )
            if current[key] - before[key]:
                r.add(
                    "recorded_target_gained_dependency_edges",
                    before_slots[key],
                    current_slots[key],
                )
        for key in current:
            if key not in before:
                r.add(
                    "candidate_target_not_observed_in_prior_depfile",
                    current_slots[key],
                    uncertain=True,
                )
    return {
        **r.result(),
        "candidate_targets": len(current),
        "candidate_dependency_edges": sum(map(len, current.values())),
        "scope_attested_by_caller": same_scope,
        "selected_changed_inputs": len(changed),
        "predicts_rebuild_or_complete_graph": False,
    }
