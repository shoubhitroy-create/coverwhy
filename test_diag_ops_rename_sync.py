import unittest

from coverwhy_native_runtime import durability

FSYNC, RENAME = "{} fsync(3<{}>) = 0", '{} rename("{}", "{}") = 0'


def trace(*rows, complete=True):
    return durability(("\n".join(rows) + "\n").encode(), complete)


class RenameSyncAcrossProcesses(unittest.TestCase):
    def test_replacement_by_another_process_ends_the_association(self):
        r = trace(FSYNC.format(1, "/d/t"), RENAME.format(2, "/d/o", "/d/t"), RENAME.format(1, "/d/t", "/d/f"),
                  FSYNC.format(1, "/d"))
        self.assertEqual(r["successful_renames_with_prior_annotated_source_sync"], 0)
        self.assertEqual(r["successful_renames_with_both_observations"], 0)

    def test_new_sync_after_replacement_counts(self):
        r = trace(FSYNC.format(1, "/d/t"), RENAME.format(2, "/d/o", "/d/t"), FSYNC.format(2, "/d/t"),
                  RENAME.format(2, "/d/t", "/d/f"))
        self.assertTrue(r["rename_rows"][1]["earlier_successful_sync_with_source_annotation"])

    def test_only_another_process_synced_the_source_is_unknown(self):
        # A helper thread, or another process's earlier file of the same name.
        r = trace(FSYNC.format(1, "/d/t"), RENAME.format(2, "/d/t", "/d/f"), FSYNC.format(3, "/d"))
        self.assertIsNone(r["rename_rows"][0]["earlier_successful_sync_with_source_annotation"])
        self.assertEqual(r["successful_renames_with_prior_annotated_source_sync"], 0)
        self.assertEqual(r["successful_renames_with_both_observations"], 0)
        # The directory sync is still seen, whichever process made it.
        self.assertEqual(r["successful_renames_with_later_annotated_parent_fsync"], 1)

    def test_own_sync_counts_when_another_process_also_synced(self):
        r = trace(FSYNC.format(1, "/d/t"), FSYNC.format(2, "/d/t"), RENAME.format(1, "/d/t", "/d/f"),
                  FSYNC.format(1, "/d"))
        self.assertEqual(r["successful_renames_with_both_observations"], 1)

    def test_single_process_partial_and_mixed_captures_are_unchanged(self):
        same = (FSYNC.format(1, "/d/t"), RENAME.format(1, "/d/t", "/d/f"), FSYNC.format(1, "/d"))
        self.assertEqual(trace(*same)["successful_renames_with_both_observations"], 1)
        # A chain is still judged by literal name, so the second source has no sync of its own.
        r = trace(*same[:2], RENAME.format(1, "/d/f", "/d/g"))
        self.assertFalse(r["rename_rows"][1]["earlier_successful_sync_with_source_annotation"])
        r = trace(*same[1:], complete=False)
        self.assertIsNone(r["rename_rows"][0]["earlier_successful_sync_with_source_annotation"])
        r = trace(*same, "fsync(3</d>) = 0")
        self.assertIsNone(r["successful_renames_with_both_observations"])
        # Re-creating the name is outside the supported calls: never a complete observation.
        r = trace(same[0], '1 unlink("/d/t") = 0', same[1])
        self.assertEqual(r["evidence"], "inconclusive")


if __name__ == "__main__":
    unittest.main()
