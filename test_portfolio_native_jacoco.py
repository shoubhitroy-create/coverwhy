"""Ordinary portfolio review of two independently generated grouped reports."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

import coverwhy_history as history


ROOT = Path(__file__).resolve().parent
ORIGINAL = Path(history.__file__).resolve().parent / "tests/fixtures/jacoco-display-aliases"
SHIPPING = ROOT / "tests/fixtures/jacoco-portfolio-shipping"


class NativeGroupedPortfolio(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        cls.db = cls.root / "history.sqlite"
        cls.history("init", "--db", cls.db)
        specs = {
            "billing-shared": (
                ORIGINAL / "mapping.json",
                [(ORIGINAL / "native-display-groups.xml", 8, 12),
                 (ORIGINAL / "native-display-groups-head.xml", 10, 12),
                 (ORIGINAL / "native-display-groups-expanded.xml", 10, 13)],
            ),
            "shipping": (
                SHIPPING / "mapping.json",
                [(SHIPPING / "base.xml", 9, 13), (SHIPPING / "head.xml", 11, 13)],
            ),
        }
        cls.scopes = {}
        cls.raw_hashes = {}
        for project, (mapping, reports) in specs.items():
            cls.raw_hashes[mapping] = hashlib.sha256(mapping.read_bytes()).hexdigest()
            for i, (report, covered, measured) in enumerate(reports, 1):
                cls.raw_hashes[report] = hashlib.sha256(report.read_bytes()).hexdigest()
                native = ET.parse(report).getroot().find("counter[@type='LINE']").attrib
                if (int(native["covered"]), int(native["covered"]) + int(native["missed"])) != (covered, measured):
                    raise AssertionError("native JaCoCo counter disagrees with expected fixture")
                derived = cls.history("jacoco-scope", "--coverage", report,
                                      "--jacoco-mapping", mapping, "--collection", project)
                scope = cls.scopes.setdefault(project, derived["scope"])
                if derived["scope"] != scope:
                    raise AssertionError("stable native group membership changed unexpectedly")
                cls.record(project, scope, i, report, "jacoco-grouped", mapping)
        # A genuinely absent later shipping observation; no implicit reuse.
        cls.history("record", *cls.context("shipping", cls.scopes["shipping"]),
                    "--run-id", "r3", "--commit", "3"*40, "--observed-at",
                    "2026-01-01T00:00:03Z", "--ci-state", "passed", "--no-reports")
        # Independent, controlled generic line-report project; counts must not blend.
        lcov = cls.root / "python.info"
        lcov.write_text("SF:quote.py\nDA:1,1\nDA:2,0\nLF:2\nLH:1\nend_of_record\n")
        cls.scopes["generic"] = "unit"
        for i in (1, 2, 3):
            cls.record("generic", "unit", i, lcov, "lcov")
        # A separately derived native whole-report series after removing a group.
        mapping = json.loads((ORIGINAL/"mapping.json").read_bytes())
        altmap = cls.root / "one-group-map.json"
        altmap.write_text(json.dumps({"schema": mapping["schema"], "groups":
            [g for g in mapping["groups"] if g["display"][0] == "Billing Core"]}))
        one = ORIGINAL / "native-display-groups-one.xml"
        new = cls.history("jacoco-scope", "--coverage", one, "--jacoco-mapping", altmap,
                          "--collection", "billing-shared")["scope"]
        if new == cls.scopes["billing-shared"]:
            raise AssertionError("membership scope unexpectedly identical")
        cls.record("billing-shared", new, 4, one, "jacoco-grouped", altmap)

    def tearDown(self):
        for file, value in self.raw_hashes.items():
            self.assertEqual(hashlib.sha256(file.read_bytes()).hexdigest(), value)

    @staticmethod
    def invoke(module, *args):
        return subprocess.run([sys.executable, "-B", "-m", module, *map(str, args)],
                              capture_output=True, timeout=30)

    @classmethod
    def history(cls, *args):
        result = cls.invoke("coverwhy_history", *args)
        if result.returncode:
            raise AssertionError(result.stderr.decode())
        return json.loads(result.stdout)

    @classmethod
    def context(cls, project, scope):
        return ("--db", cls.db, "--project", project, "--branch", "main", "--scope", scope)

    @classmethod
    def record(cls, project, scope, n, report, fmt, mapping=None):
        args = ["record", *cls.context(project, scope), "--run-id", f"r{n}", "--commit", str(n)*40,
                "--observed-at", f"2026-01-01T00:00:0{n}Z", "--ci-state", "passed",
                "--complete", "--format", fmt, "--coverage", report]
        if mapping is not None:
            args.extend(("--jacoco-mapping", mapping))
        cls.history(*args)

    @classmethod
    def endpoint(cls, project, unit, head="r2"):
        path = cls.root / (project + "-endpoints-" + head + ".json")
        path.write_text(json.dumps(cls.history("compare", *cls.context(project, cls.scopes[project]),
                                               "--base-run-id", "r1", "--head-run-id", head)))
        return ("--member", project, "main", cls.scopes[project], "-", unit, "r1", head, path)

    @staticmethod
    def cohorts(report):
        return {cohort["unit"]: cohort for cohort in report["coverage_cohorts"]}

    def endpoint_result(self, *args):
        result = self.invoke("coverwhy_portfolio_analytics", *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return self.cohorts(json.loads(result.stdout))

    def test_exact_independent_grouped_cohort_and_generic_line_isolation(self):
        args = (*self.endpoint("billing-shared", "jacoco-group-lines"),
                *self.endpoint("shipping", "jacoco-group-lines"),
                *self.endpoint("generic", "lines"))
        cohorts = self.endpoint_result(*args)
        grouped = cohorts["jacoco-group-lines"]
        self.assertEqual(grouped["expected_members"], 2)
        self.assertEqual((grouped["base"]["covered"], grouped["base"]["measured"]), (17, 25))
        self.assertEqual((grouped["head"]["covered"], grouped["head"]["measured"]), (21, 25))
        self.assertEqual(grouped["delta"]["percentage_points_display"], "16.000000")
        self.assertEqual(cohorts["lines"]["base"]["measured"], 2)
        self.assertEqual(cohorts["lines"]["head"]["covered"], 1)
        # A selection from the other native membership series cannot be treated as an endpoint.
        gap = self.endpoint_result(*self.endpoint("billing-shared", "jacoco-group-lines", "r4"),
                                   *self.endpoint("shipping", "jacoco-group-lines"))["jacoco-group-lines"]
        self.assertEqual(gap["status"], "incomplete_cohort")
        self.assertEqual(gap["unavailable_members"], [{"project": "billing-shared", "status": "missing_endpoint"}])
        self.assertIsNone(gap["delta"])

    def test_unit_requires_exact_group_scope_and_no_flag(self):
        generic = self.endpoint("generic", "jacoco-group-lines")
        grouped = self.endpoint("shipping", "jacoco-group-lines")
        for selection in (generic, (*grouped[:4], "unit-tests", *grouped[5:])):
            result = self.invoke("coverwhy_portfolio_analytics", *selection,
                                 *self.endpoint("billing-shared", "jacoco-group-lines"))
            self.assertEqual(result.returncode, 2)
            self.assertFalse(result.stdout)
        # A grouped report cannot be folded into a generic line cohort.
        wrong = self.endpoint_result(*self.endpoint("shipping", "lines"),
                                     *self.endpoint("generic", "lines"))["lines"]
        self.assertEqual(wrong["status"], "incomplete_cohort")
        self.assertIsNone(wrong["delta"])

    def test_fixed_series_checkpoints_no_group_membership_carry_forward(self):
        members = []
        for project, scope in self.scopes.items():
            path = self.root / (project + "-trend.json")
            path.write_text(json.dumps(self.history("trend", *self.context(project, scope))))
            members.append(dict(project=project, branch="main", scope=scope, flag=None,
                                unit="lines" if project == "generic" else "jacoco-group-lines",
                                format="lcov" if project == "generic" else "jacoco-grouped", history=path.name))
        manifest = self.root / "manifest.json"
        manifest.write_text(json.dumps({"members": members, "checkpoints": [
            {"label": f"checkpoint-{i}", "runs": {project: f"r{i}" for project in self.scopes}}
            for i in (1, 2, 3, 4)]}))
        result = self.invoke("coverwhy_portfolio_trend", manifest)
        self.assertEqual(result.returncode, 0, result.stderr)
        points = [self.cohorts(point) for point in json.loads(result.stdout)["checkpoints"]]
        self.assertEqual(points[0]["jacoco-group-lines"]["totals"]["covered"], 17)
        self.assertEqual(points[1]["jacoco-group-lines"]["totals"]["covered"], 21)
        self.assertEqual(points[1]["jacoco-group-lines"]["delta_from_previous"]["percentage_points_display"], "16.000000")
        self.assertEqual(points[2]["jacoco-group-lines"]["status"], "incomplete_cohort")
        self.assertEqual(points[2]["jacoco-group-lines"]["delta_from_previous"]["status"], "adjacent_checkpoint_incomplete")
        self.assertEqual(points[2]["lines"]["totals"]["covered"], 1)
        self.assertEqual(points[3]["jacoco-group-lines"]["status"], "incomplete_cohort")
        md = self.invoke("coverwhy_portfolio_trend", manifest, "--markdown")
        self.assertEqual(md.returncode, 0, md.stderr)
        self.assertIn(b"JaCoCo group-qualified reported line cohorts", md.stdout)


if __name__ == "__main__":
    unittest.main()
