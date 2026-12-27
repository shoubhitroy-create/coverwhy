"""Actual local workflow smoke on source or neutral installed preview wheel."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZIP_DEFLATED, ZipFile

import coverwhy_platform
from coverwhy_preview_resources import example_path

ROOT = Path(__file__).resolve().parent
MODULE_ROOT = Path(coverwhy_platform.__file__).resolve().parent
INSTALLED = ROOT != MODULE_ROOT
CANARY = "PRIVATE_FOURTH_WORKFLOW_CANARY_5841"
ROUTES = {
    "report-archive": "coverwhy_report_archive",
    "run-snapshot": "coverwhy_run_snapshot",
    "run-pack": "coverwhy_run_pack",
    "changed-source-pack": "coverwhy_changed_source_pack",
}
JUNIT_BEFORE = b'<testsuite name="suite" tests="1" failures="0" skipped="0"><testcase classname="C" name="x"/></testsuite>'
JUNIT_AFTER = b'<testsuite name="suite" tests="1" failures="0" skipped="1"><testcase classname="C" name="x"><skipped/></testcase></testsuite>'


class FourthWavePlatform(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cw-fourth-workflow-smoke-")
        self.addCleanup(temp.cleanup)
        self.neutral = Path(temp.name).resolve()
        self.cwd = self.neutral if INSTALLED else ROOT

    def command(self, module: str, args: list[str]) -> list[str]:
        if INSTALLED and module == "coverwhy_platform":
            launcher = Path(sys.executable).parent / ("coverwhy-platform.exe" if os.name == "nt" else "coverwhy-platform")
            return [str(launcher), *args]
        return [sys.executable, *(["-I"] if INSTALLED else []), "-B", "-m", module, *args]

    def call(self, module: str, args: list[str]):
        return subprocess.run(self.command(module, args), cwd=self.cwd, capture_output=True,
                              text=True, check=False, timeout=45)

    def route(self, family: str, args: list[str], expected: int = 0):
        result = self.call("coverwhy_platform", [family, *args])
        self.assertEqual(result.returncode, expected, result.stderr + result.stdout)
        self.assertNotIn("Traceback", result.stderr)
        return result

    def paired(self, family: str, args: list[str], *, expected: int = 0, private: bool = False):
        direct = self.call(ROUTES[family], args)
        routed = self.route(family, args, expected=expected)
        self.assertEqual((direct.returncode, direct.stdout, direct.stderr),
                         (routed.returncode, routed.stdout, routed.stderr))
        if not private:
            self.assertNotIn(CANARY, routed.stdout + routed.stderr)
        return routed

    def report_roots(self):
        before = self.neutral / (CANARY + "-before")
        after = self.neutral / (CANARY + "-after")
        before.mkdir()
        after.mkdir()
        for dest, sample, junit in ((before, "base.out", JUNIT_BEFORE), (after, "head.out", JUNIT_AFTER)):
            data = example_path(sample).read_bytes()
            self.assertEqual(data, (ROOT / "examples" / sample).read_bytes())
            (dest / "coverage.out").write_bytes(data)
            (dest / "results.junit.xml").write_bytes(junit)
        return before, after

    def test_saved_zip_no_extraction_and_exact_member_observations(self):
        before, _ = self.report_roots()
        archive = self.neutral / (CANARY + ".zip")
        with ZipFile(archive, "w", compression=ZIP_DEFLATED) as z:
            for name in ("coverage.out", "results.junit.xml"):
                z.writestr(f"reports/{CANARY}-{name}", (before / name).read_bytes())
        original = archive.read_bytes()
        names = set(self.neutral.iterdir())
        result = json.loads(self.paired("report-archive", ["inspect", str(archive), "--json"]).stdout)
        self.assertEqual(result["summary"]["current"], 2)
        self.assertFalse(result["combined_or_paired"])
        self.assertFalse(result["scope_confirmed_by_user"])
        self.assertEqual([r["format"] for r in result["members"]], ["go", "junit"])
        self.assertEqual(result["members"][0]["metrics"]["covered"], 8)
        self.assertEqual(result["members"][1]["metrics"]["outcomes"]["passed"], 1)
        self.assertEqual(archive.read_bytes(), original)
        self.assertEqual(set(self.neutral.iterdir()), names)

    @staticmethod
    def supports_snapshot():
        return (os.name == "posix" and hasattr(os, "O_NOFOLLOW") and hasattr(os, "O_DIRECTORY")
                and os.mkdir in os.supports_dir_fd and os.open in os.supports_dir_fd
                and os.scandir in os.supports_fd)

    def test_snapshot_explicit_plan_create_verify_then_separate_report_pairs(self):
        before, after = self.report_roots()
        originals = {name: (before / name).read_bytes() for name in ("coverage.out", "results.junit.xml")}
        dest = self.neutral / "baseline-copy"
        args = [str(before), str(dest), "--report", "coverage.out", "--report", "results.junit.xml", "--json"]
        if self.supports_snapshot():
            plan = json.loads(self.paired("run-snapshot", ["plan", *args]).stdout)
            self.assertEqual(plan["report_count"], 2)
            self.assertFalse(dest.exists())
            token = plan["confirmation"]
            self.assertRegex(token, r"^[a-f0-9]{64}$")
            # Wrong confirmation must fail before creating any destination.
            wrong = "0" * 64 if token != "0" * 64 else "1" * 64
            self.paired("run-snapshot", ["create", *args, "--confirm", wrong], expected=2)
            self.assertFalse(dest.exists())
            # Only the explicit routed create of the disposable fixture.
            created = self.route("run-snapshot", ["create", *args, "--confirm", token])
            self.assertEqual(json.loads(created.stdout)["status"], "preserved")
            self.assertNotIn(CANARY, created.stdout + created.stderr)
            verification = json.loads(self.paired("run-snapshot", ["verify", str(dest), "--json"]).stdout)
            self.assertEqual(verification["status"], "verified")
            self.assertEqual(verification["run_completeness"], "unverified")
            for name, data in originals.items():
                self.assertEqual((dest / "reports" / name).read_bytes(), data)
            # Simulate the user's next trusted run overwriting the original
            # selected fixture, while the explicitly preserved baseline stays exact.
            (before / "coverage.out").write_bytes((after / "coverage.out").read_bytes())
            self.assertEqual(json.loads(self.paired("run-snapshot", ["verify", str(dest), "--json"]).stdout)["status"], "verified")
            self.assertEqual((dest / "reports" / "coverage.out").read_bytes(), originals["coverage.out"])
            baseline = dest / "reports"
        else:
            refused = self.paired("run-snapshot", ["plan", *args], expected=2)
            self.assertIn("requires POSIX anchored directory operations", refused.stderr)
            self.assertFalse(dest.exists())
            baseline = before
        selections = ["--only", "coverage.out", "--only", "results.junit.xml"]
        args = [str(baseline), str(after), *selections, "--json"]
        default_plan = json.loads(self.paired("run-pack", ["plan", *args]).stdout)
        self.assertEqual(default_plan["ready_pairs"], 2)
        self.assertIsNone(default_plan["plan_digest"])
        private_plan = json.loads(self.paired("run-pack", ["plan", *args, "--local-view"], private=True).stdout)
        confirm = private_plan["plan_digest"]
        self.assertRegex(confirm, r"^[a-f0-9]{64}$")
        # Explicit confirmed comparison remains separate per logical path.
        compared = json.loads(self.paired("run-pack", ["compare", *args, "--confirm-plan", confirm, "--confirm-scope"]).stdout)
        self.assertEqual(compared["counts"]["compared_report_pairs"], 2)
        self.assertTrue(compared["exact_recognized_bytes_revalidated"])
        self.assertIsNone(compared["plan_digest"])
        self.assertTrue(compared["advisory_only"])

    def test_changed_source_review_confirmed_private_plan_and_no_execution(self):
        before = self.neutral / (CANARY + "-source-before")
        after = self.neutral / (CANARY + "-source-after")
        before.mkdir()
        after.mkdir()
        selected = CANARY + ".py"
        first = b"def fixture(x):\n    return x\n"
        second = b"def fixture(x, y):\n    return x\n"
        (before / selected).write_bytes(first)
        (after / selected).write_bytes(second)
        args = [str(before), str(after), "--file", selected, "--json"]
        plan = json.loads(self.paired("changed-source-pack", ["plan", *args]).stdout)
        self.assertEqual(plan["counts"]["paired_readable_files"], 1)
        self.assertIsNone(plan["local_plan_sha256"])
        local = json.loads(self.paired("changed-source-pack", ["plan", *args, "--local-view"]).stdout)
        token = local["local_plan_sha256"]
        self.assertRegex(token, r"^[a-f0-9]{64}$")
        result = json.loads(self.paired("changed-source-pack", ["run", *args, "--confirm-plan", token, "--confirm-scope"]).stdout)
        self.assertTrue(result["advisory_only"])
        self.assertTrue(result["scope_confirmed_by_caller"])
        self.assertEqual(result["counts"]["reviewed_pairs"], 1)
        self.assertGreater(result["counts"]["checks_observed_changes"], 0)
        self.assertIsNone(result["local_plan_sha256"])
        self.assertEqual((before / selected).read_bytes(), first)
        self.assertEqual((after / selected).read_bytes(), second)

    def test_new_navigation_entries_and_private_bad_arguments(self):
        catalog = coverwhy_platform.catalog()
        commands = {row["command"] for row in catalog["workflows"]}
        self.assertFalse(catalog["published_release_claim"])
        self.assertNotIn("guide", commands)
        self.assertTrue(set(ROUTES) <= commands)
        guide = json.loads(self.route("guide", ["list", "--json"]).stdout)
        self.assertEqual(len(guide["routes"]), 16)
        for family, action in (("report-archive", "inspect"), ("run-snapshot", "plan"),
                               ("run-pack", "plan"), ("changed-source-pack", "plan")):
            with self.subTest(family=family):
                q = json.loads(self.route("guide", ["show", family, action, "--sample-paths", "--json"]).stdout)
                self.assertEqual(q["command_template_argv"][:3], ["coverwhy-platform",family,action])
                self.assertEqual(q["sample"]["status"], "no_bundled_sample")
                self.assertIsNone(q["sample"]["local_argv"])
                self.assertNotIn(str(MODULE_ROOT), json.dumps(q))
                bad = self.paired(family, [CANARY], expected=2)
                self.assertNotIn(CANARY, bad.stdout + bad.stderr)

    def test_actual_utility_help_closed_pipe(self):
        for family in ROUTES:
            with self.subTest(family=family):
                with subprocess.Popen(self.command("coverwhy_platform", [family, "--help"]),
                                      cwd=self.cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
                    assert proc.stdout is not None
                    proc.stdout.close()
                    proc.stdout = None
                    _, err = proc.communicate(timeout=35)
                self.assertEqual(proc.returncode, 0, err)
                self.assertEqual(err, b"")


if __name__ == "__main__":
    unittest.main()
