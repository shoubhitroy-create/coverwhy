"""Pinned config vs. policy report coherence, real local native red-first fixtures."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import coverwhy_pr_service_preflight as preflight
import coverwhy_provider_handoff as handoff
import test_pr_service_preflight as fixture

SOURCE = Path(__file__).resolve().parent


@unittest.skipUnless(fixture.NODE and fixture.GIT and fixture.WHEEL_BIN, "requires native Node/Git and local published wheel")
class NativeConfiguredGateInventory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory(prefix="cw-configured-gates.")
        cls.addClassCleanup(directory.cleanup)
        cls.root = Path(directory.name).resolve()
        root = cls.root
        cls.env = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
                   "PYTHONPATH": str(SOURCE), "PYTHONDONTWRITEBYTECODE": "1",
                   "GIT_AUTHOR_NAME": "Controlled fixture", "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
                   "GIT_COMMITTER_NAME": "Controlled fixture", "GIT_COMMITTER_EMAIL": "fixture@example.invalid"}

        def run(args, expected=0, env=cls.env):
            done = subprocess.run(list(map(str, args)), cwd=root, env=env, capture_output=True, timeout=90)
            if done.returncode != expected:
                raise AssertionError((args, done.returncode, expected, done.stdout[-3000:], done.stderr))
            return done
        cls.run_tool = staticmethod(run)

        def py(module, *args, expected=0):
            return run([sys.executable, "-B", "-m", module, *args], expected)
        cls.py = staticmethod(py)

        def git(*args):
            return run([fixture.GIT, *args]).stdout.decode().strip()

        def node_run():
            run([fixture.NODE, "--test", "--experimental-test-coverage", "--test-coverage-include=src.mjs",
                 "--test-reporter=lcov", "--test-reporter-destination=head.info",
                 "--test-reporter=junit", "--test-reporter-destination=head.xml", "test.mjs"])

        git("init", "-q")
        (root / "src.mjs").write_text(
            "export function plus(x) {\n return x + 1;\n}\nexport function minus(x) {\n return x - 1;\n}\n",
            encoding="utf-8")
        prefix = ("import test from 'node:test';\nimport assert from 'node:assert/strict';\n"
                  "import {plus, minus} from './src.mjs';\ntest('plus',()=>assert.equal(plus(1),2));\n")
        full = prefix + "test('minus',()=>assert.equal(minus(1),0));\n"
        (root / "test.mjs").write_text(full, encoding="utf-8")
        config = fixture.put(root / "coverwhy.json", {
            "schema_version": 1, "flags": {"unit": {"format": "lcov", "reports": ["head.info"],
                                                     "expected_reports": 1, "project": {"min": "1"}}},
            "project": {"min": "100"}})
        git("add", "src.mjs", "test.mjs", "coverwhy.json")
        git("-c", "commit.gpgsign=false", "commit", "-qm", "base fixture")
        cls.base = git("rev-parse", "HEAD")
        node_run()
        shutil.copyfile(root / "head.info", root / "base.info")
        shutil.copyfile(root / "head.xml", root / "base.xml")
        cfg_sha = handoff.policy_sha256(config.read_bytes())
        py("coverwhy_policy", "--config", "coverwhy.json", "--expect-tested-commit", cls.base,
           "--expect-policy-sha256", cfg_sha, "--json", "--save-snapshot", "base-snapshot.json")
        cls.fixtures = {}
        for label, text, expected in (("low", prefix, 1), ("restored", full + "// restored\n", 0)):
            (root / "test.mjs").write_text(text, encoding="utf-8")
            git("add", "test.mjs")
            git("-c", "commit.gpgsign=false", "commit", "-qm", label + " fixture")
            head = git("rev-parse", "HEAD")
            node_run()  # Native runner passes for both low-coverage and restored coverage.
            policy = py("coverwhy_policy", "--config", "coverwhy.json", "--policy-commit", cls.base,
                        "--expect-tested-commit", head, "--expect-policy-sha256", cfg_sha, "--baseline",
                        "base-snapshot.json", "--expect-baseline-commit", cls.base,
                        "--json", expected=expected).stdout
            report = json.loads(policy)
            assert report["scopes"]["total"]["percent"] == ("66.66" if expected else "100.00"), report
            provider = root / f"wrapper-{label}"
            e = {**cls.env, "CW_REPORT_KIND": "both", "CW_MODE": "advisory", "CW_FORMAT": "lcov",
                 "CW_BASE_REPORT": str(root / "base.info"), "CW_HEAD_REPORT": str(root / "head.info"),
                 "CW_JUNIT_BASE": str(root / "base.xml"), "CW_JUNIT_HEAD": str(root / "head.xml"),
                 "CW_BASELINE_REF": cls.base, "CW_OUT_DIR": str(provider), "NATIVE_EXIT_CODE": "0",
                 "COVERWHY_BIN": fixture.WHEEL_BIN,
                 "COVERWHY_TESTS_BIN": str(Path(fixture.WHEEL_BIN).with_name("coverwhy-tests")),
                 "COVERWHY_PYTHON": sys.executable}
            run(["bash", SOURCE / "integrations/gitlab/scripts/run-coverwhy.sh"], 0, env=e)
            spool = root / f"attempt-{label}"
            spool.mkdir()
            for name in ("head.info", "head.xml", "coverwhy.json"):
                shutil.copyfile(root / name, spool / name)
            shutil.copyfile(provider / "status.json", spool / "status.json")
            (spool / "policy.json").write_bytes(policy)
            cls.fixtures[label] = (spool, head, expected)

    def prepare(self, label, *, edit=None, expected_report_exit=None):
        directory = tempfile.TemporaryDirectory(prefix="cw-configured-gates-case.")
        self.addCleanup(directory.cleanup)
        case = Path(directory.name)
        original, head, policy_exit = self.fixtures[label]
        spool = case / "spool"
        shutil.copytree(original, spool)
        if edit is not None:
            report = json.loads((spool / "policy.json").read_bytes())
            edit(report)
            fixture.put(spool / "policy.json", report)
            policy_exit = report["exit_code"]
        if expected_report_exit is not None:
            self.assertEqual(policy_exit, expected_report_exit)
        # Under controlled producer repinning, raw reports and reviewed config
        # remain genuine byte-for-byte matching the actual policy run.
        for name in ("head.info", "head.xml", "coverwhy.json"):
            self.assertEqual((spool / name).read_bytes(), (original / name).read_bytes())
        identity = {"project": fixture.PROJECT, "repository": fixture.REPO, "branch": fixture.BRANCH,
                    "commit": head, "run_id": f"gh-{fixture.WORKFLOW}-{fixture.RUN}-1"}
        manifest = {"schema": handoff.inventory.MANIFEST_SCHEMA, **identity,
                    "scope": "local", "expected_flags": 1, "flags": {"unit": {"format": "lcov",
                    "expected_reports": 1, "reports": {"node-1": fixture.member(spool, "head.info")}}}}
        doc = {"schema": handoff.SCHEMA, "inventory": manifest, "provider": "gitlab-ci",
               "status": fixture.member(spool, "status.json"), "policy": fixture.member(spool, "policy.json"),
               "config": fixture.member(spool, "coverwhy.json"), "policy_exit": policy_exit,
               "baseline_commit": self.base, "native_exit": 0, "observed_at": "2026-01-01T00:00:00Z",
               "junit": {"expected": 1, "reports": {"node-1": fixture.member(spool, "head.xml")}}}
        raw_handoff = fixture.put(case / "handoff.json", doc)
        receipt = json.loads(self.py("coverwhy_provider_handoff", raw_handoff, "--root", spool,
                                     "--expect-sha256", fixture.sha(raw_handoff.read_bytes())).stdout)
        evidence = fixture.put(case / "evidence.json", receipt["evidence"])
        db = case / "db.sqlite"
        self.py("coverwhy_service", "init", "--db", db)
        self.py("coverwhy_service", "ingest", "--db", db, evidence)
        query = case / "query.json"
        query.write_bytes(self.py("coverwhy_service", "query", "run", "--db", db, "--project", fixture.PROJECT,
                                  "--repository", fixture.REPO, "--run-id", identity["run_id"]).stdout)
        check = case / "check.json"
        check.write_bytes(self.py("coverwhy_pr_check_preview", "--head", head, "--native-exit", 0,
                                  "--policy-exit", policy_exit, "--report", spool / "policy.json",
                                  "--report-sha256", doc["policy"]["sha256"],
                                  "--format", "github-check-run", expected=policy_exit).stdout)
        pin = fixture.put(case / "intent.json", {"schema": "coverwhy-pr-service-preflight-v1",
                    "project": fixture.PROJECT, "repository": fixture.REPO, "branch": fixture.BRANCH,
                    "head": head, "base": self.base, "pull_request": fixture.PR, "workflow_id": fixture.WORKFLOW,
                    "run_number": fixture.RUN, "run_attempt": 1, "author_id": fixture.AUTHOR, "native_exit": 0,
                    "handoff_sha256": fixture.sha(raw_handoff.read_bytes()),
                    "query_sha256": fixture.sha(query.read_bytes()), "evidence_sha256": receipt["service_evidence_sha256"],
                    "check_sha256": fixture.sha(check.read_bytes()), "comment_sha256": None})
        args = [sys.executable, "-B", "-m", "coverwhy_pr_service_preflight", pin, "--expect-sha256",
                fixture.sha(pin.read_bytes()), "--native-exit", "0", "--root", spool, "--handoff", raw_handoff,
                "--query", query, "--check", check]
        result = subprocess.run(list(map(str, args)), cwd=self.root, env=self.env, capture_output=True, timeout=90)
        self.prepared_case = case
        return receipt, result

    def test_honest_pass_and_policy_failure_preserved(self):
        for label, expected, status in (("low", 1, "matched_failure"), ("restored", 0, "matched_success")):
            with self.subTest(label=label):
                receipt, done = self.prepare(label)
                self.assertEqual(done.returncode, expected, done.stderr)
                verdict = json.loads(done.stdout)
                self.assertEqual(verdict["status"], status)
                self.assertIs(verdict["eligible_success_intent"], expected == 0)
                self.assertIs(verdict["publisher_authorized"], False)

    def test_lowered_or_removed_configured_gate_not_eligible(self):
        def lower(report):
            failed = next(row for row in report["checks"] if row["status"] == "fail")
            self.assertEqual((failed["scope"], failed["threshold"]), ("total", "100"))
            failed.update(threshold="1", status="pass")
            report.update(verdict="pass", exit_code=0)

        def remove(report):
            report["checks"] = [row for row in report["checks"] if row["status"] != "fail"]
            self.assertEqual(len(report["checks"]), 1)
            report.update(gates_configured=1, verdict="pass", exit_code=0)

        for edit in (lower, remove):
            with self.subTest(edit=edit.__name__):
                receipt, done = self.prepare("low", edit=edit, expected_report_exit=0)
                self.assertEqual(receipt["service_gate"], "passed")
                self.assertEqual((done.returncode, done.stdout), (2, b""), done.stdout)
                self.assertNotIn(b"Traceback", done.stderr)


class ConfiguredGateInventoryMapping(unittest.TestCase):
    def setUp(self):
        self.config = {
            "schema_version": 1,
            "source_root": ".", "flags": {
                "unit": {"format": "lcov", "reports": ["unit.info"],
                         "project": {"min": "1"}, "functions": {"patch": {"min": "10"}}},
                "integration": {"format": "lcov", "reports": ["int.info"]}},
            "project": {"min": "80.0", "max_drop_pp": "0.001"}, "patch": {"min": "0"},
            "branches": {"project": {"min": "8e1"}, "patch": {"min": "50"}},
            "functions": {"project": {"min": "60"}, "patch": {"min": "65"}},
            "indirect": {"max_lost_lines": 1},
            "components": {
                "selected": {"paths": ["api/**"], "flags": ["unit", "integration"],
                             "branches": {"patch": {"min": "90"}}, "project": {"max_drop_pp": "0.2"}},
                "implicit": {"paths": ["lib/**"], "patch": {"min": "95"}},
                "no-gate": {"paths": ["docs/**"]},
            }}
        gates = [
            ("total", "project", "min", "80.0"),
            ("total", "project", "max_drop_pp", "0.001"),
            ("total", "patch", "min", "0"),
            ("total", "branch_project", "min", "8e1"),
            ("total", "branch_patch", "min", "50"),
            ("total", "function_project", "min", "60"),
            ("total", "function_patch", "min", "65"),
            ("total", "indirect", "max_lost_lines", "1"),
            ("flag:unit", "project", "min", "1"),
            ("flag:unit", "function_patch", "min", "10"),
            ("component:selected", "branch_patch", "min", "90"),
            ("component:selected", "project", "max_drop_pp", "0.2"),
            ("component:implicit", "patch", "min", "95"),
        ]
        self.report = {
            "flags": {"unit": {}, "integration": {}},
            "scopes": {"total": {}, "flag:unit": {}, "flag:integration": {},
                       "component:selected": {"selected_flags": ["integration", "unit"]},
                       "component:implicit": {}, "component:no-gate": {}},
            "checks": [{"scope": scope, "kind": kind, "rule": rule, "threshold": threshold}
                       for scope, kind, rule, threshold in gates],
            "gates_configured": len(gates),
        }

    def test_every_gate_and_scope_declaration_maps(self):
        preflight._verify_configured_gates(self.config, self.report)
        report = copy.deepcopy(self.report)
        report["checks"].reverse()  # Order is not part of the inventory.
        preflight._verify_configured_gates(self.config, report)

    def test_report_gate_and_scope_contradictions(self):
        # Exact text, not merely a numerically equal replacement; producer
        # records the reviewed config threshold string verbatim.
        cases = [
            lambda r: r["checks"][0].update(threshold="80"),
            lambda r: r["checks"][0].update(threshold=80),
            lambda r: r["checks"][1].update(kind="function_project", rule="min"),
            lambda r: r["checks"].__setitem__(1, r["checks"][0]),
            lambda r: r["checks"].pop(),
            lambda r: r["checks"].append({"scope": "flag:integration", "kind": "project",
                                          "rule": "min", "threshold": "1"}),
            lambda r: r["scopes"].pop("component:no-gate"),
            lambda r: r["scopes"].update({"component:undeclared": {}}),
            lambda r: r["scopes"]["component:selected"].update(selected_flags=["unit"]),
            lambda r: r["scopes"]["component:selected"].update(selected_flags=["unit", "integration"]),
            lambda r: r["scopes"]["component:implicit"].update(selected_flags=["unit"]),
            lambda r: r["flags"].pop("integration"),
        ]
        for index, edit in enumerate(cases):
            with self.subTest(case=index):
                report = copy.deepcopy(self.report)
                edit(report)
                report["gates_configured"] = len(report["checks"])
                with self.assertRaises(ValueError):
                    preflight._verify_configured_gates(self.config, report)

    def test_invalid_config_is_not_a_valid_inventory(self):
        config = copy.deepcopy(self.config)
        config["project"]["unknown_gate"] = "1"
        with self.assertRaises(ValueError):
            preflight._verify_configured_gates(config, self.report)
        config = copy.deepcopy(self.config)
        config["components"]["selected"]["flags"] = ["unit", "nonexistent"]
        with self.assertRaises(ValueError):
            preflight._verify_configured_gates(config, self.report)


if __name__ == "__main__":
    unittest.main()
