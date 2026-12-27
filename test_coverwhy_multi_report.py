"""Focused independent contract checks for same-scope line OR evidence."""
import json
import unittest
from unittest.mock import patch

from coverwhy_multi_report import merge_line_reports


def py_profile(files, *, branch=False, version="7.18.1"):
    return json.dumps({"meta": {"format": 3, "version": version, "branch_coverage": branch},
                       "files": {name: {"executed_lines": on, "missing_lines": off, "excluded_lines": ex}
                                 for name, (on, off, ex) in files.items()}})


def lcov(path, hits):
    lines = [f"SF:{path}"] + [f"DA:{line},{hit}" for line, hit in hits.items()]
    return "\n".join(lines + [f"LF:{len(hits)}", f"LH:{sum(bool(h) for h in hits.values())}", "end_of_record"]) + "\n"


def cobre(path, hits):
    covered = sum(bool(h) for h in hits.values())
    lines = "".join(f'<line number="{n}" hits="{h}"/>' for n, h in hits.items())
    return (f'<coverage lines-valid="{len(hits)}" lines-covered="{covered}"><packages><package name="p">'
            f'<classes><class name="A" filename="{path}"><lines>{lines}</lines></class></classes>'
            '</package></packages></coverage>')


class MultiReport(unittest.TestCase):
    def merge(self, reports, fmt="coverage-py", **options):
        return merge_line_reports(reports, fmt, same_revision_and_config=True, **options)

    def test_same_universe_all_three_formats(self):
        a = {1: 1, 2: 0, 3: 0}
        b = {1: 0, 2: 1, 3: 0}
        def p(hits):
            return py_profile({"a.py": ([k for k, v in hits.items() if v], [k for k, v in hits.items() if not v], [])})
        for fmt, fn in (("coverage-py", p), ("lcov", lambda h: lcov("a.py", h)),
                        ("cobertura", lambda h: cobre("a.py", h))):
            with self.subTest(fmt=fmt):
                result = self.merge([fn(a), fn(b)], fmt)
                self.assertTrue(result["complete"])
                self.assertEqual((result["exact_covered"], result["exact_measured"]), (2, 3))
                self.assertEqual(result["covered_ids"], [["a.py", 1], ["a.py", 2]])
                self.assertEqual(result, self.merge([fn(b), fn(a), fn(a)], fmt))

    def test_missing_line_not_silently_credited(self):
        r = self.merge([lcov("a.py", {1: 1, 2: 1}), lcov("a.py", {1: 0})], "lcov")
        self.assertFalse(r["complete"])
        self.assertEqual((r["observed_covered_lower_bound"], r["observed_distinct_lines"]), (2, 2))
        self.assertEqual(r["scope_disagreement_ids"], [["a.py", 2]])
        self.assertIsNone(r["exact_measured"])

    def test_path_alignment_requires_explicit_prefix(self):
        reports = [lcov("/build/a/src/a.py", {1: 1}), lcov("/build/b/src/a.py", {1: 0})]
        no_root = self.merge(reports, "lcov")
        self.assertFalse(no_root["complete"])
        self.assertEqual(no_root["observed_distinct_lines"], 2)
        result = self.merge(reports, "lcov", report_roots=["/build/a", "/build/b"])
        self.assertTrue(result["complete"])
        self.assertEqual(result["covered_ids"], [["src/a.py", 1]])
        wrong_root = self.merge(reports, "lcov", report_roots=["/build/ab", "/build/b"])
        self.assertFalse(wrong_root["complete"])
        self.assertEqual(wrong_root["observed_distinct_lines"], 2)

    def test_lexical_collision_refused(self):
        duplicate = lcov("src/a.py", {1: 1}) + lcov("./src/a.py", {1: 0})
        with self.assertRaises(ValueError):
            self.merge([duplicate, lcov("src/a.py", {1: 1})], "lcov")
        traversal = lcov("src/../a.py", {1: 1})
        with self.assertRaises(ValueError):
            self.merge([traversal, traversal], "lcov")

    def test_explicit_separator_normalization(self):
        a = lcov(r"C:\build\a.py", {1: 1})
        b = lcov("C:/build/a.py", {1: 0})
        r = self.merge([a, b], "lcov", report_roots=["C:/build", "C:/build"], normalize_separators=True)
        self.assertTrue(r["complete"])
        self.assertEqual(r["covered_ids"], [["a.py", 1]])

    def test_no_attestation_no_exact_gate(self):
        a = lcov("a.py", {1: 1})
        r = merge_line_reports([a, a], "lcov")
        self.assertFalse(r["complete"])
        self.assertEqual(r["observed_covered_lower_bound"], 1)
        self.assertIsNone(r["exact_covered"])

    def test_excluded_scope_disagreement(self):
        a = py_profile({"a.py": ([1], [], [2])})
        b = py_profile({"a.py": ([1], [], [3])})
        r = self.merge([a, b])
        self.assertFalse(r["complete"])
        self.assertEqual(r["scope_disagreement_lines"], 0)
        self.assertIn("shards have different explicitly excluded source-line identities", r["reasons"])

    def test_empty_file_scope_disagreement(self):
        a = py_profile({"a.py": ([1], [], []), "empty.py": ([], [], [])})
        b = py_profile({"a.py": ([1], [], [])})
        r = self.merge([a, b])
        self.assertFalse(r["complete"])
        self.assertIn("shards have different file universes", r["reasons"])

    def test_legacy_unidentifiable_line_cannot_be_credited(self):
        a = json.dumps({"meta":{"version":"7.12.0","format":3},"files":{"a.py":{
            "executed_lines":[1,2],"missing_lines":[3],
            "summary":{"covered_lines":1,"num_statements":2,"missing_lines":1}}}})
        b = py_profile({"a.py": ([3], [1], [])})
        r = self.merge([a, b])
        self.assertFalse(r["complete"])
        self.assertEqual(r["withheld_files"], ["a.py"])
        self.assertEqual(r["covered_ids"], [["a.py", 3]])

    def test_malformed_report_does_not_hide_in_other_shard(self):
        a = cobre("a", {1: 1, 2: 0})
        bad = a.replace('lines-valid="2"', 'lines-valid="3"')
        r = self.merge([a, bad], "cobertura")
        self.assertFalse(r["complete"])
        self.assertIsNone(r["exact_covered"])

    def test_branch_aggregates_never_merged(self):
        a = py_profile({"a.py": ([1], [], [])}, branch=True)
        r = self.merge([a, a])
        self.assertTrue(r["complete"])
        self.assertTrue(r["branch_data_present"])
        self.assertIsNone(r["branch_counts"])
        self.assertEqual(r["branch_merge_status"], "not_merged")

    def test_branch_header_only_remains_unmerged(self):
        a = cobre("a", {1: 1}).replace("<coverage ", '<coverage branches-valid="2" branches-covered="1" branch-rate="0.5" ')
        r = self.merge([a, a], "cobertura")
        self.assertTrue(r["branch_data_present"])
        self.assertIsNone(r["branch_counts"])
        self.assertEqual(r["branch_merge_status"], "not_merged")
        self.assertTrue(r["complete"])

    def test_limits_and_input_contract(self):
        a = lcov("a.py", {1: 1, 2: 0})
        for reports, fmt, opts in [([a], "lcov", {}), ([a, a], "go", {}), ([a,a], "lcov", {"report_roots":[None]}),
                                   ([a,a], "lcov", {"normalize_separators":1})]:
            with self.subTest(fmt=fmt,opts=opts), self.assertRaises(ValueError):
                self.merge(reports, fmt, **opts)
        with patch("coverwhy_multi_report.MAX_REPORT_BYTES", len(a) + 1), self.assertRaises(ValueError):
            self.merge([a, a], "lcov")
        with patch("coverwhy_multi_report.MAX_MERGED_IDENTITIES", 1), self.assertRaises(ValueError):
            self.merge([a, a], "lcov")


if __name__ == "__main__":
    unittest.main()
