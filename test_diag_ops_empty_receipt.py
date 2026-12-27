import unittest

import coverwhy_ops_preview.lifecycle as module
from coverwhy_ops_preview import capacity, rollout
from coverwhy_ops_preview._core import check_workflow


def review(key, registry=module.WORKFLOWS, **fields):
    return check_workflow(registry, key, {"schema": f"coverwhy-ops-{key}-v1", **fields})


class EmptyReceipt(unittest.TestCase):
    def test_all_lists_empty_is_uncertain(self):
        r = review("active-version-support-window", as_of=100, support_calendar=[], active_deployments=[])
        self.assertEqual((r["status"], r["counts"]), ("inconclusive", {"review": 0, "uncertain": 1}))
        self.assertEqual(r["findings"][0]["code"], "no-records-supplied")

    def test_supplied_records_and_listless_receipts_are_unchanged(self):
        r = review("active-version-support-window", as_of=100, support_calendar=[{"id": "v", "support_until": 200}],
                   active_deployments=[{"version": "v"}])
        self.assertEqual(r["status"], "no-recorded-mismatch")
        arm = {"events": 100, "failures": 1}
        r = review("canary-failure-fraction-policy", same_scope=True, minimum_events_per_arm=1,
                   allowed_increase_bp=0, baseline=arm, candidate=arm)
        self.assertEqual(r["status"], "no-recorded-mismatch")

    def test_empty_list_that_completes_the_receipt_stays_clean(self):
        digest = "sha256:" + "a" * 64
        same = {"registry": rollout.WORKFLOWS, "target_digest": digest, "artifact_available": True, "target_schema": "s1",
                "compatible_pairs": [], "rollback_receipt": digest, "rollback_outcome": "pass"}
        self.assertEqual(review("rollback-evidence", current_schema="s1", **same)["status"], "no-recorded-mismatch")
        # A needed transition without its pair is still reported.
        self.assertEqual(review("rollback-evidence", current_schema="s2", **same)["status"], "inconclusive")
        cost = {"registry": capacity.WORKFLOWS, "same_accounting_scope": True, "allocations": []}
        key = "cost-allocation-reconciliation"
        self.assertEqual(review(key, total_microunits=0, **cost)["status"], "no-recorded-mismatch")
        self.assertEqual(review(key, total_microunits=1, **cost)["status"], "inconclusive")

    def test_existing_finding_is_not_doubled(self):
        r = review("change-signoff-receipt-quorum", change_digest="sha256:" + "a" * 64, as_of=1,
                   minimum_distinct_reviewers=1, role_requirements=[], receipts=[])
        self.assertEqual(r["counts"], {"review": 0, "uncertain": 1})


if __name__ == "__main__":
    unittest.main()
