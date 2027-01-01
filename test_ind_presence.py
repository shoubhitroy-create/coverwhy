"""Optional JUnit presence gate, independent of pass-to-failure checks."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class PresenceGate(unittest.TestCase):
    def check_pair(self, names, expected, *options):
        with tempfile.TemporaryDirectory() as tmp:
            paths = [Path(tmp) / name for name in ("old.xml", "new.xml")]
            for path, tests in zip(paths, ("ab", names)):
                records = "".join(f'<testcase classname="c" name="{n}"/>' for n in tests)
                path.write_text(f'<testsuite name="s">{records}</testsuite>', encoding="utf-8")
            p = subprocess.run([sys.executable, "-m", "testhealth", *map(str, paths),
                                "--json", *options], text=True, capture_output=True)
            self.assertTrue(p.stdout, p.stderr)
            decision = json.loads(p.stdout)["decision"]
            self.assertEqual((p.returncode, decision["exit_code"]), (expected, expected))

    def test_missing_identity_and_equal_size_replacement(self):
        for names in ("a", "ac"):
            with self.subTest(names=names):
                self.check_pair(names, 1, "--comparable", "--fail-on-missing")

    def test_preserved_and_additional_identities(self):
        for names in ("ab", "abc"):
            self.check_pair(names, 0, "--comparable", "--fail-on-missing")

    def test_uncertainty_takes_precedence(self):
        self.check_pair("a", 2, "--fail-on-missing")
        self.check_pair("aa", 2, "--comparable", "--fail-on-missing")
        self.check_pair("cd", 2, "--comparable", "--fail-on-missing")

    def test_previous_gates_are_unchanged(self):
        self.check_pair("a", 0, "--comparable", "--fail-on-skip", "--fail-on-regression")
