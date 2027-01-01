"""Exercise the composite Action's optional pair verification via its entry point."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import baseline


ROOT = Path(__file__).resolve().parent
BASE_SHA = "a" * 40
HEAD_SHA = "b" * 40
REPO = "example/project"


class ActionProvenanceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.inputs = self.make_pair("go", "base.out", "head.out")

    def make_pair(self, fmt, base_name, head_name):
        pair = {}
        for side, name, commit in (("BASE", base_name, BASE_SHA), ("HEAD", head_name, HEAD_SHA)):
            report = self.folder / name
            manifest = self.folder / (name + ".manifest.json")
            shutil.copyfile(ROOT / "examples" / name, report)
            saved = baseline.create_baseline_manifest(
                report_path=report, manifest_path=manifest, commit_sha=commit,
                repository=REPO, fmt=fmt, toolchain="same toolchain", test_command="test all",
            )
            pair.update({side: str(report), side + "_MANIFEST": str(manifest), side + "_COMMIT": commit})
        pair.update(REQUIRE_PROVENANCE="true", FORMAT=fmt, MANIFEST_REPOSITORY=REPO,
                    MANIFEST_CONFIG_HASH=saved["config_hash"])
        return pair

    def run_action(self, inputs=None, **overrides):
        env = {key: value for key, value in os.environ.items() if not key.startswith("COVER_")}
        output, summary = self.folder / "output.txt", self.folder / "summary.md"
        for path in (output, summary):
            path.write_text("", encoding="utf-8")
        values = {**(self.inputs if inputs is None else inputs), **overrides}
        env.update({f"COVER_{key}": str(value) for key, value in values.items()})
        env.update(GITHUB_OUTPUT=str(output), GITHUB_STEP_SUMMARY=str(summary))
        done = subprocess.run([sys.executable, "-I", "-B", str(ROOT / "summary.py")],
                              cwd=self.folder, env=env, capture_output=True, text=True,
                              encoding="utf-8", timeout=15)
        outputs = dict(line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines())
        return done, outputs, summary.read_text(encoding="utf-8")

    def assert_rejected(self, expected, inputs=None, **overrides):
        done, outputs, summary = self.run_action(inputs, **overrides)
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertEqual(outputs, {"provenance_status": "failed"})
        self.assertIn(expected, done.stderr)
        self.assertIn("Coverage was not compared", summary)
        self.assertNotIn("## CoverWhy ·", summary)
        self.assertNotIn("## Test results", summary)
        self.assertNotIn("Traceback", done.stderr)
        return done, summary

    def mutate_manifest(self, side, **changes):
        path = Path(self.inputs[side + "_MANIFEST"])
        data = json.loads(path.read_text(encoding="utf-8"))
        data.update(changes)
        path.write_text(json.dumps(data), encoding="utf-8")

    def test_valid_go_pair_and_threshold_independence(self):
        done, outputs, summary = self.run_action()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(outputs["provenance_status"], "verified")
        self.assertEqual((outputs["before_pct"], outputs["after_pct"], outputs["changed"]), ("40.00", "80.00", "true"))
        self.assertIn("not a signature or proof of complete CI execution", summary)
        self.assertIn("less code was measured", summary)
        done, outputs, _ = self.run_action(MIN_COVERAGE="90")
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertEqual((outputs["provenance_status"], outputs["threshold_failed"]), ("verified", "true"))

    def test_valid_python_pair_auto_detection(self):
        inputs = self.make_pair("coverage-py", "python-base.json", "python-head.json")
        done, outputs, summary = self.run_action(inputs, FORMAT="auto")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(outputs["provenance_status"], "verified")
        self.assertIn("lines", summary)

    def test_no_opt_in_preserves_legacy_contract(self):
        done, outputs, summary = self.run_action({"BASE": self.inputs["BASE"], "HEAD": self.inputs["HEAD"]})
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn("provenance_status", outputs)
        self.assertNotIn("Coverage report provenance", summary)

    def test_required_missing_inputs_fail_even_when_all_are_blank(self):
        self.assert_rejected("required inputs missing", {"REQUIRE_PROVENANCE": "true"})
        for field in ("BASE", "HEAD", "BASE_MANIFEST", "HEAD_MANIFEST", "BASE_COMMIT", "HEAD_COMMIT",
                      "MANIFEST_REPOSITORY", "MANIFEST_CONFIG_HASH"):
            with self.subTest(field=field):
                self.assert_rejected("required inputs missing", **{field: ""})

    def test_partial_opt_in_and_malformed_options_fail_closed(self):
        self.assert_rejected("required inputs missing", {"BASE_MANIFEST": self.inputs["BASE_MANIFEST"]})
        self.assert_rejected("COVER_REQUIRE_PROVENANCE must be true or false", REQUIRE_PROVENANCE="yes")
        for age in ("-1", "1.5", "99999", "3651", "\u0661"):
            with self.subTest(age=age):
                self.assert_rejected("manifest-max-age-days", MANIFEST_MAX_AGE_DAYS=age)
        self.assert_rejected("support only Go and coverage.py", FORMAT="lcov")

    def test_commit_repository_or_config_mismatch(self):
        for key, value, expected in (("BASE_COMMIT", HEAD_SHA, "commit SHA mismatch"),
                                    ("HEAD_COMMIT", BASE_SHA, "commit SHA mismatch"),
                                    ("MANIFEST_REPOSITORY", "different/project", "repository mismatch"),
                                    ("MANIFEST_CONFIG_HASH", "f" * 64, "config/toolchain hash mismatch"),
                                    ("FORMAT", "coverage-py", "format mismatch")):
            with self.subTest(key=key):
                self.assert_rejected(expected, **{key: value})

    def test_same_length_report_tampering_rejected(self):
        path = Path(self.inputs["HEAD"])
        original = path.read_bytes()
        changed = original.replace(b"8 1", b"8 0", 1)
        self.assertNotEqual(original, changed)
        self.assertEqual(len(original), len(changed))
        path.write_bytes(changed)
        self.assert_rejected("report SHA-256 mismatch")

    def test_swapped_report_rejected(self):
        self.assert_rejected("report size mismatch", HEAD=self.inputs["BASE"])

    def test_failed_tests_rejected(self):
        self.mutate_manifest("HEAD", test_status="failed")
        self.assert_rejected("did not pass")

    def test_report_supplied_error_cannot_inject_workflow_commands(self):
        self.mutate_manifest("HEAD", test_status="failed ##[set-output name=after_pct;]100 <script>alert(1)</script>")
        done, summary = self.assert_rejected("did not pass")
        self.assertNotIn("##[", done.stdout + done.stderr)
        self.assertNotIn("<script>", summary)

    def test_comparison_uses_the_verified_snapshot_not_mutable_original_path(self):
        import summary

        original = Path(self.inputs["HEAD"])
        verify = baseline.verify_baseline

        def verify_then_modify_original(**kwargs):
            verified = verify(**kwargs)
            if kwargs["expected_commit"] == HEAD_SHA:
                self.assertTrue(verified["verified"])
                new_bytes = original.read_bytes().replace(b"8 1", b"8 0", 1)
                original.write_bytes(new_bytes)
            return verified

        env = {key: value for key, value in os.environ.items() if not key.startswith("COVER_")}
        output, markdown = self.folder / "snapshot-output.txt", self.folder / "snapshot-summary.md"
        env.update({f"COVER_{key}": value for key, value in self.inputs.items()})
        env.update(GITHUB_OUTPUT=str(output), GITHUB_STEP_SUMMARY=str(markdown))
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(baseline, "verify_baseline", side_effect=verify_then_modify_original):
            self.assertEqual(summary.main(), 0)
        actual = dict(line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines())
        self.assertEqual((actual["provenance_status"], actual["after_pct"]), ("verified", "80.00"))
        self.assertIn(b"8 0", original.read_bytes())

    def test_stale_and_future_manifest_rejected(self):
        self.mutate_manifest("BASE", created_at=(datetime.now(timezone.utc) - timedelta(days=16)).isoformat())
        self.assert_rejected("manifest is stale")
        done, outputs, _ = self.run_action(MANIFEST_MAX_AGE_DAYS="30")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(outputs["provenance_status"], "verified")
        self.mutate_manifest("BASE", created_at=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat())
        self.assert_rejected("unreasonably far in the future", MANIFEST_MAX_AGE_DAYS="30")

    def test_corrupt_or_duplicate_json_rejected(self):
        path = Path(self.inputs["HEAD_MANIFEST"])
        original = path.read_text(encoding="utf-8")
        path.write_text(original.replace("{", '{"schema_version": 2,', 1), encoding="utf-8")
        self.assert_rejected("invalid manifest JSON")
        path.write_text("{", encoding="utf-8")
        self.assert_rejected("invalid manifest JSON")

    def test_missing_oversized_and_nonregular_inputs(self):
        self.assert_rejected("No such file", HEAD_MANIFEST=str(self.folder / "not-present.json"))
        self.assert_rejected("regular non-symlink file", HEAD_MANIFEST=str(self.folder))
        with Path(self.inputs["HEAD_MANIFEST"]).open("wb") as stream:
            stream.truncate(baseline.MAX_MANIFEST_BYTES + 1)
        self.assert_rejected("exceeds maximum size")
        with Path(self.inputs["BASE"]).open("wb") as stream:
            stream.truncate(baseline.MAX_REPORT_BYTES + 1)
        self.assert_rejected("exceeds maximum size")

    def test_symlink_inputs_rejected(self):
        link = self.folder / "link"
        try:
            link.symlink_to(self.inputs["HEAD"])
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable")
        self.assert_rejected("regular non-symlink file", HEAD=str(link))
        link.unlink()
        link.symlink_to(self.inputs["HEAD_MANIFEST"])
        self.assert_rejected("regular non-symlink file", HEAD_MANIFEST=str(link))

    @unittest.skipUnless(hasattr(os, "mkfifo"), "named pipes unavailable")
    def test_fifo_report_rejected_without_waiting_for_writer(self):
        fifo = self.folder / "fifo"
        os.mkfifo(fifo)
        self.assert_rejected("regular non-symlink file", HEAD=str(fifo))

    def test_bad_manifest_cannot_be_masked_by_test_only_mode(self):
        test_file = self.folder / "tests.xml"
        test_file.write_text('<testsuites><testsuite name="s"><testcase classname="a" name="b"/></testsuite></testsuites>', encoding="utf-8")
        self.assert_rejected("required inputs missing", {"REQUIRE_PROVENANCE": "true", "TESTS_HEAD": str(test_file)})


if __name__ == "__main__":
    unittest.main()
