"""Exact-subpath Node package export declarations, not module execution."""

from __future__ import annotations

import re
from typing import Any, Optional

from . import json_input
from .common import EvidenceError, Report, relative_name

MAX_QUERIES = 128
CONDITION = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{0,95}\Z")
PACKAGE = re.compile(r"(?:@[a-z0-9][a-z0-9._~-]*/)?[a-z0-9][a-z0-9._~-]*\Z")
# Exact declared statuses; UNKNOWN includes intentionally unsupported patterns.
State = tuple[str, Optional[str]]
UNKNOWN: State = ("unsupported", None)
NO_MATCH: State = ("not_mapped", None)
BLOCKED: State = ("explicitly_null", None)


def _subpath(value: str) -> str:
    if value == ".":
        return value
    if not value.startswith("./") or any(c in value for c in "%?#*"):
        raise EvidenceError("unsupported exact subpath")
    tail = relative_name(value[2:])
    if any(part.lower() == "node_modules" for part in tail.split("/")):
        raise EvidenceError("unsupported package path segment")
    return value


def _target(value: str) -> State:
    if value == ".":
        return UNKNOWN
    try:
        _subpath(value)
    except EvidenceError:
        return UNKNOWN
    return "mapped_to_literal_target", value


def _conditions(value: Any, active: set[str], depth: int = 0) -> State:
    if depth > 16:
        return UNKNOWN
    if value is None:
        return BLOCKED
    if isinstance(value, str):
        return _target(value)
    if not isinstance(value, dict):
        # Arrays permit fallback semantics outside this supported subset.
        return UNKNOWN
    if any(not CONDITION.fullmatch(key) for key in value):
        return UNKNOWN
    for key, item in value.items():
        if key == "default" or key in active:
            result = _conditions(item, active, depth + 1)
            if result != NO_MATCH:
                return result
    return NO_MATCH


def selected(package: dict[str, Any], subpath: str, active: set[str]) -> State:
    if "exports" not in package or package["exports"] is None:
        # Node's legacy main/direct path resolution isn't established by a
        # null/missing export field. Never imply blocked package import.
        return UNKNOWN
    value = package["exports"]
    if isinstance(value, dict):
        subpaths = [key for key in value if key.startswith(".")]
        if subpaths and len(subpaths) != len(value):
            return UNKNOWN
        if subpaths:
            # Exact keys win; pattern handling and arbitrary key syntax are
            # out of scope. Unrecognized competing syntax is conservative.
            if subpath in value:
                if any("*" not in key and not _valid_subpath(key) for key in value):
                    return UNKNOWN
                return _conditions(value[subpath], active)
            if any("*" in key or not _valid_subpath(key) for key in value):
                return UNKNOWN
            return NO_MATCH
    if subpath != ".":
        # A supported root-only export doesn't provide arbitrary subpaths.
        # Validate the root declaration first; unsupported root array/object
        # shapes don't prove subpath absence.
        return NO_MATCH if _conditions(value, active) != UNKNOWN else UNKNOWN
    return _conditions(value, active)


def _valid_subpath(value: str) -> bool:
    try:
        _subpath(value)
    except EvidenceError:
        return False
    return True


def _package(raw: bytes) -> dict[str, Any]:
    value = json_input.load(raw)
    name = value.get("name")
    if not isinstance(name, str) or not PACKAGE.fullmatch(name) or len(name) > 214:
        raise EvidenceError("unsupported package name")
    return value


def analyze(
    before_raw: bytes,
    candidate_raw: bytes,
    subpaths: list[str],
    condition_groups: list[str],
    same_scope: bool,
) -> dict[str, Any]:
    old, new = _package(before_raw), _package(candidate_raw)
    if (
        not subpaths
        or not condition_groups
        or len(subpaths) * len(condition_groups) > MAX_QUERIES
    ):
        raise EvidenceError("select bounded explicit query matrix")
    paths = [_subpath(path) for path in subpaths]
    if len(set(paths)) != len(paths):
        raise EvidenceError("duplicate exact subpath query")
    groups: list[set[str]] = []
    for value in condition_groups:
        tokens = value.split(",")
        if len(tokens) > 32 or any(
            not CONDITION.fullmatch(token) or token == "default" for token in tokens
        ):
            raise EvidenceError("supply bounded explicit active conditions")
        active = set(tokens)
        if len(active) != len(tokens) or active in groups:
            raise EvidenceError("duplicate condition group")
        groups.append(active)
    report = Report("node-exports")
    states = []
    for p_slot, path in enumerate(paths, 1):
        candidates = []
        for c_slot, conditions in enumerate(groups, 1):
            a, b = selected(old, path, conditions), selected(new, path, conditions)
            states.append(
                {
                    "subpath_slot": p_slot,
                    "condition_slot": c_slot,
                    "before_status": a[0],
                    "candidate_status": b[0],
                }
            )
            candidates.append(b)
            if not same_scope or old["name"] != new["name"]:
                report.add(
                    "package_export_comparison_scope_unattested_or_different_name",
                    p_slot,
                    c_slot,
                    uncertain=True,
                )
            elif UNKNOWN in (a, b):
                report.add(
                    "unsupported_export_selection_on_one_or_both_sides",
                    p_slot,
                    c_slot,
                    uncertain=True,
                )
            elif a[1] is not None and b[1] is None:
                report.add(
                    "prior_literal_export_mapping_not_observed_for_selected_conditions",
                    p_slot,
                    c_slot,
                )
            elif a[1] is None and b[1] is not None:
                report.add(
                    "candidate_literal_export_mapping_newly_observed", p_slot, c_slot
                )
            elif a[1] != b[1]:
                report.add(
                    "literal_export_target_changed_under_same_conditions",
                    p_slot,
                    c_slot,
                )
        # A single candidate's declared targets can differ by explicitly
        # supplied active conditions. This is not an executed import or
        # a finding of incompatible stateful modules.
        distinct = {
            target
            for status, target in candidates
            if status == "mapped_to_literal_target"
        }
        if len(distinct) > 1:
            report.add(
                "candidate_literal_export_targets_diverge_across_condition_groups",
                p_slot,
            )
        if UNKNOWN in candidates:
            report.add(
                "candidate_condition_group_comparison_incomplete",
                p_slot,
                uncertain=True,
            )
    return {
        **report.result(),
        "queries": states,
        "scope_attested_by_caller": same_scope,
        "runtime_resolution_or_file_presence_verified": False,
    }
