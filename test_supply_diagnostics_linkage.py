from __future__ import annotations

import json
import unittest
from pathlib import Path

from coverwhy_supply_diagnostics import common, linkage

EXAMPLE = Path(__file__).resolve().parent / "examples/supply-diagnostics/linkage.json"


def fixture():
    return json.loads(EXAMPLE.read_text())


class LinkageTests(unittest.TestCase):
    def test_ten_distinct_workflows_and_specific_controls(self):
        codes = {
            "required_library_not_in_complete_supplied_bundle": lambda d: d[
                "requirements"
            ].pop(0),
            "selected_library_identity_conflicts_with_contract": lambda d: d[
                "requirements"
            ][1].update(expected_identity="different-lib"),
            "selected_library_architecture_conflicts_with_contract": lambda d: d[
                "requirements"
            ][2].update(architecture="x86"),
            "required_visible_symbol_not_recorded": lambda d: d["requirements"][2][
                "symbols"
            ].pop(0),
            "required_strong_symbol_has_only_weak_binding": lambda d: d["candidate"][0][
                "exports"
            ][1].update(binding="strong"),
            "required_symbol_version_differs": lambda d: d["candidate"][0]["exports"][
                1
            ].update(version="v1"),
            "required_symbol_abi_fingerprint_differs": lambda d: d["candidate"][0][
                "exports"
            ][1].update(abi_sha256="b" * 64),
            "previous_visible_export_not_recorded_visible": lambda d: d["candidate"][0][
                "exports"
            ].append(d["baseline"][0]["exports"][0]),
            "common_visible_export_abi_fingerprint_changed": lambda d: d["candidate"][
                0
            ]["exports"][0].update(abi_sha256="a" * 64),
            "exclusive_link_group_has_competing_strong_exports": lambda d: d[
                "candidate"
            ][2]["exports"][0].update(binding="weak"),
        }
        old = linkage.analyze(fixture())["counts"]
        self.assertEqual(set(old), set(codes))
        for code, mutate in codes.items():
            d = fixture()
            mutate(d)
            with self.subTest(code=code):
                self.assertNotIn(code, linkage.analyze(d)["counts"])

    def test_partial_no_absence_or_fake_platform_comparison(self):
        d = fixture()
        d["candidate_complete"] = False
        d["candidate"][0]["exports_complete"] = False
        out = linkage.analyze(d)
        for code in (
            "required_library_not_in_complete_supplied_bundle",
            "required_visible_symbol_not_recorded",
            "previous_visible_export_not_recorded_visible",
        ):
            self.assertNotIn(code, out["counts"])
        self.assertGreater(out["inconclusive_records"], 0)
        d["same_abi_context"] = False
        self.assertNotIn(
            "common_visible_export_abi_fingerprint_changed",
            linkage.analyze(d)["counts"],
        )

    def test_duplicate_or_bad_digest_and_no_names(self):
        d = fixture()
        d["candidate"][0]["exports"].append(d["candidate"][0]["exports"][0])
        with self.assertRaises(common.EvidenceError):
            linkage.analyze(d)
        d = fixture()
        d["candidate"][0]["exports"][0]["abi_sha256"] = "bad"
        with self.assertRaises(common.EvidenceError):
            linkage.analyze(d)
        self.assertNotIn("public-common", json.dumps(linkage.analyze(fixture())))
