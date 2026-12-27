from __future__ import annotations

import json
import unittest
from pathlib import Path

from coverwhy_supply_diagnostics import common, wheelhouse

EXAMPLE = (
    Path(__file__).resolve().parent / "examples/supply-diagnostics/wheelhouse.json"
)


def fixture():
    return json.loads(EXAMPLE.read_text())


class WheelhouseTests(unittest.TestCase):
    def test_ten_distinct_diagnostic_questions(self):
        controls = {
            "complete_wheelhouse_has_no_matching_wheel_tag_for_target": lambda d: d[
                "targets"
            ][0]["supported_tags"].append("cp312-cp312-win_amd64"),
            "tag_compatible_wheel_excluded_by_supported_python_range": lambda d: d[
                "candidate"
            ]["wheels"][3].update(requires_python=">=3.9"),
            "wheel_filename_and_metadata_tag_sets_differ": lambda d: d["candidate"][
                "wheels"
            ][5].update(metadata_tags=["py3-none-any"]),
            "wheel_filename_and_metadata_identity_differ": lambda d: d["candidate"][
                "wheels"
            ][4].update(metadata_name="wrong"),
            "wheel_matches_no_declared_target_environment": lambda d: (
                d["targets"][0]["supported_tags"].append("cp312-cp312-win_amd64"),
                d["candidate"]["wheels"][3].update(requires_python=">=3.9"),
            ),
            "multiple_compatible_wheels_share_best_declared_tag_rank": lambda d: d[
                "candidate"
            ]["wheels"].pop(2),
            "wheel_only_target_has_only_recorded_source_fallback": lambda d: d[
                "targets"
            ][0].update(wheel_only=False),
            "previous_target_wheel_coverage_not_observed_in_candidate": lambda d: d[
                "targets"
            ][0]["supported_tags"].append("cp312-cp312-win_amd64"),
            "target_lost_compatible_universal_tag_wheel_but_has_specific_wheel": lambda d: (
                d["candidate"]["wheels"].append(d["baseline"]["wheels"][1])
            ),
            "compatible_wheel_exact_direct_dependency_unavailable_in_supplied_set": lambda d: (
                d["candidate"]["wheels"][1]["dependencies"].clear()
            ),
        }
        old = wheelhouse.analyze(fixture())["counts"]
        self.assertTrue(set(controls) <= set(old))
        for code, mutate in controls.items():
            d = fixture()
            mutate(d)
            with self.subTest(code=code):
                self.assertLess(wheelhouse.analyze(d)["counts"].get(code, 0), old[code])

    def test_compressed_tags_unknown_range_and_partial(self):
        self.assertEqual(
            wheelhouse.filename("my_pkg-1.0-py2.py3-none-any.whl"),
            ("my-pkg", "1.0", {"py2-none-any", "py3-none-any"}),
        )
        d = fixture()
        d["candidate"]["wheels"][3]["requires_python"] = "~=3.9"
        self.assertNotIn(
            "tag_compatible_wheel_excluded_by_supported_python_range",
            wheelhouse.analyze(d)["counts"],
        )
        d["candidate"]["complete"] = False
        for code in (
            "complete_wheelhouse_has_no_matching_wheel_tag_for_target",
            "previous_target_wheel_coverage_not_observed_in_candidate",
            "compatible_wheel_exact_direct_dependency_unavailable_in_supplied_set",
        ):
            self.assertNotIn(code, wheelhouse.analyze(d)["counts"])

    def test_duplicate_filename_malformed_and_private_names(self):
        d = fixture()
        d["candidate"]["wheels"].append(d["candidate"]["wheels"][0])
        with self.assertRaises(common.EvidenceError):
            wheelhouse.analyze(d)
        with self.assertRaises(common.EvidenceError):
            wheelhouse.filename("../bad.whl")
        self.assertNotIn(
            "cp312-cp312-manylinux_x86_64", json.dumps(wheelhouse.analyze(fixture()))
        )
