"""Failures that cannot be bound to the revision are "not established" (null), never an exact zero."""
import unittest

from coverwhy_test_ops import requirements

NOTE = "adverse_outcome_recorded_for_unverified_revision"


def run(workflow, links, scope, outcome):
    left = "requirement" if workflow == "requirement-execution" else "criterion"
    body = {"schema": "coverwhy-test-ops-input-v1", "workflow": workflow, links: [{left: "r", "test": "t"}],
            "outcomes": [{"id": "t", "outcome": outcome}], "same_revision": scope}
    if left == "requirement":
        body.update(requirements=["r"], complete=True)
    else:
        body.update(criteria=[{"id": "r", "requirement": "R"}])
    return requirements.WORKFLOWS[workflow](body)


class RequirementScope(unittest.TestCase):
    CASES = (("requirement-execution", "required_test_links", "linked_adverse_outcome", "adverse_requirement_slots"),
             ("acceptance-criteria", "test_links", "criteria_with_adverse_observations", "adverse_criterion_slots"))

    def test_unverified_revision_gives_no_count(self):
        for workflow, links, fact, slots in self.CASES:
            for outcome in ("failed", "error", "passed"):
                with self.subTest(workflow=workflow, outcome=outcome):
                    result = run(workflow, links, False, outcome)
                    self.assertIsNone(result["facts"][fact])
                    self.assertEqual((result["status"], result["review_reasons"], result["detail_slots"][slots]), ("incomplete", [], []))
                    # The count is withheld, but a recorded failure stays visible.
                    self.assertEqual(NOTE in result["uncertainty_reasons"], outcome != "passed")

    def test_same_revision_counts_are_exact(self):
        for workflow, links, fact, slots in self.CASES:
            for outcome, count in (("failed", 1), ("error", 1), ("passed", 0), ("skipped", 0)):
                with self.subTest(workflow=workflow, outcome=outcome):
                    result = run(workflow, links, True, outcome)
                    self.assertIs(type(result["facts"][fact]), int)
                    self.assertEqual((result["facts"][fact], result["detail_slots"][slots]), (count, [1] * count))
                    self.assertEqual(result["status"] == "review_observed", bool(count))
                    self.assertNotIn(NOTE, result["uncertainty_reasons"])


if __name__ == "__main__":
    unittest.main()
