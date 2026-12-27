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

    def test_changed_recorded_version_of_a_common_export(self):
        changed = "common_visible_export_recorded_version_changed"
        unknown = "public_symbol_version_comparison_unknown"

        def lib(version):
            export = {"id": "f", "visible": True, "binding": "strong"}
            export.update(version=version, abi_sha256="a" * 64)
            library = {"id": "libf", "identity": "libf.so", "architecture": "x86-64"}
            return [{**library, "exports_complete": True, "exports": [export]}]

        def review(old, new, *wanted, same=True):
            d = fixture()
            d.update(baseline=lib(old), candidate=lib(new), exclusive_groups=[])
            d.update(same_abi_context=same, requirements=[])
            for version in wanted:
                need = {"id": "f", "binding": "any", "abi_sha256": None}
                row = {"provider": "libf", "expected_identity": "libf.so"}
                row.update(architecture="x86-64", symbols=[{**need, "version": version}])
                d["requirements"].append(row)
            return linkage.analyze(d)

        for old, new, counts, uncertain in (
            ("V1", "V2", {changed: 1}, 0),
            ("V1", None, {unknown: 1}, 1),
            (None, "V1", {unknown: 1}, 1),
            ("V1", "V1", {}, 0),
            (None, None, {}, 0),
        ):
            with self.subTest(old=old, new=new):
                out = review(old, new)
                self.assertEqual(out["counts"], counts)
                self.assertEqual(out["inconclusive_records"], uncertain)
        # ld.so binds an unversioned reference to a versioned definition.
        self.assertEqual(review("V2", "V2", None)["counts"], {})
        self.assertEqual(
            review("V2", "V2", "V1")["counts"], {"required_symbol_version_differs": 1}
        )
        self.assertNotIn(changed, review("V1", "V2", same=False)["counts"])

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
