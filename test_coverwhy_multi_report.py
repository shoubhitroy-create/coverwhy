"""Focused independent contract checks for same-scope line OR evidence."""
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from hashlib import sha256
import io
import json
import os
import subprocess
import sys
from pathlib import Path
import tempfile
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


class FlaggedReportInventory(unittest.TestCase):
    def merge(self, reports, observed, expected, fmt="lcov", **kwargs):
        return merge_line_reports(reports, fmt, report_flags=observed,
                                  expected_flags=expected,
                                  same_revision_and_config=True, **kwargs)

    def test_missing_shard_with_identical_file_and_line_universe(self):
        # Old unlabeled merge passes: both present reports are complete in
        # the same universe; there is no evidence of the missing third job.
        a = lcov("src/a.py", {1: 1, 2: 0})
        b = lcov("src/a.py", {1: 0, 2: 1})
        old = merge_line_reports([a, b], "lcov", same_revision_and_config=True)
        self.assertEqual((old["exact_covered"], old["exact_measured"]), (2, 2))
        self.assertTrue(old["complete"])
        self.assertNotIn("flag_inventory", old)
        result = self.merge([a, b], ["unit", "integration"],
                            ["unit", "integration", "browser"])
        self.assertFalse(result["complete"])
        self.assertEqual(result["status"], "inconclusive")
        self.assertIsNone(result["exact_covered"])
        self.assertIsNone(result["exact_measured"])
        self.assertEqual(result["observed_covered_lower_bound"], 2)
        self.assertEqual(result["scope_disagreement_lines"], 0)
        inv = result["flag_inventory"]
        self.assertEqual(inv["missing_flags"], ["browser"])
        self.assertFalse(inv["complete"])
        self.assertFalse(inv["independently_verified"])
        self.assertEqual(inv["carryforward_policy"], "disabled")
        rows = {row["flag"]: row for row in inv["per_flag"]}
        self.assertEqual(rows["unit"]["observed_covered_lines"], 1)
        self.assertEqual(rows["integration"]["observed_distinct_lines"], 2)
        self.assertEqual(rows["browser"]["status"], "missing")
        self.assertIsNone(rows["browser"]["observed_covered_lines"])
        self.assertIsNone(rows["browser"]["observed_distinct_lines"])

    def test_complete_all_three_formats_and_order_invariance(self):
        a, b = {1: 1, 2: 0, 3: 0}, {1: 0, 2: 1, 3: 0}
        def p(hits):
            return py_profile({"a.py": ([n for n,h in hits.items() if h],
                                      [n for n,h in hits.items() if not h], [])})
        for fmt, producer in (("coverage-py", p), ("lcov", lambda h: lcov("a.py", h)),
                              ("cobertura", lambda h: cobre("a.py", h))):
            with self.subTest(fmt=fmt):
                x, y = producer(a), producer(b)
                result = self.merge([x,y], ["z-unit","a-integration"], ["a-integration","z-unit"], fmt)
                self.assertTrue(result["complete"])
                self.assertTrue(result["flag_inventory"]["complete"])
                self.assertEqual((result["exact_covered"], result["exact_measured"]), (2,3))
                self.assertEqual(result, self.merge([y,x],
                    ["a-integration","z-unit"], ["z-unit","a-integration"], fmt))
                self.assertEqual([r["flag"] for r in result["flag_inventory"]["per_flag"]],
                                 ["a-integration","z-unit"])
                self.assertEqual([r["observed_covered_lines"] for r in result["flag_inventory"]["per_flag"]],
                                 [1,1])

    def test_single_present_report_is_missing_not_zero(self):
        report = lcov("a.py", {1:1})
        r = self.merge([report], ["unit"], ["unit","integration"])
        self.assertFalse(r["complete"])
        self.assertEqual(r["flag_inventory"]["missing_flags"], ["integration"])
        self.assertEqual(r["common_measured_lines"], 1)
        self.assertIsNone(r["exact_measured"])
        with self.assertRaises(ValueError):
            merge_line_reports([report], "lcov", same_revision_and_config=True)

    def test_inventory_success_does_not_override_scope_or_parser_uncertainty(self):
        a = lcov("a.py", {1:1,2:0})
        b = lcov("a.py", {1:1})
        r = self.merge([a,b], ["unit","integration"], ["unit","integration"])
        self.assertTrue(r["flag_inventory"]["complete"])
        self.assertFalse(r["complete"])
        self.assertIsNone(r["exact_covered"])
        self.assertIn("shards have different measured line universes", r["reasons"])
        valid = cobre("a.py", {1:1,2:0})
        bad = valid.replace('lines-valid="2"', 'lines-valid="3"')
        r = self.merge([valid,bad], ["good","bad"], ["good","bad"], fmt="cobertura")
        self.assertTrue(r["flag_inventory"]["complete"])
        self.assertFalse(r["complete"])
        self.assertFalse(r["flag_inventory"]["per_flag"][0]["line_evidence_complete"])
        self.assertIsNone(r["exact_measured"])

    def test_missing_flags_and_no_attestation_independently_block_gate(self):
        report = lcov("a.py",{1:1})
        r = merge_line_reports([report],"lcov",
                report_flags=["unit"],expected_flags=["unit","browser"])
        self.assertFalse(r["complete"])
        self.assertIn("one or more expected report flags are missing", r["reasons"])
        self.assertIn("same revision and coverage configuration were not attested", r["reasons"])
        r = merge_line_reports([report,report],"lcov",
                report_flags=["unit","browser"],expected_flags=["unit","browser"])
        self.assertTrue(r["flag_inventory"]["complete"])
        self.assertFalse(r["complete"])

    def test_invalid_inventory_rejected_before_parsing(self):
        cases = [
            (["unit", "unit"], ["unit", "browser"]),
            (["unit", "browser"], ["unit", "unit"]),
            (["unit", "extra"], ["unit", "browser"]),
            (["unit"], ["unit", "browser"]),
            (None, ["unit", "browser"]),
            (["unit", "browser"], None),
            (["unit", "browser"], ["unit"]),
            (["unit", "browser"], ["unit", "browser", *[str(x) for x in range(31)]]),
            (["unit", "browser"], ["unit", "browser", ""]),
            (["unit", "browser"], ["unit", "browser", "x"*46]),
            (["unit", "browser"], ["unit", "browser", "line\nbreak"]),
            (["unit", "browser"], ["unit", "browser", "unit/relative"]),
            (["unit", "browser"], ["unit", "browser", "ünit"]),
            (["unit", "browser"], ["unit", "browser", 7]),
            ("unit,browser", ["unit","browser"]),
        ]
        for observed, expected in cases:
            with self.subTest(observed=observed,expected=expected):
                with patch("coverwhy_multi_report._parse") as parse:
                    with self.assertRaises(ValueError):
                        self.merge(["invalid","invalid"], observed, expected)
                    parse.assert_not_called()

    def cli(self, paths, *opts):
        # Real CLI process and return code; no monkeypatch of argument handling.
        return subprocess.run(
            [sys.executable, "-m", "coverwhy_multi_report", *map(str,paths),
             "--format", "lcov", *opts], cwd=Path(__file__).parent,
            capture_output=True, text=True, check=False)

    def test_cli_exact_threshold_missing_flags_and_input_immutability(self):
        with tempfile.TemporaryDirectory() as root:
            unit, integration = Path(root)/"unit.info", Path(root)/"integration.info"
            unit.write_text(lcov("a.py",{1:1,2:0}),encoding="utf-8")
            integration.write_text(lcov("a.py",{1:0,2:0}),encoding="utf-8")
            before = [sha256(path.read_bytes()).hexdigest() for path in (unit,integration)]
            flags = ["--report-flag","unit","--report-flag","integration",
                     "--expected-flag","unit","--expected-flag","integration",
                     "--same-revision-and-config"]
            run = self.cli([unit,integration], *flags, "--min-coverage","50","--json")
            self.assertEqual(run.returncode,0,run.stderr)
            self.assertEqual(json.loads(run.stdout)["gate"]["status"],"pass")
            run = self.cli([unit,integration], *flags, "--min-coverage","50.0001","--json")
            self.assertEqual(run.returncode,1,run.stderr)
            self.assertTrue(json.loads(run.stdout)["flag_inventory"]["complete"])
            run = self.cli([unit,integration], *flags, "--expected-flag","browser",
                           "--min-coverage","0","--json")
            self.assertEqual(run.returncode,1,run.stderr)
            result=json.loads(run.stdout)
            self.assertEqual(result["gate"]["status"],"fail")
            self.assertFalse(result["gate"]["complete"])
            self.assertIsNone(result["coverage_percent"])
            self.assertEqual(result["flag_inventory"]["missing_flags"],["browser"])
            self.assertEqual(self.cli([unit,integration], *flags,
                             "--expected-flag","browser").returncode,1)
            text_run = self.cli([unit],"--report-flag","unit",
                                "--expected-flag","unit","--expected-flag","browser",
                                "--same-revision-and-config")
            self.assertEqual(text_run.returncode,1)
            self.assertIn("browser: missing (coverage unknown)",text_run.stdout)
            self.assertIn("1/2 observed",text_run.stdout)
            self.assertEqual(before,[sha256(path.read_bytes()).hexdigest() for path in (unit,integration)])

    def test_cli_duplicate_file_not_two_flags_but_equal_distinct_bytes_valid(self):
        with tempfile.TemporaryDirectory() as root:
            a,b = Path(root)/"a.info",Path(root)/"b.info"
            a.write_text(lcov("a.py",{1:1}),encoding="utf-8")
            b.write_bytes(a.read_bytes())
            opts = ["--report-flag","unit","--report-flag","integration",
                    "--expected-flag","unit","--expected-flag","integration",
                    "--same-revision-and-config","--json"]
            run = self.cli([a,a],*opts)
            self.assertEqual(run.returncode,2,run.stdout)
            self.assertIn("report file cannot be reused",run.stderr)
            run = self.cli([a,b],*opts)
            self.assertEqual(run.returncode,0,run.stderr)
            self.assertTrue(json.loads(run.stdout)["complete"])

    def test_cli_hardlink_alias_not_two_flags(self):
        with tempfile.TemporaryDirectory() as root:
            a,b = Path(root)/"a.info",Path(root)/"b.info"
            a.write_text(lcov("a.py",{1:1}),encoding="utf-8")
            try:
                os.link(a,b)
            except (OSError,NotImplementedError):
                self.skipTest("hard links unavailable")
            run = self.cli([a,b],"--report-flag","unit","--report-flag","integration",
                           "--expected-flag","unit","--expected-flag","integration",
                           "--same-revision-and-config")
            self.assertEqual(run.returncode,2,run.stdout)
            self.assertIn("report file cannot be reused",run.stderr)

    def test_cli_validation_before_missing_file_can_be_read(self):
        run = self.cli(["no-such-file.info"], "--report-flag","unit",
                       "--expected-flag","unit","--expected-flag","unit")
        self.assertEqual(run.returncode,2)
        self.assertIn("duplicate report or expected flag",run.stderr)
        self.assertNotIn("regular report file",run.stderr)


class LcovChecksumShardContradictions(unittest.TestCase):
    # Existing coverage.py fixture-style 22-character, unpadded base64
    # checksums, from two different source lines. Values are never emitted.
    FIRST = '4/SU+fpaq/+jE6SShCX6TA'
    OTHER = 'Ro176RhJvDYGuBP1DF9bzA'
    SAME = 'qN9VrsLtcGuvvqLQ1ePQVg'

    def report(self, path, first_hit, checksum):
        report = lcov(path, {1: first_hit, 2: int(not first_hit)})
        if checksum is not None:
            report = report.replace(f'DA:1,{first_hit}\n',
                                    f'DA:1,{first_hit},{checksum}\n')
        return report.replace('DA:2,0\n', f'DA:2,0,{self.SAME}\n').replace(
            'DA:2,1\n', f'DA:2,1,{self.SAME}\n')

    def test_canonical_conflict_withholds_path_in_flagged_and_legacy_merge(self):
        a = self.report('/unit/src/a.py', 1, self.FIRST) + lcov('/unit/src/b.py', {1:1})
        b = self.report('/integ/src/a.py', 0, self.OTHER) + lcov('/integ/src/b.py', {1:0})
        for flags in ({}, {'report_flags':['unit','integ'], 'expected_flags':['unit','integ']}):
            with self.subTest(flags=flags):
                r = merge_line_reports([a,b], 'lcov', report_roots=['/unit','/integ'],
                                       same_revision_and_config=True, **flags)
                self.assertFalse(r['complete'])
                self.assertIsNone(r['exact_measured'])
                self.assertIsNone(r['exact_covered'])
                self.assertEqual(r['withheld_files'], ['src/a.py'])
                self.assertEqual(r['line_hits'], {'src/b.py': {1: True}})
                self.assertEqual(r['observed_covered_lower_bound'], 1)
                self.assertEqual(r['observed_distinct_lines'], 1)
                self.assertEqual(r['common_measured_lines'], 1)
                self.assertIn('same canonical source path has conflicting LCOV line checksums across shards', r['reasons'])
                self.assertNotIn(self.FIRST, json.dumps(r))
                self.assertNotIn(self.OTHER, json.dumps(r))
                if flags:
                    self.assertTrue(r['flag_inventory']['complete'])
                    self.assertEqual([v['observed_distinct_lines'] for v in r['flag_inventory']['per_flag']], [3,3])

    def test_equal_and_missing_checksums_accepted_without_provenance_claim(self):
        a = self.report('src/a.py', 1, self.FIRST)
        for checksum in (self.FIRST, None):
            b = self.report('src/a.py', 0, checksum)
            r = merge_line_reports([a,b], 'lcov', same_revision_and_config=True,
                                   report_flags=['unit','integ'], expected_flags=['unit','integ'])
            self.assertTrue(r['complete'])
            self.assertEqual((r['exact_covered'],r['exact_measured']), (2,2))
            self.assertFalse(r['flag_inventory']['independently_verified'])

    def test_absent_checksum_between_contradictory_reports_cannot_hide_conflict(self):
        a = self.report('src/a.py',1,self.FIRST)
        b = self.report('src/a.py',0,None)
        c = self.report('src/a.py',0,self.OTHER)
        options = dict(same_revision_and_config=True,expected_flags=['a','b','c'])
        r = merge_line_reports([a,b,c], 'lcov', report_flags=['a','b','c'], **options)
        self.assertFalse(r['complete'])
        self.assertEqual(r['withheld_files'], ['src/a.py'])
        self.assertEqual(r['observed_distinct_lines'], 0)
        self.assertEqual(r['common_measured_lines'], 0)
        r2 = merge_line_reports([c,b,a], 'lcov', report_flags=['c','b','a'], **options)
        self.assertEqual(r, r2)

    def test_optional_parser_metadata_retains_public_tuple(self):
        from lcov import parse_lcov_lines
        report = self.report('src/a.py', 1, self.FIRST)
        evidence = {('stale.py', 3): 'stale'}
        parsed = parse_lcov_lines(report, line_checksums=evidence)
        self.assertEqual(parsed, parse_lcov_lines(report))
        self.assertEqual(len(parsed), 3)
        self.assertEqual(evidence, {('src/a.py',1): self.FIRST, ('src/a.py',2): self.SAME})
        with self.assertRaises(ValueError):
            parse_lcov_lines(report.replace('end_of_record', ''), line_checksums=evidence)
        self.assertEqual(evidence, {('src/a.py',1): self.FIRST, ('src/a.py',2): self.SAME})

    def test_cli_conflict_fails_even_zero_min_coverage(self):
        with tempfile.TemporaryDirectory() as root:
            a,b = Path(root)/'a.info', Path(root)/'b.info'
            a.write_text(self.report('src/a.py', 1, self.FIRST), encoding='utf-8')
            b.write_text(self.report('src/a.py', 0, self.OTHER), encoding='utf-8')
            run = subprocess.run([sys.executable,'-m','coverwhy_multi_report',str(a),str(b),
                '--format','lcov','--same-revision-and-config','--min-coverage','0','--json',
                '--report-flag','unit','--report-flag','integ','--expected-flag','unit','--expected-flag','integ'],
                cwd=Path(__file__).parent, capture_output=True, text=True, check=False)
            self.assertEqual(run.returncode, 1, run.stderr)
            result = json.loads(run.stdout)
            self.assertFalse(result['gate']['complete'])
            self.assertEqual(result['gate']['status'], 'fail')
            self.assertIsNone(result['coverage_percent'])
            self.assertNotIn(self.FIRST, run.stdout + run.stderr)
            self.assertNotIn(self.OTHER, run.stdout + run.stderr)


class DisjointModuleReports(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.patch = self.root / "changes.diff"
        self.receipt = self.root / "receipts.json"
        self.modules = ("one", "two")
        for module in (*self.modules, "three"):
            (self.root / module).mkdir()
            (self.root / module / "a.py").write_text("value = 2\n", encoding="utf-8")
        self.write_patch(self.modules)
        self.reports = [self.root / "first.info", self.root / "second.info"]
        self.set_reports("lcov", covered=(True, False))

    def write_patch(self, modules):
        self.patch.write_text("".join(
            f"diff --git a/{module}/a.py b/{module}/a.py\n"
            f"--- a/{module}/a.py\n+++ b/{module}/a.py\n"
            "@@ -1 +1 @@\n-value = 1\n+value = 2\n" for module in modules), encoding="utf-8")

    def set_reports(self, fmt, covered):
        producer = lcov if fmt == "lcov" else cobre
        self.rows = []
        for module, path, hit in zip(self.modules, self.reports, covered):
            raw = producer(f"{module}/a.py", {1: int(hit)}).encode()
            path.write_bytes(raw)
            self.rows.append(dict(report_sha256=sha256(raw).hexdigest(), module_prefix=module,
                                  report_root=module, source_revision="a"*40,
                                  configuration_sha256=sha256(module.encode()).hexdigest(),
                                  producer="native producer " + module))
        self.receipt.write_text(json.dumps(self.rows), encoding="utf-8")
        self.fmt = fmt

    def cli(self, *extra, attest=True, receipts=True, source=True, fmt=None):
        from coverwhy_candidate_diff import main
        args = [*map(str,self.reports), "--format", fmt or self.fmt, "--diff", str(self.patch)]
        if receipts:
            args += ["--line-module-receipts", str(self.receipt)]
        if attest:
            args += ["--attest-module-receipts"]
        if source:
            args += ["--source-root", str(self.root)]
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                rc = main(args + list(extra) + ["--json"])
            except SystemExit as exc:
                rc = exc.code
        return rc, out.getvalue(), err.getvalue()

    def result(self, expected, *extra, **kwargs):
        rc, out, err = self.cli(*extra, **kwargs)
        self.assertEqual(rc, expected, err)
        return json.loads(out)

    def test_module_line_aggregate_both_formats_threshold_and_provenance(self):
        for fmt in ("lcov", "cobertura"):
            with self.subTest(fmt=fmt):
                self.set_reports(fmt, covered=(True, False))
                result = self.result(0, "--min-changed-coverage", "50")
                gate = result["changed_line_gate"]
                self.assertEqual((gate["covered"], gate["measured"]), (1, 2))
                self.assertFalse(result["report_provenance_verified"])
                evidence = result["changed_line_evidence"]
                self.assertFalse(evidence["module_attestation"]["independently_verified"])
                self.assertEqual(len(evidence["disjoint_modules"]), 2)
                self.assertIsNone(evidence["branch_counts"])
                self.result(1, "--min-changed-coverage", "50.0001")

    def test_missing_module_changed_path_fails_even_zero(self):
        self.write_patch((*self.modules, "three"))
        result = self.result(1, "--min-changed-coverage", "0")
        self.assertFalse(result["changed_line_gate"]["complete"])
        self.assertIsNone(result["changed_line_evidence"]["coverage_percent"])
        filtered = self.result(0, "--min-changed-coverage", "50", "--diff-include", "one/*",
                               "--diff-include", "two/*")
        self.assertEqual(filtered["changed_line_gate"]["measured"], 2)

    def test_bad_receipts_fail_before_selected_output(self):
        dest = self.root / "never.json"
        changes = [
            dict(module_prefix="ONE"), dict(module_prefix="one/nested"),
            dict(module_prefix="../two"), dict(module_prefix="two."),
            dict(report_root="nonmatching"), dict(report_root="./two"),
            dict(report_sha256="0"*64), dict(source_revision="b"*40),
            dict(configuration_sha256="bad"), dict(producer=""),
            dict(unsupported="unknown"),
        ]
        for change in changes:
            with self.subTest(change=change):
                rows = deepcopy(self.rows)
                rows[1].update(change)
                self.receipt.write_text(json.dumps(rows),encoding="utf-8")
                self.assertEqual(self.cli("--min-changed-coverage", "0", "--json-file", str(dest))[0],2)
                self.assertFalse(dest.exists())

    def test_alias_duplicate_incomplete_never_pass(self):
        raw = lcov("two/a.py", {1: 1}) + lcov("two/A.py", {1: 1})
        for content in (raw, lcov("two/a.py", {1: 1}).replace("LF:1","LF:2")):
            with self.subTest(content=content):
                self.reports[1].write_text(content, encoding="utf-8")
                self.rows[1]["report_sha256"] = sha256(content.encode()).hexdigest()
                self.receipt.write_text(json.dumps(self.rows), encoding="utf-8")
                self.assertEqual(self.cli("--min-changed-coverage","0")[0],2)
        self.set_reports("lcov", (True,False))
        self.reports[1].write_bytes(self.reports[0].read_bytes())
        self.rows[1]["report_sha256"] = self.rows[0]["report_sha256"]
        self.receipt.write_text(json.dumps(self.rows), encoding="utf-8")
        self.assertEqual(self.cli("--min-changed-coverage","0")[0],2)

    def test_flags_missing_attestation_and_source(self):
        for flags in (("--same-revision-and-config",), ("--changed-branches",),
                      ("--min-fully-covered-changed-lines", "0"), ("--report-root", ""),
                      ("--allow-no-applicable",), ("--normalize-separators",),
                      ("--jacoco-module-receipts", str(self.receipt))):
            with self.subTest(flags=flags):
                self.assertEqual(self.cli(*flags)[0],2)
        for kwargs in (dict(attest=False),dict(receipts=False),dict(source=False),dict(fmt="jacoco")):
            self.assertEqual(self.cli(**kwargs)[0],2)

    def test_source_mismatch_and_unmeasured_fail_closed(self):
        (self.root/"one"/"a.py").write_text("value = 3\n",encoding="utf-8")
        self.assertEqual(self.cli("--min-changed-coverage","0")[0],2)
        (self.root/"one"/"a.py").write_text("value = 2\n",encoding="utf-8")
        raw = lcov("two/a.py",{2:1}).encode()
        self.reports[1].write_bytes(raw)
        self.rows[1]["report_sha256"] = sha256(raw).hexdigest()
        self.receipt.write_text(json.dumps(self.rows), encoding="utf-8")
        self.assertEqual(self.cli("--min-changed-coverage","0")[0],2)

    def test_saved_reports_preserve_failed_gate_and_module_label(self):
        destinations = [self.root / f"out.{ext}" for ext in ("json","md","html","txt")]
        flags = [flag for fmt,path in zip(("json","markdown","html","annotations"),destinations)
                 for flag in ("--"+fmt+"-file",str(path))]
        result = self.result(1, "--min-changed-coverage", "100", *flags)
        self.assertEqual(json.loads(destinations[0].read_text(encoding="utf-8")),result)
        for path in destinations[1:3]:
            self.assertIn("Disjoint explicit module line aggregation",path.read_text(encoding="utf-8"))
        self.assertIn("::warning file=two/a.py,line=1", destinations[3].read_text(encoding="utf-8"))

    def test_saved_writer_rejects_impossible_module_and_other_metric_combinations(self):
        from coverwhy_report_writer import write_reports, ReportWriteError
        from coverwhy_candidate_diff import main

        self.set_reports("lcov", (True, True))
        module = self.result(0, "--min-changed-coverage", "100")
        receipt = write_reports(module, {"markdown": self.root / "honest-module.md"})
        self.assertEqual(receipt.analyzer_status, 0)
        self.assertEqual(self.cli("--min-observed-changed-coverage", "100")[0], 2)
        self.assertEqual(self.cli("--min-changed-branch-coverage", "100")[0], 2)
        self.assertEqual(self.cli("--min-fully-covered-changed-lines", "100")[0], 2)

        # Actual single-report CLI receipts over the identical changed paths;
        # these cannot be pasted into a different line-only module route.
        combined = self.root / "combined.info"
        combined.write_text("".join(
            f"SF:{path}/a.py\nDA:1,1\nLF:1\nLH:1\n"
            "BRDA:1,0,0,1\nBRDA:1,0,1,1\nBRF:2\nBRH:2\nend_of_record\n"
            for path in self.modules), encoding="utf-8")
        common = ["--format", "lcov", "--diff", str(self.patch), "--source-root", str(self.root), "--json"]
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main([str(combined), *common, "--min-observed-changed-coverage", "100",
                       "--min-changed-branch-coverage", "100", "--min-fully-covered-changed-lines", "100"])
        self.assertEqual(rc, 0, err.getvalue())
        single = json.loads(out.getvalue())
        groups = (("observed_changed_line_gate",), ("changed_branch_evidence", "changed_branch_gate"),
                  ("fully_covered_line_evidence", "fully_covered_line_gate"))
        corrupt = [{key: single[key] for key in group} for group in groups]
        corrupt += [{"no_applicable_decision": {"allowed": False}}, {"shard_merge": {}},
                    {"git_untracked_scope": {}}]
        for fields in corrupt:
            with self.subTest(fields=list(fields)):
                altered = deepcopy(module)
                altered.update(fields)
                output = self.root / "forged-module.md"
                with self.assertRaises(ReportWriteError):
                    write_reports(altered, {"markdown": output})
                self.assertFalse(output.exists())

        # A legitimate disjoint-module report can carry a strict gate, while
        # a legitimate same-scope shard union cannot claim the full metric.
        out, err = io.StringIO(), io.StringIO()
        second = self.root / "second-combined.info"
        second.write_bytes(combined.read_bytes())
        with redirect_stdout(out), redirect_stderr(err):
            rc = main([str(combined), str(second), *common, "--same-revision-and-config",
                       "--min-changed-coverage", "100"])
        self.assertEqual(rc, 0, err.getvalue())
        shards = json.loads(out.getvalue())
        self.assertIn("shard_merge", shards)
        write_reports(shards, {"markdown": self.root / "honest-shards.md"})
        shards.update({key: single[key] for key in groups[-1]})
        with self.assertRaises(ReportWriteError):
            write_reports(shards, {"markdown": self.root / "forged-shards.md"})

    def test_saved_native_module_receipt_revision_must_match_git_head(self):
        import subprocess
        from coverwhy_candidate_diff import main
        from coverwhy_report_writer import write_reports, ReportWriteError

        def git(*args):
            return subprocess.check_output(["git", "-C", str(self.root), *args]).decode().strip()

        git("init", "-q")
        git("config", "user.email", "fixture@example.invalid")
        git("config", "user.name", "Fixture")
        for module in self.modules:
            (self.root / module / "a.py").write_text("value = 1\n", encoding="utf-8")
        git("add", *self.modules)
        git("commit", "-qm", "base")
        base = git("rev-parse", "HEAD")
        for module in self.modules:
            (self.root / module / "a.py").write_text("value = 2\n", encoding="utf-8")
        git("add", *self.modules)
        git("commit", "-qm", "head")
        head = git("rev-parse", "HEAD")
        self.set_reports("lcov", (True, True))
        for row in self.rows:
            row["source_revision"] = head
        self.receipt.write_text(json.dumps(self.rows), encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main([*map(str, self.reports), "--format", "lcov", "--git-root", str(self.root),
                       "--git-mode", "committed", "--git-base", base, "--git-head", head,
                       "--source-root", str(self.root), "--line-module-receipts", str(self.receipt),
                       "--attest-module-receipts", "--min-changed-coverage", "100", "--json"])
        self.assertEqual(rc, 0, err.getvalue())
        report = json.loads(out.getvalue())
        self.assertEqual(report["git_patch"]["head_commit"], head)
        write_reports(report, {"markdown": self.root / "native-honest.md"})
        report["changed_line_evidence"]["module_attestation"]["source_revision"] = "b" * 40
        with self.assertRaises(ReportWriteError):
            write_reports(report, {"markdown": self.root / "native-forged.md"})

    def test_saved_renderer_rejects_altered_module_metadata(self):
        from coverwhy_diff_review_summary import render_markdown
        result = self.result(0, "--min-changed-coverage", "50")
        self.assertIn("Disjoint explicit module line aggregation",render_markdown(result))
        result["changed_line_evidence"]["disjoint_modules"][1]["module_prefix"]="ONE"
        with self.assertRaises(ValueError):
            render_markdown(result)



if __name__ == "__main__":
    unittest.main()
