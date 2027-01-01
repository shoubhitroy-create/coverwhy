"""Exercise actual GCC14 physical-line evidence across distinct local fixtures."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


class NativeGcovPortfolio(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("gcc") or not shutil.which("gcov"):
            raise unittest.SkipTest("native GCC/gcov unavailable")
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.root = Path(temporary.name)
        cls.db = cls.root / "history.sqlite"
        cls.history("init", "--db", cls.db)
        sources = {
            "stock": ("int choose(int x) {\n if (x)\n  return 1;\n return 0;\n}\n",
                      (0, 3, 4)),
            "postage": ("int choose(int x) {\n int charge=2;\n if (x)\n  charge+=3;\n return charge;\n}\n",
                        (0, 5, 5)),
        }
        for project, (source, (old, new, total)) in sources.items():
            work = cls.root / project
            work.mkdir()
            (work / "quote.c").write_text(source)
            (work / "main.c").write_text(
                "int choose(int);\nint main(int argc, char **argv) {\n"
                " if (argc > 1) choose(1);\n return 0;\n}\n")
            cls.native(work, "gcc", "--coverage", "-O0", "-c", "quote.c", "main.c")
            cls.native(work, "gcc", "--coverage", "quote.o", "main.o", "-o", "app")
            for i, count in ((1, old), (2, new)):
                cls.native(work, str(work / "app"), *(("x",) if i == 2 else ()))
                raw = cls.native(work, "gcov", "-j", "-b", "-c", "-t", "quote.c")
                if json.loads(raw).get("format_version") != "2":
                    raise unittest.SkipTest("GCC gcov JSON v2 unavailable")
                rows = json.loads(raw)["files"][0]["lines"]
                if (sum(row["count"] > 0 for row in rows), len(rows)) != (count, total):
                    raise AssertionError("unexpected native producer counts")
                path = work / f"r{i}.json"
                path.write_bytes(raw)
                cls.record(project, i, "gcov-json", path)
                for filename in ("quote.gcda", "main.gcda"):
                    (work / filename).unlink()
        lcov = cls.root / "line.info"
        lcov.write_text("SF:quote.c\nDA:1,1\nDA:2,0\nLF:2\nLH:1\nend_of_record\n")
        cls.record("generic", 1, "lcov", lcov)
        cls.record("generic", 2, "lcov", lcov)
        cls.record("stock", 3, "lcov", lcov)
        cls.record("postage", 3, "gcov-json", cls.root / "postage/r2.json")
        cls.record("generic", 3, "lcov", lcov)

    @classmethod
    def native(cls, work, *args):
        return subprocess.run(args, cwd=work, check=True, capture_output=True, timeout=30).stdout

    @classmethod
    def invoke(cls, module, *args):
        proc = subprocess.run([sys.executable, "-B", "-m", module, *map(str, args)],
                              capture_output=True, timeout=30)
        if proc.returncode:
            raise AssertionError(proc.stderr.decode())
        return proc.stdout

    @classmethod
    def history(cls, *args):
        return cls.invoke("coverwhy_history", *args)

    @classmethod
    def context(cls, project):
        return ("--db", cls.db, "--project", project, "--branch", "main", "--scope", "native-c")

    @classmethod
    def record(cls, project, day, fmt, path):
        cls.history("record", *cls.context(project), "--run-id", f"r{day}",
                    "--commit", str(day)*40, "--observed-at", f"2026-01-01T00:00:0{day}Z",
                    "--ci-state", "passed", "--complete", "--format", fmt, "--coverage", path)

    @classmethod
    def endpoint(cls, project, unit, head="r2"):
        path = cls.root / f"{project}-compare-{head}.json"
        path.write_bytes(cls.history("compare", *cls.context(project),
                                     "--base-run-id", "r1", "--head-run-id", head))
        return ("--member", project, "main", "native-c", "-", unit, "r1", head, path)

    def cohorts(self, result):
        return {row["unit"]: row for row in result["coverage_cohorts"]}

    def test_endpoint_counts_no_unit_blend(self):
        args = (*self.endpoint("stock", "gcov-source-lines"),
                *self.endpoint("postage", "gcov-source-lines"),
                *self.endpoint("generic", "lines"))
        cohorts = self.cohorts(json.loads(self.invoke("coverwhy_portfolio_analytics", *args)))
        self.assertEqual(cohorts["gcov-source-lines"]["base"]["covered"], 0)
        self.assertEqual(cohorts["gcov-source-lines"]["base"]["measured"], 9)
        self.assertEqual(cohorts["gcov-source-lines"]["head"]["covered"], 8)
        self.assertEqual(cohorts["gcov-source-lines"]["delta"]["percentage_points_display"], "88.888889")
        self.assertEqual(cohorts["lines"]["head"]["measured"], 2)
        # A real format switch is not treated as a zero or comparable delta.
        for unit, head in (("gcov-source-lines", "r3"), ("lines", "r2")):
            args = (*self.endpoint("stock", unit, head), *self.endpoint("generic", "lines"))
            affected = self.cohorts(json.loads(self.invoke("coverwhy_portfolio_analytics", *args)))[unit]
            self.assertEqual(affected["status"], "incomplete_cohort")
            self.assertIsNone(affected["delta"])

    def test_checkpoint_counts_and_format_switch_gap(self):
        members = []
        for project in ("stock", "postage", "generic"):
            path = self.root / (project + ".json")
            path.write_bytes(self.history("trend", *self.context(project)))
            members.append(dict(project=project, branch="main", scope="native-c", flag=None,
                                unit="lines" if project == "generic" else "gcov-source-lines",
                                format="lcov" if project == "generic" else "gcov-json",
                                history=path.name))
        path = self.root / "manifest.json"
        path.write_text(json.dumps(dict(members=members, checkpoints=[
            {"label": f"checkpoint-{i}", "runs": {m["project"]: f"r{i}" for m in members}}
            for i in (1, 2, 3)])))
        result = json.loads(self.invoke("coverwhy_portfolio_trend", path))
        points = [self.cohorts(point) for point in result["checkpoints"]]
        self.assertEqual(points[0]["gcov-source-lines"]["totals"]["measured"], 9)
        self.assertEqual(points[1]["gcov-source-lines"]["totals"]["covered"], 8)
        self.assertEqual(points[1]["gcov-source-lines"]["delta_from_previous"]["percentage_points_display"], "88.888889")
        self.assertEqual(points[2]["gcov-source-lines"]["status"], "incomplete_cohort")
        self.assertEqual(points[2]["gcov-source-lines"]["unavailable_members"],
                         [{"project": "stock", "status": "declared_coverage_format_mismatch"}])
        self.assertEqual(points[2]["lines"]["totals"]["measured"], 2)
        self.assertIn(b"GCOV v2 reported physical source-line", self.invoke("coverwhy_portfolio_trend", path, "--markdown"))


if __name__ == "__main__":
    unittest.main()
