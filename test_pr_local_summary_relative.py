"""Local PR relative-gate review of ordinary native report scope changes."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
GIT = shutil.which("git")


class RelativeDisplaySemantics(unittest.TestCase):
    def test_problem_record_categories_and_unknown_count_do_not_reveal_scope(self):
        from coverwhy_pr_local_summary import _policy_problem_details
        per_flag = "file measured by this flag in the baseline is now missing from its reports"
        all_flags = "file was measured in the baseline and is now missing from every report"
        unknown = "expected report is missing: private-report-name.info"
        report = {"problems": [
            {"flag": "private-unit", "path": "private-file.py", "reason": per_flag},
            {"flag": "private-integration", "path": "private-file.py", "reason": per_flag},
            {"flag": None, "path": "private-file.py", "reason": all_flags},
            {"flag": "private-unit", "path": None, "reason": unknown},
        ]}
        detail = "\n".join(_policy_problem_details(report))
        self.assertIn("Baseline source absent from a flag's current reports: 2 problem records.", detail)
        self.assertIn("Baseline source absent from all current reports: 1 problem record.", detail)
        self.assertIn("Other/unclassified problem records: 1.", detail)
        self.assertIn("not unique files or causes assigned to individual gates", detail)
        for raw in (per_flag, all_flags, unknown, "private-unit", "private-integration", "private-file.py"):
            self.assertNotIn(raw, detail)
        self.assertEqual(_policy_problem_details({"problems": []}), [])
        unknown_only = "\n".join(_policy_problem_details({"problems": [{"reason": unknown}]}))
        self.assertIn("Other/unclassified problem records: 1.", unknown_only)
        self.assertNotIn("Review the current report inventory", unknown_only)

    def test_inconclusive_relative_counts_may_be_unavailable(self):
        from coverwhy_pr_local_summary import _relative_drop_details
        checks = [(1, {"kind": "project", "rule": "max_drop_pp", "status": "inconclusive",
                       "scope": "total", "baseline": None}),
                  (2, {"kind": "project", "rule": "max_drop_pp", "status": "pass",
                       "scope": "other", "baseline": "100.00"})]
        report = {"scopes": {"total": {"covered": None, "measured": None, "unit": None}}}
        detail = "\n".join(_relative_drop_details(report, checks))
        self.assertIn("baseline percentage display unavailable; candidate counts unavailable; comparable drop unproven.", detail)
        self.assertNotIn("Check #2", detail)

    def test_saved_pair_equal_numerator_with_shrinking_denominator(self):
        import coverwhy
        from coverwhy_pr_local_summary import _advisory
        comparison = coverwhy.compare({"live/a.go": (2, 2), "unused/b.go": (0, 2)}, {"live/a.go": (2, 2)})
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/"pair.json"
            path.write_text(json.dumps(comparison), encoding="utf-8")
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            detail = "\n".join(_advisory("coverage", path, digest, "a"*40, "b"*40))
        self.assertIn("Higher saved percentage with no additional covered units: the measured denominator shrank, not evidence of better tests.", detail)
        self.assertIn("Coverage comparison has no independently verified revision pair", detail)

@unittest.skipUnless(GIT and importlib.util.find_spec("coverage"), "requires existing Git and coverage.py")
class NativeRelativePR(unittest.TestCase):
    def test_definite_drop_and_narrower_advisory_pair(self):
        with tempfile.TemporaryDirectory(prefix="cw-native-relative-pr.") as temp:
            root = Path(temp).resolve()
            source = root / "source"
            source.mkdir()
            reports = root / "reports"
            reports.mkdir()
            env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "COVERAGE_"))}
            env.update(PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8", GIT_CONFIG_NOSYSTEM="1",
                       GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0",
                       GIT_AUTHOR_NAME="Controlled fixture", GIT_AUTHOR_EMAIL="fixture@example.invalid",
                       GIT_COMMITTER_NAME="Controlled fixture", GIT_COMMITTER_EMAIL="fixture@example.invalid")

            def git(*args):
                return subprocess.check_output([GIT, "-c", "core.hooksPath=" + os.devnull,
                                                "-c", "commit.gpgsign=false", *args],
                                               cwd=source, env=env, text=True).strip()

            def cli(tag, module, *args, expected=0):
                command = [sys.executable, "-B", "-m", module, *map(str, args)]
                result = subprocess.run(command, cwd=source, env=env, text=True, encoding="utf-8",
                                        capture_output=True, timeout=60)
                (reports / (tag + ".stdout")).write_text(result.stdout, encoding="utf-8")
                (reports / (tag + ".stderr")).write_text(result.stderr, encoding="utf-8")
                (reports / (tag + ".exit")).write_text(str(result.returncode) + "\n", encoding="utf-8")
                self.assertEqual(result.returncode, expected, (tag, result.stdout[-1000:], result.stderr))
                return result.stdout

            def sha(path):
                return hashlib.sha256(path.read_bytes()).hexdigest()

            def put(name, text):
                path = reports / name
                path.write_text(text, encoding="utf-8")
                return path

            git("init", "-q")
            parts = source / "parts"
            parts.mkdir()
            (parts / "__init__.py").write_text("FIXTURE = True\n", encoding="utf-8")
            kept = parts / "kept.py"
            kept.write_text("def price(n):\n    return n + 1\n", encoding="utf-8")
            (parts / "spare.py").write_text(
                "def quote(n):\n    if n > 0:\n        return 7\n    return 2\n", encoding="utf-8")
            runner = source / "run_tests.py"
            runner.write_text("from parts import kept, spare\nassert kept.price(1) == 2\n"
                              "assert spare.quote(1) == 7\n", encoding="utf-8")
            cfg = source / "coverwhy.json"
            cfg.write_text(json.dumps({"schema_version": 1,
                "flags": {"unit": {"format": "coverage-py", "reports": ["coverage.json"], "expected_reports": 1}},
                "project": {"max_drop_pp": "0"}, "ignore": ["run_tests.py"]}, sort_keys=True), encoding="utf-8")
            (source / ".gitignore").write_text("coverage.json\n.coverage*\n__pycache__/\n", encoding="utf-8")
            git("add", "--all")
            git("commit", "-qm", "baseline native coverage")
            base = git("rev-parse", "HEAD")
            cfg_sha = sha(cfg)

            def export(label, *extra):
                cli(label + "-coverage-export", "coverage", "json", *extra, "-o", "coverage.json")
                target = reports / (label + "-coverage.json")
                shutil.copyfile(source / "coverage.json", target)
                return target

            cli("base-native", "coverage", "run", "--source=parts", "run_tests.py")
            old = export("base")
            snapshot = reports / "base.snapshot.json"
            cli("baseline-snapshot", "coverwhy_policy", "--json", "--advisory",
                "--expect-tested-commit", base, "--expect-policy-sha256", cfg_sha,
                "--save-snapshot", snapshot)
            kept.write_text("def price(n):\n    return n + 2\n", encoding="utf-8")
            runner.write_text("from parts import kept, spare\nassert kept.price(1) == 3\n",
                              encoding="utf-8")
            git("add", "-u")
            git("commit", "-qm", "changed quote calculation and native test selection")
            head = git("rev-parse", "HEAD")
            cli("head-native", "coverage", "run", "--source=parts", "run_tests.py")
            displays = {}
            # Re-export the actual candidate native data with a deliberately
            # narrower report scope, as can happen when CI report collection changes.
            for label, opts in (("full", ()), ("narrow", ("--omit=parts/spare.py",))):
                candidate = export(label, *opts)
                native = json.loads(candidate.read_text())["files"]
                expected_counts = (4, 7) if label == "full" else (3, 3)
                counts = (sum(len(row["executed_lines"]) for row in native.values()),
                          sum(len(set(row["executed_lines"]) | set(row["missing_lines"]))
                              for row in native.values()))
                self.assertEqual(counts, expected_counts)
                strict = cli(label + "-policy", "coverwhy_policy", "--json", "--policy-commit", base,
                             "--expect-tested-commit", head, "--expect-policy-sha256", cfg_sha,
                             "--baseline", snapshot, "--expect-baseline-commit", base,
                             "--git-base", base, expected=1)
                policy = put(label + "-policy.json", strict)
                policy_doc = json.loads(strict)
                self.assertEqual(len(policy_doc["checks"]), 1)
                item = policy_doc["checks"][0]
                self.assertEqual(item["rule"], "max_drop_pp")
                self.assertEqual(item["baseline"], "85.71")
                self.assertEqual(item["status"], "fail" if label == "full" else "inconclusive")
                if label == "full":
                    self.assertEqual(policy_doc["problems"], [])
                else:
                    self.assertEqual({p["reason"] for p in policy_doc["problems"]}, {
                        "file measured by this flag in the baseline is now missing from its reports",
                        "file was measured in the baseline and is now missing from every report",
                    })
                    self.assertEqual(len(policy_doc["problems"]), 2)
                self.assertEqual((policy_doc["scopes"]["total"]["covered"],
                                  policy_doc["scopes"]["total"]["measured"]), expected_counts)

                pair = put(label + "-comparison.json", cli(label + "-pair", "coverwhy",
                           old, candidate, "--format", "coverage-py", "--json"))
                pair_doc = json.loads(pair.read_text())
                self.assertEqual(pair_doc["before"], [6, 7])
                self.assertEqual(pair_doc["after"], list(expected_counts))
                summary = cli(label + "-summary", "coverwhy_pr_local_summary", "--base", base,
                              "--head", head, "--native-exit", 0, "--policy-exit", 1,
                              "--policy-report", policy, "--policy-sha256", sha(policy),
                              "--coverage", pair, "--coverage-sha256", sha(pair), expected=1)
                displays[label] = summary

            saved = os.environ.get("CW_PR_RELATIVE_RECEIPTS")
            if saved:
                target = Path(saved)
                target.mkdir(parents=True, exist_ok=True)
                shutil.copytree(reports, target/"reports", dirs_exist_ok=True)
                shutil.copytree(source, target/"source", dirs_exist_ok=True,
                                ignore=shutil.ignore_patterns(".git"))
                subprocess.run([GIT, "bundle", "create", str(target/"source.bundle"), "--all"],
                               cwd=source, env=env, check=True, capture_output=True)
                (target/"revisions.json").write_text(json.dumps({"base": base, "head": head}), encoding="utf-8")

            full, narrow = displays["full"], displays["narrow"]
            self.assertIn("Outcome: `failed_policy`", full)
            self.assertIn("Check #1: baseline percentage display 85.71%; candidate 4/7 measured lines covered (57.14%).", full)
            self.assertIn("Outcome: `inconclusive`", narrow)
            self.assertIn("Check #1: baseline percentage display 85.71%; candidate recorded 3/3 measured lines covered; comparable drop unproven.", narrow)
            self.assertIn("Higher saved percentage with fewer covered units: the measured denominator shrank, not evidence of better tests.", narrow)
            self.assertNotIn("Higher saved percentage", full)
            self.assertNotIn("Recorded policy-wide evidence problems", full)
            self.assertIn("Baseline source absent from a flag's current reports: 1 problem record.", narrow)
            self.assertIn("Baseline source absent from all current reports: 1 problem record.", narrow)
            self.assertIn("Other/unclassified problem records: 0.", narrow)
            self.assertNotIn("parts/spare.py", narrow)
            self.assertNotIn("file was measured in the baseline and is now missing from every report", narrow)
            for summary in (full, narrow):
                self.assertIn("Exact baseline counts are not in the policy receipt.", summary)
                self.assertIn("Advisory observations do not alter the strict outcome.", summary)


if __name__ == "__main__":
    unittest.main()
