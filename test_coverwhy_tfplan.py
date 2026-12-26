"""Synthetic JSON records following documented show -json plan structure."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import coverwhy_tfplan as tf


def record(address="terraform_data.fixture", actions=("no-op",), mode="managed", *, change=None, **kwargs):
    return {"address": address, "name": "fixture", "type": "terraform_data", "mode": mode,
            "provider_name": "terraform.io/builtin/terraform",
            **kwargs, "change": {"actions": list(actions), **(change or {})}}


def document(records, **kwargs):
    return json.dumps({"format_version": "1.2", "terraform_version": "1.12.0",
                       "complete": True, "errored": False, "applyable": True,
                       "resource_changes": records, **kwargs})


class PlanTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name, "base.plan.json")
        self.head = Path(tmp.name, "head.plan.json")

    def inspect(self, rows, **kwargs):
        return tf.summarize_plan(tf.parse_plan(document(rows, **kwargs)))

    def compare(self, base, head, **kwargs):
        return tf.compare_plans(tf.parse_plan(document(base)), tf.parse_plan(document(head, **kwargs)))

    def run_cli(self, mode, base, head=None, *options):
        self.base.write_text(base, encoding="utf-8")
        args = [sys.executable, "-m", "coverwhy_tfplan", mode, str(self.base)]
        if mode == "compare":
            assert head is not None
            self.head.write_text(head, encoding="utf-8")
            args.append(str(self.head))
        return subprocess.run(args + list(options), check=False, capture_output=True)

    def test_action_catalog_exact_counts_and_order(self):
        sequences = (("no-op",), ("create",), ("read",), ("update",), ("delete",),
                     ("delete", "create"), ("create", "delete"), ("forget",))
        rows = [record(f"terraform_data.fixture[{n}]", args) for n, args in enumerate(sequences)]
        result = self.inspect(rows)
        counts = result["summary"]["counts"]
        self.assertEqual(counts["delete"], 1)
        self.assertEqual(counts["destroy_before_create"], 1)
        self.assertEqual(counts["create_before_destroy"], 1)
        self.assertEqual(result["summary"]["managed_destructive_records"], 3)
        self.assertEqual(result["summary"]["managed_replacement_records"], 2)
        self.assertEqual(sum(counts.values()), 8)
        self.assertEqual(result["resources"][5]["action_sequence"], ["delete", "create"])
        self.assertEqual(result["resources"][6]["action_sequence"], ["create", "delete"])

    def test_data_source_removal_not_infra_destruction(self):
        report = self.inspect([record("data.foo.x", ["delete"], "data"),
                               record("data.foo.y", ["read"], "data"),
                               record("data.foo.z", ["forget"], "data")])
        self.assertEqual(report["summary"]["counts"]["data_state_remove"], 2)
        self.assertEqual(report["summary"]["managed_destructive_records"], 0)

    def test_import_marker_and_noop_are_separate(self):
        report = self.inspect([record(change={"importing": {"id": "PRIVATE_IMPORT"}})])
        self.assertEqual(report["summary"]["counts"]["no_op"], 1)
        self.assertEqual(report["summary"]["reported_import_records"], 1)
        self.assertNotIn("PRIVATE_IMPORT", json.dumps(report))

    def test_moves_are_metadata_not_delete(self):
        report = self.inspect([record(previous_address="terraform_data.old_secret")])
        self.assertEqual(report["summary"]["reported_move_records"], 1)
        self.assertEqual(report["summary"]["managed_destructive_records"], 0)
        self.assertTrue(report["resources"][0]["recorded_move"])

    def test_deposed_keys_preserve_separate_objects(self):
        report = self.inspect([record(actions=["no-op"]),
                               record(actions=["delete"], deposed="secret-opaque-key")])
        self.assertEqual(report["summary"]["object_records"], 2)
        self.assertEqual(report["summary"]["deposed_records"], 1)
        self.assertEqual(report["summary"]["managed_destructive_records"], 1)
        self.assertNotIn("secret-opaque-key", json.dumps(report))

    def test_duplicate_exact_identity_rejected(self):
        with self.assertRaisesRegex(tf.PlanInputError, "duplicate"):
            self.inspect([record(), record(actions=["delete"])])

    def test_newly_destructive_vs_already_and_absent(self):
        before = [record("x.a", ["update"]), record("x.b", ["delete"]),
                  record("x.c", ["create", "delete"]), record("x.d", ["delete"])]
        after = [record("x.b", ["create", "delete"]), record("x.a", ["delete", "create"]),
                 record("x.c", ["update"]), record("x.e", ["delete"])]
        report = self.compare(before, after)
        summary = report["comparison"]["counts"]
        self.assertEqual(summary["newly_destructive"], 1)
        self.assertEqual(summary["also_destructive"], 1)
        self.assertEqual(summary["now_nondestructive_action"], 1)
        self.assertEqual(summary["destructive_candidate_only"], 1)
        self.assertEqual(summary["destructive_base_only"], 1)
        self.assertFalse(report["scope_verified"])
        new = next(r for r in report["comparison"]["records"] if r["status"] == "newly_destructive")
        self.assertEqual(new["base"]["record"], 1)
        self.assertEqual(new["candidate"]["record"], 2)
        self.assertNotIn("x.a", json.dumps(report))

    def test_replacement_order_changed_even_if_both_destructive(self):
        report = self.compare([record(actions=["create", "delete"])], [record(actions=["delete", "create"])])
        self.assertEqual(report["comparison"]["counts"]["also_destructive"], 1)
        pair = report["comparison"]["records"][0]
        self.assertTrue(pair["metadata"]["action_changed"])

    def test_deposed_changes_matched_exactly_not_collapsed(self):
        before = [record(actions=["no-op"]), record(actions=["delete"], deposed="a")]
        after = [record(actions=["delete"]), record(actions=["delete"], deposed="b")]
        report = self.compare(before, after)
        summary = report["comparison"]["counts"]
        self.assertEqual(summary["newly_destructive"], 1)
        self.assertEqual(summary["destructive_base_only"], 1)
        self.assertEqual(summary["destructive_candidate_only"], 1)

    def test_provider_mode_type_and_move_ambiguity(self):
        for kwargs in ({"provider_name": "other"}, {"type": "changed"}, {"previous_address": "old.a"}):
            with self.subTest(kwargs=kwargs):
                report = self.compare([record()], [record(actions=["delete"], **kwargs)])
                self.assertEqual(report["comparison"]["counts"]["ambiguous_identity"], 1)
                self.assertEqual(report["comparison"]["counts"]["newly_destructive"], 0)
                self.assertIsNone(report["comparison"]["records"][0]["metadata"])

    def test_reason_and_replacement_path_change_without_values(self):
        a = record(actions=["delete", "create"], action_reason="replace_because_tainted",
                   change={"replace_paths": [["PRIVATE_A"], ["nested", 0]], "before": {"secret": "BEFORE_SECRET"}})
        b = record(actions=["delete", "create"], action_reason="replace_by_request",
                   change={"replace_paths": [["PRIVATE_B"], ["nested", 0]], "after": {"secret": "AFTER_SECRET"}})
        report = self.compare([a], [b])
        row = report["comparison"]["records"][0]
        meta = row["metadata"]
        self.assertTrue(meta["reason_changed"])
        self.assertTrue(meta["replacement_paths_changed"])
        self.assertEqual(meta["new_replacement_path_count"], 1)
        self.assertEqual(meta["removed_replacement_path_count"], 1)
        self.assertEqual(row["candidate"]["action_reason"], "replacement_requested")
        self.assertNotIn("PRIVATE_", json.dumps(report))
        self.assertNotIn("SECRET", json.dumps(report))

    def test_replacement_paths_are_sets_not_reordered_lists(self):
        a = record(actions=["delete", "create"], change={"replace_paths": [["first"], ["second"]]})
        b = record(actions=["delete", "create"], change={"replace_paths": [["second"], ["first"], ["first"]]})
        row = self.compare([a], [b])["comparison"]["records"][0]
        self.assertFalse(row["metadata"]["replacement_paths_changed"])
        self.assertEqual(row["candidate"]["replacement_path_count"], 2)

    def test_unknown_reason_and_unreported_paths_explicit(self):
        a = record(actions=["create", "delete"], action_reason="PRIVATE_REASON_1")
        b = record(actions=["create", "delete"], action_reason="PRIVATE_REASON_2", change={"replace_paths": []})
        report = self.compare([a], [b])
        row = report["comparison"]["records"][0]
        self.assertEqual(row["base"]["action_reason"], "unrecognized")
        self.assertTrue(row["metadata"]["reason_changed"])
        self.assertIsNone(row["metadata"]["replacement_paths_changed"])
        self.assertTrue(row["metadata"]["replacement_path_reporting_changed"])
        self.assertNotIn("PRIVATE_REASON", json.dumps(report))

    def test_data_removal_action_drift_preserved(self):
        row = self.compare([record("data.a", ["delete"], "data")],
                           [record("data.a", ["forget"], "data")])["comparison"]["records"][0]
        self.assertTrue(row["metadata"]["action_changed"])

    def test_unknown_sensitive_masks_and_noop_distinction(self):
        a = record(change={"after_unknown": {"PRIVATE_UNKNOWN_FIELD": [False, True]},
                           "before_sensitive": {"PRIVATE_SENSITIVE_FIELD": True}, "after_sensitive": []})
        report = self.inspect([a, record("x.b", ["no-op"])])
        row = report["resources"][0]
        self.assertEqual(row["unknown_fields"], "marked")
        self.assertEqual(row["sensitive_before"], "marked")
        self.assertEqual(row["sensitive_after"], "none_marked")
        self.assertEqual(report["resources"][1]["unknown_fields"], "not_reported")
        self.assertEqual(report["summary"]["unknown_marked_records"], 1)
        self.assertEqual(report["summary"]["unknown_mask_unreported_records"], 1)
        self.assertNotIn("PRIVATE_", json.dumps(report))
        b = record(change={"after_unknown": {"key": False}, "before_sensitive": False, "after_sensitive": []})
        result = self.compare([a], [b])
        self.assertEqual(result["comparison"]["counts"]["nondestructive_pair"], 1)
        self.assertTrue(result["comparison"]["records"][0]["metadata"]["unknown_marker_changed"])

    def test_arbitrary_value_changes_not_claimed_as_metadata_change(self):
        a = record(actions=["update"], change={"before": {"id": 1}, "after": {"id": 2}})
        b = record(actions=["update"], change={"before": {"id": 3}, "after": {"id": 4}})
        result = self.compare([a], [b])
        self.assertEqual(result["comparison"]["metadata_changed_pairs"], 0)
        self.assertEqual(result["comparison"]["records"], [])

    def test_incomplete_error_deferred_suppress_compare(self):
        for kwargs, issue in (({"complete": False}, "producer_declared_incomplete"),
                              ({"errored": True}, "producer_declared_error"),
                              ({"deferred_changes": [{"secret": "PRIVATE"}]}, "deferred_changes_present"),
                              ({"applyable": False}, "producer_declared_nonapplyable_with_changes"),
                              ({"action_invocations": [{"secret": "PRIVATE"}]}, "unsupported_action_invocations_present")):
            with self.subTest(kwargs=kwargs):
                report = self.compare([record()], [record(actions=["delete"])], **kwargs)
                self.assertEqual(report["status"], "inconclusive")
                self.assertIsNone(report["comparison"])
                self.assertIn(issue, report["candidate"]["issues"])
                self.assertEqual(report["candidate"]["counts_scope"], "partial_observations_only")
                self.assertNotIn("PRIVATE", json.dumps(report))

    def test_noop_nonapplyable_is_not_incomplete(self):
        report = self.inspect([record()], applyable=False)
        self.assertEqual(report["status"], "observed")
        self.assertEqual(report["summary"]["managed_destructive_records"], 0)

    def test_legacy_producer_status_absent_is_unknown(self):
        doc = {"format_version": "1.0", "terraform_version": "1.6.1", "resource_changes": [record()]}
        report = tf.summarize_plan(tf.parse_plan(json.dumps(doc)))
        self.assertIsNone(report["summary"]["producer_complete"])
        self.assertIsNone(report["summary"]["producer_errored"])

    def test_external_drift_not_counted_as_planned_destruction(self):
        report = self.inspect([record()], resource_drift=[record(actions=["delete"])])
        self.assertEqual(report["summary"]["external_drift_records_not_analyzed"], 1)
        self.assertEqual(report["summary"]["managed_destructive_records"], 0)

    def test_unsupported_action_or_mode_rejected(self):
        for actions in ([], ["delete", "delete"], ["create", "forget"], ["replace"], ["open"], ["delete", "new"], [{}]):
            with self.subTest(actions=actions), self.assertRaises(tf.PlanInputError):
                self.inspect([record(actions=actions)])
        with self.assertRaises(tf.PlanInputError):
            self.inspect([record(mode="ephemeral", actions=["read"])])
        with self.assertRaises(tf.PlanInputError):
            self.inspect([record(mode="data", actions=["delete", "create"])])

    def test_invalid_types_and_replace_paths_rejected(self):
        for change in ({"replace_paths": "bad"}, {"replace_paths": [[True]]}, {"replace_paths": [[-1]]},
                       {"replace_paths": [[{}]]}, {"after_unknown": {"key": "SECRET"}},
                       {"before_sensitive": 7}, {"importing": "SECRET"}):
            with self.subTest(change=change), self.assertRaises(tf.PlanInputError):
                self.inspect([record(actions=["delete", "create"], change=change)])
        with self.assertRaises(tf.PlanInputError):
            self.inspect([record(actions=["update"], change={"replace_paths": [["a"]]})])

    def test_invalid_version_state_missing_collection_and_duplicates(self):
        invalid = [
            '{"format_version":"1.0","terraform_version":"1.6.1","values":{}}',
            document([], format_version="2.0"), document([], format_version="1.99"),
            document([], terraform_version="PRIVATE_PRODUCER"),
            document([], complete="true"), document([], resource_changes={}),
            '{"format_version":"1.0","format_version":"1.0"}',
            '{"x":NaN}', '{"n":' + '9' * 1024 + '}',
            '{"x":' + "[" * 3000 + "0" + "]" * 3000 + "}",
        ]
        for data in invalid:
            with self.subTest(size=len(data)), self.assertRaises(tf.PlanInputError):
                tf.parse_plan(data)

    def test_limits_fail_not_truncate(self):
        with patch.object(tf, "MAX_RESOURCES", 1), self.assertRaises(tf.PlanInputError):
            self.inspect([record("x.a"), record("x.b")])
        with patch.object(tf, "MAX_BYTES", 8), self.assertRaises(tf.PlanInputError):
            self.inspect([record()])
        with patch.object(tf, "MAX_PATHS", 1), self.assertRaises(tf.PlanInputError):
            self.inspect([record(actions=["delete", "create"], change={"replace_paths": [["a"], ["b"]]})])

    def test_cli_success_advisory_and_privacy(self):
        secret = record("terraform_data.SECRET_ADDRESS", ["delete", "create"],
                        action_reason="SECRET_REASON", deposed="SECRET_DEPOSED",
                        provider_name="SECRET_PROVIDER",
                        change={"replace_paths": [["SECRET_PATH"]], "before": {"x": "SECRET_VALUE"},
                                "importing": {"id": "SECRET_IMPORT"}, "before_sensitive": {"SECRET_KEY": True}})
        data = document([secret], variables={"SECRET_VAR": {"value": "SECRET"}}, configuration={"SECRET": "secret"})
        for options in ((), ("--json",)):
            result = self.run_cli("inspect", data, None, *options)
            self.assertEqual(result.returncode, 0)
            self.assertNotIn(b"SECRET", result.stdout + result.stderr)
        result = self.run_cli("compare", document([record()]), data, "--json")
        self.assertEqual(result.returncode, 0)
        self.assertNotIn(b"SECRET", result.stdout + result.stderr)

    def test_cli_invalid_inconclusive_no_leak(self):
        data = document([record(actions=["PRIVATE_UNKNOWN_ACTION"])])
        result = self.run_cli("inspect", data, None, "--json")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)["status"], "inconclusive")
        self.assertNotIn(b"PRIVATE", result.stdout + result.stderr)

    def test_cli_incomplete_is_visible_not_gate(self):
        data = document([record(actions=["delete"])], complete=False)
        result = self.run_cli("compare", document([record()]), data, "--json")
        self.assertEqual(result.returncode, 0)
        self.assertIsNone(json.loads(result.stdout)["comparison"])

    def test_no_network_or_referenced_file_reads(self):
        self.base.write_text(document([record(address="../x", change={"before": {"ref": "/tmp/secret"}})]))
        with patch.object(tf.os, "open", wraps=tf.os.open) as opened:
            tf.read_plan(str(self.base))
            self.assertEqual(opened.call_count, 1)

    def test_regular_and_path_error(self):
        self.base.write_text(document([]))
        try:
            self.head.symlink_to(self.base)
        except (OSError, NotImplementedError):
            self.skipTest("host cannot create symlinks")
        with self.assertRaisesRegex(tf.PlanInputError, "regular"):
            tf.read_plan(str(self.head))
        with self.assertRaisesRegex(tf.PlanInputError, "local"):
            tf.read_plan("https://PRIVATE.example/plan")

    @unittest.skipUnless(hasattr(os, "mkfifo"), "no native FIFO support")
    def test_fifo_rejected_before_open(self):
        os.mkfifo(self.base)
        with patch.object(tf.os, "open", side_effect=AssertionError("not opened")):
            with self.assertRaisesRegex(tf.PlanInputError, "regular"):
                tf.read_plan(str(self.base))

    def test_synthetic_examples_cli(self):
        root = Path(__file__).parent / "examples" / "tfplan"
        run = subprocess.run([sys.executable, "-m", "coverwhy_tfplan", "compare",
                              str(root / "base.json"), str(root / "candidate.json"), "--json"],
                             check=False, capture_output=True)
        self.assertEqual(run.returncode, 0)
        result = json.loads(run.stdout)
        self.assertEqual(result["comparison"]["counts"]["newly_destructive"], 1)
        self.assertEqual(result["comparison"]["counts"]["also_destructive"], 1)
        self.assertEqual(result["comparison"]["counts"]["destructive_candidate_only"], 1)


if __name__ == "__main__":
    unittest.main()
