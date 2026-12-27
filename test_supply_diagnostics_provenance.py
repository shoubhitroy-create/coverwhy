from __future__ import annotations

import json
import unittest
from pathlib import Path

from coverwhy_supply_diagnostics import common, provenance

EXAMPLE = (
    Path(__file__).resolve().parent / "examples/supply-diagnostics/provenance.json"
)


def fixture():
    return json.loads(EXAMPLE.read_text())


class ProvenanceTests(unittest.TestCase):
    def test_ten_distinct_explicit_expectations(self):
        controls = {
            "subject_expected_descriptor_not_unambiguously_recorded": lambda d: d[
                "contract"
            ]["subjects"].pop(1),
            "subject_recorded_digest_conflicts_with_expectation": lambda d: d[
                "statement"
            ]["subject"][0]["digest"].update(sha256="b" * 64),
            "recorded_builder_outside_explicit_allowlist": lambda d: d["statement"][
                "predicate"
            ]["runDetails"]["builder"].update(id=d["contract"]["builder_ids"][0]),
            "recorded_build_type_differs_from_contract": lambda d: d["statement"][
                "predicate"
            ]["buildDefinition"].update(buildType=d["contract"]["build_type"]),
            "recorded_external_parameter_object_differs": lambda d: d["statement"][
                "predicate"
            ]["buildDefinition"].update(externalParameters={"flag": 1}),
            "material_expected_descriptor_not_unambiguously_recorded": lambda d: d[
                "contract"
            ]["materials"].pop(1),
            "material_recorded_digest_conflicts_with_expectation": lambda d: d[
                "statement"
            ]["predicate"]["buildDefinition"]["resolvedDependencies"][0][
                "digest"
            ].update(sha256="b" * 64),
            "builder_dependency_contract_evidence_missing_or_conflicting": lambda d: d[
                "statement"
            ]["predicate"]["runDetails"]["builder"]["builderDependencies"][0][
                "digest"
            ].update(sha256="b" * 64),
            "recorded_invocation_identity_differs_from_contract": lambda d: d[
                "statement"
            ]["predicate"]["runDetails"]["metadata"].update(invocationId="new-run"),
            "recorded_build_duration_exceeds_review_contract": lambda d: d[
                "contract"
            ].update(max_duration_seconds=4000),
        }
        out = provenance.analyze(fixture())
        self.assertEqual(set(out["counts"]), set(controls))
        for code, mutate in controls.items():
            d = fixture()
            mutate(d)
            with self.subTest(code=code):
                self.assertNotIn(code, provenance.analyze(d)["counts"])

    def test_duplicate_actual_descriptor_inconclusive_not_invented_digest(self):
        d = fixture()
        d["statement"]["subject"].append(d["statement"]["subject"][0])
        out = provenance.analyze(d)
        self.assertNotIn(
            "subject_recorded_digest_conflicts_with_expectation", out["counts"]
        )
        self.assertEqual(
            out["counts"]["subject_expected_descriptor_not_unambiguously_recorded"], 2
        )

    def test_missing_or_invalid_timestamp_and_unverified_types(self):
        d = fixture()
        d["statement"]["predicate"]["runDetails"]["metadata"].update(
            finishedOn="2025-01-01T01:00:00Z"
        )
        self.assertIn(
            "build_duration_timestamp_invalid", provenance.analyze(d)["counts"]
        )
        d["statement"]["predicateType"] = "unsupported"
        with self.assertRaises(common.EvidenceError):
            provenance.analyze(d)
        self.assertNotIn("example.invalid", json.dumps(provenance.analyze(fixture())))
