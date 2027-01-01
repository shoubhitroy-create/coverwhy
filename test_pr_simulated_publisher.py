"""Native semantic-intent driven simulated publication and SIGKILL recovery."""

from __future__ import annotations

import copy
import json
import os
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import coverwhy_pr_semantic_replay as replay
import coverwhy_pr_service_preflight as preflight
import coverwhy_pr_simulated_publisher as publisher
import test_pr_config_gate_inventory as cases
import test_pr_service_preflight as fixture

SOURCE = Path(__file__).resolve().parent


@unittest.skipUnless(
    os.name == "posix" and fixture.NODE and fixture.GIT and fixture.WHEEL_BIN,
    "requires POSIX, real Node/Git and trusted published wheel",
)
class NativePublisher(unittest.TestCase):
    native_class_setup = classmethod(
        cases.NativeConfiguredGateInventory.setUpClass.__func__
    )
    original_prepare = cases.NativeConfiguredGateInventory.prepare

    @classmethod
    def setUpClass(cls):
        retained = os.environ.get("CW_PUBLISHER_REPLAY_RECEIPTS")
        if retained:
            cls.inputs = {}
            for name in ("create", "update", "conflict", "check-only"):
                d = Path(retained) / name
                cls.inputs[name] = {
                    k: d / (k + ".json")
                    for k in ("guard", "intent", "check", "comment")
                }
                if not cls.inputs[name]["comment"].exists():
                    cls.inputs[name]["comment"] = None
                cls.inputs[name]["pin"] = (d / "guard.sha256").read_text().strip()
            return
        cls.native_class_setup()
        adapter = cls()
        cls.addClassCleanup(adapter.doCleanups)
        original_run = fixture.RUN
        cls.inputs = {}
        cls.inputs["create"] = adapter.make_input("restored", original_run, [])
        old = json.loads(cls.inputs["create"]["comment"].read_bytes())
        existing = [
            {
                "id": 2,
                "body": old["request_body"]["body"],
                "user": {"id": fixture.AUTHOR},
                "issue_url": f"https://api.github.com/repos/{fixture.REPO}/issues/{fixture.PR}",
            }
        ]
        cls.inputs["update"] = adapter.make_input(
            "restored", original_run + 1, existing
        )
        cls.inputs["conflict"] = adapter.make_input("low", original_run, [])
        cls.inputs["check-only"] = adapter.make_input(
            "restored", original_run + 2, None
        )
        saved = os.environ.get("CW_PUBLISHER_RECEIPTS")
        if saved:
            target = Path(saved)
            target.mkdir(parents=True, exist_ok=True)
            for name, paths in cls.inputs.items():
                folder = target / name
                folder.mkdir()
                for key, path in paths.items():
                    if key != "pin" and path is not None:
                        (folder / (key + ".json")).write_bytes(path.read_bytes())
                (folder / "guard.sha256").write_text(paths["pin"] + "\n")

    def make_input(self, label, number, existing):
        with patch.object(fixture, "RUN", number):
            _, old = self.original_prepare(label)
        expect = 0 if label == "restored" else 1
        self.assertEqual(old.returncode, expect, old.stderr)
        case = self.prepared_case
        pin = case / "intent.json"
        p = json.loads(pin.read_bytes())
        check = case / "check.json"
        comment = None
        if existing is not None:
            status = preflight._request_plan(json.loads(check.read_bytes()), p["head"])
            status_path = fixture.put(
                case / "check-status.json",
                {
                    "schema_version": 1,
                    "kind": "coverwhy-offline-check-handoff",
                    "tested_commit": p["head"],
                    "policy_commit": p["base"],
                    "native_exit": 0,
                    "policy_exit": status["policy_exit"],
                    "exit_code": expect,
                    "result": status["reason"],
                    "check_ready": True,
                    "check_payload_sha256": fixture.sha(check.read_bytes()),
                    "policy_result": status["policy_result"],
                },
            )
            event = fixture.put(
                case / "event.json",
                {
                    "action": "synchronize",
                    "number": p["pull_request"],
                    "repository": {"full_name": p["repository"]},
                    "pull_request": {
                        "number": p["pull_request"],
                        "state": "open",
                        "head": {"sha": p["head"]},
                        "base": {
                            "sha": p["base"],
                            "repo": {"full_name": p["repository"]},
                        },
                    },
                },
            )
            inv = fixture.put(
                case / "comments.json",
                {
                    "schema": "coverwhy-saved-pr-comment-inventory-v1",
                    "repository": p["repository"],
                    "pull_request": p["pull_request"],
                    "current_head_sha": p["head"],
                    "complete": True,
                    "comments": existing,
                },
            )
            comment = case / "comment.json"
            cmd = [
                sys.executable,
                "-B",
                SOURCE / "integrations/github-pr-comment/plan_comment.py",
                "--repository",
                p["repository"],
                "--pr",
                p["pull_request"],
                "--head",
                p["head"],
                "--policy-commit",
                p["base"],
                "--workflow-id",
                p["workflow_id"],
                "--run-number",
                p["run_number"],
                "--run-attempt",
                p["run_attempt"],
                "--author-id",
                p["author_id"],
                "--native-exit",
                0,
                "--expect-body-sha256",
                p["check_sha256"],
                "--event",
                event,
                "--inventory",
                inv,
                "--status",
                status_path,
                "--check-body",
                check,
                "--confirm-trusted-inputs",
            ]
            comment.write_bytes(self.run_tool(cmd, expected=expect).stdout)
            self.assertEqual(
                json.loads(comment.read_bytes())["action"],
                "update" if existing else "create",
            )
            p["comment_sha256"] = fixture.sha(comment.read_bytes())
            fixture.put(pin, p)
        baseline = case / "baseline-raw"
        baseline.mkdir()
        (baseline / "head.info").write_bytes((self.root / "base.info").read_bytes())
        handoff = json.loads((case / "handoff.json").read_bytes())
        inv = copy.deepcopy(handoff["inventory"])
        inv.update(commit=self.base, run_id="baseline")
        inv["flags"]["unit"]["reports"]["node-1"] = fixture.member(
            baseline, "head.info"
        )
        manifest = fixture.put(
            case / "replay.json",
            {
                "schema": replay.SCHEMA,
                "intent_sha256": fixture.sha(pin.read_bytes()),
                "baseline_inventory": inv,
                "diff_mode": "none",
            },
        )
        common = [
            "--native-exit",
            0,
            "--intent",
            pin,
            "--root",
            case / "spool",
            "--handoff",
            case / "handoff.json",
            "--query",
            case / "query.json",
            "--check",
            check,
        ]
        if comment:
            common += ["--comment", comment]
        result = self.py(
            "coverwhy_pr_semantic_replay",
            manifest,
            "--expect-sha256",
            fixture.sha(manifest.read_bytes()),
            *common,
            "--source-repo",
            self.root,
            "--baseline-root",
            baseline,
            expected=expect,
        )
        receipt = case / "semantic-receipt.json"
        receipt.write_bytes(result.stdout)
        result = self.py(
            "coverwhy_pr_semantic_intent",
            manifest,
            "--expect-replay-sha256",
            fixture.sha(manifest.read_bytes()),
            *common,
            "--semantic-receipt",
            receipt,
            "--expect-semantic-receipt-sha256",
            fixture.sha(receipt.read_bytes()),
            expected=expect,
        )
        guard = case / "guard.json"
        guard.write_bytes(result.stdout)
        return {
            "guard": guard,
            "pin": fixture.sha(guard.read_bytes()),
            "intent": pin,
            "check": check,
            "comment": comment,
        }

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.folder = Path(t.name)
        publisher.init(self.folder)
        self.trace_number = 0

    def save_trace(self, label, result):
        out = os.environ.get("CW_PUBLISHER_TRACES")
        if not out:
            return
        self.trace_number += 1
        folder = (
            Path(out)
            / self._testMethodName
            / (f"{self.trace_number:02d}-" + label.replace(":", "-"))
        )
        folder.mkdir(parents=True)
        (folder / "exit.txt").write_text(str(result.returncode) + "\n")
        (folder / "stdout.json").write_bytes(result.stdout)
        (folder / "stderr.txt").write_bytes(result.stderr)
        for name in (publisher.JOURNAL, publisher.MOCK):
            source = self.folder / name
            if source.is_file() and not source.is_symlink():
                (folder / name).write_bytes(source.read_bytes())

    def plan(self, name="create"):
        p = self.inputs[name]
        return publisher.prepare(
            p["guard"], p["pin"], p["intent"], p["check"], p["comment"]
        )

    def command(self, command="apply", name="create"):
        p = self.inputs[name]
        cmd = [
            sys.executable,
            "-B",
            "-m",
            "coverwhy_pr_simulated_publisher",
            command,
            "--journal-dir",
            self.folder,
            "--guard",
            p["guard"],
            "--expect-guard-sha256",
            p["pin"],
            "--intent",
            p["intent"],
            "--check",
            p["check"],
        ]
        if p["comment"]:
            cmd += ["--comment", p["comment"]]
        return list(map(str, cmd))

    def invoke(self, command="apply", name="create", rc=0):
        result = subprocess.run(
            self.command(command, name),
            cwd=SOURCE,
            capture_output=True,
            timeout=30,
            check=False,
        )
        self.save_trace(command + "-" + name, result)
        self.assertEqual(result.returncode, rc, result.stderr)
        return json.loads(result.stdout) if result.stdout else None

    def mock(self):
        return json.loads((self.folder / publisher.MOCK).read_bytes())

    def state(self):
        return json.loads((self.folder / publisher.JOURNAL).read_bytes())

    def crash(self, stage, name="create"):
        p = self.inputs[name]
        code = """import os, signal, sys
from pathlib import Path
import coverwhy_pr_simulated_publisher as p
root,guard,pin,intent,check,comment,stage=sys.argv[1:]
plan=p.prepare(Path(guard),pin,Path(intent),Path(check),Path(comment) if comment else None)
def crash(point):
    if point==stage: os.kill(os.getpid(),signal.SIGKILL)
p.execute(Path(root),plan,fault=crash)
"""
        args = [
            sys.executable,
            "-B",
            "-c",
            code,
            self.folder,
            p["guard"],
            p["pin"],
            p["intent"],
            p["check"],
            p["comment"] or "",
            stage,
        ]
        result = subprocess.run(
            list(map(str, args)),
            cwd=SOURCE,
            timeout=30,
            capture_output=True,
            check=False,
        )
        self.save_trace("crash-" + stage + "-" + name, result)
        self.assertEqual(result.returncode, -signal.SIGKILL, result.stderr)

    def test_actual_guarded_create_update_repeat_noop(self):
        first = self.invoke()
        self.assertEqual(first["result"], "simulated_effects_recorded")
        self.assertEqual(len(self.mock()["effects"]), 2)
        before = (
            (self.folder / publisher.MOCK).read_bytes(),
            (self.folder / publisher.JOURNAL).read_bytes(),
        )
        self.assertEqual(self.invoke()["result"], "noop")
        self.assertEqual(
            before,
            (
                (self.folder / publisher.MOCK).read_bytes(),
                (self.folder / publisher.JOURNAL).read_bytes(),
            ),
        )
        second = self.invoke(name="update")
        self.assertEqual(len(self.mock()["effects"]), 4)
        self.assertEqual(
            first["receipts"]["comment"]["response"]["id"],
            second["receipts"]["comment"]["response"]["id"],
        )
        self.assertNotEqual(
            first["receipts"]["check"]["response"]["id"],
            second["receipts"]["check"]["response"]["id"],
        )
        self.assertEqual(second["receipts"]["comment"]["action"], "update")
        self.assertFalse(second["publisher_authorized"])
        self.assertFalse(second["network_used"])
        self.assertFalse(second["exactly_once_proven"])
        self.assertEqual(self.invoke()["result"], "noop")
        self.assertEqual(self.invoke(name="update")["result"], "noop")

    def test_same_attempt_conflict_and_valid_failure(self):
        self.invoke()
        before = self.mock()
        self.assertIsNone(self.invoke(name="conflict", rc=2))
        self.assertEqual(before, self.mock())
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.folder = Path(t.name)
        publisher.init(self.folder)
        failed = self.invoke(name="conflict", rc=1)
        self.assertEqual(
            failed["receipts"]["check"]["response"]["conclusion"], "failure"
        )
        self.assertEqual(self.invoke(name="conflict", rc=1)["result"], "noop")

    def test_check_only_never_implicitly_adds_comment(self):
        self.invoke(name="check-only")
        self.assertEqual(len(self.mock()["effects"]), 1)
        self.assertFalse(self.mock()["comments"])
        self.assertEqual(self.invoke(name="check-only")["result"], "noop")

    def test_sigkill_before_marker_is_safe(self):
        self.crash("check:before-marker")
        self.assertFalse(self.mock()["effects"])
        self.assertFalse(self.state()["attempts"])
        self.invoke()
        self.assertEqual(len(self.mock()["effects"]), 2)

    def test_sigkill_after_marker_without_effect_is_ambiguous(self):
        self.crash("check:after-marker")
        self.assertFalse(self.mock()["effects"])
        self.assertIsNone(self.invoke(rc=2))
        self.assertIsNone(self.invoke(command="reconcile", rc=2))
        self.assertIsNone(self.invoke(name="update", rc=2))
        self.assertFalse(self.mock()["effects"])

    def test_sigkill_after_check_effect_reconciles_no_duplicate(self):
        self.crash("check:after-effect")
        one = self.mock()
        self.assertEqual(len(one["effects"]), 1)
        self.assertIsNone(self.invoke(rc=2))
        self.assertEqual(one, self.mock())
        result = self.invoke(command="reconcile")
        self.assertEqual(len(self.mock()["effects"]), 2)
        self.assertEqual(
            result["receipts"]["check"], next(iter(one["effects"].values()))
        )
        self.assertEqual(self.invoke()["result"], "noop")

    def test_sigkill_after_comment_marker_blocks_unknown(self):
        self.crash("comment:after-marker")
        self.assertEqual(len(self.mock()["effects"]), 1)
        self.assertIsNone(self.invoke(rc=2))
        self.assertIsNone(self.invoke(command="reconcile", rc=2))
        self.assertEqual(len(self.mock()["effects"]), 1)

    def test_sigkill_after_comment_effect_reconciles_no_duplicate(self):
        self.crash("comment:after-effect")
        before = self.mock()
        self.assertEqual(len(before["effects"]), 2)
        self.assertIsNone(self.invoke(rc=2))
        self.invoke(command="reconcile")
        self.assertEqual(self.mock(), before)
        self.assertEqual(self.invoke()["result"], "noop")

    def test_sigkill_between_check_completion_and_comment_marker(self):
        self.crash("check:after-done")
        self.assertEqual(len(self.mock()["effects"]), 1)
        self.invoke()
        self.assertEqual(len(self.mock()["effects"]), 2)

    def test_sigkill_after_update_effect(self):
        self.invoke()
        self.crash("comment:after-effect", "update")
        before = self.mock()
        self.assertEqual(len(before["effects"]), 4)
        self.assertIsNone(self.invoke(name="update", rc=2))
        self.invoke(command="reconcile", name="update")
        self.assertEqual(self.mock(), before)

    def test_wrong_update_precondition_fails_before_check_effect(self):
        self.assertIsNone(self.invoke(name="update", rc=2))
        self.assertFalse(self.mock()["effects"])

    def test_mismatched_guard_and_changed_exact_plan(self):
        p = self.inputs["create"]
        with self.assertRaises(ValueError):
            publisher.prepare(
                p["guard"], "a" * 64, p["intent"], p["check"], p["comment"]
            )
        bad = fixture.put(
            self.folder / "bad.json",
            {**json.loads(p["check"].read_bytes()), "conclusion": "failure"},
        )
        with self.assertRaises(ValueError):
            publisher.prepare(p["guard"], p["pin"], p["intent"], bad, p["comment"])
        self.assertFalse(self.mock()["effects"])

    def test_native_guard_extension_is_exact_and_pin_bound(self):
        # Structural adapter contract only. Actual native replay is exercised
        # separately with Go and coverage.py producer-generated guard receipts.
        p = self.inputs["create"]
        legacy = json.loads(p["guard"].read_bytes())
        field = "native_raw_facts_reconciled"
        for fmt, unit in (("go", "statements"), ("coverage-py", "lines")):
            value = {"format": fmt, "unit": unit}
            candidate = {**legacy, field: value}
            path = fixture.put(self.folder / "guard-fixture.json", candidate)
            pinned = fixture.sha(path.read_bytes())
            accepted = publisher.prepare(
                path, pinned, p["intent"], p["check"], p["comment"]
            )
            self.assertEqual(accepted[field], value)
            with self.assertRaises(ValueError):
                publisher.prepare(path, p["pin"], p["intent"], p["check"], p["comment"])
            for invalid in (
                {"format": fmt},
                {"format": fmt, "unit": "unknown"},
                {**value, "extra": 1},
                None,
            ):
                fixture.put(path, {**legacy, field: invalid})
                with self.assertRaises(ValueError):
                    publisher.prepare(
                        path,
                        fixture.sha(path.read_bytes()),
                        p["intent"],
                        p["check"],
                        p["comment"],
                    )
            fixture.put(path, legacy)
            with self.assertRaises(ValueError):
                publisher.prepare(path, pinned, p["intent"], p["check"], p["comment"])
        # Strong schema is mandatory; never accept the older raw replay receipt.
        path = fixture.put(
            self.folder / "old.json",
            {**legacy, "schema": "coverwhy-pr-semantic-replay-receipt-v1"},
        )
        with self.assertRaises(ValueError):
            publisher.prepare(
                path,
                fixture.sha(path.read_bytes()),
                p["intent"],
                p["check"],
                p["comment"],
            )
        self.assertFalse(self.mock()["effects"])

    def test_missing_or_corrupted_effect_reconciliation_fails_closed(self):
        self.crash("check:after-effect")
        mock = self.mock()
        key = next(iter(mock["effects"]))
        mock["effects"][key]["response"]["output"]["summary"] += "\nchanged"
        fixture.put(self.folder / publisher.MOCK, mock)
        self.assertIsNone(self.invoke(command="reconcile", rc=2))
        self.assertEqual(len(self.mock()["effects"]), 1)

    def test_pending_receipt_wrong_id_rejected_even_if_in_range(self):
        self.crash("check:after-effect")
        mock = self.mock()
        key = next(iter(mock["effects"]))
        mock["effects"][key]["response"]["id"] = 2
        mock["next_id"] = 3
        fixture.put(self.folder / publisher.MOCK, mock)
        self.assertIsNone(self.invoke(command="reconcile", rc=2))
        self.assertEqual(len(self.mock()["effects"]), 1)

    def test_missing_mock_cannot_reinitialize(self):
        self.invoke()
        (self.folder / publisher.MOCK).unlink()
        self.assertIsNone(self.invoke(rc=2))
        with self.assertRaises(ValueError):
            publisher.init(self.folder)

    def test_deleted_journal_and_missing_mock_fail_closed(self):
        self.invoke()
        (self.folder / publisher.JOURNAL).unlink()
        self.assertIsNone(self.invoke(rc=2))
        self.assertIsNone(self.invoke(command="reconcile", rc=2))
        self.assertEqual(len(self.mock()["effects"]), 2)

    def test_exclusive_lock_and_unsafe_alias(self):
        with publisher.locked(self.folder):
            self.assertIsNone(self.invoke(rc=2))
        self.assertFalse(self.mock()["effects"])
        (self.folder / publisher.MOCK).unlink()
        (self.folder / publisher.MOCK).symlink_to(self.folder / publisher.JOURNAL)
        self.assertIsNone(self.invoke(rc=2))

    def test_latest_comment_inventory_not_silently_dropped(self):
        self.invoke()
        mock = self.mock()
        mock["comments"] = {}
        fixture.put(self.folder / publisher.MOCK, mock)
        self.assertIsNone(self.invoke(name="update", rc=2))
        self.assertEqual(len(self.mock()["effects"]), 2)


if __name__ == "__main__":
    unittest.main()
