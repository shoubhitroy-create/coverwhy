"""Focused independent contract checks for same-scope line OR evidence."""
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from hashlib import sha256
import io
import json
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
