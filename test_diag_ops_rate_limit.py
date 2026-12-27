import unittest

from coverwhy_runtime_diagnostics.core import analyze


def review(key, **data):
    return analyze({"schema": "coverwhy-runtime-evidence-v1", "workflow": key, "complete": True,
                    "same_scope": True, "data": data})


def window(admitted, unknown):
    r = review("rate-limit-window-accounting", window={"start_ms": 0, "end_ms": 10}, windows=[
        {"start_ms": 0, "end_ms": 10, "limit": 10, "admitted": admitted, "limited": 0, "other_rejected": 0,
         "unknown": unknown}])
    o = r["observations"]
    return o["windows"][0]["admissions_exceed_limit"], o["listed_over_budget_windows"], r["evidence_status"]


class RateLimitUnknown(unittest.TestCase):
    def test_unknown_decisions_do_not_hide_a_proven_breach(self):
        self.assertEqual(window(12, 1), (True, 1, "inconclusive"))

    def test_undecided_windows_stay_null(self):
        self.assertEqual(window(10, 1), (None, 0, "inconclusive"))
        self.assertEqual(window(2, 1), (None, 0, "inconclusive"))

    def test_known_windows_are_unchanged(self):
        self.assertEqual(window(10, 0), (False, 0, "listed_observations"))
        self.assertEqual(window(11, 0), (True, 1, "listed_observations"))


if __name__ == "__main__":
    unittest.main()
