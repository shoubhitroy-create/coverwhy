"""Prioritize ordinary blocking PR gates without changing strict results."""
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

from coverwhy_pr_local_summary import _gate_rows, MAX_GATES_SHOWN


ROOT = Path(__file__).resolve().parent
GIT = shutil.which("git")


def displayed_rows(markdown):
    rows = []
    for line in markdown.splitlines():
        if not line.startswith("| "):
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if cells and cells[0].isdigit() and len(cells) == 6:
            rows.append((int(cells[0]), *cells[1:]))
    return rows


class GateDisplayPriority(unittest.TestCase):
    def test_cap_prioritizes_every_blocking_status_before_nonblocking(self):
        checks = [
            {"scope": f"component:part{i:02}", "kind": "project", "rule": "min",
             "threshold": "100", "actual": "100.00", "status": "pass"}
            for i in range(25)
        ]
        # These statuses are ordinary when some selected jobs or measured
        # subsets haven't completed. The native end-to-end test below checks
        # the actual policy/strict-check entry points separately.
        checks[21]["status"], checks[21]["actual"] = "inconclusive", None
        checks[22]["status"], checks[22]["actual"] = "fail", "50.00"
        checks[23]["status"], checks[23]["actual"], checks[23]["kind"] = "not_applicable", None, "patch"
        checks[24]["status"], checks[24]["actual"] = "fail", "75.00"
        original = json.dumps(checks)
        text = "\n".join(_gate_rows({"checks": checks}))
        displayed = displayed_rows(text)
        self.assertEqual(len(displayed), MAX_GATES_SHOWN)
        self.assertEqual([row[0] for row in displayed[:3]], [22, 23, 25])
        self.assertEqual([row[-1] for row in displayed[:3]], ["inconclusive", "fail", "fail"])
        self.assertEqual([row[1] for row in displayed[:3]], ["Component #22", "Component #23", "Component #25"])
        self.assertIn("Not shown: 4 passed, 0 failed, 0 inconclusive, 1 not applicable.", text)
        self.assertEqual(json.dumps(checks), original)

    def test_overflowing_blockers_report_exact_hidden_counts(self):
        checks = [{"scope": f"component:part{i:02}", "kind": "project", "rule": "min",
                   "threshold": "100", "actual": "50.00", "status": "fail"}
                  for i in range(MAX_GATES_SHOWN + 3)]
        text = "\n".join(_gate_rows({"checks": checks}))
        self.assertEqual([row[0] for row in displayed_rows(text)], list(range(1, MAX_GATES_SHOWN + 1)))
        self.assertIn("Not shown: 0 passed, 3 failed, 0 inconclusive, 0 not applicable.", text)

    def test_failed_minimum_counts_stay_separate_and_use_exact_threshold(self):
        checks = [
            {"scope": "total", "kind": "project", "rule": "min",
             "threshold": "80", "actual": "75.00", "status": "fail"},
            {"scope": "total", "kind": "patch", "rule": "min",
             "threshold": "66.67", "actual": "66.66", "status": "fail"},
            {"scope": "total", "kind": "branch_project", "rule": "min",
             "threshold": "200/3", "actual": "33.33", "status": "fail"},
            {"scope": "total", "kind": "function_patch", "rule": "min",
             "threshold": "100", "actual": "50.00", "status": "fail"},
        ]
        # Distinct native metric denominators; the strict-check validator
        # determines the decision separately. No rounded-percent rounding
        # or project-line denominator may leak into the shortfall arithmetic.
        scopes = {"total": {"covered": 3, "measured": 4, "unit": "statements",
                            "patch": {"covered": 2, "measured": 3},
                            "metrics": {"branches": {"project": {"covered": 1, "measured": 3}},
                                        "functions": {"patch": {"covered": 5, "measured": 10}}}}}
        text = "\n".join(_gate_rows({"checks": checks, "scopes": scopes},scope_evidence=True))
        self.assertIn("Check #1: 3/4 measured statements covered; minimum requires 4/4 (1 more covered).", text)
        self.assertIn("Check #2: 2/3 measured changed lines covered; minimum requires 3/3 (1 more covered).", text)
        self.assertIn("Check #3: 1/3 recorded branch outcomes covered; minimum requires 2/3 (1 more covered).", text)
        self.assertIn("Check #4: 5/10 recorded function entries covered; minimum requires 10/10 (5 more covered).", text)
        self.assertIn("| 1 | measured statements | 3 | 4 | — | fail |", text)
        self.assertIn("| 2 | measured changed lines | 2 | 3 | — | fail |", text)
        self.assertIn("| 3 | recorded branch outcomes | 1 | 3 | — | fail |", text)
        self.assertIn("| 4 | recorded function entries | 5 | 10 | — | fail |", text)

    def test_scope_evidence_distinguishes_empty_measurement_and_baseline_display(self):
        checks=[{"scope":"total","kind":"project","rule":"max_drop_pp","threshold":"1","actual":"0.500","baseline":"90.50","status":"pass"},
                {"scope":"total","kind":"patch","rule":"min","threshold":"100","actual":None,"status":"not_applicable"},
                {"scope":"flag:private","kind":"project","rule":"min","threshold":"90","actual":None,"status":"inconclusive"}]
        scopes={"total":{"unit":"lines","covered":90,"measured":100,"patch":{"covered":0,"measured":0}},
                "flag:private":{"unit":"lines","covered":1,"measured":1}}
        text="\n".join(_gate_rows({"checks":checks,"scopes":scopes},scope_evidence=True))
        self.assertIn("| 1 | measured lines | 90 | 100 | 90.50 | pass |",text)
        self.assertIn("| 2 | measured changed lines | 0 | 0 | — | not_applicable |",text)
        self.assertNotIn("| 3 | measured lines",text)
        self.assertNotIn("private",text)


    def test_small_summary_keeps_original_indexes_and_order(self):
        checks = [
            {"scope": "total", "kind": "project", "rule": "min",
             "threshold": "80", "actual": "100.00", "status": "pass"},
            {"scope": "component:other", "kind": "project", "rule": "min",
             "threshold": "100", "actual": "50.00", "status": "fail"},
        ]
        text = "\n".join(_gate_rows({"checks": checks}))
        self.assertEqual([row[0] for row in displayed_rows(text)], [1, 2])
        self.assertNotIn("Not shown:", text)


@unittest.skipUnless(GIT and importlib.util.find_spec("coverage"), "requires existing Git and native coverage.py")
class NativeMultiComponentPR(unittest.TestCase):
    def test_later_failed_component_is_visible_with_native_changed_line(self):
        with tempfile.TemporaryDirectory(prefix="cw-local-pr-priority.") as temp:
            root = Path(temp).resolve()
            repo = root / "source"
            repo.mkdir()
            reports = root / "reports"
            reports.mkdir()
            env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "COVERAGE_"))}
            env.update(PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8",
                       GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0",
                       GIT_AUTHOR_NAME="Controlled fixture", GIT_AUTHOR_EMAIL="fixture@example.invalid",
                       GIT_COMMITTER_NAME="Controlled fixture", GIT_COMMITTER_EMAIL="fixture@example.invalid")

            def git(*args):
                return subprocess.check_output([GIT, "-c", "core.hooksPath=" + os.devnull,
                                                "-c", "commit.gpgsign=false", *args],
                                               cwd=repo, env=env, text=True).strip()

            def cli(tag, module, *args, expected=0):
                p = subprocess.run([sys.executable, "-B", "-m", module, *map(str, args)],
                                   cwd=repo, env=env, encoding="utf-8", capture_output=True, timeout=60)
                (reports / (tag + ".stdout")).write_text(p.stdout, encoding="utf-8")
                (reports / (tag + ".stderr")).write_text(p.stderr, encoding="utf-8")
                (reports / (tag + ".exit")).write_text(str(p.returncode) + "\n", encoding="utf-8")
                self.assertEqual(p.returncode, expected, (tag, p.stdout[-1000:], p.stderr))
                return p.stdout

            def sha(path):
                return hashlib.sha256(path.read_bytes()).hexdigest()

            git("init", "-q")
            parts = repo / "parts"
            parts.mkdir()
            # Non-empty package initializer: legacy coverage.py reports can
            # otherwise include an ambiguous zero-statement line record.
            # The fixture is about the 21 component gates, not that distinct
            # producer dialect limitation.
            (parts / "__init__.py").write_text("FIXTURE = True\n", encoding="utf-8")
            for i in range(1, 22):
                (parts / f"segment_{i:02}.py").write_text("def price(quantity):\n    return quantity + 1\n",
                                                        encoding="utf-8")

            def runner(first):
                imports = "".join(f"from parts import segment_{i:02}\n" for i in range(1, 22))
                assertions = "".join(f"assert segment_{i:02}.price(3) == {first if i == 1 else 4}\n"
                                     for i in range(1, 22))
                (repo / "run_tests.py").write_text(imports + assertions, encoding="utf-8")

            runner(4)
            cfg = repo / "coverwhy.json"
            cfg.write_text(json.dumps(
                {"schema_version": 1, "flags": {"unit": {"format": "coverage-py",
                    "reports": ["coverage.json"], "expected_reports": 1}},
                 "project": {"min": "90"},
                 "components": {f"part{i:02}": {"paths": [f"parts/segment_{i:02}.py"],
                                               "project": {"min": "100"}} for i in range(1, 22)},
                 "ignore": ["run_tests.py"]}, sort_keys=True), encoding="utf-8")
            (repo / ".gitignore").write_text("coverage.json\n.coverage*\n__pycache__/\n", encoding="utf-8")
            git("add", "--all")
            git("commit", "-qm", "baseline complete coverage")
            base = git("rev-parse", "HEAD")
            cfg_sha = sha(cfg)

            def native(label):
                cli(label + "-native", "coverage", "run", "--source=parts", "run_tests.py")
                cli(label + "-export", "coverage", "json", "-o", "coverage.json")
                shutil.copyfile(repo / "coverage.json", reports / (label + "-coverage.json"))

            native("base")
            snapshot = reports / "base.snapshot.json"
            cli("baseline", "coverwhy_policy", "--json", "--advisory", "--expect-tested-commit", base,
                "--expect-policy-sha256", cfg_sha, "--save-snapshot", snapshot)
            (parts / "segment_01.py").write_text("def price(quantity):\n    return quantity + 2\n", encoding="utf-8")
            (parts / "segment_21.py").write_text(
                "def price(quantity):\n    if quantity < 0:\n        return -quantity\n    return quantity + 1\n",
                encoding="utf-8")
            runner(5)
            git("add", "-u")
            git("commit", "-qm", "change two components")
            head = git("rev-parse", "HEAD")
            (reports / "native.patch.diff").write_text(git("diff", "--no-renames", base, head) + "\n", encoding="utf-8")
            native("head")
            native_report = json.loads((reports / "head-coverage.json").read_text(encoding="utf-8"))
            # coverage.py reports native path separators. Match just the
            # intended fixture file, without modifying the native report.
            candidates = [record for path, record in native_report["files"].items()
                          if path.replace("\\", "/") == "parts/segment_21.py"]
            self.assertEqual(len(candidates), 1)
            candidate = candidates[0]
            self.assertEqual(candidate["executed_lines"], [1, 2, 4])
            self.assertEqual(candidate["missing_lines"], [3])
            policy_raw = cli("policy", "coverwhy_policy", "--json", "--policy-commit", base,
                             "--expect-tested-commit", head, "--expect-policy-sha256", cfg_sha,
                             "--baseline", snapshot, "--expect-baseline-commit", base,
                             "--git-base", base, expected=1)
            policy = reports / "policy.json"
            policy.write_text(policy_raw, encoding="utf-8")
            report = json.loads(policy_raw)
            checks = report["checks"]
            failures = [(idx, item) for idx, item in enumerate(checks, 1) if item["status"] == "fail"]
            self.assertEqual(len(checks), 22)
            self.assertEqual(len(failures), 1)
            self.assertEqual((failures[0][0], failures[0][1]["scope"]), (22, "component:part21"))
            self.assertEqual(failures[0][1]["actual"], "75.00")
            summary = cli("summary", "coverwhy_pr_local_summary", "--base", base, "--head", head,
                          "--native-exit", 0, "--policy-exit", 1, "--policy-report", policy,
                          "--policy-sha256", sha(policy), "--patch-git-root", repo, expected=1)
            scope_view = cli("scope-summary", "coverwhy_pr_local_summary", "--base", base, "--head", head,
                             "--native-exit", 0, "--policy-exit", 1, "--policy-report", policy,
                             "--policy-sha256", sha(policy), "--scope-evidence", expected=1)
            self.assertNotIn("Exact candidate measurement counts", summary)
            self.assertIn("Exact candidate measurement counts", scope_view)
            # Direct native coverage counts: initializer 1/1, twenty healthy
            # segments 40/40, final segment 3/4. Check #1 total is 44/45;
            # a passing small component has 2/2, late failing one 3/4.
            self.assertIn("| 1 | measured lines | 44 | 45 | — | pass |", scope_view)
            self.assertIn("| 2 | measured lines | 2 | 2 | — | pass |", scope_view)
            self.assertIn("| 22 | measured lines | 3 | 4 | — | fail |", scope_view)
            self.assertIn("CoverWhy check: failure", scope_view)
            self.assertNotIn("parts/segment_21.py", scope_view)
            self.assertNotIn("| 20 | measured lines", scope_view)
            saved = os.environ.get("CW_PR_PRIORITY_RECEIPTS")
            if saved:
                target = Path(saved)
                target.mkdir(parents=True, exist_ok=True)
                shutil.copytree(reports, target / "reports", dirs_exist_ok=True)
                shutil.copytree(repo, target / "source", dirs_exist_ok=True, ignore=shutil.ignore_patterns(".git"))
                subprocess.run([GIT, "bundle", "create", str(target / "source.bundle"), "--all"],
                               cwd=repo, env=env, check=True, capture_output=True)
                (target / "revisions.json").write_text(json.dumps({"base": base, "head": head}), encoding="utf-8")
            # Independent actual Git/report oracle confirms the missed line and
            # late failing JSON check. Rendering must retain exact row index.
            self.assertIn("CoverWhy check: failure", summary)
            self.assertIn("| ` parts/segment_21.py ` | Reported uncovered | 3 |", summary)
            self.assertEqual(displayed_rows(summary)[0],
                             (22, "Component #22", "project / min", "100", "75.00", "fail"))
            self.assertIn("Not shown: 2 passed, 0 failed, 0 inconclusive, 0 not applicable.", summary)
            self.assertIn("Check #22: 3/4 measured lines covered; minimum requires 4/4 (1 more covered).", summary)
            self.assertEqual(report["problems"], [])


if __name__ == "__main__":
    unittest.main()
