"""Review explicitly selected OCI image index/manifest/config/descriptor bytes."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from coverwhy_evidence_io import read_selected_bytes

from . import json_input
from .common import EvidenceError, Report, scalar

INDEX = "application/vnd.oci.image.index.v1+json"
MANIFEST = "application/vnd.oci.image.manifest.v1+json"
CONFIG = "application/vnd.oci.image.config.v1+json"
TAR = "application/vnd.oci.image.layer.v1.tar"
LAYER = (TAR, TAR + "+gzip", TAR + "+zstd")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")
TOKEN = re.compile(r"[A-Za-z0-9_.-]{1,64}\Z")
MAX_BLOBS = 64
MAX_BYTES = 16 * 1024 * 1024
TOTAL_BYTES = 64 * 1024 * 1024
MAX_DESCRIPTORS = 2000


def obj(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise EvidenceError("expected OCI descriptor object")
    return value


def array(value: Any) -> list[Any]:
    if not isinstance(value, list) or len(value) > MAX_DESCRIPTORS:
        raise EvidenceError("OCI descriptor count")
    return value


def digest(value: Any) -> str:
    if not isinstance(value, str) or not DIGEST.fullmatch(value):
        raise EvidenceError("unsupported OCI digest")
    return value


def token(value: Any) -> str:
    if not isinstance(value, str) or not TOKEN.fullmatch(value):
        raise EvidenceError("invalid OCI platform token")
    return value


Platform = tuple[str, str, Optional[str]]


def platform(value: Any) -> Platform:
    p = obj(value)
    return (
        token(p.get("os")),
        token(p.get("architecture")),
        token(p["variant"]) if "variant" in p else None,
    )


@dataclass(frozen=True)
class Descriptor:
    digest: str
    size: int
    media: str
    platform: Platform | None
    has_embedded_data: bool


def descriptor(value: Any) -> Descriptor:
    row = obj(value)
    size = row.get("size")
    media = row.get("mediaType")
    if (
        type(size) is not int
        or not 0 <= size <= 2**53 - 1
        or not isinstance(media, str)
    ):
        raise EvidenceError("unsupported OCI descriptor fields")
    return Descriptor(
        digest(row.get("digest")),
        size,
        scalar(media),
        platform(row["platform"]) if "platform" in row else None,
        "data" in row,
    )


def manifest(raw: bytes, media: str) -> dict[str, Any]:
    data = json_input.load(raw)
    if (
        data.get("schemaVersion") != 2
        or type(data.get("schemaVersion")) is not int
        or data.get("mediaType", media) != media
    ):
        raise EvidenceError("unsupported OCI document schema or media")
    return data


class Selected:
    def __init__(self, mappings: list[tuple[str, Path]], r: Report):
        if len(mappings) > MAX_BLOBS:
            raise EvidenceError("selected blob count")
        self.paths: dict[str, Path] = {}
        for key, path in mappings:
            if digest(key) in self.paths:
                raise EvidenceError("duplicate selected blob digest")
            self.paths[key] = path
        self.data: dict[str, bytes] = {}
        self.actual_digests: dict[str, str] = {}
        self.attempted: set[str] = set()
        self.total = 0
        self.r = r

    def get(self, d: Descriptor, *slots: int) -> bytes | None:
        if d.has_embedded_data:
            self.r.add("embedded_descriptor_data_not_verified", *slots, uncertain=True)
            return None
        if d.digest not in self.paths:
            self.r.add(
                "referenced_descriptor_blob_not_explicitly_selected",
                *slots,
                uncertain=True,
            )
            return None
        self.attempted.add(d.digest)
        if d.digest not in self.data:
            if self.total >= TOTAL_BYTES:
                raise EvidenceError("aggregate blob budget")
            raw = read_selected_bytes(
                self.paths[d.digest], min(MAX_BYTES, TOTAL_BYTES - self.total)
            )
            self.total += len(raw)
            self.data[d.digest] = raw
            self.actual_digests[d.digest] = "sha256:" + hashlib.sha256(raw).hexdigest()
        else:
            raw = self.data[d.digest]
        if d.size != len(raw) or self.actual_digests[d.digest] != d.digest:
            self.r.add(
                "selected_blob_bytes_do_not_match_descriptor_digest_or_size", *slots
            )
            return None
        return raw


def analyze(
    index_raw: bytes, mappings: list[tuple[str, Path]], required: list[str]
) -> dict[str, Any]:
    document = manifest(index_raw, INDEX)
    descriptors = [descriptor(item) for item in array(document.get("manifests"))]
    r = Report("oci-graph")
    blobs = Selected(mappings, r)
    if len(required) > 128:
        raise EvidenceError("platform requirement bound")
    requirements = []
    for value in required:
        parts = value.split("/")
        if len(parts) not in (2, 3):
            raise EvidenceError("expected exact os/architecture[/variant]")
        p = (
            token(parts[0]),
            token(parts[1]),
            token(parts[2]) if len(parts) == 3 else None,
        )
        if p in requirements:
            raise EvidenceError("duplicate platform requirement")
        requirements.append(p)
    for slot, p in enumerate(requirements, 1):
        matches = []
        unknown = False
        for d in descriptors:
            if d.media != MANIFEST or d.platform is None:
                unknown = True
                continue
            a = d.platform
            if a[:2] == p[:2]:
                if p[2] is None or a[2] == p[2]:
                    matches.append(d)
                elif a[2] is None:
                    unknown = True
        if not matches:
            r.add(
                "required_platform_declaration_not_observed_in_selected_index",
                slot,
                uncertain=unknown,
            )
        elif len(matches) > 1:
            r.add(
                "multiple_direct_manifest_descriptors_match_platform",
                slot,
                uncertain=True,
            )
    descriptor_work = len(descriptors)
    json_work = len(index_raw)
    for slot, d in enumerate(descriptors, 1):
        if d.media != MANIFEST:
            r.add(
                "non_direct_image_manifest_descriptor_not_traversed",
                slot,
                uncertain=True,
            )
            continue
        raw = blobs.get(d, slot)
        if raw is None:
            continue
        json_work += len(raw)
        if json_work > TOTAL_BYTES:
            raise EvidenceError("aggregate parsed JSON work budget")
        image = manifest(raw, MANIFEST)
        config_d = descriptor(image.get("config"))
        layer_ds = [descriptor(item) for item in array(image.get("layers"))]
        descriptor_work += 1 + len(layer_ds)
        if descriptor_work > MAX_DESCRIPTORS:
            raise EvidenceError("aggregate descriptor work budget")
        if "artifactType" in image or config_d.media != CONFIG:
            r.add(
                "manifest_is_not_supported_oci_image_configuration",
                slot,
                uncertain=True,
            )
            continue
        config_raw = blobs.get(config_d, slot, 0)
        diff_ids: list[str] | None = None
        if config_raw is not None:
            json_work += len(config_raw)
            if json_work > TOTAL_BYTES:
                raise EvidenceError("aggregate parsed JSON work budget")
            config = json_input.load(config_raw)
            p = platform(config)
            rootfs = obj(config.get("rootfs"))
            if rootfs.get("type") != "layers":
                raise EvidenceError("unsupported root filesystem type")
            diff_ids = [digest(value) for value in array(rootfs.get("diff_ids"))]
            if d.platform is None:
                r.add(
                    "index_platform_annotation_unavailable_for_config",
                    slot,
                    uncertain=True,
                )
            elif d.platform[:2] != p[:2] or (
                d.platform[2] is not None and p[2] is not None and d.platform[2] != p[2]
            ):
                r.add("index_platform_annotation_conflicts_with_selected_config", slot)
            elif d.platform[2] != p[2]:
                r.add("platform_variant_relation_not_established", slot, uncertain=True)
            if len(diff_ids) != len(layer_ds):
                r.add(
                    "config_rootfs_diff_id_count_differs_from_manifest_layer_count",
                    slot,
                )
        for layer_slot, layer_d in enumerate(layer_ds, 1):
            if layer_d.media not in LAYER:
                r.add(
                    "unsupported_oci_layer_media_not_verified",
                    slot,
                    layer_slot,
                    uncertain=True,
                )
                continue
            blobs.get(layer_d, slot, layer_slot)
            if diff_ids is not None and len(diff_ids) == len(layer_ds):
                if layer_d.media == TAR:
                    if layer_d.digest != diff_ids[layer_slot - 1]:
                        r.add(
                            "uncompressed_layer_descriptor_disagrees_with_ordered_config_diff_id",
                            slot,
                            layer_slot,
                        )
                else:
                    r.add(
                        "compressed_layer_diff_id_not_verified_without_decompression",
                        slot,
                        layer_slot,
                        uncertain=True,
                    )
    for slot, key in enumerate(blobs.paths, 1):
        if key not in blobs.attempted:
            r.add(
                "selected_blob_not_reached_by_supported_descriptors",
                slot,
                uncertain=True,
            )
    return {
        **r.result(),
        "recorded_direct_index_descriptors": len(descriptors),
        "selected_blobs": len(blobs.paths),
        "actually_read_blob_bytes": blobs.total,
        "required_platform_queries": len(requirements),
        "nested_indexes_or_registry_verified": False,
        "platform_runtime_compatibility_verified": False,
    }
