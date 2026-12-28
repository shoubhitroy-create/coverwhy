"""Explicit saved JAR multi-release and class/service descriptor evidence."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any

# Reuse the existing hardened ZIP directory/header/inflation validation. No
# new extraction path or arbitrary archive-member open is implemented here.
from coverwhy_package_artifacts import (
    ArtifactInputError,
    _zip_payload,
    _zip_records,
    _ZipRecord,
)

from .common import EvidenceError, Report, relative_name, text

MAX_RELEASES = 8
MAX_QUERIES = 128
MAX_RELEASE = 255
MAX_JAR_BYTES = 16 * 1024 * 1024
MANIFEST = "META-INF/MANIFEST.MF"
SERVICES = "META-INF/services/"
VERSIONS = "META-INF/versions/"
BINARY = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*(?:\.[A-Za-z_$][A-Za-z0-9_$]*)*\Z")
ATTRIBUTE = re.compile(rb"[A-Za-z0-9_-]{1,70}\Z")


def binary_class(name: str) -> str:
    if not BINARY.fullmatch(name) or len(name) > 1024:
        raise EvidenceError("unsupported Java binary name")
    return name.replace(".", "/") + ".class"


def attributes(raw: bytes) -> dict[str, str]:
    if len(raw) > 1024 * 1024:
        raise EvidenceError("manifest size limit")
    normalized = raw.replace(b"\r\n", b"\n")
    if b"\r" in normalized:
        raise EvidenceError("unsupported manifest newline")
    # Continuations can split UTF-8 sequences; join physical bytes first.
    logical: list[bytearray] = []
    if not normalized.endswith(b"\n") or normalized.count(b"\n") > 20_000:
        raise EvidenceError("incomplete or over-limit manifest lines")
    for line in normalized.split(b"\n"):
        if not line:
            break
        if line.startswith(b" "):
            if not logical:
                raise EvidenceError("orphan manifest continuation")
            logical[-1].extend(line[1:])
        else:
            logical.append(bytearray(line))
        if len(logical) > 1000 or len(logical[-1]) > 65536:
            raise EvidenceError("manifest attribute work limit")
    result = {}
    for logical_line in logical:
        key, separator, value = bytes(logical_line).partition(b": ")
        if not separator or not ATTRIBUTE.fullmatch(key):
            raise EvidenceError("invalid manifest main attribute")
        name = key.decode("ascii").lower()
        if name in result:
            raise EvidenceError("ambiguous duplicate manifest main attribute")
        try:
            result[name] = value.decode("utf-8", errors="strict")
        except UnicodeError as exc:
            raise EvidenceError("unsupported manifest text") from exc
    if "manifest-version" not in result:
        raise EvidenceError("manifest main version unavailable")
    return result


def class_version(raw: bytes) -> tuple[int, int] | None:
    if len(raw) < 8 or raw[:4] != b"\xca\xfe\xba\xbe":
        return None
    minor = int.from_bytes(raw[4:6], "big")
    major = int.from_bytes(raw[6:8], "big")
    if major < 45 or major >= 56 and minor not in (0, 65535):
        return None
    return major, minor


def providers(raw: bytes) -> list[str]:
    if len(raw) > 64 * 1024:
        raise EvidenceError("service descriptor byte limit")
    value = text(raw).replace("\r\n", "\n")
    if "\r" in value:
        raise EvidenceError("unsupported service descriptor line separator")
    result = []
    seen = set()
    for row in value.split("\n"):
        item = row.split("#", 1)[0].strip(" \t")
        if not item:
            continue
        binary_class(item)
        if item not in seen:
            result.append(item)
            seen.add(item)
        if len(seen) > 2000:
            raise EvidenceError("service provider count limit")
    return result


@dataclass(frozen=True)
class Entry:
    record: _ZipRecord
    version: int


class Jar:
    def __init__(self, raw: bytes):
        if len(raw) > MAX_JAR_BYTES:
            raise EvidenceError("JAR byte limit")
        self.raw = raw
        try:
            self.records = _zip_records(raw)
        except ArtifactInputError as exc:
            raise EvidenceError("unsupported JAR archive") from exc
        self.base: dict[str, Entry] = {}
        self.versions: dict[str, list[Entry]] = {}
        self.manifest: dict[str, str] = {}
        self.ignored_versioned_metadata = 0
        self.versioned_records = 0
        self._hashes: dict[str, str] = {}
        self._classes: dict[str, tuple[int, int] | None] = {}
        self._providers: dict[str, list[str]] = {}
        for record in self.records:
            name = record.info.orig_filename
            if record.info.is_dir():
                continue
            relative_name(name)
            if name.casefold() == MANIFEST.casefold() and name != MANIFEST:
                raise EvidenceError("unsupported noncanonical manifest spelling")
            if name == MANIFEST:
                self.manifest = attributes(self.payload(record))
            if not name.startswith(VERSIONS):
                self.base[name] = Entry(record, 0)
                continue
            self.versioned_records += 1
            value, sep, logical = name[len(VERSIONS) :].partition("/")
            if (
                not sep
                or not re.fullmatch(r"[1-9][0-9]{0,2}", value)
                or not 9 <= int(value) <= MAX_RELEASE
            ):
                raise EvidenceError("unsupported versioned JAR entry path")
            relative_name(logical)
            if logical.startswith("META-INF/") or logical == "META-INF":
                self.ignored_versioned_metadata += 1
                continue
            self.versions.setdefault(logical, []).append(Entry(record, int(value)))
        self.multi = self.manifest.get("multi-release", "").lower() == "true"

    def payload(self, record: _ZipRecord) -> bytes:
        try:
            return _zip_payload(self.raw, record)
        except ArtifactInputError as exc:
            raise EvidenceError("unsupported JAR member payload") from exc

    def effective(self, release: int) -> dict[str, Entry]:
        result = dict(self.base)
        if self.multi:
            for name, options in self.versions.items():
                eligible = [item for item in options if item.version <= release]
                if eligible:
                    result[name] = max(eligible, key=lambda item: item.version)
        return result

    def hash(self, entry: Entry) -> str:
        name = entry.record.info.orig_filename
        if name not in self._hashes:
            self._hashes[name] = hashlib.sha256(self.payload(entry.record)).hexdigest()
        return self._hashes[name]

    def header(self, entry: Entry) -> tuple[int, int] | None:
        name = entry.record.info.orig_filename
        if name not in self._classes:
            self._classes[name] = class_version(self.payload(entry.record))
        return self._classes[name]

    def provider_list(self, entry: Entry) -> list[str]:
        name = entry.record.info.orig_filename
        if name not in self._providers:
            self._providers[name] = providers(self.payload(entry.record))
        return self._providers[name]


def release(value: str) -> int:
    if (
        not value.isascii()
        or not value.isdigit()
        or len(value) > 3
        or not 8 <= int(value) <= MAX_RELEASE
    ):
        raise EvidenceError("unsupported declared Java release feature")
    return int(value)


def analyze(
    raw: bytes,
    before_raw: bytes | None,
    release_values: list[str],
    queries: list[str],
    same_scope: bool,
    preview: bool,
) -> dict[str, Any]:
    current = Jar(raw)
    before = Jar(before_raw) if before_raw is not None else None
    releases = [release(value) for value in release_values]
    if (
        not releases
        or len(releases) > MAX_RELEASES
        or len(set(releases)) != len(releases)
        or len(queries) * len(releases) > MAX_QUERIES
        or len(set(queries)) != len(queries)
    ):
        raise EvidenceError("ambiguous or over-limit selected Java target queries")
    # Logical query names only; never open an external JAR/classpath from a
    # manifest or materialize a member.
    for name in queries:
        relative_name(name)
        if name.startswith(VERSIONS):
            raise EvidenceError(
                "query logical effective member, not physical version path"
            )
    r = Report("jar")
    if current.versioned_records and not current.multi:
        r.add(
            "versioned_entries_present_without_multi_release_true_flag",
            1,
            uncertain=True,
        )
    if current.ignored_versioned_metadata:
        r.add(
            "versioned_meta_inf_entries_outside_supported_runtime_view",
            1,
            uncertain=True,
        )
    if before is not None and not same_scope:
        r.add("jar_comparison_scope_unattested", 1, 2, uncertain=True)
    rows = []
    target_summaries = []
    provider_work = 0
    for slot, feature in enumerate(releases, 1):
        effective = current.effective(feature)
        past = before.effective(feature) if before is not None else {}
        classes = services = too_new = malformed = providers_missing = 0
        for member_slot, (name, item) in enumerate(sorted(effective.items()), 1):
            if name.endswith(".class"):
                classes += 1
                header = current.header(item)
                if header is None:
                    malformed += 1
                    r.add(
                        "effective_class_header_invalid_or_unsupported",
                        slot,
                        member_slot,
                        uncertain=True,
                    )
                else:
                    major, minor = header
                    if major > feature + 44:
                        too_new += 1
                        r.add(
                            "effective_class_header_major_exceeds_declared_java_release",
                            slot,
                            member_slot,
                        )
                    if minor == 65535 and major >= 56:
                        if major != feature + 44:
                            r.add(
                                "effective_preview_class_requires_different_java_release",
                                slot,
                                member_slot,
                            )
                        elif not preview:
                            r.add(
                                "effective_preview_class_requires_preview_setting_not_attested",
                                slot,
                                member_slot,
                                uncertain=True,
                            )
            if name.startswith(SERVICES):
                service = name[len(SERVICES) :]
                binary_class(service)
                services += 1
                declared_providers = current.provider_list(item)
                provider_work += len(declared_providers)
                if provider_work > 100_000:
                    raise EvidenceError("aggregate service provider work limit")
                for provider_slot, provider in enumerate(declared_providers, 1):
                    if binary_class(provider) not in effective:
                        providers_missing += 1
                        r.add(
                            "declared_service_provider_class_not_in_selected_effective_jar",
                            slot,
                            member_slot,
                            provider_slot,
                            uncertain=True,
                        )
        for attr in ("main-class", "premain-class", "agent-class"):
            if (
                attr in current.manifest
                and binary_class(current.manifest[attr]) not in effective
            ):
                r.add(
                    "manifest_launcher_class_not_in_selected_effective_jar",
                    slot,
                    uncertain=True,
                )
        for qslot, name in enumerate(queries, 1):
            chosen = effective.get(name)
            previous = past.get(name)
            row: dict[str, Any] = {
                "release_slot": slot,
                "query_slot": qslot,
                "candidate_recorded": chosen is not None,
                "candidate_selected_version": chosen.version
                if chosen is not None
                else None,
            }
            if before is not None:
                row["before_recorded"] = previous is not None
                row["before_selected_version"] = previous.version if previous else None
                if same_scope:
                    if previous and chosen is None:
                        r.add(
                            "prior_effective_jar_member_not_in_candidate_for_declared_release",
                            slot,
                            qslot,
                        )
                    elif chosen and previous is None:
                        r.add(
                            "candidate_effective_jar_member_new_for_declared_release",
                            slot,
                            qslot,
                        )
                    elif previous and chosen:
                        if previous.version != chosen.version:
                            r.add(
                                "selected_multi_release_member_version_changed",
                                slot,
                                qslot,
                            )
                        assert before is not None
                        if before.hash(previous) != current.hash(chosen):
                            r.add(
                                "selected_effective_jar_member_bytes_changed",
                                slot,
                                qslot,
                            )
            rows.append(row)
        target_summaries.append(
            {
                "declared_java_release": feature,
                "effective_members": len(effective),
                "class_headers_inspected": classes,
                "newer_class_major_headers": too_new,
                "malformed_or_unknown_class_headers": malformed,
                "service_descriptors": services,
                "provider_classes_not_observed_in_selected_jar": providers_missing,
            }
        )
    return {
        **r.result(),
        "multi_release_true_recorded": current.multi,
        "physical_versioned_members": current.versioned_records,
        "unsupported_versioned_meta_inf_members": current.ignored_versioned_metadata,
        "scope_attested_by_caller": same_scope,
        "preview_enabled_attested_by_caller": preview,
        "declared_targets": target_summaries,
        "queries": rows,
        "actual_jvm_load_or_signature_verified": False,
    }
