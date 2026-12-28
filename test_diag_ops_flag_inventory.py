import unittest

import coverwhy_ops_preview.lifecycle as module
from coverwhy_ops_preview._core import check_workflow


def review(key, **fields):
    return check_workflow(module.WORKFLOWS, key, {"schema": f"coverwhy-ops-{key}-v1", **fields})


def flags(active, removals=()):
    return review("flag-lifecycle-reference-review", as_of=100, flags=[{"id": "known", "review_due": 200}],
                  active_references=list(active), planned_removals=list(removals))


class FlagInventory(unittest.TestCase):
    def test_active_reference_without_inventory_is_uncertain(self):
        r = flags(["known", "orphan", "other"])
        self.assertEqual(r["status"], "inconclusive")
        self.assertEqual([(f["code"], f["count"]) for f in r["findings"]],
                         [("active-flag-reference-not-in-inventory", 2)])

    def test_known_flags_are_unchanged(self):
        self.assertEqual(flags(["known"])["status"], "no-recorded-mismatch")
        self.assertEqual(flags(["known", "orphan"], ["known"])["status"], "review-needed")


if __name__ == "__main__":
    unittest.main()
