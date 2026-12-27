import unittest

import coverwhy_ops_preview.operations as module
from coverwhy_ops_preview._core import check_workflow


def review(key, **fields):
    return check_workflow(module.WORKFLOWS, key, {"schema": f"coverwhy-ops-{key}-v1", **fields})


def freeze(opened, closed, writes=True):
    return review("transaction-freeze-window-review", start=100, end=200, transactions=[
        {"id": "t", "opened": opened, "closed": closed, "write_capable": writes}])["status"]


class FreezeInstant(unittest.TestCase):
    def test_same_second_write_inside_freeze_is_found(self):
        for second in (100, 150, 199):
            self.assertEqual(freeze(second, second), "review-needed", second)

    def test_outside_and_read_only_stay_clean(self):
        for opened, closed in ((99, 99), (200, 200), (90, 100), (200, 210), (10, 20)):
            self.assertEqual(freeze(opened, closed), "no-recorded-mismatch", (opened, closed))
        self.assertEqual(freeze(150, 150, False), "no-recorded-mismatch")

    def test_other_outcomes_are_unchanged(self):
        self.assertEqual(freeze(90, 120), "review-needed")
        self.assertEqual(freeze(150, None), "inconclusive")
        self.assertEqual(freeze(150, 150, None), "inconclusive")


if __name__ == "__main__":
    unittest.main()
