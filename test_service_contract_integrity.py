"""Failing-first aggregate validation controls through the real service CLI."""
from __future__ import annotations

import copy

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import coverwhy_service_contract as contract
from test_service_cli import ServiceCase

HEAD = "a" * 40
BASE = "b" * 40
ROOT = Path(__file__).resolve().parent


class AggregateIntegrity(ServiceCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory(prefix="cw-service-integrity-")
        cls.addClassCleanup(temporary.cleanup)
        cls.project = Path(temporary.name).resolve()
        (cls.project / "a.js").write_text("x\n" * 200_000, encoding="utf-8")
        cls.config = {"schema_version": 1, "flags": {"unit": {"format": "lcov", "reports": ["unit.info"]}},
                      "project": {"max_drop_pp": "0.0002"}}
        cls.write_lcov(100_000)
        cls.policy(BASE, 1, "--save-snapshot", str(cls.project / "base.json"))
        cls.write_lcov(99_999)
        cls.failed_report = cls.policy(HEAD, 1, "--baseline", str(cls.project / "base.json"))
        assert cls.failed_report["checks"][0]["baseline"] == "50.00"
        assert cls.failed_report["checks"][0]["actual"] == "0.000"
        cls.config["project"] = {"min": "1"}
        cls.config["patch"] = {"min": "1"}
        # A real diff outside the known source has no applicable coverage line.
        diff = cls.project / "change.patch"
        diff.write_text("diff --git a/README.md b/README.md\n--- a/README.md\n+++ b/README.md\n"
                        "@@ -0,0 +1 @@\n+text\n", encoding="utf-8")
        (cls.project / "README.md").write_text("text\n", encoding="utf-8")
        cls.patch_report = cls.policy(HEAD, 0, "--diff", str(diff))
        assert any(check["kind"] == "patch" and check["status"] == "not_applicable"
                   for check in cls.patch_report["checks"])

    @classmethod
    def write_lcov(cls, covered):
        data = "SF:a.js\n" + "".join(f"DA:{line},{int(line <= covered)}\n" for line in range(1, 200_001))
        (cls.project / "unit.info").write_text(data + "end_of_record\n", encoding="utf-8")

    @classmethod
    def policy(cls, commit, code, *args):
        config = cls.project / "coverwhy.json"
        config.write_text(json.dumps(cls.config), encoding="utf-8")
        result = subprocess.run([sys.executable, "-m", "coverwhy_policy", "--config", str(config),
                                 "--commit", commit, "--json", *args], cwd=ROOT,
                                capture_output=True, timeout=120)
        if result.returncode != code:
            raise AssertionError((result.returncode, result.stderr, result.stdout[-3000:]))
        return json.loads(result.stdout)

    def build_args(self, report, code, *args):
        path = self.put("policy.json", report)
        return ("build", "--project", "shop", "--repository", "org/web", "--branch", "main",
                "--commit", HEAD, "--run-id", "r1", "--observed-at", "2026-01-01T00:00:00Z",
                "--native-status", "passed", "--native-exit", "0", "--policy-mode", "strict",
                "--policy-report", path, "--policy-exit", code, *args)

    def test_impossible_pass_despite_display_overlap(self):
        # Real baseline 50%, head 49.9995%. The earliest possible exact drop
        # is .0005, even though the displayed drop floors to .000.
        honest = self.ok(*self.build_args(self.failed_report, 1))
        self.assertEqual(contract.gate(honest), "policy_failed")
        tampered = copy.deepcopy(self.failed_report)
        tampered["checks"][0]["status"] = "pass"
        tampered.update(verdict="pass", exit_code=0)
        self.refused(*self.build_args(tampered, 0))
        # Equality at a feasible lower endpoint is allowed.
        tampered["checks"][0]["threshold"] = "0.0005"
        self.assertEqual(contract.gate(self.ok(*self.build_args(tampered, 0))), "passed")

    def test_impossible_fail_despite_display_overlap(self):
        report = copy.deepcopy(self.failed_report)
        # Baseline floor 50.00 plus head 49.9995 bounds the drop above by
        # .0105, strictly. Declaring a failure at .0106 cannot be true.
        report["checks"][0].update(actual="0.010", threshold="0.0106")
        self.refused(*self.build_args(report, 1))
        report["checks"][0]["threshold"] = "0.0104"
        self.assertEqual(contract.gate(self.ok(*self.build_args(report, 1))), "policy_failed")

    def test_zero_patch_requires_matching_status_and_null_actual(self):
        honest = self.ok(*self.build_args(self.patch_report, 0))
        self.assertEqual(contract.gate(honest), "passed")
        for target, field, value in (("row", "status", "inconclusive"), ("row", "percent", "0.00"),
                                      ("row", "covered", 1), ("row", "uncovered", 1),
                                      ("check", "actual", "0.00")):
            with self.subTest(target=target, field=field):
                report = copy.deepcopy(self.patch_report)
                check = next(item for item in report["checks"] if item["kind"] == "patch")
                row = report["scopes"][check["scope"]]["patch"]
                (row if target == "row" else check)[field] = value
                self.refused(*self.build_args(report, 0))

    def test_partial_shards_cannot_claim_observed_tests(self):
        junit = self.put("junit.xml", b'<testsuite tests="1"><testcase classname="c" name="a"/></testsuite>')
        report = self.ok(*self.build_args(self.patch_report, 0, "--junit", junit,
                                         "--shards-expected", "2", "--shards-received", "1"))
        self.assertEqual(report["tests"]["state"], "incomplete")
        self.store(report)
        report["identity"]["run_id"] = "bad"
        report["tests"]["state"] = "observed"
        bad = self.put("bad.json", report)
        self.refused("ingest", "--db", self.db, bad)
        self.assertEqual(self.ids(), ["r1"])


class DropIntervals(unittest.TestCase):
    def test_physical_baseline_bounds(self):
        row = {"status": "observed", "covered": 2, "measured": 3}
        # 100.00% is an exact baseline. The true drop is 100/3.
        item = {"status": "pass", "actual": "33.333", "baseline": "100.00", "threshold": "33.334"}
        contract._check_drop(row, item)
        for mutation in ({"baseline": "100.01"}, {"actual": "33.334"},
                         {"status": "fail", "threshold": "33.3334"}):
            with self.subTest(mutation=mutation), self.assertRaises(contract.ContractError):
                contract._check_drop(row, {**item, **mutation})

    def test_negative_drop_floor(self):
        row = {"status": "observed", "covered": 2, "measured": 3}
        # Floor, not truncate, at a negative value.
        contract._check_drop(row, {"status": "pass", "actual": "-16.667", "baseline": "50.00",
                                   "threshold": "0"})


if __name__ == "__main__":
    unittest.main()
