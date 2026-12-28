"""Saved wheel filename/tag and explicit offline installer-target evidence."""

from __future__ import annotations

import re
from itertools import product
from typing import Any

from . import common as c
from .constraints import version

PART = re.compile(r"[a-z0-9_]+\Z")
DISTRIBUTION = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9_.-]*[A-Za-z0-9])?\Z")
VER = re.compile(r"[0-9][A-Za-z0-9._+!]*\Z")


def name(n: Any) -> str:
    if not isinstance(n, str) or len(n) > 96 or not DISTRIBUTION.fullmatch(n):
        raise c.EvidenceError("unsupported distribution identity")
    return re.sub(r"[-_.]+", "-", n).lower()


def release(v: Any) -> str:
    if not isinstance(v, str) or len(v) > 96 or not VER.fullmatch(v):
        raise c.EvidenceError("unsupported opaque version identity")
    return v


def tag(value: Any) -> str:
    if (
        not isinstance(value, str)
        or len(value) > 160
        or len(value.split("-")) != 3
        or any(not PART.fullmatch(x) for x in value.split("-"))
    ):
        raise c.EvidenceError("expected exact uncompressed compatibility tag")
    return value


def filename(value: Any) -> tuple[str, str, set[str]]:
    if not isinstance(value, str) or len(value) > 256 or not value.endswith(".whl"):
        raise c.EvidenceError("expected wheel basename")
    parts = value[:-4].split("-")
    if (
        len(parts) not in (5, 6)
        or not parts[0].isascii()
        or not re.fullmatch(r"[A-Za-z0-9_]+", parts[0])
    ):
        raise c.EvidenceError("unsupported wheel filename layout")
    package, ver = name(parts[0]), release(parts[1])
    if len(parts) == 6 and not re.fullmatch(r"[0-9][A-Za-z0-9_]*", parts[2]):
        raise c.EvidenceError("unsupported build tag")
    axes = [axis.split(".") for axis in parts[-3:]]
    if (
        any(
            len(set(axis)) != len(axis) or any(not PART.fullmatch(x) for x in axis)
            for axis in axes
        )
        or len(axes[0]) * len(axes[1]) * len(axes[2]) > 256
    ):
        raise c.EvidenceError("unsupported or over-limit compressed wheel tags")
    return package, ver, {"-".join(x) for x in product(*axes)}


def python_allows(spec: Any, python: int) -> bool | None:
    if spec is None:
        return None
    if not isinstance(spec, str) or len(spec) > 512:
        raise c.EvidenceError("unsupported interpreter constraint")
    if not spec.strip():
        return True
    checks = []
    for raw in spec.split(","):
        m = re.fullmatch(
            r"\s*(>=|<=|==|>|<)\s*((?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){0,2})\s*",
            raw,
        )
        if not m:
            return None
        pieces = m.group(2).split(".")
        val = version(".".join(pieces + ["0"] * (3 - len(pieces))))
        checks.append(
            {
                ">=": python >= val,
                "<=": python <= val,
                "==": python == val,
                ">": python > val,
                "<": python < val,
            }[m.group(1)]
        )
    return all(checks)


def request(raw: Any) -> tuple[str, str]:
    row = c.obj(raw, {"package", "version"})
    return name(row["package"]), release(row["version"])


def snapshot(
    raw: Any, report: c.Report, side: int
) -> tuple[bool, list[dict[str, Any]], set[tuple[str, str]]]:
    d = c.obj(raw, {"complete", "wheels", "sources"})
    complete = c.boolean(d["complete"])
    items = []
    seen = set()
    for wi, raw_item in enumerate(c.array(d["wheels"], 1024), 1):
        item = c.obj(
            raw_item,
            {
                "filename",
                "metadata_name",
                "metadata_version",
                "metadata_tags",
                "requires_python",
                "dependencies",
            },
        )
        p, v, tags = filename(item["filename"])
        if item["filename"] in seen:
            raise c.EvidenceError("duplicate wheel filename record")
        seen.add(item["filename"])
        good = True
        if item["metadata_name"] is None or item["metadata_version"] is None:
            report.add("wheel_identity_metadata_unknown", side, wi, unknown=True)
            good = False
        elif (p, v) != (name(item["metadata_name"]), release(item["metadata_version"])):
            report.add("wheel_filename_and_metadata_identity_differ", side, wi)
            good = False
        if item["metadata_tags"] is None:
            report.add("wheel_declared_metadata_tags_unknown", side, wi, unknown=True)
            good = False
        else:
            ts = [tag(x) for x in c.array(item["metadata_tags"], 256)]
            if len(set(ts)) != len(ts):
                raise c.EvidenceError("duplicate metadata tag")
            if set(ts) != tags:
                report.add("wheel_filename_and_metadata_tag_sets_differ", side, wi)
                good = False
        # Validate type even for artifacts not in a target's selection.
        python_allows(item["requires_python"], 0)
        dependencies = (
            None
            if item["dependencies"] is None
            else [request(r) for r in c.array(item["dependencies"], 256)]
        )
        if dependencies is not None and len(set(dependencies)) != len(dependencies):
            raise c.EvidenceError("duplicate exact dependency request")
        items.append(
            {
                "slot": wi,
                "key": (p, v),
                "tags": tags,
                "good": good,
                "requires_python": item["requires_python"],
                "deps": dependencies,
            }
        )
    sources = [request(r) for r in c.array(d["sources"], 1024)]
    if len(set(sources)) != len(sources):
        raise c.EvidenceError("duplicate source distribution request")
    return complete, items, set(sources)


def analyze(data: Any) -> dict[str, Any]:
    d = c.obj(data, {"schema", "baseline", "candidate", "targets"})
    if d["schema"] != "coverwhy-wheelhouse-v1":
        raise c.EvidenceError("unsupported wheelhouse evidence")
    report = c.Report("wheelhouse")
    bc, before, _ = snapshot(d["baseline"], report, 1)
    cc, after, source = snapshot(d["candidate"], report, 2)
    targets = c.index(c.array(d["targets"], 64))
    if not targets:
        raise c.EvidenceError("expected explicit installer-target matrix")
    covered = set()
    wheel_unknown = set()
    work = 0
    for ti, raw in targets.values():
        target = c.obj(
            raw,
            {
                "id",
                "python",
                "supported_tags",
                "wheel_only",
                "baseline_request",
                "candidate_request",
            },
        )
        py = version(target["python"])
        only = c.boolean(target["wheel_only"])
        ts = [tag(x) for x in c.array(target["supported_tags"], 4096)]
        if not ts or len(set(ts)) != len(ts):
            raise c.EvidenceError(
                "expected nonempty unique ordered accepted target tags"
            )
        ranks = {value: rank for rank, value in enumerate(ts)}
        oldkey, newkey = (
            request(target["baseline_request"]),
            request(target["candidate_request"]),
        )

        def choices(
            items: list[dict[str, Any]],
            candidate: bool,
            tag_ranks: dict[str, int],
            py_version: int,
            target_slot: int,
            current_key: tuple[str, str],
        ) -> tuple[
            dict[tuple[str, str], list[tuple[int, dict[str, Any]]]],
            set[tuple[str, str]],
            set[tuple[str, str]],
        ]:
            matched: dict[tuple[str, str], list[tuple[int, dict[str, Any]]]] = {}
            unknown = set()
            tagged = set()
            for item in items:
                pairs = item["tags"] & tag_ranks.keys()
                if not pairs:
                    continue
                key = item["key"]
                tagged.add(key)
                allowed = python_allows(item["requires_python"], py_version)
                if not item["good"] or allowed is None:
                    unknown.add(key)
                    if candidate:
                        wheel_unknown.add(item["slot"])
                    continue
                if not allowed:
                    if candidate and key == current_key:
                        report.add(
                            "tag_compatible_wheel_excluded_by_supported_python_range",
                            target_slot,
                            item["slot"],
                        )
                    continue
                matched.setdefault(key, []).append(
                    (min(tag_ranks[t] for t in pairs), item)
                )
                if candidate:
                    covered.add(item["slot"])
            return matched, unknown, tagged

        old_choices, old_unknown, _ = choices(before, False, ranks, py, ti, newkey)
        new_choices, new_unknown, new_tagged = choices(
            after, True, ranks, py, ti, newkey
        )
        old = old_choices.get(oldkey, [])
        new = new_choices.get(newkey, [])
        if not new:
            if cc and newkey not in new_unknown:
                if newkey not in new_tagged:
                    report.add(
                        "complete_wheelhouse_has_no_matching_wheel_tag_for_target", ti
                    )
                if only and newkey in source:
                    report.add(
                        "wheel_only_target_has_only_recorded_source_fallback", ti
                    )
                if bc and old and oldkey not in old_unknown:
                    report.add(
                        "previous_target_wheel_coverage_not_observed_in_candidate", ti
                    )
            else:
                report.add("target_wheel_availability_inconclusive", ti, unknown=True)
        else:
            best = min(r for r, _ in new)
            if sum(r == best for r, _ in new) > 1:
                report.add(
                    "multiple_compatible_wheels_share_best_declared_tag_rank", ti
                )
            universal = lambda pairs, tag_ranks=ranks: any(
                any(x.endswith("-none-any") for x in item["tags"] & tag_ranks.keys())
                for _, item in pairs
            )
            if (
                bc
                and cc
                and oldkey not in old_unknown
                and newkey not in new_unknown
                and universal(old)
                and not universal(new)
            ):
                report.add(
                    "target_lost_compatible_universal_tag_wheel_but_has_specific_wheel",
                    ti,
                )
            for _, item in new:
                deps = item["deps"]
                if deps is None:
                    report.add(
                        "wheel_direct_dependency_evidence_unknown",
                        ti,
                        item["slot"],
                        unknown=True,
                    )
                    continue
                for di, key in enumerate(deps, 1):
                    work += 1
                    if work > 100_000:
                        raise c.EvidenceError(
                            "wheelhouse direct dependency work limit exceeded"
                        )
                    if not new_choices.get(key) and (only or key not in source):
                        if cc and key not in new_unknown:
                            report.add(
                                "compatible_wheel_exact_direct_dependency_unavailable_in_supplied_set",
                                ti,
                                item["slot"],
                                di,
                            )
                        else:
                            report.add(
                                "wheel_direct_dependency_availability_inconclusive",
                                ti,
                                item["slot"],
                                di,
                                unknown=True,
                            )
    for item in after:
        slot = item["slot"]
        if slot not in covered:
            if slot not in wheel_unknown and item["good"]:
                report.add("wheel_matches_no_declared_target_environment", slot)
            else:
                report.add(
                    "wheel_target_compatibility_inconclusive", slot, unknown=True
                )
    return report.output()
