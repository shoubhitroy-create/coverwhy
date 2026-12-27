"""Compare explicitly captured native pkg-config normal/static link receipts."""

from __future__ import annotations

import re
import shlex
from collections import Counter
from typing import Any

from . import json_input
from .common import EvidenceError, Report, scalar

SCHEMA = "pkg-config-link-receipt-v1"
REQUIREMENT = re.compile(r"([A-Za-z0-9_.+:-]+)(?:\s*(<=|>=|=|<|>)\s*([^\s]+))?\Z")
MAX_FLAGS = 4096


def field(value: Any) -> str:
    if (
        not isinstance(value, str)
        or len(value) > 131072
        or any(c in value for c in ("\0", "\r"))
    ):
        raise EvidenceError("unsupported saved pkg-config output")
    return value


def flags(value: Any) -> list[str]:
    raw = field(value).rstrip("\n")
    if "\n" in raw or any(ord(c) < 32 and c != "\t" for c in raw):
        raise EvidenceError("unsupported flag receipt framing")
    # shlex only tokenizes the saved POSIX-style output. Nothing is passed
    # to a shell, compiler or linker, and flags are never executed.
    items = shlex.split(raw, posix=True, comments=False)
    if len(items) > MAX_FLAGS:
        raise EvidenceError("flag token budget")
    return [scalar(item) for item in items]


def requirements(value: Any) -> Counter[tuple[str, str | None, str | None]]:
    records = field(value).splitlines()
    if len(records) > MAX_FLAGS:
        raise EvidenceError("requirement record budget")
    result: Counter[tuple[str, str | None, str | None]] = Counter()
    for record in records:
        if not record.strip():
            continue
        m = REQUIREMENT.fullmatch(record.strip())
        if m is None:
            raise EvidenceError("unsupported pkg-config requirement record")
        package = scalar(m[1])
        version = scalar(m[3]) if m[3] is not None else None
        result[package, m[2], version] += 1
    return result


def parse(
    raw: bytes,
) -> tuple[
    str,
    list[str],
    list[str],
    Counter[tuple[str, str | None, str | None]],
    Counter[tuple[str, str | None, str | None]],
]:
    obj = json_input.load(raw)
    if (
        set(obj)
        != {
            "schema",
            "package",
            "normal_libs",
            "static_libs",
            "public_requires",
            "private_requires",
        }
        or obj["schema"] != SCHEMA
    ):
        raise EvidenceError("unsupported native receipt schema")
    package = obj["package"]
    if (
        not isinstance(package, str)
        or not package
        or not re.fullmatch(r"[A-Za-z0-9_.+:-]+", package)
    ):
        raise EvidenceError("invalid package label")
    return (
        scalar(package),
        flags(obj["normal_libs"]),
        flags(obj["static_libs"]),
        requirements(obj["public_requires"]),
        requirements(obj["private_requires"]),
    )


def analyze(a: bytes, b: bytes, same: bool) -> dict[str, Any]:
    old, new = parse(a), parse(b)
    r = Report("pkg-config")
    # A normal-mode command can legitimately omit flags from the static
    # command and vice versa. Compare exact recorded sequences and multisets.
    if not same or old[0] != new[0]:
        r.add(
            "pkg_config_comparison_scope_different_or_unattested", 1, 2, uncertain=True
        )
    else:
        old_normal, old_static, new_normal, new_static = old[1], old[2], new[1], new[2]
        if old_normal != new_normal:
            r.add("recorded_normal_link_flag_sequence_changed", 1, 2)
        if old_static != new_static:
            r.add("recorded_static_link_flag_sequence_changed", 1, 2)
            if old_normal == new_normal:
                r.add("recorded_static_link_flags_changed_while_normal_unchanged", 1, 2)
        extra_before = Counter(old_static) - Counter(old_normal)
        extra_after = Counter(new_static) - Counter(new_normal)
        if extra_before - extra_after:
            r.add("prior_static_only_link_flag_occurrences_not_in_candidate", 1, 2)
        if extra_after - extra_before:
            r.add("candidate_static_only_link_flag_occurrences_newly_observed", 1, 2)
        if old[3] != new[3]:
            r.add("recorded_public_requirement_clauses_changed", 1, 2)
        if old[4] != new[4]:
            r.add("recorded_private_requirement_clauses_changed", 1, 2)
    return {
        **r.result(),
        "normal_flag_counts": [len(old[1]), len(new[1])],
        "static_flag_counts": [len(old[2]), len(new[2])],
        "public_requirement_counts": [sum(old[3].values()), sum(new[3].values())],
        "private_requirement_counts": [sum(old[4].values()), sum(new[4].values())],
        "scope_attested_by_caller": same,
        "actual_linker_resolution_verified": False,
    }
