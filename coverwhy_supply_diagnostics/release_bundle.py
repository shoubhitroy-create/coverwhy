"""Verify internal consistency of an explicit multi-artifact release evidence set."""

from __future__ import annotations

from typing import Any

from . import common as c

KINDS = ("wheel", "sdist", "npm", "binary", "container", "source-archive", "other")


def analyze(data: Any) -> dict[str, Any]:
    d = c.obj(
        data,
        {
            "schema",
            "complete",
            "package",
            "version",
            "source_revision",
            "variants",
            "artifacts",
            "distinct_digest_groups",
            "shared_metadata_groups",
        },
    )
    if d["schema"] != "coverwhy-release-bundle-v1":
        raise c.EvidenceError("unsupported release bundle schema")
    report = c.Report("release-bundle")
    complete = c.boolean(d["complete"])
    package = c.ident(d["package"])
    version = c.ident(d["version"])
    revision = c.ident(d["source_revision"])
    variants = c.index(c.array(d["variants"], 512))
    actual = c.index(c.array(d["artifacts"], 1024))
    if not variants:
        raise c.EvidenceError("release must declare intended variant inventory")
    groups: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    for _, v in variants.values():
        c.obj(v, {"id", "kind", "required_tags", "expected_sha256"})
        c.label(v["kind"], KINDS)
        c.unique(c.array(v["required_tags"], 128))
        if v["expected_sha256"] is not None:
            c.digest(v["expected_sha256"])
    for ai, raw in actual.values():
        item = c.obj(
            raw,
            {
                "id",
                "variant",
                "package",
                "version",
                "kind",
                "tags",
                "sha256",
                "source_revision",
                "metadata_sha256",
            },
        )
        variant = c.ident(item["variant"])
        c.ident(item["package"])
        c.ident(item["version"])
        c.label(item["kind"], KINDS)
        if item["tags"] is not None:
            c.unique(c.array(item["tags"], 128))
        for key in ("sha256", "metadata_sha256"):
            if item[key] is not None:
                c.digest(item[key])
        if item["source_revision"] is not None:
            c.ident(item["source_revision"])
        if (item["package"], item["version"]) != (package, version):
            report.add("artifact_package_or_version_conflicts_with_release_cohort", ai)
        if item["source_revision"] is None:
            report.add("artifact_source_revision_unknown", ai, unknown=True)
        elif item["source_revision"] != revision:
            report.add("artifact_source_revision_conflicts_with_release", ai)
        groups.setdefault(variant, []).append((ai, item))
        if variant not in variants:
            report.add("artifact_variant_not_in_explicit_release_plan", ai)
    for variant, (vi, contract) in variants.items():
        rows = groups.get(variant, [])
        if not rows:
            report.add(
                "planned_variant_missing_from_complete_bundle"
                if complete
                else "planned_variant_observation_unknown",
                vi,
                unknown=not complete,
            )
            continue
        if len(rows) > 1:
            report.add("planned_single_variant_has_multiple_artifact_records", vi)
        for ai, item in rows:
            if contract["kind"] != item["kind"]:
                report.add("artifact_kind_differs_from_variant_contract", vi, ai)
            if contract["required_tags"]:
                if item["tags"] is None:
                    report.add("artifact_tag_evidence_unknown", vi, ai, unknown=True)
                elif set(contract["required_tags"]) - set(item["tags"]):
                    report.add("required_exact_variant_tags_not_recorded", vi, ai)
            if contract["expected_sha256"] is not None:
                if item["sha256"] is None:
                    report.add("artifact_digest_unknown", vi, ai, unknown=True)
                elif item["sha256"] != contract["expected_sha256"]:
                    report.add(
                        "artifact_digest_conflicts_with_supplied_checksum", vi, ai
                    )
    for field, key, code, unknown in (
        (
            "distinct_digest_groups",
            "sha256",
            "explicit_distinct_variants_share_recorded_digest",
            "distinct_variant_digest_unknown",
        ),
        (
            "shared_metadata_groups",
            "metadata_sha256",
            "explicit_shared_metadata_variants_disagree",
            "shared_variant_metadata_unknown",
        ),
    ):
        for gi, raw in enumerate(c.array(d[field], 128), 1):
            ids = c.unique(c.array(c.obj(raw, {"variants"})["variants"], 128))
            if len(ids) < 2 or ids - variants.keys():
                raise c.EvidenceError("group requires known distinct planned variants")
            if any(len(groups.get(v, [])) != 1 for v in ids):
                report.add(unknown, gi, unknown=True)
                continue
            observations = [groups[v][0][1][key] for v in sorted(ids)]
            known = [v for v in observations if v is not None]
            if (field == "distinct_digest_groups" and len(set(known)) < len(known)) or (
                field == "shared_metadata_groups" and len(set(known)) > 1
            ):
                report.add(code, gi)
            if len(known) != len(observations):
                report.add(unknown, gi, unknown=True)
    return report.output()
