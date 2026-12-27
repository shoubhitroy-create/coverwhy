from __future__ import annotations

import json
import unittest
from pathlib import Path

from coverwhy_supply_diagnostics import common, notices

EXAMPLE = Path(__file__).resolve().parent / "examples/supply-diagnostics/notices.json"


def fixture():
    return json.loads(EXAMPLE.read_text())


class NoticeTests(unittest.TestCase):
    def test_ten_distinct_review_questions(self):
        controls = {
            "all_recorded_license_choices_include_blocked_policy_term": lambda d: d[
                "components"
            ][0].update(declared="MIT OR GPL-2.0-only"),
            "no_fully_allowed_recorded_choice_established": lambda d: d[
                "allowed_terms"
            ].append("LicenseRef-Mystery"),
            "selected_license_terms_not_a_recorded_choice": lambda d: d["components"][
                2
            ].update(selected_terms=["MIT"]),
            "selected_recorded_choice_contains_blocked_policy_term": lambda d: d[
                "components"
            ][3].update(selected_terms=["MIT"]),
            "declared_and_concluded_have_no_identical_recorded_choice": lambda d: d[
                "components"
            ][3].update(concluded="MIT"),
            "required_notice_not_in_complete_saved_inventory": lambda d: d[
                "components"
            ][3]["required_notices"].pop(0),
            "required_notice_mapped_to_different_component": lambda d: d["notices"][
                0
            ].update(component="selected-denied"),
            "required_notice_digest_differs_from_explicit_reference": lambda d: d[
                "notices"
            ][0].update(sha256="a" * 64),
            "explicitly_required_source_offer_record_absent": lambda d: d["components"][
                3
            ].update(source_offer_observed=True),
            "recorded_license_review_bound_to_different_artifact_digest": lambda d: d[
                "components"
            ][3].update(reviewed_artifact_sha256="b" * 64),
        }
        old = notices.analyze(fixture())["counts"]
        # The fixture also records a blocked concluded license, reported under its own code.
        self.assertEqual(
            set(old),
            set(controls)
            | {"all_concluded_license_choices_include_blocked_policy_term"},
        )
        for code, mutate in controls.items():
            d = fixture()
            mutate(d)
            with self.subTest(code=code):
                self.assertLess(notices.analyze(d)["counts"].get(code, 0), old[code])

    def test_correct_and_or_precedence_and_with_literal(self):
        self.assertEqual(
            notices.expression("MIT OR BSD-3-Clause AND Apache-2.0"),
            {frozenset({"mit"}), frozenset({"bsd-3-clause", "apache-2.0"})},
        )
        self.assertEqual(
            notices.expression(
                "(mit OR BSD-3-Clause) AND GPL-2.0-only WITH Classpath-exception-2.0"
            ),
            {
                frozenset({"mit", "gpl-2.0-only with classpath-exception-2.0"}),
                frozenset(
                    {"bsd-3-clause", "gpl-2.0-only with classpath-exception-2.0"}
                ),
            },
        )
        self.assertIsNone(notices.expression("GPL-2.0+"))
        self.assertIsNone(notices.expression("MIT OR"))
        self.assertIsNone(notices.expression("MIT AND (BSD-3-Clause"))

    def test_blocked_concluded_license_is_reported(self):
        code = "all_concluded_license_choices_include_blocked_policy_term"
        both = "MIT OR GPL-2.0-only"
        for declared, concluded, blocked in (
            (both, "GPL-2.0-only", True),
            ("NOASSERTION", "GPL-2.0-only", True),
            (both, "GPL-2.0-only AND MIT", True),
            (both, "MIT", False),
            (both, both, False),
            (both, "NOASSERTION", False),
        ):
            d = fixture()
            d["components"] = d["components"][:1]
            d["components"][0].update(declared=declared, concluded=concluded)
            with self.subTest(declared=declared, concluded=concluded):
                counts = notices.analyze(d)["counts"]
                self.assertEqual(counts.get(code, 0), int(blocked))

    def test_partial_and_conflict_and_privacy(self):
        d = fixture()
        d["notices_complete"] = False
        self.assertNotIn(
            "required_notice_not_in_complete_saved_inventory",
            notices.analyze(d)["counts"],
        )
        d["allowed_terms"].append("gpl-2.0-only")
        with self.assertRaises(common.EvidenceError):
            notices.analyze(d)
        self.assertNotIn("GPL-2.0-only", json.dumps(notices.analyze(fixture())))
