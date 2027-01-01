"""Ordinary aliased native JaCoCo group analytics and mapping consistency."""
from hashlib import sha256
import copy
import json
from pathlib import Path
import subprocess
import sys
import unittest
from xml.etree import ElementTree as ET

from coverwhy_java_line_profiles import parse_java_line_profile
from coverwhy_jacoco_group_aliases import analyze, compare, SCHEMA, COMPARE_SCHEMA

ROOT = Path(__file__).resolve().parent
FIX = ROOT / "tests/fixtures/jacoco-display-aliases"


class JaCoCoDisplayAliases(unittest.TestCase):
    def setUp(self):
        self.raw = (FIX / "native-display-groups.xml").read_bytes()
        self.mapping = (FIX / "mapping.json").read_bytes()

    def test_native_group_display_names_keep_equal_source_names_distinct(self):
        # Policy's ordinary grouped parser is intentionally unchanged.
        with self.assertRaisesRegex(ValueError, "portable explicit group"):
            parse_java_line_profile(self.raw, "jacoco", grouped_paths=True)
        result = analyze(self.raw, self.mapping)
        self.assertEqual(result["schema"], SCHEMA)
        self.assertEqual(result["report_sha256"], sha256(self.raw).hexdigest())
        self.assertEqual(result["mapping_provenance"], "caller_declared_exact_display_hierarchies")
        self.assertTrue(result["advisory_only"])
        self.assertFalse(result["policy_evaluated"])
        self.assertFalse(result["source_root_verified"])
        self.assertFalse(result["execution_isolation_verified"])
        expected_lines = {"covered": 4, "measured": 6, "status": "observed"}
        expected_branches = {"covered": 1, "measured": 2, "status": "observed"}
        self.assertEqual(result["files"], [
            {"group_alias": ["billing", "classes"], "source_label": "demo/Calc.java",
             "lines": expected_lines, "branches": expected_branches},
            {"group_alias": ["shared", "classes"], "source_label": "demo/Calc.java",
             "lines": expected_lines, "branches": expected_branches},
        ])
        self.assertEqual(len(result["groups"]), 4)
        for group in result["groups"]:
            self.assertEqual(group["lines"], expected_lines)
            self.assertEqual(group["branches"], expected_branches)
        self.assertEqual(result["totals"], {
            "lines": {"covered": 8, "measured": 12, "status": "observed"},
            "branches": {"covered": 2, "measured": 4, "status": "observed"},
        })

    def test_execution_metrics_follow_native_instruction_and_method_counters(self):
        # The native controlled report contains one class per module:
        # constructor not run, pick and main run. Physical line record
        # instruction totals must agree with sourcefile/group summaries.
        raw = ET.fromstring(self.raw)
        classes, sources = list(raw.iter("class")), list(raw.iter("sourcefile"))
        self.assertEqual((len(classes), len(sources)), (2, 2))
        for cls, source in zip(classes, sources):
            methods = {node.attrib["name"]: next(
                (int(c.attrib["covered"]), int(c.attrib["missed"]))
                for c in node.findall("counter") if c.attrib["type"] == "METHOD")
                for node in cls.findall("method")}
            self.assertEqual(methods, {"<init>": (0, 1), "pick": (1, 0), "main": (1, 0)})
            instructions = (
                sum(int(line.attrib["ci"]) for line in source.findall("line")),
                sum(int(line.attrib["ci"]) + int(line.attrib["mi"]) for line in source.findall("line")))
            self.assertEqual(instructions, (12, 17))
        default = analyze(self.raw, self.mapping)
        self.assertNotIn("instructions", default["totals"])
        self.assertNotIn("methods", default["totals"])
        actual = analyze(self.raw, self.mapping, include_execution_metrics=True)
        expected_instructions = {"covered": 12, "measured": 17, "status": "observed"}
        expected_methods = {"covered": 2, "measured": 3, "status": "observed"}
        for row in actual["files"]:
            self.assertEqual(row["instructions"], expected_instructions)
            self.assertNotIn("methods", row)
        for row in actual["groups"]:
            self.assertEqual(row["instructions"], expected_instructions)
            self.assertEqual(row["methods"], expected_methods)
        self.assertEqual(actual["totals"]["instructions"],
                         {"covered": 24, "measured": 34, "status": "observed"})
        self.assertEqual(actual["totals"]["methods"],
                         {"covered": 4, "measured": 6, "status": "observed"})
        self.assertEqual(actual["totals"]["lines"], default["totals"]["lines"])
        self.assertFalse(actual["policy_evaluated"])
        cli = subprocess.run([sys.executable, "-B", "-m", "coverwhy_jacoco_group_aliases",
                              str(FIX / "native-display-groups.xml"), str(FIX / "mapping.json"),
                              "--execution-metrics"], cwd=ROOT, capture_output=True, check=True)
        self.assertEqual(json.loads(cli.stdout), actual)

    def test_missing_optional_native_method_summary_withholds_affected_groups(self):
        # A controlled reduced-metadata projection of the intact fixture,
        # not claimed to be a new native producer output.
        root = ET.fromstring(self.raw)
        billing = root.find("group/group")
        for counter in billing.findall("counter"):
            if counter.attrib["type"] == "METHOD":
                billing.remove(counter)
        reduced = ET.tostring(root, encoding="utf-8")
        actual = analyze(reduced, self.mapping, include_execution_metrics=True)
        unavailable = {"covered": None, "measured": None, "status": "unavailable"}
        groups = {tuple(group["alias"]): group for group in actual["groups"]}
        self.assertEqual(groups[("billing", "classes")]["methods"], unavailable)
        self.assertEqual(groups[("billing",)]["methods"], unavailable)
        self.assertEqual(actual["totals"]["methods"], unavailable)
        self.assertEqual(groups[("shared",)]["methods"],
                         {"covered": 2, "measured": 3, "status": "observed"})
        self.assertEqual(actual["totals"]["instructions"],
                         {"covered": 24, "measured": 34, "status": "observed"})
        self.assertEqual(actual["totals"]["lines"],
                         {"covered": 8, "measured": 12, "status": "observed"})

    def test_native_group_comparison_preserves_independent_exact_metrics(self):
        head = (FIX / "native-display-groups-head.xml").read_bytes()
        actual = compare(self.raw, self.mapping, head, self.mapping)
        self.assertEqual(actual["schema"], COMPARE_SCHEMA)
        self.assertTrue(actual["advisory_only"])
        self.assertFalse(actual["policy_evaluated"])
        self.assertFalse(actual["scope_identity_verified"])
        self.assertEqual(actual["scope"]["status"], "same_declared_members")
        self.assertEqual(actual["base_only_groups"], [])
        self.assertEqual(actual["head_only_groups"], [])
        expected = {"lines": (8, 12, 10, 12, 50, 3),
                    "branches": (2, 4, 4, 4, 50, 1),
                    "instructions": (24, 34, 28, 34, 200, 17),
                    "methods": (4, 6, 4, 6, 0, 1)}
        for metric, (bc, bm, hc, hm, n, d) in expected.items():
            row = actual["totals"][metric]
            self.assertEqual((row["before"]["covered"], row["before"]["measured"],
                              row["after"]["covered"], row["after"]["measured"]),
                             (bc, bm, hc, hm))
            self.assertEqual(row["covered_change"], hc - bc)
            self.assertFalse(row["denominator_changed"])
            self.assertEqual(row["percentage_point_change"], {"numerator": n, "denominator": d})
        self.assertEqual(len(actual["groups"]), 4)
        for group in actual["groups"]:
            self.assertEqual(group["presence"], "both")
            self.assertEqual(group["metrics"]["lines"]["covered_change"], 1)

    def test_native_group_comparison_reports_denominator_changes_explicitly(self):
        head = (FIX / "native-display-groups-expanded.xml").read_bytes()
        actual = compare(self.raw, self.mapping, head, self.mapping)
        self.assertEqual(actual["scope"]["status"], "same_declared_members")
        expected = {"lines": (2, 1, 400, 39),
                    "instructions": (4, 2, 1100, 153),
                    "methods": (0, 1, -200, 21)}
        for metric, (covered, measured, n, d) in expected.items():
            row = actual["totals"][metric]
            self.assertEqual(row["status"], "denominator_changed")
            self.assertTrue(row["denominator_changed"])
            self.assertEqual((row["covered_change"], row["measured_change"]),
                             (covered, measured))
            self.assertEqual(row["percentage_point_change"], {"numerator": n, "denominator": d})
        billing = next(g for g in actual["groups"] if g["alias"] == ["billing"])
        self.assertEqual(billing["metrics"]["lines"]["measured_change"], 1)
        self.assertEqual(billing["metrics"]["methods"]["measured_change"], 1)
        shared = next(g for g in actual["groups"] if g["alias"] == ["shared"])
        self.assertFalse(shared["metrics"]["lines"]["denominator_changed"])

    def test_missing_and_new_native_groups_do_not_get_root_percentage_comparisons(self):
        one = (FIX / "native-display-groups-one.xml").read_bytes()
        mapping = json.loads(self.mapping)
        mapping["groups"] = [g for g in mapping["groups"] if g["alias"][0] == "billing"]
        one_mapping = json.dumps(mapping).encode()
        for base, bm, head, hm, absence in (
            (self.raw, self.mapping, one, one_mapping, "base_only"),
            (one, one_mapping, self.raw, self.mapping, "head_only"),
        ):
            actual = compare(base, bm, head, hm)
            self.assertEqual(actual["scope"]["status"], "changed_declared_members")
            self.assertEqual(actual[absence + "_groups"], [["shared"], ["shared", "classes"]])
            for row in actual["totals"].values():
                self.assertEqual(row["status"], "scope_changed")
                self.assertIsNone(row["percentage_point_change"])
                self.assertIsNotNone(row["measured_change"])
            shared = next(g for g in actual["groups"] if g["alias"] == ["shared"])
            self.assertEqual(shared["presence"], absence)
            self.assertIsNone(shared["metrics"]["lines"]["covered_change"])
            billing = next(g for g in actual["groups"] if g["alias"] == ["billing"])
            self.assertEqual(billing["scope"]["status"], "same_declared_members")
            self.assertIsNotNone(billing["metrics"]["lines"]["percentage_point_change"])

    def test_compare_preserves_optional_method_unavailable_without_discarding_lines(self):
        root = ET.fromstring((FIX / "native-display-groups-head.xml").read_bytes())
        billing = root.find("group/group")
        for counter in billing.findall("counter"):
            if counter.attrib["type"] == "METHOD":
                billing.remove(counter)
        actual = compare(self.raw, self.mapping, ET.tostring(root, encoding="utf-8"), self.mapping)
        methods = actual["totals"]["methods"]
        self.assertEqual(methods["status"], "unavailable")
        self.assertIsNone(methods["after"]["covered"])
        self.assertIsNone(methods["covered_change"])
        self.assertIsNone(methods["percentage_point_change"])
        self.assertEqual(actual["totals"]["lines"]["covered_change"], 2)

    def test_cli_comparison_replays_unchanged_native_input_reports(self):
        base = FIX / "native-display-groups.xml"
        head = FIX / "native-display-groups-expanded.xml"
        mapping = FIX / "mapping.json"
        head_bytes = head.read_bytes()
        proc = subprocess.run([sys.executable, "-B", "-m", "coverwhy_jacoco_group_aliases",
                               str(head), str(mapping), "--baseline-report", str(base),
                               "--baseline-mapping", str(mapping)],
                              cwd=ROOT, capture_output=True, check=True)
        self.assertEqual(json.loads(proc.stdout),
                         compare(self.raw, self.mapping, head_bytes, self.mapping))
        self.assertEqual(base.read_bytes(), self.raw)
        self.assertEqual(head.read_bytes(), head_bytes)

    def test_mapping_order_is_irrelevant_but_alias_choice_is_explicit(self):
        expected = analyze(self.raw, self.mapping)
        obj = json.loads(self.mapping)
        obj["groups"].reverse()
        self.assertEqual(analyze(self.raw, json.dumps(obj).encode()), expected)
        for row in obj["groups"]:
            if row["alias"][0] == "billing":
                row["alias"][0] = "billing-ui"
        renamed = analyze(self.raw, json.dumps(obj).encode())
        self.assertEqual(renamed["report_sha256"], expected["report_sha256"])
        self.assertEqual(renamed["totals"], expected["totals"])
        self.assertNotEqual(renamed["mapping_sha256"], expected["mapping_sha256"])
        self.assertEqual(renamed["files"][0]["group_alias"], ["billing-ui", "classes"])

    def test_mappings_must_match_observed_hierarchies_and_parents(self):
        original = json.loads(self.mapping)
        missing = copy.deepcopy(original)
        missing["groups"].pop()
        unused = copy.deepcopy(original)
        unused["groups"].append({"display": ["Other"], "alias": ["other"]})
        ambiguous = copy.deepcopy(original)
        ambiguous["groups"][2]["alias"] = ["billing"]
        wrong_parent = copy.deepcopy(original)
        wrong_parent["groups"][1]["alias"] = ["other", "classes"]
        for obj in (missing, unused, ambiguous, wrong_parent):
            with self.subTest(obj=obj):
                with self.assertRaises(ValueError):
                    analyze(self.raw, json.dumps(obj).encode())

    def test_cli_reports_advisory_native_metrics_without_modifying_report(self):
        report = FIX / "native-display-groups.xml"
        result = subprocess.run([sys.executable, "-B", "-m", "coverwhy_jacoco_group_aliases",
                                 str(report), str(FIX / "mapping.json")],
                                cwd=ROOT, capture_output=True, check=True)
        self.assertEqual(json.loads(result.stdout), analyze(self.raw, self.mapping))
        self.assertEqual(report.read_bytes(), self.raw)


if __name__ == "__main__":
    unittest.main()
