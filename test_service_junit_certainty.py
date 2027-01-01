"""Actual producer/service CLI checks for supplied JUnit completeness."""
from __future__ import annotations

import unittest

import coverwhy_service_contract as contract
import test_service_cli as cli


class SuppliedJUnitCertainty(cli.ServiceCase):
    def setUp(self):
        super().setUp()
        (self.root / "src").mkdir()
        self.put("src/app.py", b"def f(x):\n    return x\n\ndef g():\n    return 2\n")
        self.put("unit.info", b"TN:\nSF:src/app.py\nDA:1,1\nDA:2,1\nDA:4,1\nDA:5,0\nLF:4\nLH:3\nend_of_record\n")

    def build(self, junit, *, policy=None, native=("passed", "0"), shard=(1, 1)):
        if policy is None:
            policy = cli.BuildTests.policy(self)
        args = [] if junit is None else ["--junit", self.put("junit.xml", junit)]
        return self.ok(
            "build", "--project", "shop", "--repository", "org/web", "--branch", "main",
            "--commit", cli.A, "--run-id", "r1", "--observed-at", "2026-01-01T00:00:00Z",
            *policy, "--native-status", native[0], "--native-exit", native[1],
            "--shards-expected", shard[0], "--shards-received", shard[1], *args,
        )

    def test_supplied_junit_outcomes(self):
        normal = b'<testsuite tests="1" failures="0"><testcase classname="c" name="ok"/></testsuite>'
        cases = (
            ("absent", None, None, "passed"),
            ("healthy", normal, "observed", "passed"),
            ("explicit zero", b'<testsuite tests="0"/>', "observed", "passed"),
            ("all skipped", b'<testsuite tests="1" skipped="1"><testcase name="ok"><skipped/></testcase></testsuite>',
             "observed", "passed"),
            ("declared failure", normal.replace(b'failures="0"', b'failures="1"'), "incomplete", "tests_incomplete"),
            ("declared error", normal.replace(b'failures="0"', b'errors="1"'), "incomplete", "tests_incomplete"),
            ("missing case", normal.replace(b'tests="1"', b'tests="2"'), "incomplete", "tests_incomplete"),
            ("undeclared empty", b'<testsuites/>', "incomplete", "tests_incomplete"),
            ("duplicate",
             b'<testsuite tests="2"><testcase classname="c" name="ok"/><testcase classname="c" name="ok"/></testsuite>',
             "incomplete", "tests_incomplete"),
            ("unknown accounts for declared failure",
             b'<testsuite tests="1" failures="1"><testcase name="ok" status="unknown"/></testsuite>',
             "observed", "tests_incomplete"),
            ("unknown retry", b'<testsuite tests="1"><testcase name="ok"><flakyFailure/></testcase></testsuite>',
             "observed", "tests_incomplete"),
            ("recorded failure", b'<testsuite tests="1" failures="1"><testcase name="no"><failure/></testcase></testsuite>',
             "observed", "tests_contradict_native"),
        )
        policy = cli.BuildTests.policy(self)
        for name, data, state, gate in cases:
            with self.subTest(name=name):
                evidence = self.build(data, policy=policy)
                self.assertEqual(evidence["policy"]["verdict"], "pass")
                self.assertEqual(None if evidence["tests"] is None else evidence["tests"]["state"], state)
                self.assertEqual(contract.gate(evidence), gate)
                self.assertEqual(contract.gate(contract.parse_evidence(contract.canonical(evidence))), gate)

    def test_precedence_and_compatibility(self):
        incomplete = b'<testsuite tests="1" errors="1"><testcase name="ok"/></testsuite>'
        failed = b'<testsuite tests="2"><testcase name="no"><failure/></testcase></testsuite>'
        strict = cli.BuildTests.policy(self)
        self.assertEqual(contract.gate(self.build(incomplete, policy=strict, native=("failed", "7"))), "native_failed")
        self.assertEqual(contract.gate(self.build(failed, policy=strict)), "tests_contradict_native")
        self.assertEqual(contract.gate(self.build(incomplete, policy=strict, shard=(2, 1))), "policy_inconclusive")
        advisory = cli.BuildTests.policy(self, "90", "--advisory")
        self.assertEqual(contract.gate(self.build(incomplete, policy=advisory)), "advisory_only")
        failing_policy = cli.BuildTests.policy(self, "90")
        self.assertEqual(contract.gate(self.build(incomplete, policy=failing_policy)), "policy_failed")
        # Unknown shard inventory does not change the passed result when
        # there is no supplied JUnit evidence to contradict it.
        self.assertEqual(contract.gate_from_facts("passed", "strict", "pass", 1, "unknown", None), "passed")

    def test_gate_facts_validate_certainty(self):
        facts = ("passed", "strict", "pass", 1, "complete", 0)
        self.assertEqual(contract.gate_from_facts(*facts), "passed")
        self.assertEqual(contract.gate_from_facts(*facts, True), "tests_incomplete")
        for bad in (None, 1, "yes"):
            with self.subTest(invalid=bad), self.assertRaises(contract.ContractError):
                contract.gate_from_facts(*facts, bad)
        with self.assertRaises(contract.ContractError):
            contract.gate_from_facts(*facts[:-1], None, True)


if __name__ == "__main__":
    unittest.main()
