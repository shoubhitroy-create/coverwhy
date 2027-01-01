"""Ordinary selected-job aggregation using actual native producer exports."""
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

from coverwhy_line_aggregate import aggregate_jobs, aggregate_verified_reports, PreviewError


def digest(data):
    return hashlib.sha256(data).hexdigest()


class NativeSelectedJobs(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.root = Path(self.scratch.name)
        self.reports = {}
        self.manifest = {}

    def run_tool(self, *args):
        done = subprocess.run(args, cwd=self.root, capture_output=True, check=False,
                              env={**os.environ, "GOPROXY": "off", "GOSUMDB": "off",
                                   "GOTOOLCHAIN": "local", "GOMAXPROCS": "2",
                                   "PYTHONDONTWRITEBYTECODE": "1"}, timeout=120)
        self.assertEqual(done.returncode, 0, (args, done.stdout, done.stderr))
        return done.stdout

    def add(self, name, data, fmt, config, *paths):
        self.reports[name] = data
        self.manifest[name] = {"format": fmt, "sha256": digest(data),
                               "configuration": digest(config.encode()),
                               "sources": {p: digest((self.root / p).read_bytes()) for p in paths}}

    @unittest.skipUnless(importlib.util.find_spec("coverage"), "coverage.py not installed")
    def test_native_complementary_python_jobs(self):
        (self.root / "calc.py").write_text(
            "def choose(flag):\n    if flag:\n        return 1\n    return 0\n")
        for name, flag in (("yes", True), ("no", False)):
            (self.root / "run.py").write_text(f"from calc import choose\nchoose({flag})\n")
            self.run_tool(sys.executable, "-m", "coverage", "run", "--branch", "--include=calc.py", "run.py")
            self.run_tool(sys.executable, "-m", "coverage", "json", "-o", name + ".json")
            data = (self.root / (name + ".json")).read_bytes()
            raw = json.loads(data)["files"]["calc.py"]
            self.assertEqual(raw["summary"]["covered_lines"], 3)
            self.add(name, data, "coverage-py", "coverage branch include=calc.py", "calc.py")
        out = aggregate_jobs(self.reports, self.manifest, self.root)
        self.assertEqual(out["coverage"], aggregate_verified_reports(
            {name: {name: data} for name, data in self.reports.items()},
            {name: "coverage-py" for name in self.reports}, self.root,
            expected_counts={name: 1 for name in self.reports}, inventory_complete=True))
        self.assertEqual(out["overlap"], ["calc.py"])
        self.assertEqual(out["coverage"]["line_subset"]["native"]["measured"], 4)
        self.assertEqual(out["coverage"]["line_subset"]["native"]["covered"], 4)
        self.assertEqual(out["metrics"]["coverage-py"]["branches"]["covered"], 2)
        self.assertEqual(out["metrics"]["coverage-py"]["branches"]["measured"], 2)
        self.assertIsNone(out["metrics"]["coverage-py"]["functions"])
        self.assertEqual(out, aggregate_jobs(dict(reversed(list(self.reports.items()))),
                                             self.manifest, self.root))
        with self.assertRaises(PreviewError):
            aggregate_jobs({"yes": self.reports["yes"]}, self.manifest, self.root)
        with self.assertRaises(PreviewError):
            aggregate_jobs({"yes": self.reports["yes"], "no": self.reports["yes"]},
                           {"yes": self.manifest["yes"], "no": self.manifest["yes"]}, self.root)
        other_source = {**self.manifest, "no": {**self.manifest["no"],
                        "sources": {"other.py": self.manifest["no"]["sources"]["calc.py"]}}}
        with self.assertRaises(PreviewError):
            aggregate_jobs(self.reports, other_source, self.root)
        changed = {**self.manifest, "no": {**self.manifest["no"], "configuration": digest(b"different run selection")}}
        with self.assertRaises(PreviewError):
            aggregate_jobs(self.reports, changed, self.root)

    @unittest.skipUnless(shutil.which("gcc") and shutil.which("gcov"), "native GCC not installed")
    def test_native_gcc_functions_and_go_statement_partition(self):
        go = os.environ.get("CW_JOB_GO")
        if not go:
            self.skipTest("reviewed local Go toolchain not supplied")
        (self.root / "main.c").write_text(
            "int one(void) { return 1; }\nint two(void) { return 2; }\n"
            "int main(int argc, char **argv) {\n    (void)argv;\n"
            "    return argc > 1 ? one() != 1 : two() != 2;\n}\n")
        self.run_tool("gcc", "--coverage", "-O0", "-c", "main.c", "-o", "main.o")
        self.run_tool("gcc", "--coverage", "main.o", "-o", "runner")
        for name, args in (("c-one", ("yes",)), ("c-two", ())):
            self.run_tool(str(self.root / "runner"), *args)
            data = self.run_tool("gcov", "-j", "-t", "main.gcno")
            raw = json.loads(data)
            if raw.get("format_version") != "2":
                self.skipTest("GCC native v2 JSON function evidence unavailable")
            functions = raw["files"][0]["functions"]
            self.assertEqual(sum(f["execution_count"] > 0 for f in functions), 2)
            self.add(name, data, "gcov-json", "gcc -O0 --coverage", "main.c")
            (self.root / "main.gcda").unlink()
        go_root = self.root / "go"
        go_root.mkdir()
        (go_root / "go.mod").write_text("module example.org/selectedjobs\n\ngo 1.20\n")
        (go_root / "calc.go").write_text("package calc\nfunc One() int {return 1}\nfunc Two() int {return 2}\n")
        (go_root / "calc_test.go").write_text(
            'package calc\nimport "testing"\nfunc TestOne(t *testing.T) { if One()!=1 { t.Fail() } }\n')
        self.run_tool(go, "-C", str(go_root), "test", "-coverprofile=coverage.out", ".")
        # Native Go module name maps explicitly into this selected source root.
        self.add("go-unit", (go_root / "coverage.out").read_bytes(), "go", "go test coverage", "go/calc.go")
        out = aggregate_jobs(self.reports, self.manifest, self.root,
                             path_fixes=[{"from": "example.org/selectedjobs/", "to": "go/"}])
        self.assertEqual(out["overlap"], ["main.c"])
        self.assertEqual(out["coverage"]["by_format"]["go"]["unit"], "statements")
        self.assertEqual(out["coverage"]["by_format"]["go"]["measured"], 2)
        self.assertEqual(out["coverage"]["by_format"]["go"]["covered"], 1)
        self.assertEqual(out["coverage"]["line_subset"]["native"]["measured"],
                         out["coverage"]["by_format"]["gcov-json"]["measured"])
        self.assertEqual(out["metrics"]["gcov-json"]["functions"]["covered"], 3)
        self.assertEqual(out["metrics"]["gcov-json"]["functions"]["measured"], 3)
        self.assertIsNone(out["metrics"]["gcov-json"]["branches"])
        self.assertIsNone(out["metrics"]["go"]["functions"])


if __name__ == "__main__":
    unittest.main()
