"""Real Node/Git policy + provider + aggregate + local semantic replay cases."""
import copy
import json
import shutil
import subprocess
import sys
import unittest

import coverwhy_pr_semantic_replay as replay
import test_pr_config_gate_inventory as cases
import test_pr_service_preflight as fixture


@unittest.skipUnless(fixture.NODE and fixture.GIT and fixture.WHEEL_BIN, "requires native Node/Git and local published wheel")
class NativeSemanticReplay(unittest.TestCase):
    setUpClass = classmethod(cases.NativeConfiguredGateInventory.setUpClass.__func__)
    prepare = cases.NativeConfiguredGateInventory.prepare

    def run_replay(self, label, *, edit=None, mutation=None, expected_preflight=0):
        _, before = self.prepare(label, edit=edit)
        self.assertEqual(before.returncode, expected_preflight, before.stderr)
        case = self.prepared_case
        base_root = case / "baseline-raw"
        base_root.mkdir()
        shutil.copyfile(self.root / "base.info", base_root / "head.info")
        handoff = json.loads((case / "handoff.json").read_bytes())
        base_manifest = copy.deepcopy(handoff["inventory"])
        base_manifest.update(commit=self.base, run_id="baseline")
        base_manifest["flags"]["unit"]["reports"]["node-1"] = fixture.member(base_root, "head.info")
        manifest = {"schema": replay.SCHEMA, "intent_sha256": fixture.sha((case / "intent.json").read_bytes()),
                    "baseline_inventory": base_manifest, "diff_mode": "none"}
        if mutation is not None:
            mutation(manifest, base_root)
        pin = fixture.put(case / "replay.json", manifest)
        self.replay_pin = pin
        args = [sys.executable, "-B", "-m", "coverwhy_pr_semantic_replay", pin, "--expect-sha256",
                fixture.sha(pin.read_bytes()), "--native-exit", "0", "--intent", case / "intent.json",
                "--root", case / "spool", "--handoff", case / "handoff.json", "--query", case / "query.json",
                "--check", case / "check.json", "--source-repo", self.root, "--baseline-root", base_root]
        return subprocess.run(list(map(str, args)), cwd=self.root, env=self.env, capture_output=True, timeout=90, check=False)

    def test_replay_exact_honest_pass_and_failure(self):
        for label, rc in (("restored", 0), ("low", 1)):
            with self.subTest(label=label):
                result = self.run_replay(label, expected_preflight=rc)
                self.assertEqual(result.returncode, rc, result.stderr)
                reply = json.loads(result.stdout)
                self.assertIs(reply["raw_policy_replayed"], True)
                self.assertIs(reply["native_execution_verified"], False)
                self.assertIs(reply["publisher_authorized"], False)
                self.assertIs(reply["eligible_success_intent"], rc == 0)

    def test_changed_counts_preserving_pinned_raw_reports_vetoed(self):
        def inflate(report):
            for row in report["scopes"].values():
                if row["status"] == "observed":
                    row.update(covered=row["measured"], percent="100.00")
            for c in report["checks"]:
                c.update(actual="100.00", status="pass")
            report.update(verdict="pass", exit_code=0)
        result = self.run_replay("low", edit=inflate)
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertFalse(result.stdout)

    def test_missing_raw_baseline_bad_identity_or_unsupported_diff_vetoed(self):
        mutations = [lambda manifest, root: (root / "head.info").unlink(),
                     lambda manifest, root: (root / "head.info").write_bytes(b"changed"),
                     lambda manifest, root: manifest["baseline_inventory"].update(commit="a" * 40),
                     lambda manifest, root: manifest.update(diff_mode="unknown")]
        for i, mutation in enumerate(mutations):
            with self.subTest(i=i):
                result = self.run_replay("restored", mutation=mutation)
                self.assertEqual(result.returncode, 2, result.stdout)
                self.assertFalse(result.stdout)
