"""Candidate-only installed-style changed-line and conservative shard controls."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent


@unittest.skipUnless(shutil.which("git"), "native Git is required")
class CandidateDiffCLI(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("config", "user.name", "fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("config", "core.autocrlf", "false")
        self.source = self.repo / "app.py"
        self.source.write_bytes(b"a = 1\nb = 1\nc = 1\n")
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        self.base = self.git("rev-parse", "HEAD").strip()
        self.source.write_bytes(b"a = 2\nb = 2\nc = 2\n")
        self.git("add", ".")
        self.git("commit", "-qm", "head")
        self.head = self.git("rev-parse", "HEAD").strip()
        self.patch = self.root / "patch.diff"
        self.patch.write_bytes(subprocess.check_output(["git", "-C", str(self.repo), "diff", self.base, self.head]))

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), *args], text=True)

    def lcov(self, name, lines, path="app.py", branches=False):
        out = self.root / name
        text = f"SF:{path}\n" + "".join(f"DA:{line},{hit}\n" for line, hit in lines)
        if branches:
            text += "BRDA:1,0,0,1\nBRDA:1,0,1,0\nBRF:2\nBRH:1\n"
        text += f"LF:{len(lines)}\nLH:{sum(bool(hit) for _, hit in lines)}\nend_of_record\n"
        out.write_text(text, encoding="utf-8")
        return out

    def python_report(self, name, hits):
        out = self.root / name
        out.write_text(json.dumps({"meta": {"version": "7.13.1", "branch_coverage": False},
                                   "files": {"app.py": {"executed_lines": [n for n, hit in hits if hit],
                                                        "missing_lines": [n for n, hit in hits if not hit],
                                                        "excluded_lines": []}}}))
        return out

    def run_cli(self, reports, *flags, fmt="lcov", source=True, native=False, as_json=True):
        cmd = [sys.executable, "-B", str(ROOT / "coverwhy_candidate_diff.py"),
               *map(str, reports), "--format", fmt]
        if as_json:
            cmd.append("--json")
        if source:
            cmd += ["--source-root", str(self.repo)]
        if native:
            cmd += ["--git-root", str(self.repo), "--git-mode", "committed", "--git-base", self.base, "--git-head", self.head]
        else:
            cmd += ["--diff", str(self.patch)]
        return subprocess.run(cmd + list(flags), capture_output=True, text=True)

    def result(self, process, rc):
        self.assertEqual(process.returncode, rc, process.stderr)
        return json.loads(process.stdout)

    def test_single_candidate_exact_without_baseline(self):
        one = self.lcov("one.info", [(1, 1), (2, 0), (3, 0)])
        for threshold, rc in (("33.3333333333333333", 0), ("33.3333333333333334", 1)):
            data = self.result(self.run_cli([one], "--min-changed-coverage", threshold), rc)
            self.assertEqual(data["mode"], "candidate-diff")
            self.assertFalse(data["baseline_supplied"])
            self.assertNotIn("before", data)
            self.assertNotIn("after", data)
            self.assertEqual((data["changed_line_gate"]["covered"], data["changed_line_gate"]["measured"]), (1, 3))
        data = self.result(self.run_cli([one], "--min-changed-coverage", "0", source=False), 1)
        self.assertIsNone(data["changed_line_evidence"]["coverage_percent"])

    def test_observed_floor_separate_from_strict_and_exact_threshold(self):
        report = self.lcov("partial.info", [(1, 1), (2, 0)])
        for threshold, rc in (("50", 0), ("50.0000000000000001", 1)):
            result = self.result(self.run_cli([report], "--min-observed-changed-coverage", threshold), rc)
            gate = result["observed_changed_line_gate"]
            self.assertEqual((gate["covered"], gate["measured"], gate["unmeasured"]), (1, 2, 1))
            self.assertTrue(gate["subset_evidence_valid"])
            self.assertFalse(gate["full_changed_line_evidence_complete"])
            self.assertIsNone(result["changed_line_evidence"]["coverage_percent"])
            self.assertNotIn("changed_line_gate", result)
        both = self.result(self.run_cli([report], "--min-changed-coverage", "0",
                                       "--min-observed-changed-coverage", "50"), 1)
        self.assertEqual(both["changed_line_gate"]["status"], "fail")
        self.assertEqual(both["observed_changed_line_gate"]["status"], "pass")
        default = self.result(self.run_cli([report], "--min-changed-coverage", "0"), 1)
        self.assertNotIn("observed_changed_line_gate", default)

    def test_observed_floor_rejects_missing_source_no_exact_report_path_and_incomplete(self):
        report = self.lcov("partial.info", [(1, 1)])
        for source, report_path in ((False, report), (True, self.lcov("missing.info", [(1, 1)], path="absent.py"))):
            payload = self.result(self.run_cli([report_path], "--min-observed-changed-coverage", "0", source=source), 1)
            self.assertFalse(payload["observed_changed_line_gate"]["subset_evidence_valid"])
        mismatched = self.root / "incomplete.info"
        mismatched.write_text("SF:app.py\nDA:1,1\nLF:3\nLH:1\nend_of_record\n")
        payload = self.result(self.run_cli([mismatched], "--min-observed-changed-coverage", "0"), 1)
        self.assertFalse(payload["observed_changed_line_gate"]["subset_evidence_valid"])
        self.source.write_bytes(b"a = 3\nb = 3\nc = 3\n")
        self.assertEqual(self.run_cli([report], "--min-observed-changed-coverage", "0").returncode, 2)
        self.assertEqual(self.run_cli([report, report], "--same-revision-and-config",
                                      "--min-observed-changed-coverage", "0").returncode, 2)

    def test_observed_floor_rejects_changed_file_with_no_measured_changed_line(self):
        self.source.write_bytes(b"a = 1\nb = 2\nc = 2\n")
        second = self.repo / "other.py"
        second.write_bytes(b"d = 7\n")
        self.git("add", ".")
        self.git("commit", "-qm", "two changed files")
        self.patch.write_bytes(subprocess.check_output(["git", "-C", str(self.repo), "diff", self.base, "HEAD"]))
        report = self.root / "two.info"
        report.write_text("SF:app.py\nDA:2,1\nLF:1\nLH:1\nend_of_record\n"
                          "SF:other.py\nLF:0\nLH:0\nend_of_record\n")
        payload = self.result(self.run_cli([report], "--min-observed-changed-coverage", "0"), 1)
        self.assertFalse(payload["observed_changed_line_gate"]["subset_evidence_valid"])

    def test_observed_floor_refuses_omitted_untracked_paths(self):
        (self.repo / "untracked.py").write_text("z = 3\n")
        report = self.lcov("partial.info", [(1, 1)])
        self.source.write_bytes(b"a = 3\nb = 3\nc = 3\n")
        proc = subprocess.run([sys.executable, "-B", str(ROOT / "coverwhy_candidate_diff.py"),
                               str(report), "--format", "lcov", "--git-root", str(self.repo),
                               "--git-mode", "merge-base-working-tree", "--git-base", self.base,
                               "--source-root", str(self.repo), "--min-observed-changed-coverage", "0", "--json"],
                              capture_output=True, text=True)
        payload = self.result(proc, 1)
        self.assertTrue(payload["git_patch"]["untracked_paths_omitted"])
        self.assertFalse(payload["observed_changed_line_gate"]["subset_evidence_valid"])

    def test_plain_output_actionable_file_has_fixed_prefix(self):
        one = self.lcov("one.info", [(1, 1), (2, 0), (3, 0)])
        process = self.run_cli([one], as_json=False)
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertIn("- app.py: missed [2, 3]", process.stdout)
        self.assertFalse(any(line.lstrip().startswith("::") for line in process.stdout.splitlines()))

    @unittest.skipIf(os.name == "nt", "leading colon filename is not a valid Windows path")
    def test_plain_output_cannot_start_github_workflow_command_from_filename(self):
        path = "::warning::fixture_only.py"
        source = self.repo / path
        source.write_bytes(b"x = 1\n")
        self.git("add", ".")
        self.git("commit", "-qm", "workflow-command-shaped path")
        source.write_bytes(b"x = 2\n")
        self.patch.write_bytes(subprocess.check_output(["git", "-C", str(self.repo), "diff"]))
        report = self.lcov("unsafe-name.info", [(1, 0)], path=path)
        text = self.run_cli([report], "--min-changed-coverage", "100", as_json=False)
        self.assertEqual(text.returncode, 1, text.stderr)
        self.assertIn("- " + path + ": missed [1]", text.stdout)
        self.assertFalse(any(line.lstrip().startswith("::") for line in text.stdout.splitlines()))
        payload = self.result(self.run_cli([report], "--min-changed-coverage", "100"), 1)
        self.assertEqual(payload["changed_line_evidence"]["files"][0]["path"], path)
        self.assertEqual(payload["changed_line_gate"]["status"], "fail")

    def test_existing_candidate_stdout_legacy_escape_and_json_semantics(self):
        # Explicit synthetic saved patch and report, without opening the
        # protected command-shaped filename. Capture stdout locally only.
        path="##[warning]COVERWHY_LOCAL_ONLY_PROBE.py"
        patch=f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -1 +1 @@\n-x=1\n+x=2\n"
        self.patch.write_text(patch,encoding="utf-8")
        report=self.lcov("legacy-name.info",[(1,0)],path=path)
        for as_json in (False,True):
            result=self.run_cli([report],source=False,as_json=as_json)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertNotIn("##[",result.stdout)
            self.assertIn("COVERWHY_LOCAL_ONLY_PROBE",result.stdout)
            if as_json:
                self.assertEqual(json.loads(result.stdout)["changed_line_evidence"]["files"][0]["path"],path)

    def test_direct_or_compatible(self):
        one = self.lcov("one.info", [(1, 1), (2, 0), (3, 0)])
        two = self.lcov("two.info", [(1, 0), (2, 1), (3, 1)])
        data = self.result(self.run_cli([one, two], "--same-revision-and-config", "--min-changed-coverage", "100", native=True), 0)
        self.assertEqual((data["changed_line_gate"]["covered"], data["changed_line_gate"]["measured"]), (3, 3))
        self.assertEqual(data["shard_merge"]["shard_count"], 2)
        self.assertFalse(data["git_patch"]["report_provenance_verified"])
        data = self.result(self.run_cli([one, two], "--min-changed-coverage", "0"), 1)
        self.assertEqual(data["shard_merge"]["status"], "inconclusive")
        self.assertIsNone(data["changed_line_evidence"]["coverage_percent"])

    def test_direct_or_disjoint_explicitly_uncovered(self):
        one = self.lcov("one.info", [(1, 0)])
        two = self.lcov("two.info", [(2, 0), (3, 0)])
        data = self.result(self.run_cli([one, two], "--same-revision-and-config", "--min-changed-coverage", "0"), 1)
        self.assertEqual(data["shard_merge"]["observed_distinct_lines"], 3)
        self.assertEqual(data["shard_merge"]["observed_covered_lower_bound"], 0)
        self.assertEqual(data["changed_line_evidence"]["counts"]["unknown"], 3)
        self.assertIsNone(data["changed_line_evidence"]["coverage_percent"])

    def test_python_literal_and_merged(self):
        one = self.python_report("one.json", [(1, 1), (2, 0), (3, 0)])
        two = self.python_report("two.json", [(1, 0), (2, 1), (3, 1)])
        data = self.result(self.run_cli([one], "--min-changed-coverage", "100", fmt="coverage-py"), 1)
        self.assertEqual(data["changed_line_gate"]["covered"], 1)
        data = self.result(self.run_cli([one, two], "--same-revision-and-config", "--min-changed-coverage", "100", fmt="coverage-py"), 0)
        self.assertEqual(data["changed_line_gate"]["covered"], 3)

    def test_branch_and_ref_filter_scope(self):
        one = self.lcov("one.info", [(1, 1), (2, 1), (3, 1)], branches=True)
        data = self.result(self.run_cli([one], "--min-changed-coverage", "100", "--min-changed-branch-coverage", "50", "--diff-include", "app.py", native=True), 0)
        self.assertEqual(data["changed_line_gate"]["covered"], 3)
        self.assertEqual((data["changed_branch_gate"]["covered"], data["changed_branch_gate"]["measured"]), (1, 2))
        data = self.result(self.run_cli([one], "--min-changed-coverage", "0", "--diff-exclude", "app.py", native=True), 1)
        self.assertEqual(data["diff_scope"]["selected"]["entries"], 0)
        self.assertEqual(self.run_cli([one, one], "--same-revision-and-config", "--min-changed-branch-coverage", "0").returncode, 2)

    def test_report_roots_and_quiet(self):
        one = self.lcov("one.info", [(1, 1), (2, 0), (3, 0)], path="/first/app.py")
        two = self.lcov("two.info", [(1, 0), (2, 1), (3, 1)], path="/second/app.py")
        data = self.result(self.run_cli([one, two], "--report-root", "/first", "--report-root", "/second",
                                        "--same-revision-and-config", "--min-changed-coverage", "100"), 0)
        self.assertEqual(data["changed_line_gate"]["covered"], 3)
        quiet = self.run_cli([one], "--report-root", "/first", "--min-changed-coverage", "100", "--quiet", as_json=False)
        self.assertEqual(quiet.returncode, 1)
        self.assertEqual(quiet.stdout, "")
        self.assertIn("Threshold failed", quiet.stderr)

    def test_java_and_cobertura_single_native_fixtures(self):
        fixtures = ROOT / "examples/java-line-adapters"
        for fmt in ("jacoco", "clover"):
            flags = ["--project-prefix", "src"] if fmt == "jacoco" else ["--report-root", "/tmp/diffcover-java-audit/repo"]
            cmd = [sys.executable, "-B", str(ROOT / "coverwhy_candidate_diff.py"), str(fixtures / f"head/{fmt}.xml"),
                   "--format", fmt, "--diff", str(fixtures / "patch.diff"), "--source-root", str(fixtures / "candidate"),
                   "--min-changed-coverage", "50", "--min-changed-branch-coverage", "50", "--json", *flags]
            result = self.result(subprocess.run(cmd, capture_output=True, text=True), 0)
            self.assertEqual((result["changed_line_gate"]["covered"], result["changed_line_gate"]["measured"]), (2, 4))
            self.assertEqual((result["changed_branch_gate"]["covered"], result["changed_branch_gate"]["measured"]), (1, 2))
        fixtures = ROOT / "examples/branch-line-adapters"
        cmd = [sys.executable, "-B", str(ROOT / "coverwhy_candidate_diff.py"), str(fixtures / "head.xml"), "--format", "cobertura",
               "--diff", str(fixtures / "patch.diff"), "--source-root", str(fixtures),
               "--min-changed-branch-coverage", "50", "--json"]
        result = self.result(subprocess.run(cmd, capture_output=True, text=True), 0)
        self.assertEqual((result["changed_branch_gate"]["covered"], result["changed_branch_gate"]["measured"]), (1, 2))

    def _python_head(self, text):
        self.source.write_bytes(text.encode("utf-8"))
        self.git("add", "app.py")
        self.git("commit", "-qm", "fixture candidate")
        self.head = self.git("rev-parse", "HEAD").strip()
        self.patch.write_bytes(subprocess.check_output(["git", "-C", str(self.repo), "diff", self.base, self.head]))

    def test_python_plain_noncode_mixed_only_measured_counts(self):
        self._python_head("a = 1\n# new note\n\nb = 2\nc = 1\n")
        report = self.python_report("head.json", [(1, 1), (4, 1), (5, 1)])
        result = self.result(self.run_cli([report], "--min-changed-coverage", "100", fmt="coverage-py"), 0)
        e = result["changed_line_evidence"]
        self.assertEqual((e["counts"]["covered"], e["counts"]["non_code"], e["counts"]["unmeasured"]), (1, 2, 0))
        self.assertEqual(e["files"][0]["non_code"], [2, 3])
        self.assertFalse(e["immutable_source_non_code_verified"])
        orphan = self.python_report("shard.json", [(1, 1), (4, 1), (5, 1)])
        result = self.result(self.run_cli([report, orphan], "--same-revision-and-config",
                                          "--min-changed-coverage", "0", fmt="coverage-py"), 1)
        self.assertFalse(result["changed_line_evidence"]["counts"].get("non_code", 0))

    def test_python_noncode_requires_explicit_immutable_blob_for_na(self):
        self._python_head("a = 1\n# new note\n\nb = 1\nc = 1\n")
        report = self.python_report("head.json", [(1, 1), (4, 1), (5, 1)])
        flags = ("--min-changed-coverage", "100", "--allow-no-applicable")
        ordinary = self.result(self.run_cli([report], "--min-changed-coverage", "0",
                                            fmt="coverage-py", native=True), 1)
        self.assertEqual(ordinary["changed_line_evidence"]["status"], "no_measured_changed_lines")
        self.assertIsNone(ordinary["changed_line_evidence"]["coverage_percent"])
        result = self.result(self.run_cli([report], *flags, fmt="coverage-py", native=True), 0)
        self.assertEqual(result["changed_line_gate"]["status"], "not_applicable")
        self.assertTrue(result["changed_line_evidence"]["immutable_source_non_code_verified"])
        self.assertFalse(result["report_provenance_verified"])
        self.assertIsNone(result["changed_line_evidence"]["coverage_percent"])
        self.assertEqual(self.run_cli([report], *flags, fmt="coverage-py").returncode, 2)
        # Local source still matches every patch coordinate, but differs outside
        # them: Git head binding must refuse a zero-line waiver.
        with self.source.open("ab") as f:
            f.write(b"new_variable = 7\n")
        stale = self.result(self.run_cli([report], *flags, fmt="coverage-py", native=True), 1)
        self.assertFalse(stale["no_applicable_decision"]["allowed"])
        self.assertFalse(stale["changed_line_evidence"]["immutable_source_non_code_verified"])

    def test_python_semantic_text_never_waived(self):
        from coverwhy_line_diff import _plain_python_non_code

        cases = (
            ('x = """some text\n# not a comment\n\nlast"""\n', [2, 3]),
            ('x = (\n    # inside expression\n    1\n)\n', [2]),
            ('x = (\n    1 +\n    2\n)\n', [3]),
            ('# coding: latin-1\nx = 1\n', [1]),
            ('#!/usr/bin/env python3\nx = 1\n', [1]),
            ('# apparent note\nreturn 4\n', [1]),
            ('# apparent note\nif\n', [1]),
            ('# apparent note\n' + ' ' * (512 * 1024) + '\n', [1]),
        )
        for text, lines in cases:
            with self.subTest(text=text[:80]):
                self.assertEqual(_plain_python_non_code(text.encode(), text, lines), set())
        good = "if True:\n    # documentation\n    value = 3\n\n"
        self.assertEqual(_plain_python_non_code(good.encode(), good, [2, 4]), {2, 4})

    def test_python_measured_comment_rejected_explicit_exclusion_not_waived(self):
        self._python_head("a = 1\n# new note\nb = 1\nc = 1\n")
        measured = self.python_report("contradiction.json", [(1, 1), (2, 1), (3, 1), (4, 1)])
        self.assertEqual(self.run_cli([measured], "--min-changed-coverage", "0", fmt="coverage-py").returncode, 2)
        excluded = self.python_report("excluded.json", [(1, 1), (3, 1), (4, 1)])
        payload = json.loads(excluded.read_text())
        payload["files"]["app.py"]["excluded_lines"] = [2]
        excluded.write_text(json.dumps(payload))
        result = self.result(self.run_cli([excluded], "--min-changed-coverage", "0", fmt="coverage-py"), 1)
        self.assertEqual(result["changed_line_evidence"]["counts"]["non_code"], 0)
        self.assertEqual(result["changed_line_evidence"]["counts"]["unmeasured"], 1)

    def _native_rename(self, name="renamed.py", *, edit=True):
        self.base = self.head
        self.git("mv", "app.py", name)
        target = self.repo / name
        if edit:
            target.write_bytes(b"a = 3\nb = 2\nc = 2\n")
        self.git("add", ".")
        self.git("commit", "-qm", "rename candidate")
        self.head = self.git("rev-parse", "HEAD").strip()
        return target

    def test_native_rename_opt_in_counts_only_edited_lines_default_unchanged(self):
        self._native_rename()
        report = self.lcov("rename.info", [(1, 1), (2, 0), (3, 0)], path="renamed.py")
        default = self.result(self.run_cli([report], "--min-changed-coverage", "90", native=True), 1)
        self.assertEqual((default["changed_line_gate"]["covered"], default["changed_line_gate"]["measured"]), (1, 3))
        self.assertNotIn("rename_detection", default["git_patch"])
        result = self.result(self.run_cli([report], "--detect-renames", "--min-changed-coverage", "90", native=True), 0)
        self.assertEqual((result["changed_line_gate"]["covered"], result["changed_line_gate"]["measured"]), (1, 1))
        self.assertEqual(result["git_patch"]["rename_detection"], "git-find-renames-50-percent")
        self.assertEqual(result["git_patch"]["rename_sources_verified"], 1)
        self.assertFalse(result["git_patch"]["report_provenance_verified"])

    def test_native_rename_quoted_names_and_destination_filters(self):
        name = "edited café file.py"
        self._native_rename(name)
        report = self.lcov("quoted.info", [(1, 1), (2, 0), (3, 0)], path=name)
        for selection in (("--diff-include", name), ("--diff-exclude", "app.py")):
            with self.subTest(selection=selection):
                result = self.result(self.run_cli([report], "--detect-renames", "--min-changed-coverage", "90", *selection, native=True), 0)
                self.assertEqual(result["changed_line_evidence"]["files"][0]["path"], name)
                self.assertEqual(result["git_patch"]["rename_sources_verified"], 1)
        result = self.result(self.run_cli([report], "--detect-renames", "--min-changed-coverage", "0",
                                          "--allow-no-applicable", "--diff-include", "app.py", native=True), 1)
        self.assertFalse(result["no_applicable_decision"]["allowed"])

    def test_native_pure_rename_waives_only_with_exact_source_and_explicit_policy(self):
        target = self._native_rename(edit=False)
        report = self.lcov("pure.info", [(1, 1), (2, 0), (3, 0)], path="renamed.py")
        result = self.result(self.run_cli([report], "--detect-renames", "--min-changed-coverage", "90", native=True), 1)
        self.assertIsNone(result["changed_line_evidence"]["coverage_percent"])
        result = self.result(self.run_cli([report], "--detect-renames", "--min-changed-coverage", "90",
                                          "--allow-no-applicable", native=True), 0)
        self.assertEqual(result["changed_line_gate"]["status"], "not_applicable")
        self.assertFalse(result["changed_line_gate"]["complete"])
        self.assertEqual(result["changed_line_gate"]["measured"], 0)
        self.assertIsNone(result["changed_line_evidence"]["coverage_percent"])
        target.write_bytes(b"a = 9\nb = 2\nc = 2\n")
        failed = self.run_cli([report], "--detect-renames", "--min-changed-coverage", "0", "--allow-no-applicable", native=True)
        self.assertEqual(failed.returncode, 2)
        self.assertIn("exact candidate Git blob", failed.stderr)
        self.assertEqual(failed.stdout, "")

    def test_native_rename_rejects_saved_mutable_no_source_and_untracked(self):
        self._native_rename()
        report = self.lcov("rename-opts.info", [(1, 1), (2, 0), (3, 0)], path="renamed.py")
        for flags, kwargs in (
            ((), {"native": False}),
            ((), {"native": True, "source": False}),
            (("--git-mode", "working-tree"), {"native": True}),
            (("--include-untracked",), {"native": True}),
        ):
            with self.subTest(flags=flags, kwargs=kwargs):
                failed = self.run_cli([report], "--detect-renames", "--min-changed-coverage", "0", *flags, **kwargs)
                self.assertEqual(failed.returncode, 2)
                self.assertIn("--detect-renames requires immutable native Git scope", failed.stderr)
                self.assertEqual(failed.stdout, "")

    def test_native_rename_rejects_stale_unmodified_region_even_with_matching_hunk(self):
        self.source.write_bytes(b"".join(f"x{i} = {i}\n".encode() for i in range(20)))
        self.git("add", ".")
        self.git("commit", "-qm", "long original")
        self.base = self.git("rev-parse", "HEAD").strip()
        self.git("mv", "app.py", "renamed.py")
        target = self.repo / "renamed.py"
        target.write_bytes(target.read_bytes().replace(b"x0 = 0\n", b"x0 = 7\n"))
        self.git("add", ".")
        self.git("commit", "-qm", "edit at top")
        self.head = self.git("rev-parse", "HEAD").strip()
        report = self.lcov("stale.info", [(i, 1) for i in range(1, 21)], path="renamed.py")
        self.result(self.run_cli([report], "--detect-renames", "--min-changed-coverage", "90", native=True), 0)
        target.write_bytes(target.read_bytes().replace(b"x19 = 19\n", b"x19 = 99\n"))
        failed = self.run_cli([report], "--detect-renames", "--min-changed-coverage", "0", native=True)
        self.assertEqual(failed.returncode, 2)
        self.assertIn("exact candidate Git blob", failed.stderr)

    def test_native_rename_rejects_pure_binary(self):
        # Git does not emit a binary marker for an exact binary rename.
        self.source.write_bytes(b"x\x00y")
        self.git("add", ".")
        self.git("commit", "-qm", "binary original")
        self.head = self.git("rev-parse", "HEAD").strip()
        self._native_rename(edit=False)
        report = self.lcov("binary.info", [(1, 1)], path="renamed.py")
        failed = self.run_cli([report], "--detect-renames", "--min-changed-coverage", "0", "--allow-no-applicable", native=True)
        self.assertEqual(failed.returncode, 2)
        self.assertIn("non-binary UTF-8", failed.stderr)

    def test_native_rename_rechecks_source_before_emitting_result(self):
        from coverwhy import _prepare_diff, _read_diff, _label_diff_scope
        from coverwhy_candidate_diff import _parser
        target = self._native_rename(edit=False)
        report = self.lcov("recheck.info", [(1, 1)], path="renamed.py")
        args = _parser().parse_args([str(report), "--format", "lcov", "--git-root", str(self.repo), "--git-mode", "committed",
                                     "--git-base", self.base, "--git-head", self.head, "--source-root", str(self.repo), "--detect-renames"])
        args.exclude = []
        _prepare_diff(args)
        _read_diff(args)
        self.assertEqual(args.git_rename_verified, 1)
        target.write_bytes(b"changed after proof\n")
        with self.assertRaisesRegex(ValueError, "exact candidate Git blob"):
            _label_diff_scope(args, {})

    def test_native_rename_scope_proof_missing_cannot_waive(self):
        from coverwhy_git_diff import acquire_git_diff
        from coverwhy_diff_scope import select_patch, verified_no_applicable
        self._native_rename(edit=False)
        report = self.lcov("waive-proof.info", [(1, 1)], path="renamed.py")
        result = self.result(self.run_cli([report], "--detect-renames", "--min-changed-coverage", "0", "--allow-no-applicable", native=True), 0)
        acquired = acquire_git_diff(self.repo, mode="committed", base=self.base, head=self.head, detect_renames=True)
        decision = verified_no_applicable(select_patch(acquired.text), acquisition=acquired,
                                          evidence=result["changed_line_evidence"], allow=True)
        self.assertFalse(decision.allowed)
        self.assertIn("rename source proof", decision.reason)

    def test_native_rename_refuses_symlinked_destination_source(self):
        target = self._native_rename(edit=False)
        report = self.lcov("symlink.info", [(1, 1)], path="renamed.py")
        actual = self.root / "alias-target.py"
        actual.write_bytes(target.read_bytes())
        target.unlink()
        try:
            target.symlink_to(actual)
        except (OSError, NotImplementedError):
            self.skipTest("symlink creation unavailable")
        failed = self.run_cli([report], "--detect-renames", "--min-changed-coverage", "0", "--allow-no-applicable", native=True)
        self.assertEqual(failed.returncode, 2)
        self.assertIn("verify exact bounded native rename source", failed.stderr)
