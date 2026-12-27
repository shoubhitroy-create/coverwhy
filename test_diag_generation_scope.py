"""Unverified generation evidence is null; a recorded positive observation stays visible."""
import unittest

from coverwhy_test_ops import generation


def run(workflow, **body):
    return generation.WORKFLOWS[workflow]({"schema": "coverwhy-test-ops-input-v1", "workflow": workflow, **body})


def replay(context, *outcomes, seed="7"):
    rows = [{"attempt_id": str(i), "seed": seed, "outcome": o, "failure_fingerprint": "x" if o == "failure" else None}
            for i, o in enumerate(outcomes)]
    return run("seed-replay", planned_seed="7", attempt_receipts=rows, same_oracle_context=context)


def labels(count, total, complete):
    return run("label-coverage", minimum_label_fraction_ppm=[{"label": "x", "fraction_ppm": 500000}], total_valid_trials=total,
               label_counts=[{"label": "x", "count": count}], complete=complete)


class GenerationScope(unittest.TestCase):
    def test_mixed_replays_stay_visible_without_context(self):
        for outcomes in (("pass", "failure"), ("failure", "pass", "timeout")):
            result = replay(False, *outcomes)
            self.assertIs(result["facts"]["mixed_pass_failure_observed"], True)
            self.assertEqual((result["status"], result["review_reasons"]), ("incomplete", []))
            self.assertEqual(result["uncertainty_reasons"], ["seed_replay_scope_or_receipts_unverified"])

    def test_no_mix_is_null_unless_established(self):
        for result in (replay(False, "pass", "pass"), replay(True, "pass"), replay(True), replay(True, "pass", "pass", "unknown"),
                       replay(True, "pass", "failure", seed="8")):
            self.assertIsNone(result["facts"]["mixed_pass_failure_observed"])
            self.assertEqual(result["status"], "incomplete")

    def test_established_replays_are_unchanged(self):
        for outcomes, mixed, status in ((("pass", "pass"), False, "observations_only"), (("failure", "failure"), False, "observations_only"),
                                        (("pass", "failure"), True, "review_observed")):
            result = replay(True, *outcomes)
            self.assertIs(result["facts"]["mixed_pass_failure_observed"], mixed)
            self.assertEqual(result["status"], status)

    def test_label_shortfall_needs_a_complete_trial(self):
        for args in ((1, 10, False), (9, 10, False), (0, 0, True)):
            result = labels(*args)
            self.assertIsNone(result["facts"]["labels_with_threshold_shortfall"])
            self.assertEqual((result["status"], result["review_reasons"]), ("incomplete", []))
        for count, short, status in ((4, 1, "review_observed"), (5, 0, "observations_only")):
            result = labels(count, 10, True)
            self.assertEqual((result["facts"]["labels_with_threshold_shortfall"], result["status"]), (short, status))


if __name__ == "__main__":
    unittest.main()
