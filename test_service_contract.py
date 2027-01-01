"""Evidence contract tests. Policy reports come from the real coverwhy_policy entry point."""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

import coverwhy_service_contract as contract
from coverwhy_service_contract import ContractError

ROOT = Path(__file__).resolve().parent
EXAMPLES = ROOT / "examples" / "aggregate-service"
SCHEMA = json.loads((ROOT / "docs" / "service-evidence-v1.schema.json").read_text(encoding="utf-8"))
HEAD, BASE = "a" * 40, "b" * 40
SECRET = "private-token-9731"
DELETE = object()

IDENTITY = {"project": "calc", "repository": "example/calc", "branch": "main", "commit": HEAD, "run_id": "run-1"}
PASSED = {"status": "passed", "exit_code": 0}
SKIPPED = {"status": "skipped", "exit_code": None}
COMPLETE = {"state": "complete", "expected": 1, "received": 1}
PARTIAL = {"state": "partial", "expected": 3, "received": 1}
UNKNOWN = {"state": "unknown", "expected": None, "received": 0}
JUNIT = (b'<testsuite name="s" tests="2"><testcase classname="c" name="a"/>'
         b'<testcase classname="c" name="b"/></testsuite>')

UNIT = {"format": "lcov", "reports": ["unit.info"]}
OTHER = {"format": "lcov", "reports": ["other.info"]}
GO = {"format": "go", "reports": ["go.out"]}


def lcov(path, lines, extra=""):
    return f"SF:{path}\n" + "".join(f"DA:{n},{hit}\n" for n, hit in lines.items()) + extra + "end_of_record\n"


def build(report=None, code=None, *, mode="strict", junit=(), native=None, shards=None, identity=None,
          observed_at="2026-01-02T03:04:05Z"):
    return contract.build_evidence(
        policy_report=report, policy_exit=code, mode=mode, junit_reports=list(junit),
        identity=identity or IDENTITY, observed_at=observed_at, native=native or PASSED, shards=shards or COMPLETE)


def states(evidence):
    return {s["name"]: (s["state"], s["unit"], s["covered"], s["measured"]) for s in evidence["scopes"]}


def sample():
    """Hand-written valid evidence, not produced by the builder."""
    return {
        "kind": "coverwhy-aggregate-evidence", "schema_version": 1, "identity": dict(IDENTITY),
        "observed_at": "2026-01-02T03:04:05Z", "native": dict(PASSED), "shards": dict(COMPLETE),
        "scopes": [
            {"name": "component:api", "unit": "lines", "state": "observed", "covered": 0, "measured": 0,
             "carried_from": None},
            {"name": "flag:unit", "unit": "lines", "state": "observed", "covered": 2, "measured": 3,
             "carried_from": None},
            {"name": "total", "unit": "lines", "state": "observed", "covered": 2, "measured": 3,
             "carried_from": None}],
        "policy": {"mode": "strict", "verdict": "pass", "exit_code": 0,
                   "checks": {"pass": 1, "fail": 0, "inconclusive": 0, "not_applicable": 2}, "problems": 0,
                   "baseline_commit": None, "tool_version": "0.8.0"},
        "tests": {"state": "observed", "records": 5, "passed": 1, "failed": 1, "error": 1, "skipped": 1, "unknown": 1},
        "sources": [{"role": "junit-report", "sha256": "c" * 64, "bytes": 9},
                    {"role": "policy-report", "sha256": "0" * 64, "bytes": 10}],
    }


def edited(path, value, source=None):
    """A copy with one dotted path replaced; DELETE removes it."""
    result = copy.deepcopy(sample() if source is None else source)
    target = result
    *parents, last = path.split(".")
    for part in parents:
        target = target[int(part)] if type(target) is list else target[part]
    key = int(last) if type(target) is list else last
    if value is DELETE:
        del target[key]
    else:
        target[key] = value
    return result


class Rejects(unittest.TestCase):
    def rejects(self, call, *args, **kwargs):
        with self.assertRaises(ContractError) as caught:
            call(*args, **kwargs)
        message = str(caught.exception)
        self.assertIn(message, {value for name, value in vars(contract).items() if name.startswith("BAD_")})
        self.assertNotIn(SECRET, message)
        return message


class RealPolicyTests(Rejects):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.write("a.py", "a = 1\nb = 2\nc = 3\n")
        self.write("b.py", "a = 1\nb = 2\n")
        self.write("g.go", "package g\n\nfunc F() int {\n\treturn 1\n}\n")
        self.write("go.mod", "module example.com/m\n")
        self.write("go.out", "mode: set\nexample.com/m/g.go:3.14,5.2 1 1\n")
        self.write("unit.info", lcov("a.py", {1: 1, 2: 1, 3: 0}, "BRDA:1,0,0,1\nBRDA:1,0,1,0\nBRF:2\nBRH:1\n"
                                                                 "FN:1,f\nFNDA:1,f\nFNF:1\nFNH:1\n"))
        self.write("other.info", lcov("b.py", {1: 1, 2: 0}))

    def write(self, name, text):
        path = self.root / name
        path.write_bytes(text.encode("utf-8"))
        return path

    def policy(self, config, *args, commit=HEAD):
        """(stdout bytes, exit code) of an actual coverwhy-check process."""
        self.write("coverwhy.json", json.dumps({"schema_version": 1, **config}))
        done = subprocess.run(
            [sys.executable, "-m", "coverwhy_policy", "--config", str(self.root / "coverwhy.json"), "--json",
             *(("--commit", commit) if commit else ()), *map(str, args)],
            cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
        self.assertIn(done.returncode, (0, 1), done.stderr)
        return done.stdout, done.returncode

    def snapshot(self, config):
        self.policy(config, "--save-snapshot", self.root / "base.json", commit=BASE)
        return "--baseline", self.root / "base.json"

    def test_counts_flags_components_and_zero_denominator(self):
        report, code = self.policy({
            "flags": {"unit": UNIT, "other": OTHER}, "project": {"min": "60"},
            "components": {"a": {"paths": ["a.py"], "project": {"min": "66.66"}}, "none": {"paths": ["zz/**"]}}})
        evidence = build(report, code, junit=[JUNIT])
        self.assertEqual(states(evidence), {
            "component:a": ("observed", "lines", 2, 3), "component:none": ("observed", "lines", 0, 0),
            "flag:other": ("observed", "lines", 1, 2), "flag:unit": ("observed", "lines", 2, 3),
            "total": ("observed", "lines", 3, 5)})
        self.assertEqual(evidence["policy"]["checks"], {"pass": 2, "fail": 0, "inconclusive": 0, "not_applicable": 0})
        self.assertEqual(evidence["sources"], [
            {"role": "junit-report", "sha256": hashlib.sha256(JUNIT).hexdigest(), "bytes": len(JUNIT)},
            {"role": "policy-report", "sha256": hashlib.sha256(report).hexdigest(), "bytes": len(report)}])
        self.assertEqual(contract.gate(evidence), "passed")
        self.assertEqual(contract.parse_evidence(contract.canonical(evidence)), evidence)
        for private in (b"a.py", b"unit.info", self.root.name.encode()):
            self.assertNotIn(private, contract.canonical(evidence))

    def test_failed_inconclusive_and_no_gate(self):
        for config, verdict, gate in (
                ({"project": {"min": "67"}}, "fail", "policy_failed"),
                ({"patch": {"min": "1"}}, "inconclusive", "policy_inconclusive"),
                ({}, "pass", "no_applicable_gate")):
            with self.subTest(config=config):
                evidence = build(*self.policy({"flags": {"unit": UNIT}, **config}))
                self.assertEqual((evidence["policy"]["verdict"], contract.gate(evidence)), (verdict, gate))

    def test_branch_and_function_gates(self):
        order = ("pass", "fail", "inconclusive", "not_applicable")
        for config, checks, gate in (
                ({"branches": {"project": {"min": "50"}}, "functions": {"project": {"min": "100"}}},
                 (2, 0, 0, 0), "passed"),
                ({"branches": {"project": {"min": "50.01"}}}, (0, 1, 0, 0), "policy_failed"),
                ({"flags": {"unit": UNIT, "other": OTHER}, "branches": {"project": {"min": "1"}}},
                 (0, 0, 1, 0), "policy_inconclusive")):
            with self.subTest(config=config):
                evidence = build(*self.policy({"flags": {"unit": UNIT}, **config}))
                self.assertEqual(tuple(evidence["policy"]["checks"][key] for key in order), checks)
                self.assertEqual(contract.gate(evidence), gate)

    def test_patch_metric_not_applicable(self):
        patch = self.write("change.patch", "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n"
                           "@@ -1,2 +1,3 @@\n a = 1\n b = 2\n+c = 3\n")
        report, code = self.policy({"flags": {"unit": UNIT}, "patch": {"min": "1"},
                                    "branches": {"patch": {"min": "1"}}}, "--diff", patch)
        self.assertEqual(build(report, code)["policy"]["checks"],
                         {"pass": 0, "fail": 1, "inconclusive": 0, "not_applicable": 1})

    def test_mixed_units_have_no_total_counts(self):
        evidence = build(*self.policy({"flags": {"unit": UNIT, "go": {**GO, "project": {"min": "100"}}}}))
        self.assertEqual(states(evidence), {"flag:go": ("observed", "statements", 1, 1),
                                            "flag:unit": ("observed", "lines", 2, 3),
                                            "total": ("incomplete", None, None, None)})
        self.assertEqual(contract.gate(evidence), "passed")

    def test_missing_and_incomplete_are_never_zero(self):
        absent = {"format": "lcov", "reports": ["absent.info"]}
        self.write("empty.info", "")
        missing, incomplete = ("missing", None, None, None), ("incomplete", "lines", None, None)
        for config, expected in (
                ({"flags": {"x": absent}, "project": {"min": "1"}}, {"flag:x": missing, "total": missing}),
                ({"flags": {"x": {"format": "lcov", "reports": ["empty.info"]}}},
                 {"flag:x": missing, "total": missing}),
                ({"flags": {"unit": UNIT, "x": absent}, "components": {"none": {"paths": ["zz/**"]}}},
                 {"component:none": incomplete, "flag:unit": ("observed", "lines", 2, 3), "flag:x": missing,
                  "total": incomplete}),
                ({"flags": {"x": {"format": "lcov", "reports": ["oth*.info"], "expected_reports": 2}}},
                 {"flag:x": incomplete, "total": incomplete})):
            with self.subTest(config=config):
                evidence = build(*self.policy(config))
                self.assertEqual(states(evidence), expected)
                self.assertEqual(contract.gate(evidence), "policy_inconclusive")

    def test_carried_flag(self):
        config = {"flags": {"unit": UNIT, "other": {**OTHER, "carryforward": True}},
                  "components": {"b": {"paths": ["b.py"]}}}
        baseline = self.snapshot(config)
        (self.root / "other.info").unlink()
        evidence = build(*self.policy(config, *baseline))
        self.assertEqual(states(evidence), {
            "component:b": ("incomplete", "lines", None, None), "flag:other": ("carried", "lines", None, None),
            "flag:unit": ("observed", "lines", 2, 3), "total": ("incomplete", "lines", None, None)})
        self.assertEqual({s["name"]: s["carried_from"] for s in evidence["scopes"] if s["carried_from"]},
                         {"flag:other": BASE})
        self.assertEqual(evidence["policy"]["baseline_commit"], BASE)
        self.assertEqual(contract.gate(evidence), "policy_inconclusive")

    def test_only_carried_evidence_leaves_total_missing(self):
        config = {"flags": {"other": {**OTHER, "carryforward": True}}}
        baseline = self.snapshot(config)
        (self.root / "other.info").unlink()
        self.assertEqual(states(build(*self.policy(config, *baseline))), {
            "flag:other": ("carried", "lines", None, None), "total": ("missing", None, None, None)})

    def test_drop_and_lost_line_gates(self):
        config = {"flags": {"unit": UNIT, "other": OTHER}, "project": {"max_drop_pp": "0.5"},
                  "indirect": {"max_lost_lines": 0},
                  "components": {"none": {"paths": ["zz/**"], "project": {"max_drop_pp": "1"}}}}
        baseline = self.snapshot(config)
        for hits, checks, gate in (  # baseline 3/5; then 3/5, 2/5 (20 points lower), 4/5 (a negative drop)
                ({1: 1, 2: 0}, {"pass": 2, "fail": 0, "inconclusive": 0, "not_applicable": 1}, "passed"),
                ({1: 0, 2: 0}, {"pass": 0, "fail": 2, "inconclusive": 0, "not_applicable": 1}, "policy_failed"),
                ({1: 1, 2: 1}, {"pass": 2, "fail": 0, "inconclusive": 0, "not_applicable": 1}, "passed")):
            with self.subTest(hits=hits):
                self.write("other.info", lcov("b.py", hits))
                evidence = build(*self.policy(config, *baseline))
                self.assertEqual((evidence["policy"]["checks"], contract.gate(evidence)), (checks, gate))

    def test_advisory(self):
        config = {"flags": {"unit": UNIT}, "project": {"min": "99"}}
        report, code = self.policy(config, "--advisory")
        self.assertEqual(code, 0)
        evidence = build(report, code, mode="advisory")
        self.assertEqual((evidence["policy"]["verdict"], evidence["policy"]["exit_code"]), ("fail", 1))
        self.assertEqual(contract.gate(evidence), "advisory_only")
        self.rejects(build, report, code)  # a failing advisory run is not a strict one
        self.rejects(build, report, 1, mode="advisory")  # --advisory never exits 1
        config["project"] = {"min": "1"}
        report, code = self.policy(config, "--advisory")
        self.assertEqual(contract.gate(build(report, code, mode="advisory")), "advisory_only")

    def test_partial_shards_withhold_counts_and_never_pass(self):
        report, code = self.policy({"flags": {"unit": UNIT}, "project": {"min": "1"}})
        evidence = build(report, code, junit=[JUNIT], shards=PARTIAL)
        self.assertEqual(states(evidence), {"flag:unit": ("incomplete", "lines", None, None),
                                            "total": ("incomplete", "lines", None, None)})
        self.assertEqual((evidence["tests"]["state"], evidence["policy"]["verdict"]), ("incomplete", "pass"))
        self.assertEqual(contract.gate(evidence), "policy_inconclusive")
        self.assertEqual(contract.gate(build(report, code, shards=UNKNOWN)), "passed")

    def test_commit_exit_and_presence_binding(self):
        config = {"flags": {"unit": UNIT}, "project": {"min": "1"}}
        report, code = self.policy(config)
        self.rejects(build, report, code, identity={**IDENTITY, "commit": BASE})
        self.rejects(build, *self.policy(config, commit=None))
        for wrong in (1, 2, None, False, 0.0, "0"):
            self.rejects(build, report, wrong)
        for wrong in (0, 1, True, 256, -1):
            self.rejects(build, None, wrong)
        for allowed in (None, 2, 255):
            evidence = build(None, allowed)
            self.assertEqual((contract.gate(evidence), states(evidence)),
                             ("policy_unavailable", {"total": ("missing", None, None, None)}))
        self.rejects(build, report, code, mode="strictish")

    def test_native_outcome_wins_and_skipped_carries_nothing(self):
        report, code = self.policy({"flags": {"unit": UNIT}, "project": {"min": "1"}})
        for native, gate in (({"status": "failed", "exit_code": 7}, "native_failed"),
                             ({"status": "failed", "exit_code": None}, "native_failed"),
                             ({"status": "unknown", "exit_code": None}, "native_unverified")):
            self.assertEqual(contract.gate(build(report, code, native=native)), gate)
        self.assertEqual(contract.gate(build(native=SKIPPED, shards=UNKNOWN)), "skipped")
        self.rejects(build, report, code, native=SKIPPED)
        self.rejects(build, native=SKIPPED, junit=[JUNIT])
        self.rejects(build, None, 2, native=SKIPPED)

    def test_names_that_are_not_labels(self):
        self.assertEqual(self.rejects(build, *self.policy({"flags": {"_unit": UNIT}})), contract.BAD_NAME)

    def test_tampered_reports(self):
        config = {"flags": {"unit": {**UNIT, "branches": {"project": {"min": "50"}}}, "other": OTHER},
                  "project": {"min": "60", "max_drop_pp": "0.5"}, "indirect": {"max_lost_lines": 0}}
        report, code = self.policy(config, *self.snapshot(config))
        good = json.loads(report)
        self.assertEqual(contract.gate(build(contract.canonical(good), code)), "passed")
        where = {(c["scope"], c["kind"], c["rule"]): f"checks.{n}" for n, c in enumerate(good["checks"])}
        low, drop, lost, branch = (where[key] for key in (
            ("total", "project", "min"), ("total", "project", "max_drop_pp"),
            ("total", "indirect", "max_lost_lines"), ("flag:unit", "branch_project", "min")))
        cells = "scopes.flag:unit.metrics.branches.project"
        for path, value in (
                ("scopes.total.covered", 5), ("scopes.total.covered", 6), ("scopes.total.covered", True),
                ("scopes.total.percent", "99.00"), ("scopes.flag:other.percent", "99.00"),
                ("scopes.flag:other.covered", 2), ("scopes.flag:other.status", "inconclusive"),
                ("scopes.total.unit", "branches"), ("scopes.total.unit", None), ("scopes.total", DELETE),
                ("scopes.flag:unit", DELETE), ("scopes.flag:ghost", good["scopes"]["flag:unit"]),
                ("flags.other.reports", []), ("flags.other.carried", {"from_commit": BASE, "runs": 1}),
                ("verdict", "fail"), ("exit_code", 1), ("exit_code", False), ("gates_configured", 9),
                ("tool", SECRET), ("version", ""), ("version", SECRET + " /home"), ("schema_version", 2),
                ("problems", [{"flag": None, "path": None, "reason": SECRET}]), ("baseline_commit", "abc"),
                (low, DELETE), (low + ".status", "fail"), (low + ".status", "not_applicable"),
                (low + ".threshold", "60.01"), (low + ".threshold", SECRET), (low + ".threshold", "1e999999999"),
                (low + ".kind", "unknown"), (low + ".scope", "flag:ghost"), (low + ".scope", ["x"]),
                (low, good["checks"][int(drop.split(".")[1])]),
                (drop + ".actual", "20.000"), (drop + ".baseline", "90.00"), (drop + ".status", "fail"),
                (drop + ".status", "not_applicable"), (drop + ".threshold", "-1"),
                (lost + ".actual", "3"), (lost + ".status", "fail"), (lost + ".status", "not_applicable"),
                ("indirect", None), ("indirect.lost", {"a.py": [1]}),
                (branch + ".actual", "99.00"), (branch + ".threshold", "50.01"), (branch + ".status", "fail"),
                (branch + ".status", "not_applicable"), (branch + ".rule", "max"), (branch, DELETE),
                (cells + ".covered", 2), (cells + ".measured", 0), (cells + ".percent", "51.00"),
                (cells + ".status", "fail"), ("scopes.flag:unit.metrics", DELETE)):
            with self.subTest(path=path, value=value):
                self.rejects(build, contract.canonical(edited(path, value, good)), code)

    def test_report_json_hazards(self):
        report, code = self.policy({"flags": {"unit": UNIT}})
        slot = b'"problems": []'
        self.assertEqual(report.count(slot), 1)
        build(report.replace(slot, slot + b', "x": 1'), code)  # the edit itself is not what is refused
        for bad in (b"", b"[]", b"\xef\xbb\xbf" + report, report[:-3], report + b"{}",
                    report.replace(b'"verdict"', b'"verdict": "pass", "verdict"', 1),
                    *(report.replace(slot, slot + b', "x": ' + value) for value in (
                        b"NaN", b"1.5", b'"\\ud800"', b"[" * 100 + b"]" * 100)),
                    b" " * (4 * 1024 * 1024) + report, report.decode()):
            self.rejects(build, bad, code)


class JUnitTests(Rejects):
    def summary(self, *reports):
        return build(junit=reports)["tests"]

    def test_outcomes(self):
        report = (b'<testsuites tests="6" failures="1" errors="1" skipped="1"><testsuite name="s">'
                  b'<testcase classname="c" name="pass"/><testcase classname="c" name="fail"><failure/></testcase>'
                  b'<testcase classname="c" name="error"><error/></testcase>'
                  b'<testcase classname="c" name="skip"><skipped/></testcase>'
                  b'<testcase classname="c" name="flaky"><flakyFailure/></testcase>'
                  b'<testcase classname="c" name="said" status="unknown"/></testsuite></testsuites>')
        self.assertEqual(self.summary(report), {"state": "observed", "records": 6, "passed": 1, "failed": 1,
                                                "error": 1, "skipped": 1, "unknown": 2})

    def test_duplicates_and_disagreeing_totals_are_incomplete(self):
        twice = (b'<testsuite name="s"><testcase classname="c" name="a"/>'
                 b'<testcase classname="c" name="a"><failure/></testcase></testsuite>')
        self.assertEqual(self.summary(twice), {"state": "incomplete", "records": 2, "passed": 1, "failed": 1,
                                               "error": 0, "skipped": 0, "unknown": 0})
        self.assertEqual(self.summary(JUNIT, JUNIT + b"\n")["state"], "incomplete")
        self.assertEqual(self.summary(JUNIT.replace(b'tests="2"', b'tests="5"'))["state"], "incomplete")
        both = self.summary(JUNIT, JUNIT.replace(b'"c"', b'"d"'))
        self.assertEqual((both["state"], both["records"]), ("observed", 4))

    def test_zero_records(self):
        self.assertEqual(self.summary(b'<testsuite name="s" tests="0"/>')["state"], "observed")
        self.assertEqual(self.summary(b"<testsuites/>")["state"], "incomplete")
        self.assertIsNone(self.summary())

    def test_unusable(self):
        self.rejects(build, junit=[JUNIT, JUNIT])
        for bad in (b"", b"<coverage/>", JUNIT[:-5], JUNIT + b"<x/>", JUNIT.decode(),
                    b'<!DOCTYPE x [<!ENTITY a "' + SECRET.encode() + b'">]>' + JUNIT,
                    f'<testsuite><testcase name="{SECRET}" status="weird"/></testsuite>'.encode()):
            self.rejects(build, junit=[bad])


class ValidationTests(Rejects):
    BAD: tuple = (
        ("kind", "x"), ("schema_version", True), ("schema_version", 2), ("schema_version", 1.0), ("extra", SECRET),
        ("policy", DELETE), ("identity.project", ""), ("identity.project", "-x"), ("identity.project", "a b"),
        ("identity.project", "a" * 129), ("identity.project", "a\n"), ("identity.project", "\u0661"),
        ("identity.project", 1), ("identity.commit", "A" * 40), ("identity.commit", "a" * 41),
        ("identity.commit", "a" * 40 + "\n"), ("identity.extra", "x"), ("identity", None),
        ("observed_at", "2026-02-30T00:00:00Z"), ("observed_at", "2026-01-01T00:00:60Z"),
        ("observed_at", "0000-01-01T00:00:00Z"), ("observed_at", "2026-01-01 00:00:00Z"),
        ("observed_at", "2026-01-01T00:00:00+00:00"), ("observed_at", 5),
        ("native.exit_code", None), ("native.exit_code", 1), ("native.exit_code", False), ("native.status", "failed"),
        ("native.status", "unknown"), ("native.status", []), ("native", {"status": "failed", "exit_code": 256}),
        ("native", SKIPPED), ("shards.received", 0), ("shards.expected", None), ("shards.state", "unknown"),
        ("shards", {"state": "complete", "expected": 0, "received": 0}), ("shards", PARTIAL),
        ("shards", {"state": "partial", "expected": 1, "received": 1}),
        ("shards", {"state": "unknown", "expected": None, "received": -1}),
        ("scopes", []), ("scopes", {}), ("scopes.2", DELETE), ("scopes.0.name", "total"), ("scopes.0.name", "zz"),
        ("scopes.0.name", "component:"), ("scopes.0.name", "component:_x"), ("scopes.0.name", "flag:zz"),
        ("scopes.1.covered", 4), ("scopes.1.covered", -1), ("scopes.1.covered", True), ("scopes.1.covered", 2.0),
        ("scopes.1.covered", None), ("scopes.1.measured", 10 ** 15 + 1), ("scopes.1.unit", None),
        ("scopes.1.unit", "branches"), ("scopes.1.state", "incomplete"), ("scopes.1.carried_from", BASE),
        ("scopes.1.percent", "66.66"),
        ("scopes.1", {"name": "flag:unit", "unit": None, "state": "missing", "covered": None, "measured": None,
                      "carried_from": None}),  # the policy reported no problem
        ("policy.exit_code", 1), ("policy.exit_code", False), ("policy.verdict", "fail"), ("policy.problems", 1),
        ("policy.checks.fail", 1), ("policy.checks.inconclusive", 1), ("policy.checks.pass", True),
        ("policy.checks.pass", 5000), ("policy.checks.other", 0), ("policy.mode", "x"),
        ("policy.baseline_commit", "x"), ("policy.tool_version", ""), ("policy.tool_version", "a b"), ("policy", None),
        ("tests.records", 4), ("tests.passed", 2), ("tests.unknown", False), ("tests.state", "missing"), ("tests", None),
        ("sources", []), ("sources.0", DELETE), ("sources.0.role", "source"), ("sources.0.role", "policy-report"),
        ("sources.0.sha256", "C" * 64), ("sources.0.sha256", "0" * 64), ("sources.0.bytes", 0),
        ("sources.0.bytes", True), ("sources", list(reversed(sample()["sources"]))),
    )

    def test_sample_is_valid_and_copied(self):
        source = sample()
        result = contract.validate_evidence(source)
        self.assertEqual(result, source)
        result["scopes"][0]["name"] = result["policy"]["checks"]["pass"] = "changed"
        self.assertEqual(source, sample())

    def test_rejections(self):
        for path, value in self.BAD:
            with self.subTest(path=path, value=value):
                self.rejects(contract.validate_evidence, edited(path, value))
        for value in (None, [], "x", 1, {1: 2}):
            self.rejects(contract.validate_evidence, value)

    def test_carried_needs_a_problem_and_a_baseline(self):
        evidence = edited("scopes.1", {"name": "flag:unit", "unit": "lines", "state": "carried", "covered": None,
                                       "measured": None, "carried_from": BASE})
        self.rejects(contract.validate_evidence, evidence)
        evidence["policy"].update(problems=1, verdict="inconclusive", exit_code=1)
        self.rejects(contract.validate_evidence, evidence)
        evidence["policy"]["baseline_commit"] = BASE
        self.assertEqual(contract.gate({**evidence, "tests": GREEN}), "policy_inconclusive")
        for path, value in (("carried_from", None), ("covered", 1), ("name", "component:unit")):
            self.rejects(contract.validate_evidence, edited("scopes.1." + path, value, evidence))

    def test_scope_limit(self):
        base = sample()
        row = base["scopes"][0]
        rows = [{**row, "name": f"component:{n:03}"} for n in range(511)] + [base["scopes"][2]]
        self.assertEqual(len(contract.validate_evidence({**base, "scopes": rows})["scopes"]), 512)
        rows.insert(511, {**row, "name": "component:999"})
        self.rejects(contract.validate_evidence, {**base, "scopes": rows})

    def test_json_hazards(self):
        text = contract.canonical(sample())
        count = b'"measured":3'
        for bad in (b"", b"null", b"[]", b"\xef\xbb\xbf" + text, text.decode("ascii").encode("utf-16"),
                    text + b"x", text[:-1], b"\xff" + text, text.decode("ascii"),
                    text.replace(b'"kind":', b'"kind":"x","kind":', 1),
                    text.replace(b'"project":', b'"project":"x","project":', 1),
                    *(text.replace(count, b'"measured":' + value) for value in (
                        b"3.0", b"3e0", b"NaN", b"Infinity", b"true", b"9" * 100000)),
                    text.replace(b'"calc"', b'"\\ud800"'), text.replace(b'"kind"', b'"\\udfff"'),
                    text.replace(b'"calc"', b'"' + SECRET.encode() + b' "'),
                    text.replace(b'"policy":{', b'"policy":' + b"[" * 200000 + b"{"),
                    b"[" * 500000, b'{"a":' * 100000, b'"' + b'\\"' * 400000, b'"' * 500001,
                    text + b" " * (contract.MAX_BYTES + 1 - len(text))):
            self.rejects(contract.parse_evidence, bad)

    def test_equivalent_text_has_one_digest(self):
        value = sample()
        text = json.dumps(dict(reversed(list(value.items()))), indent=3).encode()
        padded = text + b" " * (contract.MAX_BYTES - len(text))
        self.assertEqual(contract.parse_evidence(padded), value)
        expected = hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        self.assertEqual(contract.evidence_digest(contract.parse_evidence(padded)), expected)
        self.assertNotEqual(contract.evidence_digest(edited("scopes.1.covered", 1)), expected)
        self.rejects(contract.evidence_digest, edited("scopes.1.covered", 9))
        self.rejects(contract.canonical, {"x": float("nan")})
        self.rejects(contract.canonical, {"x": object()})

    def test_percent(self):
        for covered, measured, expected in ((0, 0, None), (0, 3, "0.00"), (2, 3, "66.66"), (3, 3, "100.00"),
                                            (99999, 100000, "99.99"), (10 ** 15 - 1, 10 ** 15, "99.99"), (1, 8, "12.50")):
            self.assertEqual(contract.percent(covered, measured), expected)
        for bad in ((1, 0), (4, 3), (-1, 3), (True, 3), (1.0, 3), (None, 3), (0, 10 ** 15 + 1)):
            self.rejects(contract.percent, *bad)


GREEN = {"state": "observed", "records": 3, "passed": 2, "failed": 0, "error": 0, "skipped": 1, "unknown": 0}


class GateTests(Rejects):
    TABLE = (
        # native, mode, verdict, passes, shards, test failures, gate; earlier rules win over later ones
        ("failed", "strict", "pass", 1, "complete", None, "native_failed"),
        ("failed", None, None, None, "partial", None, "native_failed"),
        ("unknown", "strict", "pass", 1, "complete", None, "native_unverified"),
        ("skipped", None, None, None, "unknown", None, "skipped"),
        ("passed", None, None, None, "complete", None, "policy_unavailable"),
        ("passed", None, None, None, "partial", None, "policy_unavailable"),
        ("passed", "advisory", "pass", 1, "complete", None, "advisory_only"),
        ("passed", "advisory", "fail", 0, "partial", None, "advisory_only"),
        ("passed", "strict", "fail", 3, "complete", None, "policy_failed"),
        ("passed", "strict", "fail", 3, "partial", None, "policy_failed"),
        ("passed", "strict", "inconclusive", 3, "complete", None, "policy_inconclusive"),
        ("passed", "strict", "pass", 0, "complete", None, "no_applicable_gate"),
        ("passed", "strict", "pass", 0, "partial", None, "no_applicable_gate"),
        ("passed", "strict", "pass", 1, "partial", None, "policy_inconclusive"),
        ("passed", "strict", "pass", 1, "unknown", None, "passed"),
        ("passed", "strict", "pass", 1, "complete", None, "passed"),
        ("passed", "strict", "pass", 1, "complete", 0, "passed"),
        ("passed", "strict", "pass", 1, "complete", 0, True, "tests_incomplete"),
        ("passed", "strict", "pass", 1, "complete", 1, "tests_contradict_native"),
        ("passed", None, None, None, "partial", 2, "tests_contradict_native"),
        ("passed", "strict", "fail", 1, "complete", 1, "tests_contradict_native"),
        ("failed", "strict", "pass", 1, "complete", 1, "native_failed"),
        ("unknown", "strict", "pass", 1, "complete", 1, "native_unverified"),
    )

    def test_every_branch(self):
        for *facts, expected in self.TABLE:
            with self.subTest(facts=facts):
                self.assertEqual(contract.gate_from_facts(*facts), expected)
        self.assertEqual({row[-1] for row in self.TABLE}, set(contract.GATES))

    def test_only_these_fact_combinations_pass(self):
        passing = {(native, mode, verdict, passes, shards, failures)
                   for native in contract.NATIVE_STATES for shards in contract.SHARD_STATES
                   for failures in (None, 0, 1)
                   for mode, verdict, passes in [(None, None, None)] + [
                       (m, v, n) for m in contract.MODES for v in contract.VERDICTS for n in (0, 1)]
                   if contract.gate_from_facts(native, mode, verdict, passes, shards, failures) == "passed"}
        self.assertEqual(passing, {
            ("passed", "strict", "pass", 1, shards, failures) for shards in ("complete", "unknown") for failures in (None, 0)})

    def test_unknown_facts_raise(self):
        good = ("passed", "strict", "pass", 1, "complete", 0)
        for index, values in enumerate(((None, "ok", 0), ("Strict", None, 1), ("ok", None), (None, True, -1, "1"),
                                        (None, "none", 1), (True, -1, "1"))):
            for value in values:
                facts = [*good]
                facts[index] = value
                with self.subTest(facts=facts):
                    self.rejects(contract.gate_from_facts, *facts)

    def test_gate_validates_then_uses_the_facts(self):
        # The sample claims native success beside one failed and one error record.
        self.assertEqual(contract.gate(sample()), "tests_contradict_native")
        self.assertEqual(contract.gate({**sample(), "tests": GREEN}), "passed")
        unknown = {**GREEN, "passed": 1, "unknown": 1}
        self.assertEqual(contract.gate({**sample(), "tests": unknown}), "tests_incomplete")
        self.assertEqual(contract.gate({**sample(), "tests": {**GREEN, "state": "incomplete"}}), "tests_incomplete")
        untested = {**sample(), "tests": None}
        untested["sources"] = [row for row in untested["sources"] if row["role"] != "junit-report"]
        self.assertEqual(contract.gate(untested), "passed")
        self.rejects(contract.gate, edited("policy.checks.fail", 1))


def accepts(schema, value):
    """Only the JSON Schema keywords our schema uses; any other is a KeyError."""
    kinds = {"object": dict, "array": list, "string": str, "integer": int, "null": type(None)}
    rules = {
        "$schema": lambda _: True, "title": lambda _: True, "$comment": lambda _: True, "$defs": lambda _: True,
        "type": lambda names: any(type(value) is kinds[n] for n in ([names] if type(names) is str else names)),
        "const": lambda expected: type(value) is type(expected) and value == expected,
        "enum": lambda options: value in options,
        "pattern": lambda text: type(value) is not str or re.search(re.sub(r"\$$", r"\\Z", text), value) is not None,
        "minimum": lambda least: type(value) is not int or value >= least,
        "maximum": lambda most: type(value) is not int or value <= most,
        "minItems": lambda least: type(value) is not list or len(value) >= least,
        "maxItems": lambda most: type(value) is not list or len(value) <= most,
        "items": lambda item: type(value) is not list or all(accepts(item, v) for v in value),
        "required": lambda names: type(value) is not dict or set(names) <= set(value),
        "additionalProperties": lambda _: type(value) is not dict or set(value) <= set(schema["properties"]),
        "properties": lambda rows: type(value) is not dict or all(
            accepts(rows[key], item) for key, item in value.items() if key in rows),
        "anyOf": lambda options: any(accepts(option, value) for option in options),
        "oneOf": lambda options: sum(accepts(option, value) for option in options) == 1,
        "$ref": lambda ref: accepts(SCHEMA["$defs"][ref.rsplit("/", 1)[1]], value),
    }
    return all([rules[key](rule) for key, rule in schema.items()])


class SchemaAndExampleTests(Rejects):
    # Bad samples the schema cannot refuse: dates, order, uniqueness, sums and cross-section agreement.
    BEYOND_SCHEMA = 25

    def test_enums_and_limits(self):
        props, defs = SCHEMA["properties"], SCHEMA["$defs"]
        scope, policy = defs["scope"]["properties"], defs["policy"]["properties"]
        for listed, known in (
                (props["native"]["properties"]["status"]["enum"], contract.NATIVE_STATES),
                (props["shards"]["properties"]["state"]["enum"], contract.SHARD_STATES),
                (scope["state"]["enum"], contract.SCOPE_STATES), (scope["unit"]["enum"], (*contract.UNITS, None)),
                (policy["mode"]["enum"], contract.MODES), (policy["verdict"]["enum"], contract.VERDICTS),
                (policy["checks"]["required"], contract.CHECKS),
                (defs["tests"]["required"], ("state", "records", *contract.OUTCOMES)),
                (defs["tests"]["properties"]["state"]["enum"], contract.TEST_STATES),
                (defs["source"]["properties"]["role"]["enum"], contract.ROLES)):
            self.assertEqual(sorted(listed, key=str), sorted(known, key=str))
        self.assertEqual((props["scopes"]["maxItems"], defs["count"]["maximum"]),
                         (contract.MAX_SCOPES, contract.MAX_COUNT))

    def test_schema_never_refuses_valid_and_refuses_bad_shapes(self):
        self.assertTrue(accepts(SCHEMA, sample()))
        missed = [path for path, value in ValidationTests.BAD if accepts(SCHEMA, edited(path, value))]
        self.assertEqual(len(missed), self.BEYOND_SCHEMA, missed)

    def test_examples(self):
        for name, gate in (("passed", "passed"), ("carried", "policy_inconclusive"), ("skipped", "skipped")):
            data = (EXAMPLES / f"{name}.json").read_bytes()
            self.assertEqual(contract.gate(contract.parse_evidence(data)), gate)
            self.assertTrue(accepts(SCHEMA, json.loads(data)))

    def test_readme_steps_reproduce_the_examples(self):
        script = re.search(r"```python\n(.*?)```", (EXAMPLES / "README.md").read_text(encoding="utf-8"), re.S)
        assert script is not None
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder).resolve()
            shutil.copytree(EXAMPLES / "project", work / "project")
            policy = [sys.executable, "-m", "coverwhy_policy", "--config", str(work / "project" / "coverwhy.json"),
                      "--json"]
            for name, code, args in (
                    ("passed", 0, ["--commit", "1" * 40, "--save-snapshot", str(work / "base.json")]),
                    ("carried", 1, ["--commit", "2" * 40, "--baseline", str(work / "base.json")])):
                done = subprocess.run([*policy, *args], cwd=ROOT, stdout=subprocess.PIPE, check=False)
                self.assertEqual(done.returncode, code)
                (work / f"{name}-policy.json").write_bytes(done.stdout)
                if name == "passed":
                    (work / "project" / "integration.info").unlink()
            (work / "build.py").write_text(script[1], encoding="utf-8")
            subprocess.run([sys.executable, str(work / "build.py"), str(work)], cwd=ROOT, check=True,
                           stdout=subprocess.PIPE, env={**os.environ, "PYTHONPATH": str(ROOT)})
            for name in ("passed", "carried", "skipped"):
                made, kept = (contract.parse_evidence((where / f"{name}.json").read_bytes())
                              for where in (work, EXAMPLES))
                for evidence in (made, kept):  # these follow the CoverWhy version and checkout line endings
                    if evidence["policy"]:
                        evidence["policy"]["tool_version"] = "x"
                    evidence["sources"] = [row["role"] for row in evidence["sources"]]
                self.assertEqual(made, kept)


if __name__ == "__main__":
    unittest.main()
