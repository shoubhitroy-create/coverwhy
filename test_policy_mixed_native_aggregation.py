"""Actual mixed line-producer policy and explicit measured group inventory."""
from pathlib import Path
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

import test_policy_gcov_json_native as gcov_fixture
import test_policy_jacoco_grouped_native as java_fixture

ROOT = Path(__file__).resolve().parent
GROUPS = ["@group/one/one/@source/", "@group/two/two/@source/"]
FIXES = [{"from": "src/", "to": "python/src/"}, {"from": "main.c", "to": "c/main.c"},
         {"from": GROUPS[0], "to": "one/src/"}, {"from": GROUPS[1], "to": "two/src/"},
         {"from": "demo/", "to": "one/src/demo/"}]
PYTHON_SOURCE = "def answer(x):\n    if x:\n        return 2\n    return 4\n"


def line_count(path):
    root = ET.parse(path).getroot()
    row = next(x.attrib for x in root.findall("counter") if x.attrib["type"] == "LINE")
    return int(row["covered"]), int(row["covered"]) + int(row["missed"])


class MixedNativePolicy(unittest.TestCase):
    def setUp(self):
        if importlib.util.find_spec("coverage") is None:
            self.skipTest("native coverage.py unavailable")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": str(ROOT)}
        self.java = java_fixture.GroupedJacocoNative()
        self.addCleanup(self.java.doCleanups)
        self.java.setUp()
        self.gcov = gcov_fixture.NativeGcovPolicy()
        self.addCleanup(self.gcov.doCleanups)
        self.gcov.setUp()
        self.reports = self.root / "reports"
        self.reports.mkdir()
        self.generate()

    def run_tool(self, args, rc=0, cwd=None):
        result = subprocess.run(list(map(str, args)), cwd=cwd or self.root, env=self.env,
                                capture_output=True, check=False, timeout=45)
        self.assertEqual(result.returncode, rc, (args, result.stdout, result.stderr))
        return result

    def generate(self):
        py = self.root / "python"
        (py / "src").mkdir(parents=True)
        (py / "src/calc.py").write_text(PYTHON_SOURCE)
        for name, value in (("true", True), ("false", False)):
            (py / "run.py").write_text(f"from src.calc import answer\nanswer({value!r})\n")
            self.run_tool([sys.executable, "-m", "coverage", "run", "--branch", "--source=src", "run.py"], cwd=py)
            for format_name, suffix in (("json", ".json"), ("lcov", ".info")):
                self.run_tool([sys.executable, "-m", "coverage", format_name, "-o",
                               self.reports / ("python-" + name + suffix)], cwd=py)
        for name in ("true", "false"):
            totals = json.loads((self.reports / ("python-" + name + ".json")).read_text())["totals"]
            self.assertEqual((totals["covered_lines"], totals["num_statements"]), (3, 4))
        graph = self.gcov.compile("main.c", gcov_fixture.C)
        true = self.gcov.report(graph, "true", ("yes",))
        false = self.gcov.report(graph, "false", rc=1, gzip=True)
        (self.root / "c").mkdir()
        shutil.copyfile(self.gcov.root / "main.c", self.root / "c/main.c")
        shutil.copyfile(true, self.reports / "c-true.json")
        shutil.copyfile(false, self.reports / "c-false.gcov.json.gz")
        for module in ("one", "two"):
            p = self.root / module / "src/demo/Calc.java"
            p.parent.mkdir(parents=True)
            shutil.copyfile(self.java.root / module / "src/demo/Calc.java", p)
        shutil.copyfile(self.java.root / "grouped.xml", self.reports / "java-current.xml")
        shutil.copyfile(self.java.root / "grouped.xml", self.reports / "java-full.xml")
        self.assertEqual(line_count(self.reports / "java-full.xml"), (8, 12))

    def flags(self):
        return {"python": {"format": "coverage-py", "reports": ["reports/python-true.json"]},
                "c": {"format": "gcov-json", "reports": ["reports/c-true.json"]},
                "java": {"format": "jacoco-grouped", "reports": ["reports/java-current.xml"], "expected_reports": 1}}

    def check(self, flags, minimum, rc, *, extras=None, args=()):
        config = {"schema_version": 1, "flags": flags, "path_fixes": FIXES,
                  "project": {"min": minimum}, **(extras or {})}
        (self.root / "coverwhy.json").write_text(json.dumps(config))
        result = self.run_tool([sys.executable, "-B", "-m", "coverwhy_policy", "--config", "coverwhy.json",
                                "--json", *args], rc)
        return json.loads(result.stdout) if result.stdout else result.stderr.decode()

    def assert_total(self, got, counts, verdict):
        scope = got["scopes"]["total"]
        self.assertEqual((scope["covered"], scope["measured"]), counts)
        self.assertEqual(got["verdict"], verdict)

    def test_actual_mixed_native_line_aggregation_and_same_source_overlap(self):
        flags = self.flags()
        components = {"python": {"paths": ["python/**"], "project": {"min": "75"}},
                      "c": {"paths": ["c/**"], "project": {"min": "83.33"}},
                      "java": {"paths": ["one/**", "two/**"], "project": {"min": "66.66"}}}
        got = self.check(flags, "72.72", 0, extras={"components": components})
        self.assert_total(got, (16, 22), "pass")
        self.assertEqual({row["scope"]: row["actual"] for row in got["checks"]},
                         {"total": "72.72", "component:python": "75.00", "component:c": "83.33",
                          "component:java": "66.66"})
        self.assert_total(self.check(flags, "72.73", 1), (16, 22), "fail")
        # Exact equal source line universes: complementary native Python
        # JSON/LCOV and C v2 plain/gzip reports OR hits without double-counting.
        merged = self.flags()
        merged["python-other"] = {"format": "lcov", "reports": ["reports/python-false.info"]}
        merged["c"]["reports"].append("reports/c-false.gcov.json.gz")
        self.assert_total(self.check(merged, "81.81", 0), (18, 22), "pass")
        # Native same-module JaCoCo additional run; separate official CLI
        # merged report is an independent oracle for the same source union.
        self.java.run_tool([self.java.java, f"-javaagent:{self.java.agent}=destfile=one-false.exec,append=false",
                            "-cp", "one/classes", "demo.Calc", "no"])
        self.java.run_tool([self.java.java, "-jar", self.java.cli, "report", "one-false.exec", "--classfiles",
                            "one/classes", "--sourcefiles", "one/src", "--xml", "one-false.xml"])
        self.java.run_tool([self.java.java, "-jar", self.java.cli, "report", "one.exec", "one-false.exec",
                            "--classfiles", "one/classes", "--sourcefiles", "one/src", "--xml", "one-combined.xml"])
        self.assertEqual(line_count(self.java.root / "one-combined.xml"), (5, 6))
        shutil.copyfile(self.java.root / "one-false.xml", self.reports / "java-one-false.xml")
        merged = self.flags()
        merged["java-one-other"] = {"format": "jacoco", "reports": ["reports/java-one-false.xml"]}
        self.assert_total(self.check(merged, "77.27", 0), (17, 22), "pass")

    def test_declared_native_group_inventory_missing_module_without_baseline(self):
        # Generate a genuine partial grouped report using the same official
        # exporter, including just module one; its counters still reconcile.
        harness = self.java.root / "harness/GroupedExport.java"
        source = java_fixture.EXPORTER.replace('new String[] {"one", "two"}', 'new String[] {"one"}')
        source = source.replace('"grouped.xml"', '"grouped-one-only.xml"')
        harness.write_text(source)
        self.java.javac("-cp", self.java.cli, "-d", "harness", "harness/GroupedExport.java")
        self.java.run_tool([self.java.java, "-cp", self.java.cli + os.pathsep + "harness", "GroupedExport"])
        partial = self.java.root / "grouped-one-only.xml"
        self.assertEqual(line_count(partial), (4, 6))
        full = self.reports / "java-full.xml"
        current = self.reports / "java-current.xml"
        flags = self.flags()
        self.assert_total(self.check(flags, "72.72", 0, args=("--save-snapshot", "default.snapshot.json")),
                          (16, 22), "pass")
        shutil.copyfile(partial, current)
        # Compatibility: without declaration or baseline, only observed
        # group counts are scored, and the older snapshot still can detect loss.
        self.assert_total(self.check(flags, "72.73", 0), (12, 16), "pass")
        self.assert_total(self.check(flags, "72.73", 1, args=("--baseline", "default.snapshot.json")),
                          (12, 16), "inconclusive")
        flags["java"]["expected_groups"] = GROUPS
        got = self.check(flags, "72.73", 1)
        self.assert_total(got, (12, 16), "inconclusive")
        self.assertIsNone(got["checks"][0]["actual"])
        self.assertIn("missing 1 (@group/two/two/@source/)", json.dumps(got["problems"]))
        shutil.copyfile(full, current)
        got = self.check(flags, "72.72", 0, args=("--save-snapshot", "declared.snapshot.json"))
        self.assert_total(got, (16, 22), "pass")
        default = json.loads((self.root / "default.snapshot.json").read_text())
        declared = json.loads((self.root / "declared.snapshot.json").read_text())
        self.assertNotEqual(default["config_digest"], declared["config_digest"])
        self.assertNotEqual(default["config_identity"]["flags"]["java"]["report_spec_sha256"],
                            declared["config_identity"]["flags"]["java"]["report_spec_sha256"])
        # Expected groups are a set, but are bound into report selection identity.
        flags["java"]["expected_groups"] = list(reversed(GROUPS))
        self.assert_total(self.check(flags, "72.72", 0, args=("--baseline", "declared.snapshot.json")),
                          (16, 22), "pass")
        flags["java"]["expected_groups"] = GROUPS[:1]
        got = self.check(flags, "0", 1)
        self.assertIn("unexpected 1 (@group/two/two/@source/)", json.dumps(got["problems"]))
        flags["java"]["expected_groups"] = GROUPS
        got = self.check(flags, "0", 1, extras={"ignore": ["two/**"]})
        self.assertIn("missing 1 (@group/two/two/@source/)", json.dumps(got["problems"]))
        flags["java"]["expected_groups"] = ["@group/unknown/@source/"]
        err = self.check(flags, "0", 2)
        self.assertIn("requires explicit mappings", err)
        flags = self.flags()
        flags["python"]["expected_groups"] = GROUPS
        err = self.check(flags, "0", 2)
        self.assertIn("requires distinct full grouped JaCoCo prefixes", err)


if __name__ == "__main__":
    unittest.main()
