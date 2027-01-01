"""Ordinary Go JSON-to-JUnit conversion, including repeated executions."""

import importlib.util
import json
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path


_CONVERTER = Path(__file__).resolve().parent / "integrations/non-github-kit/go_test_to_junit.py"
_SPEC = importlib.util.spec_from_file_location("go_test_to_junit", _CONVERTER)
GO_JUNIT = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(GO_JUNIT)


class GoJUnitConverter(unittest.TestCase):
    @staticmethod
    def convert(*events):
        raw = "\n".join(json.dumps(event) for event in events)
        return ET.fromstring(GO_JUNIT.convert_go_test_json_to_junit(raw))

    def test_repeated_terminal_results_preserve_all_outcomes_and_attempt_output(self):
        def event(action, test, **fields):
            return {"Package": "example.com/p", "Action": action, "Test": test, **fields}

        root = self.convert(
            event("run", "TestRepeat"),
            event("output", "TestRepeat", Output="first fail\n"),
            event("fail", "TestRepeat", Elapsed=0.01),
            event("run", "TestRepeat"),
            event("output", "TestRepeat", Output="second fail\n"),
            event("fail", "TestRepeat", Elapsed=0.02),
            event("run", "TestRepeat"),
            event("output", "TestRepeat", Output="third pass\n"),
            event("pass", "TestRepeat", Elapsed=0.0),
            event("output", "TestSkip", Output="first skip\n"),
            event("skip", "TestSkip", Elapsed=0.0),
            event("output", "TestSkip", Output="second skip\n"),
            event("skip", "TestSkip", Elapsed=0.0),
            {"Package": "example.com/p", "Action": "fail", "Elapsed": 0.1},
        )
        suite = root.find("testsuite")
        self.assertEqual(suite.get("tests"), "5")
        self.assertEqual(suite.get("failures"), "2")
        self.assertEqual(suite.get("skipped"), "2")
        self.assertEqual(suite.get("time"), "0.030000")
        repeats = suite.findall("./testcase[@name='TestRepeat']")
        self.assertEqual(len(repeats), 3)
        self.assertTrue(all(case.get("classname") == "example.com/p" for case in repeats))
        self.assertEqual([case.get("time") for case in repeats],
                         ["0.010000", "0.020000", "0.000000"])
        self.assertEqual(repeats[0].find("failure").text, "first fail\n")
        self.assertEqual(repeats[1].find("failure").text, "second fail\n")
        self.assertIsNone(repeats[2].find("failure"))
        skipped = suite.findall("./testcase[@name='TestSkip']")
        self.assertEqual([case.find("skipped").text for case in skipped],
                         ["first skip\n", "second skip\n"])

    def test_absent_elapsed_is_omitted_but_reported_zero_is_preserved(self):
        root = self.convert(
            {"Package": "p/mixed", "Action": "pass", "Test": "TestUnknown"},
            {"Package": "p/mixed", "Action": "pass", "Test": "TestZero", "Elapsed": 0},
            {"Package": "p/mixed", "Action": "skip", "Test": "TestSkipped"},
            {"Package": "p/measured", "Action": "pass", "Test": "TestSlow", "Elapsed": 0.5},
            {"Package": "p/measured", "Action": "pass", "Test": "TestZero", "Elapsed": 0},
            {"Package": "p/unknown", "Action": "fail", "Test": "TestFailed"},
        )
        mixed = root.find("./testsuite[@name='p/mixed']")
        self.assertNotIn("time", mixed.attrib)
        self.assertNotIn("time", mixed.find("./testcase[@name='TestUnknown']").attrib)
        self.assertNotIn("time", mixed.find("./testcase[@name='TestSkipped']").attrib)
        self.assertEqual(mixed.find("./testcase[@name='TestZero']").get("time"), "0.000000")
        measured = root.find("./testsuite[@name='p/measured']")
        self.assertEqual(measured.get("time"), "0.500000")
        self.assertEqual(measured.find("./testcase[@name='TestSlow']").get("time"), "0.500000")
        unknown = root.find("./testsuite[@name='p/unknown']")
        self.assertNotIn("time", unknown.attrib)
        self.assertNotIn("time", unknown.find("testcase").attrib)

    def test_equal_test_names_in_different_packages_stay_separate(self):
        root = self.convert(
            {"Package": "p/b", "Action": "output", "Test": "TestName", "Output": "b detail"},
            {"Package": "p/a", "Action": "output", "Test": "TestName", "Output": "a detail"},
            {"Package": "p/b", "Action": "fail", "Test": "TestName", "Elapsed": 0.1},
            {"Package": "p/a", "Action": "fail", "Test": "TestName", "Elapsed": 0.2},
        )
        self.assertEqual([suite.get("name") for suite in root.findall("testsuite")], ["p/a", "p/b"])
        self.assertEqual([suite.find("testcase/failure").text for suite in root.findall("testsuite")],
                         ["a detail", "b detail"])


if __name__ == "__main__":
    unittest.main()
