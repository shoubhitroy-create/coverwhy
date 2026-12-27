"""Native Cobertura branch aggregate replay and fail-closed controls."""
from pathlib import Path
from xml.etree import ElementTree as ET
import unittest

from coverwhy_branch_diff import compare_changed_branches, evaluate_changed_branch_threshold
from coverwhy_cobertura_branch import parse_cobertura_branch_lines
from cobertura import parse_cobertura

FIX = Path(__file__).parent / "examples/branch-line-adapters"


def native(side="head"):
    return (FIX / (side + ".xml")).read_bytes()


def modified(mutate):
    root = ET.fromstring(native())
    mutate(root)
    return ET.tostring(root, encoding="utf-8")


def branch(root):
    return root.find(".//class/lines/line[@branch='true']")


class CoberturaBranchTests(unittest.TestCase):
    def compare(self, data, **kw):
        return compare_changed_branches(data, "cobertura", (FIX/"patch.diff").read_text(), source_root=FIX, **kw)

    def test_actual_coveragepy_export(self):
        r = self.compare(native())
        self.assertEqual(r["metric"], "cobertura_condition_outcome_aggregates")
        self.assertEqual(r["status"], "complete")
        self.assertEqual(r["counts"], dict(covered=1, missed=1, branchless_lines=1,
                                         unmeasured_lines=0, unknown_lines=0, opaque_files=0))
        self.assertEqual(r["coverage_percent"], "50.00")
        self.assertEqual(evaluate_changed_branch_threshold(r, "50"), "passed")
        self.assertEqual(evaluate_changed_branch_threshold(r, "50.0001"), "failed")
        self.assertEqual(parse_cobertura(native()), parse_cobertura_branch_lines(native())[0])

    def test_actual_archived_coverlet_uses_class_aggregate_not_mirrors(self):
        data = (Path(__file__).parent/"examples/workspace-kits/dotnet/head/TestResults/coverage.cobertura.xml").read_bytes()
        profile, _, result, uncertain = parse_cobertura_branch_lines(data)
        self.assertEqual(profile.notes, ())
        self.assertEqual(profile.incomplete, ())
        self.assertEqual(uncertain, frozenset())
        self.assertEqual(result["Shop/Cart.cs"], {17:(1,1),28:(2,2)})
        self.assertEqual(result["Shop/Types.cs"], {28:(2,0),29:(2,0)})
        self.assertEqual(sum(c for rows in result.values() for c,_ in rows.values()),9)
        self.assertEqual(sum(c+m for rows in result.values() for c,m in rows.values()),14)
        self.assertEqual(parse_cobertura(data), profile)

    def test_condition_percent_malformed_or_contradictory_rejects(self):
        for raw in ("50%", "50% (1/0)", "50% (3/2)", "0% (1/2)", "50% (1/-2)", "NaN% (1/2)"):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                self.compare(modified(lambda root, raw=raw:branch(root).set("condition-coverage",raw)))

    def test_integer_truncation_and_exact_threshold(self):
        def mutate(root):
            branch(root).set("condition-coverage","66% (2/3)")
            root.set("branches-covered","2")
            root.set("branches-valid","3")
            root.set("branch-rate","0.6666")
        r = self.compare(modified(mutate))
        self.assertEqual(r["status"],"complete")
        self.assertEqual(r["coverage_percent"],"66.67")
        self.assertEqual(evaluate_changed_branch_threshold(r,"66.67"),"failed")
        self.assertEqual(evaluate_changed_branch_threshold(r,"200/3"),"passed")

    def test_missing_or_false_branch_flag_rejected(self):
        for mode in ("false", "missing", "garbage"):
            def mutate(root, mode=mode):
                x=branch(root)
                if mode=="missing":
                    x.attrib.pop("branch")
                else:
                    x.set("branch",mode)
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                self.compare(modified(mutate))

    def test_branch_flag_without_fraction_rejected(self):
        with self.assertRaises(ValueError):
            self.compare(modified(lambda root:branch(root).attrib.pop("condition-coverage")))

    def test_covered_branch_on_missed_line_rejected(self):
        with self.assertRaises(ValueError):
            self.compare(modified(lambda root:branch(root).set("hits","0")))

    def test_root_malformed_or_contradictory_unverified(self):
        for key,val in (("branches-covered","3"),("branches-valid","-1"),("branch-rate","NaN")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.compare(modified(lambda root, key=key, val=val:root.set(key,val)))
        for key,val in (("branches-valid","4"),("branches-covered","0"),("branch-rate","0.9")):
            with self.subTest(key=key):
                r=self.compare(modified(lambda root, key=key, val=val:root.set(key,val)))
                self.assertEqual(r["status"],"inconclusive")
                self.assertIsNone(r["coverage_percent"])
        r=self.compare(modified(lambda root:root.attrib.pop("branches-valid")))
        self.assertEqual(r["status"],"inconclusive")

    def test_branchless_or_branch_disabled_zero_totals_no_gate(self):
        for explicit in (True,False):
            def mutate(root, explicit=explicit):
                for line in root.findall(".//class/lines/line"):
                    line.attrib.pop("condition-coverage",None)
                    line.attrib.pop("branch",None)
                    if explicit: line.set("branch","false")
                root.set("branches-covered","0")
                root.set("branches-valid","0")
                root.set("branch-rate","0")
            r=self.compare(modified(mutate))
            self.assertEqual(r["status"],"no_measured_changed_branches" if explicit else "inconclusive")
            self.assertIsNone(r["coverage_percent"])
            self.assertEqual(evaluate_changed_branch_threshold(r,"0"),"inconclusive")

    def test_duplicate_branch_aggregates_not_or_or_sum(self):
        def mutate(root):
            import copy
            root.find(".//class/lines").append(copy.deepcopy(branch(root)))
            root.set("branches-covered","2")
            root.set("branches-valid","4")
        r=self.compare(modified(mutate))
        self.assertEqual(r["status"],"inconclusive")
        self.assertEqual(r["counts"]["unknown_lines"],2)
        self.assertIsNone(r["coverage_percent"])

    def test_duplicate_classes_and_multi_root_identity_withheld(self):
        def mutate(root):
            import copy
            root.find(".//classes").append(copy.deepcopy(root.find(".//class")))
            ET.SubElement(root.find("sources"),"source").text="/other"
            root.set("branches-covered","2")
            root.set("branches-valid","4")
        r=self.compare(modified(mutate))
        self.assertEqual(r["status"],"inconclusive")
        self.assertIsNone(r["coverage_percent"])

    def test_method_mirror_is_not_additional_branch_outcomes(self):
        def mutate(root):
            import copy
            method=ET.SubElement(root.find(".//class/methods"),"method")
            lines=ET.SubElement(method,"lines")
            lines.append(copy.deepcopy(branch(root)))
        r=self.compare(modified(mutate))
        self.assertEqual(r["status"],"complete")
        self.assertEqual((r["counts"]["covered"],r["counts"]["missed"]),(1,1))

    def test_method_only_branch_bound_cannot_be_hidden(self):
        def mutate(root):
            import copy
            method=ET.SubElement(root.find(".//class/methods"),"method")
            lines=ET.SubElement(method,"lines")
            copied=copy.deepcopy(branch(root))
            copied.set("number","3")
            lines.append(copied)
        r=self.compare(modified(mutate))
        self.assertEqual(r["status"],"inconclusive")
        self.assertEqual(r["counts"]["unknown_lines"],2)

    def test_unknown_report_path_not_suffix_guess(self):
        r=self.compare(modified(lambda root: root.find(".//class").set("filename","other/app.py")))
        self.assertEqual(r["status"],"inconclusive")
        self.assertEqual(r["counts"]["unknown_lines"],2)

    def test_utf8_and_utf16_native_aggregate_preserved(self):
        xml=ET.tostring(ET.fromstring(native()),encoding="utf-16")
        self.assertEqual(self.compare(xml)["status"],"complete")
