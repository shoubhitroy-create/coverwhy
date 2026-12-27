"""Reconcile saved Git stage entries with explicit submodule config output.

Inputs are native NUL-delimited git ls-files --stage -z and git config
--null --no-includes --file .gitmodules --list, not repository reads.
"""

from __future__ import annotations

import re
from typing import Any

from .common import MAX_ROWS, EvidenceError, Report, relative_name, scalar, text

ENTRY = re.compile(r"([0-7]{6}) ([0-9a-f]{40}|[0-9a-f]{64}) ([0-3])\t(.+)\Z", re.DOTALL)
CONFIG = re.compile(r"submodule\.(.+)\.(path|url)\Z", re.IGNORECASE)


def records(raw: bytes) -> list[str]:
    value = text(raw)
    if not value:
        return []
    if not value.endswith("\0"):
        raise EvidenceError("missing NUL record terminator")
    rows = value[:-1].split("\0")
    if len(rows) > MAX_ROWS or "" in rows:
        raise EvidenceError("invalid native record boundaries")
    return rows


def index(raw: bytes) -> tuple[dict[str, tuple[int, str]], set[str]]:
    result: dict[str, tuple[int, str]] = {}
    stage_keys = set()
    unresolved = set()
    any_stage_zero = set()
    oid_lengths = set()
    for slot, line in enumerate(records(raw), 1):
        m = ENTRY.fullmatch(line)
        if m is None:
            raise EvidenceError("invalid Git stage record")
        mode, oid, stage, name = m.groups()
        if mode not in ("100644", "100755", "120000", "160000"):
            raise EvidenceError("unsupported Git stage mode")
        oid_lengths.add(len(oid))
        if len(oid_lengths) > 1:
            raise EvidenceError("inconsistent object hash widths")
        name = relative_name(name)
        identity = (name, stage)
        if identity in stage_keys:
            raise EvidenceError("duplicate path/stage")
        stage_keys.add(identity)
        if stage != "0":
            unresolved.add(name)
        else:
            any_stage_zero.add(name)
            if mode == "160000":
                if set(oid) == {"0"}:
                    raise EvidenceError("missing gitlink object identity")
                result[name] = slot, oid
    if any_stage_zero & unresolved:
        raise EvidenceError("stage zero and conflict stages coexist")
    return result, unresolved


def config(raw: bytes) -> dict[str, tuple[int, str | None]]:
    sections: dict[str, dict[str, str]] = {}
    section_slots: dict[str, int] = {}
    for slot, line in enumerate(records(raw), 1):
        key, sep, value = line.partition("\n")
        if not sep:
            raise EvidenceError("missing config value")
        m = CONFIG.fullmatch(key)
        if m is None:
            # Other config keys (branch/update) are outside supported scope.
            continue
        section = scalar(m[1])
        field = m[2].lower()
        fields = sections.setdefault(section, {})
        if field in fields:
            raise EvidenceError("ambiguous repeated submodule config key")
        fields[field] = scalar(value)
        section_slots.setdefault(section, slot)
    result: dict[str, tuple[int, str | None]] = {}
    for identity, fields in sections.items():
        if "path" not in fields:
            raise EvidenceError("submodule URL without path")
        name = relative_name(fields["path"])
        if name in result:
            raise EvidenceError("multiple sections claim one submodule path")
        result[name] = section_slots[identity], fields.get("url")
    return result


def analyze(
    stage_raw: bytes,
    config_raw: bytes,
    before_stage_raw: bytes | None,
    before_config_raw: bytes | None,
    complete_scope: bool,
) -> dict[str, Any]:
    current, unresolved = index(stage_raw)
    mappings = config(config_raw)
    r = Report("gitlinks")
    for path, (slot, _) in current.items():
        if path not in mappings:
            r.add(
                "gitlink_without_recorded_submodule_mapping",
                slot,
                uncertain=not complete_scope,
            )
    for path, (slot, url) in mappings.items():
        if path in unresolved:
            r.add(
                "submodule_mapping_has_unresolved_git_index_stages",
                slot,
                uncertain=True,
            )
        elif path not in current:
            r.add(
                "submodule_mapping_without_recorded_stage_zero_gitlink",
                slot,
                uncertain=not complete_scope,
            )
        if url is None:
            r.add("submodule_mapping_without_recorded_url", slot, uncertain=True)
    if (before_stage_raw is None) != (before_config_raw is None):
        raise EvidenceError("incomplete previous evidence pair")
    if before_stage_raw is not None and before_config_raw is not None:
        prev, prev_unresolved = index(before_stage_raw)
        prev_mappings = config(before_config_raw)
        for path, (slot, oid) in current.items():
            if path in prev_unresolved:
                r.add("previous_gitlink_revision_is_unresolved", slot, uncertain=True)
            elif path in prev:
                old_slot, old_oid = prev[path]
                if not complete_scope or len(oid) != len(old_oid):
                    r.add(
                        "paired_gitlink_identity_context_unattested",
                        old_slot,
                        slot,
                        uncertain=True,
                    )
                elif old_oid != oid:
                    r.add("exact_gitlink_revision_changed", old_slot, slot)
        for path, (slot, url) in mappings.items():
            if path in prev_mappings:
                old_slot, old_url = prev_mappings[path]
                if not complete_scope or old_url is None or url is None:
                    r.add(
                        "paired_submodule_source_text_unavailable",
                        old_slot,
                        slot,
                        uncertain=True,
                    )
                elif old_url != url:
                    r.add("recorded_submodule_source_url_text_changed", old_slot, slot)

        for path, (slot, _) in current.items():
            if path not in prev and path not in prev_unresolved:
                r.add(
                    "candidate_gitlink_path_not_observed_in_prior_index",
                    slot,
                    uncertain=not complete_scope,
                )
        for path, (slot, _) in prev.items():
            if path in unresolved:
                r.add("candidate_gitlink_revision_is_unresolved", slot, uncertain=True)
            elif path not in current:
                r.add(
                    "prior_gitlink_path_not_observed_in_candidate_index",
                    slot,
                    uncertain=not complete_scope,
                )
    return {
        **r.result(),
        "stage_zero_gitlinks": len(current),
        "recorded_mappings": len(mappings),
        "unresolved_index_paths": len(unresolved),
        "scope_attested_by_caller": complete_scope,
        "actual_submodule_checkout_or_remote_verified": False,
    }
