import unittest

import coverwhy_ops_preview.recovery as module
from coverwhy_ops_preview._core import check_workflow


def review(key, **fields):
    return check_workflow(module.WORKFLOWS, key, {"schema": f"coverwhy-ops-{key}-v1", **fields})


def restore(expected, restored):
    def make(ids):
        return [{"id": i, "records": 1, "partitions": []} for i in ids]
    return review("restore-reconciliation", expected=make(expected), restored=make(restored),
                  same_count_definition=True)


class RestoreExtra(unittest.TestCase):
    def test_unexpected_dataset_is_uncertain(self):
        r = restore(["a"], ["a", "stray"])
        self.assertEqual(r["status"], "inconclusive")
        self.assertEqual((r["findings"][0]["code"], r["findings"][0]["count"]),
                         ("restored-dataset-outside-expected-inventory", 1))

    def test_equal_inventory_stays_clean(self):
        self.assertEqual(restore(["a", "b"], ["b", "a"])["status"], "no-recorded-mismatch")


if __name__ == "__main__":
    unittest.main()
