"""Offline controls for the opt-in real-world validation harness."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import venv
from pathlib import Path

from scripts import validate_real_world as validation


ROOT = Path(__file__).resolve().parent


class ValidationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_runs_never_replace_existing_workspace(self):
        old = self.root / "work" / "pflag"
        old.mkdir(parents=True)
        marker = old / "notes"
        marker.write_text("keep")
        a, b = (validation.new_run_directory(self.root) for _ in range(2))
        self.assertNotEqual(a, b)
        self.assertEqual(a.parent, self.root.resolve())
        if os.name == "posix":
            self.assertEqual(a.stat().st_mode & 0o077, 0)
        with self.assertRaises(FileExistsError):
            validation.copy_worktree(a, old)
        self.assertEqual(marker.read_text(), "keep")

    def test_optimized_mode_stops_before_creating_workspace(self):
        parent = self.root / "runs"
        run = subprocess.run([sys.executable, "-O", str(ROOT / "scripts/validate_real_world.py"),
                              "--work-root", str(parent)], capture_output=True, text=True)
        self.assertEqual(run.returncode, 2)
        self.assertIn("require assertions", run.stderr)
        self.assertFalse(parent.exists())

    @unittest.skipUnless(os.name == "posix", "validation harness uses POSIX virtual environments")
    def test_cli_ignores_host_pythonpath_override(self):
        env_dir = self.root / "venv"
        venv.EnvBuilder(with_pip=False).create(env_dir)
        python, _, wrapper = validation.coverwhy_command(env_dir)
        site = Path(subprocess.check_output([python, "-I", "-c",
                    "import sysconfig; print(sysconfig.get_path('purelib'))"], text=True).strip())
        (site / "coverwhy.py").write_text("def main(): print('pinned CLI')\n")
        Path(wrapper).write_text("from coverwhy import main\nmain()\n")
        ambient = self.root / "other-checkout"
        ambient.mkdir()
        (ambient / "coverwhy.py").write_text("def main(): print('other CLI --diff')\n")
        env = {**os.environ, "PYTHONPATH": str(ambient)}
        self.assertIn("--diff", validation.run([python, wrapper], env=env).stdout)
        self.assertEqual(validation.run(validation.coverwhy_command(env_dir), env=env).stdout, "pinned CLI\n")

    @unittest.skipUnless(shutil.which("git"), "git required")
    def test_checkout_is_pinned_and_never_reuses_dirty_sources(self):
        source = self.root / "upstream.git"
        source.mkdir()

        def git(*args):
            return subprocess.check_output(["git", "-c", "user.name=Test",
                "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false",
                *args], cwd=source, text=True).strip()

        git("init", "-q")
        file = source / "revision"
        file.write_text("pinned")
        git("add", "revision")
        git("commit", "-qm", "pin")
        pin = git("rev-parse", "HEAD")
        file.write_text("newer")
        git("commit", "-qam", "later")
        url = (self.root / "upstream").as_uri()
        checkout, sha = validation.ensure_repo(self.root, "clone", url, pin)
        self.assertEqual(sha, pin)
        self.assertEqual((checkout / "revision").read_text(), "pinned")
        (checkout / "revision").write_text("uncommitted")
        with self.assertRaisesRegex(ValueError, "refusing to reuse"):
            validation.ensure_repo(self.root, "clone", url, pin)

    def test_rename_must_fail_strict_with_the_expected_file_pair(self):
        old, new = "a.py", "b.py"
        body = dict(before=[1, 2], after=[1, 2], delta_pp=0, scope_changed=True,
                    files=[{"file": old, "scope": "base-only"}, {"file": new, "scope": "head-only"}])

        def check(rc, **change):
            result = subprocess.CompletedProcess([], rc, json.dumps(dict(body, **change)))
            return validation.validate_rename(result, (1, 2), old, new)

        self.assertEqual(check(1), body)
        for rc, change in [(0, {}), (1, {"scope_changed": False}), (1, {"after": [2, 2]}),
                           (1, {"files": [{"file": old, "scope": "both"}]})]:
            with self.subTest(rc=rc, change=change), self.assertRaises(ValueError):
                check(rc, **change)

    def test_action_checks_real_outputs_and_catches_false_green(self):
        outputs = self.root / "outputs"
        summary = self.root / "summary"
        env = {**os.environ, "COVER_BASE": str(ROOT / "examples/base.out"),
               "COVER_HEAD": str(ROOT / "examples/head.out"), "COVER_FORMAT": "go",
               "COVER_STRICT": "true", "COVER_NORMALIZE": "false", "COVER_BY_PACKAGE": "false",
               "COVER_EXCLUDE": "", "COVER_MIN_COVERAGE": "", "COVER_MAX_DROP_PP": "",
               "GITHUB_OUTPUT": str(outputs), "GITHUB_STEP_SUMMARY": str(summary)}
        r = subprocess.run([sys.executable, "-I", str(ROOT / "summary.py")], env=env)
        self.assertEqual(r.returncode, 1)
        def check():
            return validation.validate_action_outputs(outputs, summary, (8, 20), (8, 10), True, "statements")
        self.assertEqual(check()["after_pct"], "80.00")
        orig = outputs.read_text()
        for bad in ("", orig.replace("80.00", "79.99"), orig.replace("changed=true", "changed=false")):
            outputs.write_text(bad)
            with self.assertRaisesRegex(ValueError, "Action outputs"):
                check()
        outputs.write_text(orig)
        good_summary = summary.read_text(encoding="utf-8")
        for bad in ("", good_summary.replace("## CoverWhy · +40.000", "## CoverWhy · -40.000"),
                    good_summary.replace("Head 8/10", "Head 18/1000"),
                    good_summary.replace("Base 8/20 statements (40.00%)", "Base 8/20 lines (99.00%)")):
            summary.write_text(bad, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "summary"):
                check()

    def test_benchmark_compares_cli_and_api_with_generated_counts(self):
        expected = {"before": [2, 4], "after": [3, 4], "delta_pp": 25.0, "scope_changed": False,
                    "files": [{}], "packages": [{}]}
        args = ([2, 4], [3, 4], 1, 1)
        validation.check_benchmark_output(json.dumps(expected), expected, *args)
        with self.assertRaises(ValueError):
            validation.check_benchmark_output("", expected, *args)
        for change in ({"before": [0, 4]}, {"delta_pp": -25.0}, {"scope_changed": True},
                       {"files": []}, {"packages": []}):
            bad = dict(expected, **change)
            for cli, api in ((bad, expected), (expected, bad)):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    validation.check_benchmark_output(json.dumps(cli), api, *args)
