import unittest

from coverwhy_runtime_diagnostics.core import analyze


def review(key, **data):
    return analyze({"schema": "coverwhy-runtime-evidence-v1", "workflow": key, "complete": True,
                    "same_scope": True, "data": data})


def pool(borrowed, capacity=2):
    o = review("connection-pool-acquire", window={"start_ms": 0, "end_ms": 10}, capacity=capacity, requests=[
        {"id": str(i), "requested_ms": 0, "acquired_ms": 0, "finished_ms": 5, "outcome": "released"}
        for i in range(borrowed)])["observations"]
    return o["observed_capacity_reached"], o["recorded_peak_exceeds_declared_capacity"]


class PoolCapacity(unittest.TestCase):
    def test_exceeding_capacity_counts_as_reaching_it(self):
        self.assertEqual([pool(n) for n in (1, 2, 3)], [(False, False), (True, False), (True, True)])


if __name__ == "__main__":
    unittest.main()
