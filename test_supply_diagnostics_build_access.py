from __future__ import annotations

import json
import unittest
from pathlib import Path

from coverwhy_supply_diagnostics import build_access, common

EXAMPLE = (
    Path(__file__).resolve().parent / "examples/supply-diagnostics/build-access.json"
)


def fixture():
    return json.loads(EXAMPLE.read_text())


class BuildAccessTests(unittest.TestCase):
    def test_ten_distinct_observations_and_counterparts(self):
        controls = {
            "observed_read_not_declared_as_input_or_action_output": lambda d: d[
                "actions"
            ][0]["inputs"].append("hidden-read"),
            "observed_write_not_declared_as_output": lambda d: d["actions"][0][
                "outputs"
            ].extend(["hidden-write", "protected"]),
            "observed_read_outside_explicit_allowed_root_set": lambda d: d["actions"][
                0
            ]["allowed_read_roots"].append("outside"),
            "observed_write_outside_explicit_allowed_root_set": lambda d: d["actions"][
                0
            ]["allowed_write_roots"].extend(["outside", "src"]),
            "observed_write_to_explicitly_protected_input": lambda d: d["files"][
                0
            ].update(read_only=False),
            "fresh_generated_file_read_before_recorded_write": lambda d: d["files"][
                5
            ].update(fresh_generated=False),
            "recorded_read_digest_differs_from_latest_prior_write": lambda d: d[
                "events"
            ][5].update(sha256="a" * 64),
            "exclusive_output_has_multiple_observed_writers": lambda d: d["files"][
                5
            ].update(exclusive_writer=False),
            "required_read_not_in_complete_action_trace": lambda d: d["actions"][0][
                "must_read"
            ].clear(),
            "required_write_not_in_complete_action_trace": lambda d: d["actions"][0][
                "must_write"
            ].clear(),
        }
        old = build_access.analyze(fixture())["counts"]
        self.assertEqual(set(old), set(controls))
        for code, mutate in controls.items():
            d = fixture()
            mutate(d)
            with self.subTest(code=code):
                self.assertNotIn(code, build_access.analyze(d)["counts"])

    def test_partial_scope_preserves_observed_actions_but_no_absence_or_latest_claim(
        self,
    ):
        d = fixture()
        d["complete"] = False
        out = build_access.analyze(d)
        for code in (
            "required_read_not_in_complete_action_trace",
            "required_write_not_in_complete_action_trace",
            "fresh_generated_file_read_before_recorded_write",
            "recorded_read_digest_differs_from_latest_prior_write",
        ):
            self.assertNotIn(code, out["counts"])
        self.assertIn("observed_write_to_explicitly_protected_input", out["counts"])
        self.assertGreater(out["inconclusive_records"], 0)

    def test_duplicate_order_or_unknown_file_and_privacy(self):
        d = fixture()
        d["events"][1]["sequence"] = 1
        with self.assertRaises(common.EvidenceError):
            build_access.analyze(d)
        d = fixture()
        d["events"][1]["file"] = "unknown"
        with self.assertRaises(common.EvidenceError):
            build_access.analyze(d)
        self.assertNotIn("hidden-read", json.dumps(build_access.analyze(fixture())))
