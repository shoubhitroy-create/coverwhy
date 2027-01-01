"""Regression against native coverage.py 7.18 XML and cross-format oracle."""
import json
from pathlib import Path
import subprocess
import sys
import unittest

import coverwhy
import diagnose

ROOT = Path(__file__).resolve().parent
FIX = ROOT / "tests" / "fixtures" / "cobertura-relative-scope"


def pair(base_root, head_root, filename="calcs.py"):
    def report(root):
        return (f'<coverage>{root}<packages><package><classes>'
                f'<class filename="{filename}"><lines><line number="1" hits="1"/>'
                '</lines></class></classes></package></packages></coverage>')
    return [coverwhy.parse_profile(report(r), "cobertura") for r in (base_root, head_root)]


def source(label):
    return f"<sources><source>{label}</source></sources>"


class RelativeScope(unittest.TestCase):
    def cli(self, suffix, *args):
        return subprocess.run(
            [sys.executable, str(ROOT / "coverwhy.py"), str(FIX / f"alpha.{suffix}"),
             str(FIX / f"beta.{suffix}"), "--json", *args], cwd=ROOT,
            capture_output=True, text=True, timeout=20,
        )

    def test_native_scope_mismatch_detected_not_a_coverage_gain(self):
        # Native JSON preserves all identities; compare exact observed totals
        # but do not claim the same underlying file based on XML names.
        oracle = self.cli("json", "--strict-scope")
        self.assertEqual(oracle.returncode, 1, oracle.stderr)
        expected = json.loads(oracle.stdout)
        self.assertTrue(expected["scope_changed"])
        self.assertEqual({row["file"]: row["scope"] for row in expected["files"]},
                         {"alpha/calcs.py": "base-only", "beta/calcs.py": "head-only"})
        for options in ((), ("--strict-scope",), ("--max-drop-pp", "0"),
                        ("--min-coverage", "90")):
            with self.subTest(options=options):
                got = self.cli("xml", *options)
                self.assertEqual(got.returncode, int(bool(options)), got.stderr)
                result = json.loads(got.stdout)
                self.assertEqual((result["before"], result["after"]), ([4, 5], [5, 5]))
                self.assertTrue(result["scope_changed"])
                self.assertEqual(result["files"][0]["file"], "calcs.py")
                self.assertEqual(set(result["incomplete"]), {"base", "head"})
                self.assertIn("different relative source roots", result["notes"][0])
                self.assertEqual(diagnose.diagnose(result)["severity"], "caution")

    def test_conservative_relative_labels_only(self):
        for a, b, filename, conflict in (
            ("alpha", "beta", "calcs.py", True),
            (".", "alpha", "calcs.py", True),
            ("pkg/alpha", r"pkg\beta", "calcs.py", True),
            ("alpha", "beta", "alpha/calcs.py", True),  # do not double-prefix
            ("alpha", "alpha", "calcs.py", False),
            ("./pkg/alpha/", r"pkg\alpha", "calcs.py", False),
            ("/build/job/a", "/build/job/b", "calcs.py", False),
            (r"C:\agent\a", r"D:\agent\b", "calcs.py", False),
            ("/build/job/a", "alpha", "calcs.py", False),
            ("../alpha", "beta", "calcs.py", False),
            ("alpha", "beta", "/fixed/source/calcs.py", False),
            ("alpha", "beta", r"C:\fixed\calcs.py", False),
        ):
            with self.subTest(a=a, b=b, filename=filename):
                base, head = pair(source(a), source(b), filename)
                report = coverwhy.compare(base, head)
                self.assertEqual(report["scope_changed"], conflict)
                self.assertEqual("incomplete" in report, conflict)
                self.assertEqual(tuple(base.files), (filename,))
        for unknown in ("", source(""), source("alpha") + source("extra"),
                        source("alpha<extension/>"), source("a" * 4097)):
            with self.subTest(unknown=unknown[:50]):
                report = coverwhy.compare(*pair(unknown, source("beta")))
                self.assertFalse(report["scope_changed"])
                self.assertNotIn("incomplete", report)

    def test_excluded_conflicting_name_no_longer_compared(self):
        base, head = pair(source("alpha"), source("beta"))
        base.files["/fixed/calcs.py"] = head.files["/fixed/calcs.py"] = (1, 1)
        report = coverwhy.compare(base, head, exclude=("calcs.py",))
        self.assertFalse(report["scope_changed"])
        self.assertNotIn("incomplete", report)


if __name__ == "__main__":
    unittest.main()
