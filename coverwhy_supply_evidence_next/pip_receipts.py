"""Reconcile actual pip v1 install-report and inspect saved observations."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from . import json_input
from .common import MAX_ROWS, EvidenceError, Report, scalar

NAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,253}[A-Za-z0-9])?\Z")
HASH = re.compile(r"[0-9a-fA-F]{64}\Z")


def obj(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise EvidenceError("expected producer object")
    return value


def string(value: Any) -> str:
    if not isinstance(value, str):
        raise EvidenceError("expected producer text")
    return scalar(value)


def flag(value: Any) -> bool:
    if not isinstance(value, bool):
        raise EvidenceError("expected producer boolean")
    return value


@dataclass(frozen=True)
class Origin:
    kind: str
    url: str
    archive: str | None
    commit: str | None
    vcs: str | None
    editable: bool | None
    subdirectory: str | None


def origin(raw: Any) -> Origin:
    data = obj(raw)
    url = string(data.get("url"))
    keys = [key for key in ("archive_info", "dir_info", "vcs_info") if key in data]
    if len(keys) != 1:
        raise EvidenceError("ambiguous source descriptor")
    kind = keys[0]
    body = obj(data[kind])
    archive = commit = vcs = None
    editable = None
    if kind == "archive_info":
        hashes = obj(body["hashes"]) if "hashes" in body else {}
        sha = hashes.get("sha256")
        if sha is not None:
            if not isinstance(sha, str) or not HASH.fullmatch(sha):
                raise EvidenceError("invalid recorded SHA-256")
            archive = sha.lower()
        if "hash" in body:
            h = string(body["hash"])
            algorithm, sep, value = h.partition("=")
            if not sep:
                raise EvidenceError("invalid archive hash")
            if algorithm == "sha256":
                if (
                    not HASH.fullmatch(value)
                    or archive is not None
                    and archive != value.lower()
                ):
                    raise EvidenceError("conflicting archive SHA-256")
                archive = value.lower()
    elif kind == "vcs_info":
        commit = string(body.get("commit_id"))
        vcs = string(body.get("vcs"))
    else:
        editable = flag(body.get("editable", False))
    subdirectory = string(data["subdirectory"]) if "subdirectory" in data else None
    return Origin(kind, url, archive, commit, vcs, editable, subdirectory)


@dataclass(frozen=True)
class Item:
    slot: int
    version: str
    origin: Origin | None
    requested: bool | None
    installer: str | None
    is_direct: bool | None


def parse(raw: bytes, install: bool) -> tuple[dict[str, Item], dict[str, str]]:
    data = json_input.load(raw)
    if data.get("version") != "1":
        raise EvidenceError("unsupported pip receipt version")
    string(data.get("pip_version"))
    environment_raw = obj(data.get("environment"))
    required = {
        "implementation_name",
        "python_version",
        "python_full_version",
        "sys_platform",
        "platform_machine",
        "os_name",
    }
    if not required <= environment_raw.keys() or len(environment_raw) > 64:
        raise EvidenceError("unsupported pip environment")
    environment = {
        string(k): string(v) if v != "" else "" for k, v in environment_raw.items()
    }
    rows = data.get("install" if install else "installed")
    if not isinstance(rows, list) or len(rows) > MAX_ROWS:
        raise EvidenceError("expected bounded pip receipt items")
    result: dict[str, Item] = {}
    for slot, row in enumerate(rows, 1):
        record = obj(row)
        meta = obj(record.get("metadata"))
        name = string(meta.get("name"))
        if not NAME.fullmatch(name):
            raise EvidenceError("unsupported distribution name")
        name = re.sub(r"[-_.]+", "-", name).lower()
        if name in result:
            raise EvidenceError("ambiguous normalized distribution name")
        version = string(meta.get("version"))
        source: Origin | None
        requested: bool | None
        if install:
            direct = flag(record.get("is_direct"))
            source = origin(record.get("download_info"))
            requested = flag(record.get("requested"))
            installer = None
        else:
            direct = None
            string(record.get("metadata_location"))
            source = origin(record["direct_url"]) if "direct_url" in record else None
            requested = flag(record["requested"]) if "requested" in record else None
            installer = string(record["installer"]) if "installer" in record else None
        result[name] = Item(slot, version, source, requested, installer, direct)
    return result, environment


def analyze(
    plan_raw: bytes, installed_raw: bytes, same_scope: bool, fresh_target: bool
) -> dict[str, Any]:
    planned, env_a = parse(plan_raw, True)
    installed, env_b = parse(installed_raw, False)
    r = Report("pip-receipts")
    if not same_scope or env_a != env_b:
        r.add("install_inspect_context_different_or_unattested", 1, 2, uncertain=True)
    else:
        for name, expected in planned.items():
            seen = installed.get(name)
            if seen is None:
                r.add(
                    "planned_distribution_not_in_supplied_inspect_receipt",
                    expected.slot,
                    uncertain=not fresh_target,
                )
                continue
            pair = expected.slot, seen.slot
            if expected.version != seen.version:
                r.add("recorded_planned_and_installed_version_text_differs", *pair)
            if expected.is_direct:
                a, b = expected.origin, seen.origin
                assert a is not None
                if b is None:
                    r.add(
                        "expected_direct_url_metadata_not_recorded",
                        *pair,
                        uncertain=True,
                    )
                elif a.kind != b.kind:
                    r.add("recorded_direct_origin_kinds_differ", *pair)
                else:
                    if a.subdirectory != b.subdirectory:
                        r.add("recorded_direct_origin_subdirectory_differs", *pair)
                    if a.url != b.url:
                        r.add("recorded_direct_origin_url_text_differs", *pair)
                    if a.kind == "archive_info":
                        if a.archive is None or b.archive is None:
                            r.add(
                                "recorded_archive_sha256_pair_unavailable",
                                *pair,
                                uncertain=True,
                            )
                        elif a.archive != b.archive:
                            r.add("recorded_direct_archive_sha256_differs", *pair)
                    if a.kind == "vcs_info" and (a.vcs, a.commit) != (b.vcs, b.commit):
                        r.add("recorded_direct_vcs_revision_differs", *pair)
                    if a.kind == "dir_info" and a.editable != b.editable:
                        r.add("recorded_direct_directory_editable_mode_differs", *pair)
            else:
                # Index-downloaded URLs need not be recorded in installed PEP610.
                r.add(
                    "non_direct_planned_archive_not_proven_by_inspect_metadata",
                    *pair,
                    uncertain=True,
                )
            if fresh_target:
                if seen.installer != "pip" or seen.requested is None:
                    r.add(
                        "fresh_target_requested_marker_evidence_unavailable",
                        *pair,
                        uncertain=True,
                    )
                elif seen.requested != expected.requested:
                    r.add("recorded_requested_marker_differs_from_planned_flag", *pair)
        if fresh_target:
            for name, seen in installed.items():
                if name not in planned:
                    r.add(
                        "installed_distribution_not_in_supplied_plan_receipt",
                        seen.slot,
                        uncertain=True,
                    )
    return {
        **r.result(),
        "planned_records": len(planned),
        "installed_records": len(installed),
        "scope_attested_by_caller": same_scope,
        "fresh_target_attested": fresh_target,
        "environment_markers_equal": env_a == env_b,
        "installed_file_bytes_or_resolver_verified": False,
    }
