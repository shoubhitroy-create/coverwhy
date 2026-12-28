"""Safe, evidence-preserving review projections for both diff report schemas."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import pydiff
from coverwhy_diff_review_summary import render_markdown

ROOT = Path(__file__).resolve().parent
EXAMPLE = ROOT / "examples" / "diff-review-summary"


def paired():
    return pydiff.compare_python_diff(
        pydiff.read_python_line_profile(EXAMPLE / "base.json"),
        pydiff.read_python_line_profile(EXAMPLE / "head.json"),
        pydiff.parse_git_diff((EXAMPLE / "changes.patch").read_text()),
    )


def candidate():
    return {"format": "lcov", "status": "inconclusive", "source_verified": False,
            "counts": {"covered": 1, "uncovered": 1, "unmeasured": 1, "unknown": 0, "opaque_files": 1},
            "coverage_percent": "50.00", "files": [
                {"path": "x.js", "status": "observed", "covered": [1], "uncovered": [2], "unmeasured": [3], "unknown": []},
                {"path": "blob.bin", "status": "opaque", "covered": [], "uncovered": [], "unmeasured": [], "unknown": []}]}


class DiffReviewSummaryTests(unittest.TestCase):
    def test_python_report_distinguishes_changed_existing_measurement(self):
        report = paired()
        original = copy.deepcopy(report)
        text = render_markdown(report)
        self.assertIn("0 covered, **1 uncovered**", text)
        self.assertIn("Changed-line coverage: 0/1", text)
        self.assertIn("Existing mapped lines previously covered and now uncovered: **1**", text)
        self.assertIn("1 no longer measured", text)
        self.assertIn("changed, uncovered: 3", text)
        self.assertIn("previously covered, now uncovered (mapped head lines): 2", text)
        self.assertIn("mapped, no longer measured: 5", text)
        self.assertEqual(report, original)

    def test_unmapped_and_held_are_never_clean_or_zero(self):
        report = paired()
        report["summary"]["changed_line_coverage_pct"] = None
        report["identity_withheld"] = ["other.py"]
        for field in ("existing_lost_coverage", "existing_newly_covered", "newly_excluded", "no_longer_excluded"):
            report["summary"][field] = None
        text = render_markdown(report)
        self.assertIn("N/A (not established", text)
        self.assertIn("**not established globally**", text)
        self.assertIn("available mapped records only", text)

    def test_candidate_only_disclaimer_and_unknown(self):
        text = render_markdown(candidate())
        self.assertIn("1 covered, **1 uncovered**, 1 not measured, 0 unresolved; 1 opaque files", text)
        self.assertIn("Coverage among measured changed lines only: 1/2", text)
        self.assertIn("cannot establish whether existing lines lost coverage", text)
        self.assertIn("not evidence of covered or non-executable code", text)
        self.assertNotIn("Existing mapped lines previously covered", text)

    def test_candidate_no_measurements(self):
        report = candidate()
        report.update(status="no_measured_changed_lines", coverage_percent=None,
                      counts={"covered": 0, "uncovered": 0, "unmeasured": 1, "unknown": 0, "opaque_files": 0})
        report["files"] = [{"path": "new.js", "status": "observed", "covered": [], "uncovered": [], "unmeasured": [3], "unknown": []}]
        self.assertIn("N/A (no measured lines)", render_markdown(report))

    def test_unsafe_path_never_creates_raw_markup_or_workflow_command(self):
        report = candidate()
        report["files"][0]["path"] = "bad`name\n::error::secret @owner <script> | & \u202e.py"
        text = render_markdown(report)
        for bad in ("\n::error", "@owner", "<script>", "\u202e", "bad`name"):
            self.assertNotIn(bad, text)
        self.assertIn("\\u000a", text)
        self.assertIn("\\u0060", text)

    def test_reject_bad_metrics(self):
        for report in (paired(), candidate()):
            corrupt = copy.deepcopy(report)
            if "summary" in corrupt:
                corrupt["summary"]["changed_missed"] = 0
            else:
                corrupt["counts"]["uncovered"] = 0
            with self.assertRaises(ValueError):
                render_markdown(corrupt)
        report = candidate()
        report["files"][0]["unknown"] = [2]
        report["counts"]["unknown"] = 1
        with self.assertRaises(ValueError):
            render_markdown(report)
        report = candidate()
        report["status"] = "complete"
        with self.assertRaises(ValueError):
            render_markdown(report)

    def test_saved_gate_is_advisory_and_not_recomputed(self):
        report = paired()
        report["changed_line_gate"] = {"status": "fail", "complete": True, "covered": 0, "measured": 1, "threshold": "80", "failures": ["below gate"]}
        text = render_markdown(report)
        self.assertIn("recorded by the saved report: **FAIL**", text)
        self.assertIn("does not rerun or certify it", text)
        report["changed_line_gate"].update(status="pass", failures=[])
        with self.assertRaises(ValueError):
            render_markdown(report)

    def test_integrated_generic_gate_and_incomplete_subset(self):
        evidence = candidate()
        evidence.update(coverage_percent=None, observed_subset_coverage_percent="50.00")
        report = {"before": [3, 5], "after": [4, 5], "changed_line_evidence": evidence,
                  "changed_line_gate": {"status": "fail", "complete": False, "covered": 1, "measured": 2,
                                        "threshold": "85.5", "failures": ["incomplete"]}}
        text = render_markdown(report)
        self.assertIn("Overall report coverage (separate from patch evidence): 3/5", text)
        self.assertIn("Coverage among measured changed lines only: 1/2", text)
        self.assertIn("Overall changed-line coverage: N/A", text)
        self.assertIn("threshold 85.5%; complete evidence: no", text)
        report["changed_line_gate"].update(status="pass")
        with self.assertRaises(ValueError):
            render_markdown(report)

    def test_cli_success_and_fixed_error(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "review.json"
            path.write_text(json.dumps(paired()), encoding="utf-8")
            args = [sys.executable, "-B", "-m", "coverwhy_diff_review_summary", str(path)]
            run = subprocess.run(args, cwd=ROOT, text=True, capture_output=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertIn("changed, uncovered: 3", run.stdout)
            for bad in ('{"private":"secret","private":2}', '{"private":NaN}', '{"format":[]}', '{}'):
                path.write_text(bad, encoding="utf-8")
                run = subprocess.run(args, cwd=ROOT, text=True, capture_output=True)
                self.assertEqual((run.returncode, run.stdout), (2, ""))
                self.assertNotIn("secret", run.stderr)
                self.assertNotIn(str(path), run.stderr)

    def test_cli_portable_markdown_output_with_legacy_codepages(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "review.json"
            path.write_text(json.dumps(paired()), encoding="utf-8")
            args = [sys.executable, "-B", "-m", "coverwhy_diff_review_summary", str(path)]
            outputs = []
            for encoding in ("cp1252:strict", "ascii:strict", "utf-8:strict"):
                with self.subTest(encoding=encoding):
                    run = subprocess.run(args, cwd=ROOT, capture_output=True,
                                         env={**os.environ, "PYTHONIOENCODING": encoding})
                    self.assertEqual((run.returncode, run.stderr), (0, b""))
                    self.assertIn(b"changed, uncovered: 3", run.stdout)
                    self.assertIn(b" -> ", run.stdout)
                    outputs.append(run.stdout)
            self.assertEqual(len(set(outputs)), 1)

    def test_caps_detail_but_preserves_count(self):
        report = candidate()
        data = report["files"][0]
        data["uncovered"] = list(range(10, 51))
        report["counts"]["uncovered"] = 41
        report["coverage_percent"] = "2.38"
        text = render_markdown(report)
        self.assertIn("**41 uncovered**", text)
        self.assertIn("(+25 more)", text)


if __name__ == "__main__":
    unittest.main()


class BranchAndScopeProjectionTests(unittest.TestCase):
    def test_actual_native_java_reports_and_gates(self):
        fixtures = ROOT / "examples" / "java-line-adapters"
        for fmt in ("jacoco", "clover"):
            with self.subTest(fmt=fmt):
                opts = ["--project-prefix", "src"] if fmt == "jacoco" else ["--head-report-root", "/tmp/diffcover-java-audit/repo"]
                command = [sys.executable, "-m", "coverwhy", str(fixtures/"base"/(fmt+".xml")),
                           str(fixtures/"head"/(fmt+".xml")), "--format", fmt,
                           "--diff", str(fixtures/"patch.diff"), "--source-root", str(fixtures/"candidate"),
                           "--json", "--min-changed-coverage", "50", "--changed-branches",
                           "--min-changed-branch-coverage", "50"] + opts
                run = subprocess.run(command, cwd=ROOT, check=False, capture_output=True)
                self.assertEqual(run.returncode, 0, run.stderr)
                report = json.loads(run.stdout)
                text = render_markdown(report)
                self.assertIn("2/4 (50.000%)", text)
                self.assertIn("Overall changed-branch coverage: 1/2 (50.000%)", text)
                self.assertIn("Changed-branch gate recorded by the saved report: **PASS**", text)
                self.assertIn("recorded branch outcomes missed on lines: 4", text)
                self.assertIn("branch outcomes (separate from lines)", text)
                altered = copy.deepcopy(report)
                altered["changed_branch_evidence"]["counts"]["missed"] = 0
                with self.assertRaises(ValueError):
                    render_markdown(altered)
                altered = copy.deepcopy(report)
                altered["changed_branch_gate"]["threshold"] = "50.001"
                with self.assertRaises(ValueError):
                    render_markdown(altered)
                altered = copy.deepcopy(report)
                altered["changed_branch_evidence"]["coverage_percent"] = None
                altered["changed_branch_evidence"]["status"] = "inconclusive"
                altered["changed_branch_gate"].update(status="fail", complete=False, failures=["incomplete"])
                text = render_markdown(altered)
                self.assertIn("Overall changed-branch coverage: N/A", text)
                self.assertIn("Coverage among observed branch outcomes only: 1/2", text)
                report["changed_branch_gate"]["threshold"] = "100/2"
                self.assertIn("threshold 100/2%", render_markdown(report))

    def test_nonapplicable_requires_explicit_immutable_unfiltered_proof(self):
        report = {"changed_line_evidence": {"format": "lcov", "status": "no_measured_changed_lines",
                    "counts": {"covered": 0, "uncovered": 0, "unmeasured": 0, "unknown": 0, "opaque_files": 0},
                    "coverage_percent": None, "source_verified": True, "files": [],
                    "report_note_count": 0, "report_incomplete_count": 0},
                  "changed_line_gate": {"status": "not_applicable", "complete": False, "covered": 0, "measured": 0,
                                        "threshold": "80", "failures": []},
                  "no_applicable_decision": {"allowed": True, "reason": "zero candidate additions", "status": "not_applicable"},
                  "git_patch": {"mode": "committed", "untracked_paths_omitted": False, "report_provenance_verified": False,
                                "base_commit": "a"*40, "head_commit": "b"*40, "sha256": "c"*64},
                  "diff_scope": {"scope_narrowed": False, "selected": {"entries": 1, "candidate_added_lines": 0, "opaque_candidate_entries": 0},
                                 "unfiltered": {"entries": 1, "candidate_added_lines": 0, "opaque_candidate_entries": 0}}}
        text = render_markdown(report)
        self.assertIn("NOT APPLICABLE", text)
        self.assertIn("not a pass or coverage score", text)
        self.assertIn("1/1 entries selected", text)
        self.assertNotIn("100.000%", text)
        for key in ("no_applicable_decision", "git_patch", "diff_scope"):
            changed = copy.deepcopy(report)
            del changed[key]
            with self.assertRaises(ValueError):
                render_markdown(changed)
        report["diff_scope"]["scope_narrowed"] = True
        self.assertIn("narrowed", render_markdown(report))
        report["diff_scope"]["selected"]["candidate_added_lines"] = 1
        with self.assertRaises(ValueError):
            render_markdown(report)

    def test_local_summary_cli_escapes_legacy_runner_command_anywhere(self):
        report=candidate()
        probe="##[warning]COVERWHY_LOCAL_ONLY_PROBE.js"
        report["files"][0]["path"]=probe
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"review.json"
            path.write_text(json.dumps(report),encoding="utf-8")
            result=subprocess.run([sys.executable,"-m","coverwhy_diff_review_summary",str(path)],cwd=ROOT,capture_output=True,check=False)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertNotIn(b"##[",result.stdout)
            self.assertIn(b"COVERWHY_LOCAL_ONLY_PROBE",result.stdout)

class LiveGateConsistencyTests(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root = Path(holder.name)
        self.native = ROOT / "examples" / "branch-line-adapters"

    def run_cli(self, module, *args):
        return subprocess.run([sys.executable, "-B", "-m", module, *map(str, args)],
                              cwd=ROOT, capture_output=True, check=False)

    def writer(self, report, name, expected):
        source = self.root / (name + ".json")
        target = self.root / (name + ".md")
        source.write_text(json.dumps(report), encoding="utf-8")
        run = self.run_cli("coverwhy_report_writer", source, "--markdown", target)
        self.assertEqual(run.returncode, expected, run.stderr)
        self.assertEqual(target.exists(), expected in (0, 1))
        return target.read_text(encoding="utf-8") if target.exists() else ""

    def test_live_missing_changed_line_cannot_be_serialized_as_complete(self):
        (self.root / "sample.py").write_text("a=2\nb=3\n", encoding="utf-8")
        patch = self.root / "change.patch"
        patch.write_text("diff --git a/sample.py b/sample.py\n--- a/sample.py\n+++ b/sample.py\n"
                         "@@ -1 +1,2 @@\n-a=1\n+a=2\n+b=3\n", encoding="utf-8")
        info = self.root / "head.info"
        info.write_text("TN:\nSF:sample.py\nDA:1,1\nLF:1\nLH:1\nend_of_record\n", encoding="utf-8")
        run = self.run_cli("coverwhy_candidate_diff", info, "--format", "lcov", "--diff", patch,
                           "--source-root", self.root, "--min-changed-coverage", "100", "--json")
        self.assertEqual(run.returncode, 1, run.stderr)
        report = json.loads(run.stdout)
        self.assertEqual(report["changed_line_evidence"]["counts"]["unmeasured"], 1)
        self.assertIn("**FAIL**", self.writer(report, "genuine-fail", 1))
        report["changed_line_gate"].update(status="pass", complete=True, failures=[])
        self.writer(report, "false-pass", 2)

    def test_live_branch_and_full_receipts_reject_false_complete(self):
        run = self.run_cli("coverwhy_candidate_diff", self.native / "head.info", "--format", "lcov",
                           "--diff", self.native / "patch.diff", "--min-changed-coverage", "0",
                           "--min-changed-branch-coverage", "0", "--min-fully-covered-changed-lines", "0",
                           "--json")
        self.assertEqual(run.returncode, 1, run.stderr)
        report = json.loads(run.stdout)
        self.writer(report, "all-fail", 1)
        for gate in ("changed_line_gate", "changed_branch_gate", "fully_covered_line_gate"):
            with self.subTest(gate=gate):
                altered = copy.deepcopy(report)
                altered[gate].update(status="pass", complete=True, failures=[])
                self.writer(altered, gate, 2)

    def test_live_python_branch_output_and_saved_projection(self):
        for threshold, expected in (("50", 0), ("51", 1)):
            with self.subTest(threshold=threshold):
                output = self.root / ("live-" + threshold + ".json")
                md = self.root / ("live-" + threshold + ".md")
                html = self.root / ("live-" + threshold + ".html")
                run = self.run_cli("coverwhy_candidate_diff", self.native / "head.json", "--format", "coverage-py",
                                   "--diff", self.native / "patch.diff", "--source-root", self.native,
                                   "--min-changed-branch-coverage", threshold, "--json",
                                   "--json-file", output, "--markdown-file", md, "--html-file", html)
                self.assertEqual(run.returncode, expected, run.stderr)
                report = json.loads(run.stdout)
                self.assertEqual(json.loads(output.read_text(encoding="utf-8")), report)
                self.assertIn("coverage_py_distinct_branch_arcs", md.read_text(encoding="utf-8"))
                self.assertIn("coverage_py_distinct_branch_arcs", html.read_text(encoding="utf-8"))
                self.assertEqual(md.read_text(encoding="utf-8"), self.writer(report, "saved-" + threshold, expected))
                report["changed_branch_evidence"]["metric"] = "unverified_metric"
                self.writer(report, "wrong-metric-" + threshold, 2)

    def test_live_paired_gate_requires_actual_changed_line_score(self):
        run = self.run_cli("coverwhy", EXAMPLE / "base.json", EXAMPLE / "head.json",
                           "--format", "coverage-py", "--diff", EXAMPLE / "changes.patch",
                           "--min-changed-coverage", "0", "--json")
        self.assertEqual(run.returncode, 0, run.stderr)
        report = json.loads(run.stdout)
        self.writer(report, "valid-pair", 0)
        changed = copy.deepcopy(report)
        changed["summary"]["changed_line_coverage_pct"] = None
        self.writer(changed, "missing-score", 2)
        changed = copy.deepcopy(report)
        changed["incomplete"] = {"head": ["damaged report"]}
        self.writer(changed, "damaged-head", 2)

    def test_gate_integrity_counter_and_unsupported_hidden_branch_gate(self):
        run = self.run_cli("coverwhy_candidate_diff", self.native / "head.info", "--format", "lcov",
                           "--diff", self.native / "patch.diff", "--source-root", self.native,
                           "--min-changed-coverage", "0", "--json")
        self.assertEqual(run.returncode, 0, run.stderr)
        report = json.loads(run.stdout)
        self.writer(report, "valid-line", 0)
        for missing in ("report_note_count", "report_incomplete_count"):
            altered = copy.deepcopy(report)
            del altered["changed_line_evidence"][missing]
            self.writer(altered, "no-" + missing, 2)
        altered = copy.deepcopy(report)
        altered["changed_line_evidence"]["report_note_count"] = 1
        self.writer(altered, "note-present", 2)
        altered = paired()
        altered["changed_branch_gate"] = dict(status="pass", complete=True, failures=[])
        self.writer(altered, "hidden-branch", 2)
