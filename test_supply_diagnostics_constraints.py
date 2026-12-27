from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from coverwhy_supply_diagnostics import common, constraints

ROOT = Path(__file__).resolve().parent
EXAMPLE = ROOT / "examples/supply-diagnostics/constraints.json"

EXPECTED = {
    "selected_version_outside_required_interval",
    "shared_slot_requirements_have_disjoint_intersection",
    "supplied_complete_catalog_has_no_admissible_version",
    "selected_version_absent_from_complete_supplied_catalog",
    "wrong_selected_package_identity",
    "selected_source_conflicts_with_declared_source",
    "required_features_not_recorded_in_selection",
    "explicit_peer_group_selection_disagrees",
    "explicitly_forbidden_coinstall_pair_observed",
    "explicit_cross_context_lockstep_disagrees",
}


def fixture():
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


class ConstraintsTests(unittest.TestCase):
    def test_ten_actual_distinct_findings_and_anonymous_output(self):
        data = fixture()
        result = constraints.analyze(data)
        self.assertTrue(EXPECTED <= set(result["counts"]))
        self.assertNotIn("private-package", json.dumps(result))
        self.assertTrue(result["advisory_only"])

    def test_each_claim_has_specific_negative_semantic_control(self):
        d = fixture()
        old = constraints.analyze(d)["counts"]
        controls = {
            "selected_version_outside_required_interval": lambda x: x["contexts"][0][
                "requests"
            ][0]["range"].update(lower="1.0.0"),
            "shared_slot_requirements_have_disjoint_intersection": lambda x: x[
                "contexts"
            ][0]["requests"][0]["range"].update(lower="1.0.0"),
            "supplied_complete_catalog_has_no_admissible_version": lambda x: x[
                "contexts"
            ][0]["catalogs"][0]["versions"].append("3.0.0"),
            "selected_version_absent_from_complete_supplied_catalog": lambda x: x[
                "contexts"
            ][0]["catalogs"][0]["versions"].append("2.0.0"),
            "wrong_selected_package_identity": lambda x: x["contexts"][0]["selected"][
                1
            ].update(package="expected-other"),
            "selected_source_conflicts_with_declared_source": lambda x: x["contexts"][
                0
            ]["selected"][0].update(source="trusted-source"),
            "required_features_not_recorded_in_selection": lambda x: x["contexts"][0][
                "selected"
            ][0].update(features=["required-flag"]),
            "explicit_peer_group_selection_disagrees": lambda x: x["contexts"][0][
                "selected"
            ][3].update(version="1.0.0", source="old-source"),
            "explicitly_forbidden_coinstall_pair_observed": lambda x: x["contexts"][0][
                "selected"
            ].pop(1),
            "explicit_cross_context_lockstep_disagrees": lambda x: x["contexts"][1][
                "selected"
            ][0].update(version="1.0.0"),
        }
        for code, change in controls.items():
            data = fixture()
            change(data)
            with self.subTest(code=code):
                self.assertLess(
                    constraints.analyze(data)["counts"].get(code, 0), old[code]
                )

    def test_clean_control_and_partial_catalog_not_false_absence(self):
        d = fixture()
        selected = d["contexts"][0]["selected"]
        for item in selected:
            item["source"] = "trusted-source"
            item["features"] = ["required-flag"]
        ctx = d["contexts"][0]
        ctx["requests"] = []
        ctx["catalogs"] = []
        ctx["peer_groups"] = []
        ctx["forbidden_pairs"] = []
        d["cross_context"] = []
        self.assertEqual(constraints.analyze(d)["counts"], {})
        d = fixture()
        for cat in d["contexts"][0]["catalogs"]:
            cat["complete"] = False
        out = constraints.analyze(d)
        self.assertNotIn(
            "supplied_complete_catalog_has_no_admissible_version", out["counts"]
        )
        self.assertNotIn(
            "selected_version_absent_from_complete_supplied_catalog", out["counts"]
        )
        self.assertGreater(out["inconclusive_records"], 0)

    def test_exclusive_boundary_conflict_and_unknown_source(self):
        self.assertEqual(
            constraints.bounds(
                {
                    "lower": "1.0.0",
                    "upper": "1.0.0",
                    "include_lower": False,
                    "include_upper": True,
                }
            ),
            (constraints.version("1.0.0") + 1, constraints.version("1.0.0")),
        )
        d = fixture()
        d["contexts"][0]["selected"][0]["source"] = None
        d["contexts"][0]["selected"][0]["features"] = None
        out = constraints.analyze(d)
        self.assertIn("selected_source_unknown", out["counts"])
        self.assertIn("selected_features_unknown", out["counts"])

    def test_different_identity_does_not_fake_numeric_intersection(self):
        d = fixture()
        ctx = d["contexts"][0]
        ctx["requests"] = copy.deepcopy(ctx["requests"][:2])
        ctx["requests"][1]["package"] = "different"
        ctx["catalogs"] = []
        result = constraints.analyze(d)
        self.assertIn(
            "shared_slot_has_incompatible_package_identities", result["counts"]
        )
        self.assertNotIn(
            "shared_slot_requirements_have_disjoint_intersection", result["counts"]
        )

    def test_duplicate_unsupported_numeric_and_bad_record(self):
        for mutate in (
            lambda d: d["contexts"][0]["requests"].append(
                d["contexts"][0]["requests"][0]
            ),
            lambda d: d["contexts"][0]["selected"][0].update(version="1.2.3-rc1"),
            lambda d: d["contexts"][0]["requests"].append("bad"),
        ):
            d = fixture()
            mutate(d)
            with self.assertRaises(common.EvidenceError):
                constraints.analyze(d)

    def test_cli_valid_and_malformed(self):
        p = subprocess.run(
            [
                sys.executable,
                "-B",
                "-m",
                "coverwhy_supply_diagnostics",
                "constraints",
                str(EXAMPLE),
                "--json",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(EXPECTED <= set(json.loads(p.stdout)["counts"]))
        with tempfile.TemporaryDirectory() as td:
            pth = Path(td) / "bad.json"
            pth.write_text('{"schema": "x", "schema": "x"}')
            p = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    "-m",
                    "coverwhy_supply_diagnostics",
                    "constraints",
                    str(pth),
                    "--json",
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(p.returncode, 2)
            self.assertEqual(p.stdout, "")
