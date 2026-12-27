from __future__ import annotations

import json
import unittest
from pathlib import Path

from coverwhy_supply_diagnostics import common, release_bundle

EXAMPLE = (
    Path(__file__).resolve().parent / "examples/supply-diagnostics/release-bundle.json"
)


def fixture():
    return json.loads(EXAMPLE.read_text())


class BundleTests(unittest.TestCase):
    def test_ten_distinct_questions_and_counterparts(self):
        codes = {
            "planned_variant_missing_from_complete_bundle": lambda d: d["variants"].pop(
                4
            ),
            "artifact_variant_not_in_explicit_release_plan": lambda d: d[
                "artifacts"
            ].pop(5),
            "planned_single_variant_has_multiple_artifact_records": lambda d: d[
                "artifacts"
            ].pop(3),
            "artifact_package_or_version_conflicts_with_release_cohort": lambda d: d[
                "artifacts"
            ][0].update(version="v1"),
            "artifact_kind_differs_from_variant_contract": lambda d: d["artifacts"][
                4
            ].update(kind="sdist"),
            "required_exact_variant_tags_not_recorded": lambda d: d["artifacts"][
                0
            ].update(tags=["tag-linux"]),
            "artifact_source_revision_conflicts_with_release": lambda d: d["artifacts"][
                0
            ].update(source_revision="rev1"),
            "artifact_digest_conflicts_with_supplied_checksum": lambda d: d[
                "artifacts"
            ][0].update(sha256="b" * 64),
            "explicit_distinct_variants_share_recorded_digest": lambda d: d[
                "artifacts"
            ][1].update(sha256="b" * 64),
            "explicit_shared_metadata_variants_disagree": lambda d: d["artifacts"][
                1
            ].update(metadata_sha256="a" * 64),
        }
        out = release_bundle.analyze(fixture())
        self.assertEqual(set(out["counts"]), set(codes))
        for code, mutate in codes.items():
            d = fixture()
            mutate(d)
            with self.subTest(code=code):
                self.assertNotIn(code, release_bundle.analyze(d)["counts"])

    def test_unknown_does_not_fabricate_negative_identity(self):
        d = fixture()
        d["complete"] = False
        d["artifacts"][0].update(
            sha256=None, metadata_sha256=None, source_revision=None, tags=None
        )
        out = release_bundle.analyze(d)
        for code in (
            "planned_variant_missing_from_complete_bundle",
            "artifact_digest_conflicts_with_supplied_checksum",
            "artifact_source_revision_conflicts_with_release",
            "required_exact_variant_tags_not_recorded",
            "explicit_distinct_variants_share_recorded_digest",
            "explicit_shared_metadata_variants_disagree",
        ):
            self.assertNotIn(code, out["counts"])
        self.assertGreater(out["inconclusive_records"], 0)

    def test_duplicate_identity_reject_and_no_raw_digests(self):
        d = fixture()
        d["artifacts"].append(d["artifacts"][0])
        with self.assertRaises(common.EvidenceError):
            release_bundle.analyze(d)
        self.assertNotIn("a" * 64, json.dumps(release_bundle.analyze(fixture())))
