import json
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from coverwhy import compare, parse, read

ROOT = Path(__file__).parent
BASE = ROOT / "examples/base.out"
HEAD = ROOT / "examples/head.out"


class Coverage(unittest.TestCase):
    def test_scope(self):
        result = compare(read(BASE), read(HEAD))
        self.assertEqual(result["delta_pp"], 40)
        self.assertEqual(result["files"][0]["scope"], "base-only")
        self.assertEqual(result["files"][0]["impact_pp"], 40)

    def test_weighted(self):
        result = parse(["mode: count", "a:1.1,2.2 99 0", "b:1.1,2.2 1 500"])
        self.assertEqual(compare(result, result)["before"], [1, 100])

    def test_duplicates(self):
        for mode in ("set", "count", "atomic"):
            block = "C:/a b.go:1.1,2.2 4 "
            self.assertEqual(parse(["mode: " + mode, block+"0", block+"1", block+"1"]),
                             {"C:/a b.go": (4, 4)})

    def test_invalid(self):
        for lines in [[], ["bad"], ["mode: set"], ["mode: count", "bad"],
                      ["mode: set", "a:2.1,1.1 1 1"], ["mode: set", "a:1.1,2.2 0 0"],
                      ["mode: set", "a:1.1,2.2 1 1", "a:1.1,2.2 2 0"]]:
            with self.assertRaises(ValueError):
                parse(lines)

    def test_identity(self):
        p = read(BASE)
        self.assertEqual(compare(p, p)["files"], [])

    def test_regression(self):
        self.assertEqual(compare({"a": (4, 4)}, {"a": (3, 4)})["delta_pp"], -25)

    def test_accounting(self):
        rng = random.Random(42)

        def profile():
            return {i: (rng.randint(0, n), n) for i, n in enumerate(
                rng.choices(range(1, 100), k=rng.randint(1, 20)))}
        for _ in range(1000):
            a, b = profile(), profile()
            r = compare(a, b)
            self.assertAlmostEqual(sum(row["impact_pp"] for row in r["files"]), r["delta_pp"])
            self.assertAlmostEqual(r["delta_pp"], -compare(b, a)["delta_pp"])

    def test_cli(self):
        for target, status in [(HEAD, 1), (BASE, 0), (ROOT/"missing.out", 2)]:
            run = subprocess.run([sys.executable, str(ROOT/"coverwhy.py"), str(BASE),
                                  str(target), "--json", "--strict-scope"],
                                 capture_output=True, text=True)
            self.assertEqual(run.returncode, status)
            if status != 2:
                self.assertEqual(json.loads(run.stdout)["scope_changed"], bool(status))

    def test_normalize_separators_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            windows = Path(tmp) / "windows.out"
            windows.write_text(BASE.read_text(encoding="utf-8").replace("/", chr(92)),
                               encoding="utf-8")
            command = [sys.executable, str(ROOT/"coverwhy.py"), str(BASE),
                       str(windows), "--strict-scope"]
            exact = subprocess.run(command + ["--json"], capture_output=True, text=True)
            self.assertEqual(exact.returncode, 1)
            report = json.loads(exact.stdout)
            self.assertTrue(report["scope_changed"])
            self.assertEqual(len(report["files"]), 4)
            normalized = subprocess.run(command + ["--json", "--normalize-separators"],
                                        capture_output=True, text=True)
            self.assertEqual(normalized.returncode, 0, normalized.stderr)
            report = json.loads(normalized.stdout)
            self.assertFalse(report["scope_changed"])
            self.assertEqual(report["files"], [])
            self.assertEqual(report["before"], [8, 20])
            self.assertEqual(report["after"], [8, 20])
            rendered = subprocess.run(command + ["--normalize-separators"],
                                      capture_output=True, text=True)
            self.assertEqual(rendered.returncode, 0, rendered.stderr)
            self.assertEqual(len(rendered.stdout.splitlines()), 1)

    def test_normalize_separators_keeps_case_and_drive_letters(self):
        base = {"C:/src/Foo.go": (1, 2), "D:/src/bar.go": (2, 2)}
        head = {r"C:\src\foo.go": (1, 2), r"E:\src\bar.go": (2, 2)}
        report = compare(base, head, normalize_separators=True)
        self.assertTrue(report["scope_changed"])
        self.assertEqual(len(report["files"]), 4)
        self.assertEqual(report["before"], report["after"])
        self.assertIn(r"C:\src\foo.go", head)

    def test_normalize_separators_collision_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            collision = Path(tmp) / "collision.out"
            collision.write_text("mode: set\n"
                                 "app/a.go:1.1,2.2 1 1\n"
                                 "app\\a.go:1.1,2.2 1 0\n", encoding="utf-8")
            for base, head in [(collision, BASE), (BASE, collision)]:
                with self.subTest(base=base):
                    command = [sys.executable, str(ROOT/"coverwhy.py"),
                               str(base), str(head), "--json"]
                    exact = subprocess.run(command, capture_output=True, text=True)
                    self.assertEqual(exact.returncode, 0)
                    normalized = subprocess.run(command + ["--normalize-separators"],
                                                capture_output=True, text=True)
                    self.assertEqual(normalized.returncode, 2)
                    self.assertIn("collision", normalized.stderr)
                    self.assertIn("app/a.go", normalized.stderr)
                    self.assertEqual(normalized.stdout, "")

    def test_normalize_separators_reports_real_coverage_change(self):
        base = {"C:/src/foo.go": (1, 2)}
        head = {r"C:\src\foo.go": (2, 2)}
        report = compare(base, head, normalize_separators=True)
        self.assertFalse(report["scope_changed"])
        self.assertEqual(report["delta_pp"], 50)
        self.assertEqual(report["files"], [
            {"file": "C:/src/foo.go", "scope": "both",
             "before": [1, 2], "after": [2, 2], "impact_pp": 50.0}
        ])
