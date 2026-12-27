import unittest

from coverwhy_runtime_diagnostics.core import analyze


def review(key, **data):
    return analyze({"schema": "coverwhy-runtime-evidence-v1", "workflow": key, "complete": True,
                    "same_scope": True, "data": data})


def child(outcome, finished):
    r = review("async-task-lifecycle", window={"start_ms": 0, "end_ms": 100}, tasks=[
        {"id": "p", "parent": None, "created_ms": 0, "finished_ms": 50, "outcome": "success", "detached": False},
        {"id": "c", "parent": "p", "created_ms": 1, "finished_ms": finished, "outcome": outcome, "detached": False}])
    o = r["observations"]
    return (o["non_detached_child_outliving_parent"], [d["parent_finished_before_child"] for d in o["details"]],
            r["evidence_status"])


class TaskFinish(unittest.TestCase):
    def test_unknown_finish_is_not_ordered(self):
        self.assertEqual(child("unknown", None), (0, [None], "inconclusive"))

    def test_recorded_order_is_unchanged(self):
        self.assertEqual(child("unfinished", None), (1, [True], "listed_observations"))
        self.assertEqual(child("success", 60), (1, [True], "listed_observations"))
        self.assertEqual(child("success", 50), (0, [], "listed_observations"))


if __name__ == "__main__":
    unittest.main()
