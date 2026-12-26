"""Check saved producer summaries independently of the discovery signatures."""

import json
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from coverwhy_workspace.formats import identify


ROOT = Path(__file__).resolve().parent
KITS = ROOT / "examples" / "workspace-kits"
FIXTURES = ROOT / "tests" / "fixtures"


class WorkspaceKitTests(unittest.TestCase):
    def read(self, path, fmt):
        data = (KITS / path).read_bytes()
        self.assertEqual(identify(data)[0], fmt, path)
        return data

    def test_pytest_coverage_and_junit(self):
        for side, hits, tests in (("base", 3, 1), ("head", 4, 2)):
            data = self.read(f"python/{side}/coverage.json", "coverage-py")
            totals = json.loads(data)["totals"]
            self.assertEqual(
                (totals["covered_lines"], totals["num_statements"]), (hits, 4)
            )
            suite = ET.fromstring(
                self.read(f"python/{side}/reports/junit.xml", "junit")
            )
            self.assertEqual(len(suite.findall(".//testcase")), tests)
            self.assertIsNone(suite.find(".//failure"))
            self.assertIsNone(suite.find(".//error"))
            self.assertIsNone(suite.find(".//skipped"))
            self.assertIsNone(suite.find(".//*[@hostname]"))

    def test_jest_lcov(self):
        for side, hits in (("base", 3), ("head", 4)):
            data = self.read(f"jest/{side}/coverage/lcov.info", "lcov")
            counts = {"LH": 0, "LF": 0}
            for line in data.decode().splitlines():
                key, _, value = line.partition(":")
                if key in counts:
                    counts[key] += int(value)
            self.assertEqual(counts, {"LH": hits, "LF": 4})

    def test_go_coverprofile_statements(self):
        for side, expected in (("base", 2), ("head", 3)):
            data = self.read(f"go/{side}/coverage.out", "go")
            header, *blocks = data.decode().splitlines()
            self.assertEqual(header, "mode: set")
            total = hits = 0
            for block in blocks:
                _, weight, count = block.rsplit(" ", 2)
                total += int(weight)
                if int(count):
                    hits += int(weight)
            self.assertEqual((hits, total), (expected, 3))

    def test_surefire_two_tests(self):
        for side, skipped in (("base", 0), ("head", 1)):
            path = f"java/{side}/target/surefire-reports/TEST-PriceTest.xml"
            suite = ET.fromstring(self.read(path, "junit"))
            self.assertIsNone(suite.find("properties"))
            self.assertEqual(suite.attrib["tests"], "2")
            self.assertEqual(suite.attrib["skipped"], str(skipped))
            self.assertEqual(len(suite.findall("testcase/skipped")), skipped)

    def test_coverlet_reports(self):
        for side, original, hits in (("base", "tests-b", 25), ("head", "merged", 39)):
            data = self.read(
                f"dotnet/{side}/TestResults/coverage.cobertura.xml", "cobertura"
            )
            native = FIXTURES / "cobertura" / "producers" / f"coverlet-{original}.xml"
            self.assertEqual(data, native.read_bytes())
            root = ET.fromstring(data)
            self.assertEqual(root.attrib["lines-covered"], str(hits))
            self.assertEqual(root.attrib["lines-valid"], "51")
