"""Native local semantic receipt producer and downstream guard."""
import json
import subprocess
import sys
import unittest

import test_pr_semantic_replay as replay
import test_pr_service_preflight as fixture


@unittest.skipUnless(fixture.NODE and fixture.GIT and fixture.WHEEL_BIN, "requires native Node/Git and local published wheel")
class NativeSemanticIntent(unittest.TestCase):
    setUpClass = classmethod(replay.NativeSemanticReplay.setUpClass.__func__)
    prepare = replay.NativeSemanticReplay.prepare
    run_replay = replay.NativeSemanticReplay.run_replay

    def run_guard(self, receipt, *, digest=None):
        case = self.prepared_case
        args = [sys.executable, "-B", "-m", "coverwhy_pr_semantic_intent", self.replay_pin,
                "--expect-replay-sha256", fixture.sha(self.replay_pin.read_bytes()), "--native-exit", "0",
                "--intent", case / "intent.json", "--root", case / "spool", "--handoff", case / "handoff.json",
                "--query", case / "query.json", "--check", case / "check.json", "--semantic-receipt", receipt,
                "--expect-semantic-receipt-sha256", digest or fixture.sha(receipt.read_bytes())]
        return subprocess.run(list(map(str, args)), cwd=self.root, env=self.env, capture_output=True, timeout=90, check=False)

    def accept_receipt(self, result):
        p = self.prepared_case / "semantic-receipt.json"
        p.write_bytes(result.stdout)
        return p

    def test_honest_success_and_failure(self):
        for label, rc in (("restored", 0), ("low", 1)):
            with self.subTest(label=label):
                replayed = self.run_replay(label, expected_preflight=rc)
                self.assertEqual(replayed.returncode, rc, replayed.stderr)
                guard = self.run_guard(self.accept_receipt(replayed))
                self.assertEqual(guard.returncode, rc, guard.stderr)
                d = json.loads(guard.stdout)
                self.assertIs(d["eligible_success_intent"], rc == 0)
                self.assertIs(d["trusted_receipt_pin_matched"], True)
                self.assertIs(d["raw_policy_reexecuted_by_guard"], False)
                self.assertIs(d["publisher_authorized"], False)

    def test_receipt_mismatch_missing_and_changed_fields(self):
        replayed = self.run_replay("restored")
        self.assertEqual(replayed.returncode, 0, replayed.stderr)
        p = self.accept_receipt(replayed)
        good = json.loads(p.read_bytes())
        self.assertEqual(self.run_guard(p, digest="a" * 64).returncode, 2)
        for field in ("base_commit", "head_commit", "canonical_policy_sha256", "raw_policy_sha256",
                      "reviewed_config_sha256", "baseline_inventory_sha256", "service_evidence_sha256",
                      "manifest_sha256", "native_exit", "policy_exit", "raw_policy_replayed", "schema"):
            with self.subTest(field=field):
                altered = dict(good)
                altered.pop(field)
                fixture.put(p, altered)
                result = self.run_guard(p)
                self.assertEqual(result.returncode, 2, result.stdout)
                self.assertFalse(result.stdout)
        for field, value in (("canonical_policy_sha256", "b" * 64), ("native_exit", False),
                             ("schema", "coverwhy-pr-semantic-replay-receipt-v1")):
            with self.subTest(changed=field):
                altered = dict(good)
                altered[field] = value
                fixture.put(p, altered)
                result = self.run_guard(p)
                self.assertEqual(result.returncode, 2, result.stdout)
                self.assertFalse(result.stdout)
        p.unlink()
        result = self.run_guard(p, digest="a" * 64)
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertFalse(result.stdout)

    def test_forged_counts_cannot_reuse_real_receipt(self):
        honest = self.run_replay("restored")
        self.assertEqual(honest.returncode, 0, honest.stderr)
        earlier = self.accept_receipt(honest)
        def inflate(report):
            for row in report["scopes"].values():
                if row["status"] == "observed":
                    row.update(covered=row["measured"], percent="100.00")
            for c in report["checks"]:
                c.update(actual="100.00", status="pass")
            report.update(verdict="pass", exit_code=0)
        forged = self.run_replay("low", edit=inflate)
        self.assertEqual(forged.returncode, 2)
        self.assertFalse(forged.stdout)
        guard = self.run_guard(earlier)
        self.assertEqual(guard.returncode, 2, guard.stdout)
        self.assertFalse(guard.stdout)
