"""Trust bindings of coverwhy-check, against real temporary Git repositories.

Each attack is first run the ordinary way and must PASS the gate (the gap), then
with values a CI job takes from trusted metadata and must not pass.
Requires the trust-binding options to be wired into coverwhy_policy.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import coverwhy_policy_lock

HERE = Path(__file__).resolve().parent
_RUN = "import sys; sys.path.insert(0, sys.argv.pop(1)); import coverwhy_policy; sys.exit(coverwhy_policy.main())"
POLICY = {
    "schema_version": 1,
    "flags": {"unit": {"format": "lcov", "reports": ["unit.info"]}},
    "project": {"min": "80"},
    "patch": {"min": "80"},
}


def policy(**changes):
    return {**POLICY, **changes}


def lcov(**files):
    """lcov(app=[1, 0]) records app.py line 1 hit and line 2 missed."""
    return "".join(f"SF:{name}.py\n" + "".join(f"DA:{n},{hit}\n" for n, hit in enumerate(hits, 1))
                   + "end_of_record\n" for name, hits in files.items())


@unittest.skipUnless(shutil.which("git"), "git is required")
class TrustBindingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.top = Path(temporary.name).resolve() / "repo"
        self.top.mkdir()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        self.git("init", "-q", "-b", "main")
        for key, value in (("user.name", "t"), ("user.email", "t@example.invalid"), ("core.autocrlf", "false")):
            self.git("config", key, value)
        self.write("coverwhy.json", json.dumps(POLICY))
        self.write(".gitignore", "*.info\n*.snapshot\n")
        self.write("app.py", "a = 1\nb = 2\n")
        self.base = self.commit("base")

    # -- helpers
    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.top, env=self.env, check=True,
                              capture_output=True, text=True).stdout.strip()

    def write(self, name, text):
        path = self.top / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())
        return path

    def commit(self, message):
        self.git("add", "-A", "-f")
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD")

    def change(self, files):
        """A pull request: commit files on a branch without ignored reports."""
        self.git("checkout", "-q", "-b", "pr")
        for name, text in files.items():
            self.write(name, text)
            self.git("add", "-f", "--", name)
        self.git("commit", "-q", "-m", "change")
        return self.git("rev-parse", "HEAD")

    def check(self, *args, env=None):
        done = subprocess.run([sys.executable, "-c", _RUN, str(HERE), "--json", *args], cwd=self.top,
                              env={**self.env, **(env or {})}, capture_output=True, text=True, timeout=120)
        report = json.loads(done.stdout) if done.stdout.startswith("{") else None
        return done.returncode, report, done.stderr

    def trusted(self, head, *extra):
        return self.check("--git-base", self.base, "--policy-commit", self.base,
                          "--expect-tested-commit", head, *extra)

    def assert_gap_then_blocked(self, head, code, needle, plain=(), locked=None):
        before, report, error = self.check("--git-base", self.base, *plain)
        self.assertEqual((before, report and report["verdict"]), (0, "pass"), (report, error))
        after, report, error = locked() if locked else self.trusted(head)
        self.assertEqual(after, code, (report, error))
        if code == 2:
            self.assertIsNone(report)
            self.assertIn(needle, error)
        else:
            self.assertNotEqual(report["verdict"], "pass")
            self.assertIn(needle, json.dumps(report))
        return report

    # -- authentic outcomes
    def test_honest_change_passes_and_records_bindings(self):
        head = self.change({"app.py": "a = 1\nb = 2\nc = 3\n"})
        self.write("unit.info", lcov(app=[1, 1, 1]))
        code, report, error = self.trusted(head)
        self.assertEqual((code, report["verdict"], report["commit"]), (0, "pass", head), error)
        self.assertEqual(report["trust"]["policy_commit"], self.base)
        self.assertEqual(report["trust"]["tested_commit"], head)
        self.assertNotIn("trust", self.check("--git-base", self.base)[1])

    def test_real_regression_still_fails_and_missing_report_is_inconclusive(self):
        head = self.change({"app.py": "a = 1\nb = 2\nc = 3\n"})
        self.write("unit.info", lcov(app=[1, 1, 0]))
        code, report, _ = self.trusted(head)
        self.assertEqual((code, report["verdict"]), (1, "fail"))
        self.assertEqual(self.trusted(head, "--advisory")[0], 0)  # advisory keeps its old meaning
        (self.top / "unit.info").unlink()
        code, report, _ = self.trusted(head)
        self.assertEqual((code, report["verdict"]), (1, "inconclusive"))

    # -- candidate edits the policy
    def relaxed(self, new_policy, needle, report_text=None, files=None, base_policy=None):
        if base_policy:
            self.write("coverwhy.json", json.dumps(base_policy))
            self.base = self.commit("base policy")
        head = self.change({"coverwhy.json": json.dumps(new_policy), **(files or {})})
        self.write("unit.info", report_text or lcov(app=[1, 0]))
        report = self.assert_gap_then_blocked(head, 1, needle)
        self.assertEqual(report["trust"]["policy_commit"], self.base)

    def test_lowered_threshold(self):
        self.relaxed(policy(project={"min": "10"}), '"status": "fail"')

    def test_removed_flag(self):
        two = policy(flags={**POLICY["flags"], "it": {"format": "lcov", "reports": ["it.info"]}})
        self.relaxed(POLICY, "expected report is missing: it.info", lcov(app=[1, 1]), base_policy=two)

    def test_reduced_report_inventory(self):
        def inventory(count):
            return policy(flags={"unit": {"format": "lcov", "reports": ["unit*.info"], "expected_reports": count}})
        self.relaxed(inventory(1), "expected 2 reports, found 1", lcov(app=[1, 1]), base_policy=inventory(2))

    def test_added_ignore_rule(self):
        self.relaxed(policy(ignore=["bad.py"]), '"status": "fail"', lcov(app=[1, 1], bad=[0, 0, 0]),
                     files={"bad.py": "x = 1\ny = 2\nz = 3\n"})

    def test_changed_path_mapping(self):
        self.write("bad.py", "x = 1\ny = 2\nz = 3\n")
        base = policy(ignore=["generated/**"])
        self.relaxed(policy(ignore=["generated/**"], path_fixes=[{"from": "bad.py", "to": "generated/bad.py"}]),
                     '"status": "fail"', lcov(app=[1, 1], bad=[0, 0, 0]),
                     base_policy=base)

    def test_policy_digest_lock(self):
        digest = coverwhy_policy_lock.policy_sha256((self.top / "coverwhy.json").read_bytes())
        head = self.change({"coverwhy.json": json.dumps(policy(project={"min": "10"}))})
        self.write("unit.info", lcov(app=[1, 0]))
        for extra in ((), ("--advisory",)):
            self.assert_gap_then_blocked(head, 2, "differs from --expect-policy-sha256", locked=lambda extra=extra: self.check(
                "--git-base", self.base, "--expect-policy-sha256", digest, *extra))

    def test_digest_ignores_crlf_only(self):
        text = json.dumps(POLICY, indent=2) + "\n"
        digest = coverwhy_policy_lock.policy_sha256(text.encode())
        self.write("coverwhy.json", text.replace("\n", "\r\n"))
        self.write("unit.info", lcov(app=[1, 1]))
        self.write("empty.diff", "")
        code, report, error = self.check("--diff", "empty.diff", "--expect-policy-sha256", digest)
        self.assertEqual((code, report["trust"]["policy_sha256"]), (0, digest), error)

    def test_policy_in_subdirectory_and_deleted_from_checkout(self):
        self.write("ci/coverwhy.json", json.dumps(policy(source_root="..", flags={
            "unit": {"format": "lcov", "reports": ["unit.info"]}})))
        self.base = self.commit("nested")
        self.git("rm", "-q", "ci/coverwhy.json")
        head = self.commit("delete policy")
        self.write("ci/unit.info", lcov(app=[1, 0]))
        code, report, error = self.trusted(head, "--config", "ci/coverwhy.json", "--root", ".")
        self.assertEqual((code, report["verdict"] if report else error), (1, "fail"), error)

    @unittest.skipIf(os.name == "nt", "symlinks need privilege on Windows")
    def test_symlink_policy_at_trusted_commit_and_linked_directory(self):
        self.write("real.json", json.dumps(POLICY))
        os.symlink("real.json", self.top / "linked.json")
        head = self.commit("link")
        self.write("unit.info", lcov(app=[1, 1]))
        code, _, error = self.check("--config", "linked.json", "--policy-commit", head)
        self.assertEqual(code, 2)
        self.assertIn("not a regular file", error)
        self.write("real/coverwhy.json", json.dumps(POLICY))
        os.symlink("real", self.top / "ci")
        head = self.commit("linked directory")
        code, _, error = self.check("--config", "ci/coverwhy.json", "--policy-commit", head)
        self.assertEqual(code, 2)
        self.assertIn("through a link", error)

    # -- replay, staleness, wrong commit
    def test_real_nested_trusted_policy_keeps_exact_path_digest(self):
        strict = policy(project={"min": "90"}, patch={"min": "0"})
        lax = policy(project={"min": "0"}, patch={"min": "0"})
        ci = self.write("ci/coverwhy.json", json.dumps(strict))
        root = self.write("coverwhy.json", json.dumps(lax))
        self.base = self.commit("two trusted policies")
        strict_digest = coverwhy_policy_lock.policy_sha256(ci.read_bytes())
        lax_digest = coverwhy_policy_lock.policy_sha256(root.read_bytes())
        self.write("ci/unit.info", lcov(app=[1, 1]))
        argv = ("--config", "ci/coverwhy.json", "--root", ".")
        code, report, error = self.trusted(self.base, *argv, "--expect-policy-sha256", strict_digest)
        self.assertEqual((code, report["verdict"], report["trust"]["policy_sha256"]), (0, "pass", strict_digest), error)
        self.write("ci/unit.info", lcov(app=[1, 0]))
        code, report, error = self.trusted(self.base, *argv)
        self.assertEqual((code, report["verdict"], report["trust"]["policy_sha256"]), (1, "fail", strict_digest), error)
        code, report, error = self.trusted(self.base, *argv, "--expect-policy-sha256", lax_digest)
        self.assertEqual((code, report), (2, None), (report, error))
        self.assertIn("differs from --expect-policy-sha256", error)

    @unittest.skipIf(os.name == "nt", "symlinks need privilege on Windows")
    def test_linked_worktree_root_is_refused_in_trust_mode(self):
        alias = self.top.parent / "alias"
        os.symlink(self.top, alias, target_is_directory=True)
        self.write("unit.info", lcov(app=[1, 1]))
        code, report, error = self.trusted(self.base, "--config", str(alias / "coverwhy.json"))
        self.assertEqual((code, report), (2, None), (report, error))
        self.assertIn("through a link", error)

    @unittest.skipIf(os.name == "nt", "symlinks need privilege on Windows")
    def test_linked_policy_directory_cannot_alias_the_worktree_root(self):
        # A trusted fixed config argument must never select a different policy
        # path at the same commit merely because the candidate made ci -> .
        strict = policy(project={"min": "90"}, patch={"min": "0"})
        lax = policy(project={"min": "0"}, patch={"min": "0"})
        self.write("ci/coverwhy.json", json.dumps(strict))
        self.write("coverwhy.json", json.dumps(lax))
        self.base = self.commit("trusted policy paths")
        self.git("rm", "-r", "ci")
        os.symlink(".", self.top / "ci", target_is_directory=True)
        head = self.commit("replace nested config path with root alias")
        self.write("unit.info", lcov(app=[1, 0]))
        for extra in ((), ("--advisory",)):
            with self.subTest(extra=extra):
                code, report, error = self.trusted(head, "--config", "ci/coverwhy.json", "--root", ".", *extra)
                self.assertEqual((code, report), (2, None), (report, error))
                self.assertIn("through a link", error)

    @unittest.skipIf(os.name == "nt", "symlinks need privilege on Windows")
    def test_linked_policy_directory_cannot_select_another_checkout(self):
        strict = policy(project={"min": "90"}, patch={"min": "0"})
        lax = policy(project={"min": "0"}, patch={"min": "0"})
        self.write("ci/coverwhy.json", json.dumps(strict))
        self.write("coverwhy.json", json.dumps(lax))
        self.base = self.commit("trusted policy paths")
        other = self.top.parent / "other"
        self.git("rm", "-r", "ci")
        os.symlink(other, self.top / "ci", target_is_directory=True)
        head = self.commit("candidate chooses an alternate checkout")
        subprocess.run(["git", "clone", "-q", str(self.top), str(other)], env=self.env, check=True)
        (other / "unit.info").write_text(lcov(app=[1, 0]), encoding="utf-8")
        code, report, error = self.trusted(head, "--config", "ci/coverwhy.json")
        self.assertEqual((code, report), (2, None), (report, error))
        self.assertIn("through a link", error)

    def test_report_committed_by_the_change(self):
        head = self.change({"app.py": "a = 1\nb = 2\nc = 3\n", "unit.info": lcov(app=[1, 1, 1])})
        self.assert_gap_then_blocked(head, 2, "input is committed in the change")

    @unittest.skipIf(os.name == "nt", "symlinks need privilege on Windows")
    def test_report_linked_to_a_committed_fixture(self):
        self.git("checkout", "-q", "-b", "pr")
        self.write("fixtures/old.info", lcov(app=[1, 1]))
        os.symlink("fixtures/old.info", self.top / "unit.info")
        head = self.commit("linked report")
        self.assert_gap_then_blocked(head, 2, "input is committed in the change")

    def test_hardlinked_committed_report_is_refused(self):
        head = self.change({"app.py": "a = 1\nb = 2\nc = 3\n",
                            "fixtures/old.info": lcov(app=[1, 1, 1])})
        try:
            os.link(self.top / "fixtures/old.info", self.top / "unit.info")
        except OSError as error:
            self.skipTest(f"hardlinks unavailable: {error}")
        self.assert_gap_then_blocked(head, 2, "multiple hardlinks")
        code, report, error = self.trusted(head, "--advisory")
        self.assertEqual((code, report), (2, None))
        self.assertIn("multiple hardlinks", error)
        (self.top / "unit.info").unlink()
        self.write("unit.info", lcov(app=[1, 1, 1]))
        self.assertEqual(self.trusted(head)[0], 0)

    def test_committed_baseline_and_diff_are_refused(self):
        self.write("unit.info", lcov(app=[1, 1]))
        self.write("saved.diff", "")
        self.git("add", "-f", "saved.diff")
        self.git("commit", "-q", "-m", "diff")
        head = self.git("rev-parse", "HEAD")
        code, _, error = self.check("--diff", "saved.diff", "--expect-tested-commit", head)
        self.assertEqual(code, 2)
        self.assertIn("not produced by this run: saved.diff", error)

    def test_unbound_stale_baseline(self):
        self.write("unit.info", lcov(app=[1, 1]))
        self.check("--advisory", "--commit", self.base, "--save-snapshot", "old.snapshot")
        head = self.change({"other.txt": "x\n"})
        self.write("empty.diff", "")
        before, report, _ = self.check("--baseline", "old.snapshot", "--diff", "empty.diff")
        self.assertEqual(before, 0, report)
        code, _, error = self.check("--baseline", "old.snapshot", "--expect-tested-commit", head)
        self.assertEqual(code, 2)
        self.assertIn("--baseline also needs", error)
        code, _, error = self.check("--baseline", "old.snapshot", "--expect-tested-commit", head,
                                    "--expect-baseline-commit", head)
        self.assertEqual(code, 2)
        self.assertIn("not from the expected commit", error)

    def test_merge_commit_is_not_the_branch_head(self):
        head = self.change({"app.py": "a = 1\nb = 2\nc = 3\n"})
        self.git("checkout", "-q", "main")
        self.write("base_only.txt", "moved\n")
        self.base = self.commit("base moved")
        self.git("checkout", "-q", "--detach", "main")
        self.git("merge", "-q", "--no-ff", "-m", "merge", head)
        merge = self.git("rev-parse", "HEAD")
        self.write("unit.info", lcov(app=[1, 1, 1]))
        self.assert_gap_then_blocked(head, 2, "not the --expect-tested-commit", plain=("--commit", merge))
        self.assertEqual(self.trusted(merge)[0], 0)
        code, _, error = self.trusted(merge, "--commit", head)
        self.assertEqual(code, 2)
        self.assertIn("differs from --expect-tested-commit", error)

    def test_dirty_worktree(self):
        head = self.change({"app.py": "a = 1\nb = 2\nc = 3\n"})
        self.write("app.py", "a = 1\nb = 2\n")  # uncovered line removed after checkout
        self.write("unit.info", lcov(app=[1, 1]))
        self.write("empty.diff", "")
        before = self.check("--diff", "empty.diff")
        self.assertEqual(before[0], 0, before)
        code, _, error = self.check("--diff", "empty.diff", "--expect-tested-commit", head)
        self.assertEqual(code, 2)
        self.assertIn("dirty worktree", error)
        self.git("update-index", "--skip-worktree", "app.py")
        code, _, error = self.check("--diff", "empty.diff", "--expect-tested-commit", head)
        self.assertEqual(code, 2)
        self.assertIn("skip-worktree", error)

    # -- hostile environment and configuration
    def test_refs_abbreviations_and_unknown_commits_are_refused(self):
        self.write("unit.info", lcov(app=[1, 1]))
        for value in ("main", self.base[:12], "0" * 40, self.base + "^"):
            for option in ("--policy-commit", "--expect-tested-commit"):
                with self.subTest(value=value, option=option):
                    code, report, _ = self.check(option, value, "--advisory")
                    self.assertEqual((code, report), (2, None))
        self.assertEqual(self.check("--expect-policy-sha256", "")[0], 2)

    def test_git_environment_replace_refs_and_hooks(self):
        head = self.change({"coverwhy.json": json.dumps(policy(project={"min": "10"}))})
        self.write("unit.info", lcov(app=[1, 0]))
        lax = self.git("rev-parse", f"{head}:coverwhy.json")
        self.git("replace", self.git("rev-parse", f"{self.base}:coverwhy.json"), lax)
        marker = self.top.parent / "executed"
        hook = self.top.parent / "hook"
        hook.write_text(f"#!/bin/sh\ntouch '{marker.as_posix()}'\n")
        hook.chmod(0o755)
        self.git("config", "core.fsmonitor", hook.as_posix())
        other = self.top.parent / "other"
        subprocess.run(["git", "init", "-q", str(other)], env=self.env, check=True)
        code, report, error = self.check(
            "--git-base", self.base, "--policy-commit", self.base, "--expect-tested-commit", head,
            env={"GIT_DIR": str(other / ".git"), "GIT_WORK_TREE": str(other),
                 "GIT_CONFIG_PARAMETERS": "'core.hooksPath'='/nonexistent'"})
        self.assertEqual((code, report and report["verdict"]), (1, "fail"), error)
        self.assertFalse(marker.exists())

    def test_configured_filter_driver_is_refused_not_run(self):
        self.git("config", "filter.x.clean", "false")
        code, _, error = self.check("--expect-tested-commit", self.base)
        self.assertEqual(code, 2)
        self.assertIn("filter", error)


if __name__ == "__main__":
    unittest.main()
