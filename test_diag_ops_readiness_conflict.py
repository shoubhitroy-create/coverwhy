import unittest

import coverwhy_ops_preview.operations as module
from coverwhy_ops_preview._core import check_workflow


def review(key, **fields):
    return check_workflow(module.WORKFLOWS, key, {"schema": f"coverwhy-ops-{key}-v1", **fields})


def handoff(*spans):
    return review("read-cutover-readiness-handoff", start=0, end=100, accepted_endpoints=["a", "b"],
                  readiness_intervals=[dict(zip(("endpoint", "start", "end", "ready"), s)) for s in spans])


class ReadinessConflict(unittest.TestCase):
    def test_same_endpoint_ready_and_not_ready_is_uncertain(self):
        for order in (1, -1):
            r = handoff(*[("a", 0, 100, True), ("a", 40, 60, False)][::order])
            self.assertEqual(r["status"], "inconclusive")
            self.assertEqual(r["findings"][0]["code"], "read-cutover-endpoint-readiness-contradictory")

    def test_no_conflict_stays_clean(self):
        self.assertEqual(handoff(("a", 0, 100, True), ("b", 40, 60, False))["status"], "no-recorded-mismatch")
        self.assertEqual(handoff(("a", 0, 50, True), ("a", 50, 100, False), ("b", 50, 100, True))["status"],
                         "no-recorded-mismatch")
        self.assertEqual(handoff(("a", 0, 120, True), ("a", 100, 120, False))["status"], "no-recorded-mismatch")

    def test_gap_is_still_reported(self):
        r = handoff(("a", 0, 40, True), ("a", 40, 100, False))
        self.assertEqual((r["status"], r["metrics"]["cutover_seconds_without_confirmed_ready_endpoint"]),
                         ("review-needed", 60))


if __name__ == "__main__":
    unittest.main()
