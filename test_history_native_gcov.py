"""History records from actual GCC v2 reports, with local browser verification."""
import gzip
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import coverwhy_history_exchange as exchange

ROOT = Path(__file__).resolve().parent
CONTEXT = ["--project", "calc", "--branch", "main", "--scope", "native-c"]


class NativeGcovHistory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("gcc") or not shutil.which("gcov"):
            raise unittest.SkipTest("native GCC/gcov unavailable")
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.work = Path(tmp.name)
        (cls.work / "stock.c").write_text("int choose(int enabled) {\n    if (enabled)\n"
                                          "        return 1;\n    return 0;\n}\n")
        (cls.work / "main.c").write_text("int choose(int enabled);\n"
                                         "int main(int argc, char **argv) {\n"
                                         "    if (argc > 1)\n        choose(1);\n    return 0;\n}\n")
        cls.native("gcc", "--coverage", "-O0", "-c", "stock.c", "main.c")
        cls.native("gcc", "--coverage", "stock.o", "main.o", "-o", "app")
        for name, args, expected in (("base", (), "0.00% of 4"), ("head", ("x",), "75.00% of 4")):
            cls.native(str(cls.work / "app"), *args)
            summary = cls.native("gcov", "-b", "-c", "stock.c").decode()
            raw = cls.native("gcov", "-j", "-b", "-c", "-t", "stock.c")
            if json.loads(raw).get("format_version") != "2":
                raise unittest.SkipTest("native GCC gcov JSON v2 unavailable")
            if "Lines executed:" + expected not in summary:
                raise AssertionError(summary)
            path = cls.work / (name + (".json" if name == "base" else ".json.gz"))
            path.write_bytes(raw if name == "base" else gzip.compress(raw))
            for filename in ("main.gcda", "stock.gcda"):
                (cls.work / filename).unlink()
            setattr(cls, name, path)
        cls.lcov = cls.work / "stock.info"
        cls.lcov.write_text("SF:stock.c\nDA:1,1\nDA:2,1\nDA:3,1\nDA:4,0\nLF:4\nLH:3\nend_of_record\n")

    @classmethod
    def native(cls, *args):
        proc = subprocess.run(args, cwd=cls.work, check=True, capture_output=True, timeout=30)
        return proc.stdout

    def cli(self, *args):
        proc = subprocess.run([sys.executable, "-B", "-m", "coverwhy_history", *map(str, args)],
                              cwd=ROOT, capture_output=True, text=True, timeout=20)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def make_db(self, name):
        db = self.work / (name + ".sqlite")
        self.cli("init", "--db", db)
        for i, fmt, path in ((1, "gcov-json", self.base), (2, "gcov-json", self.head),
                             (3, "lcov", self.lcov), (4, None, None)):
            options = ("--format", fmt, "--coverage", path, "--reference") if fmt else ("--no-reports",)
            self.cli("record", "--db", db, *CONTEXT, "--run-id", f"r{i}", "--commit", str(i)*40,
                     "--observed-at", f"2026-01-01T00:00:0{i}Z", "--ci-state", "passed",
                     *(["--complete"] if fmt else []), *options)
        return db

    def test_native_zero_and_nonzero_counts_compare_and_mixed_format_gap(self):
        db = self.make_db("native")
        trend = self.cli("trend", "--db", db, *CONTEXT)
        rows = trend["rows"]
        for row, count, display in ((rows[0], 0, "0.000000"), (rows[1], 3, "75.000000")):
            self.assertEqual(row["coverage"], {"state": "observed", "format": "gcov-json",
                                                "files": 1, "covered": count, "measured": 4,
                                                "percentage_display": display})
        self.assertEqual(rows[1]["deltas"]["coverage"]["percentage_points_display"], "75.000000")
        self.assertEqual(rows[2]["deltas"]["coverage"], {"status": "incompatible_coverage_format"})
        self.assertEqual(rows[3]["coverage"], {"state": "not_collected"})
        self.assertEqual(rows[3]["deltas"]["coverage"], {"status": "no_comparable_observation"})
        comparison = self.cli("compare", "--db", db, *CONTEXT, "--base-run-id", "r1", "--head-run-id", "r2")
        self.assertEqual(comparison["deltas"]["coverage"]["covered"], 3)
        self.assertEqual(comparison["deltas"]["coverage"]["measured"], 0)
        baseline = self.cli("baseline", "--db", db, *CONTEXT, "--family", "coverage",
                            "--format", "gcov-json", "--before", "2026-01-01T00:00:03Z")
        self.assertEqual(baseline["observation"]["run_id"], "r2")
        self.assertEqual(baseline["observation"]["coverage"]["format"], "gcov-json")

    def test_exchange_consumes_real_native_history_without_format_coercion(self):
        db = self.make_db("exchange")
        trend = self.cli("trend", "--db", db, *CONTEXT)
        result = exchange.merge_exports([json.dumps(trend).encode()], project="calc", branch="main",
                                        scope="native-c", flag=None, independent_families=True)
        rows = result["runs"]
        self.assertEqual(rows[1]["observation"]["coverage"]["format"], "gcov-json")
        self.assertEqual(rows[1]["deltas"]["coverage"]["percentage_points_display"], "75.000000")
        self.assertEqual(rows[2]["deltas"]["coverage"], {"status": "incompatible_coverage_format"})

    def test_page_validator_accepts_actual_native_history_and_unit(self):
        if not shutil.which("node"):
            self.skipTest("Node unavailable for local page validator")
        db = self.make_db("page")
        trend = self.cli("trend", "--db", db, *CONTEXT, "--until", "2026-01-01T00:00:03Z")
        # Execute the exact page's validation and label function, without DOM
        # rendering or a browser claim. Event handlers are intentionally omitted.
        page = (ROOT / "docs/history.html").read_text().split("<script>", 1)[1]
        functions = page.split('function el(', 1)[0]
        unit = next(line for line in page.splitlines() if line.startswith("const unit="))
        runner = functions + unit + """
const fs = require('fs');
const report = JSON.parse(fs.readFileSync(0, 'utf8'));
validate(report);
console.log(unit(report.rows[1].coverage.format));
"""
        proc = subprocess.run(["node", "-e", runner], input=json.dumps(trend), text=True,
                              capture_output=True, timeout=20)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "reported physical source lines")
