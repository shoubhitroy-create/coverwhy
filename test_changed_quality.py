"""Independent changed-quality mapping and fail-closed budget tests."""
from __future__ import annotations

import json
import random
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from coverwhy_changed_quality import compare_changed_quality, render_quality_output
from coverwhy_quality import parse_report

ROOT = Path(__file__).resolve().parent
PATCH = b"diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1,2 +1,3 @@\n a = 1\n+b = 2\n c = 3\n"
SOURCE = "a = 1\nb = 2\nc = 3\n"
MANIFEST = b'["x.py"]'


def ruff(name="x.py", line=2, *, end_line=None, end_column=2, code="F821"):
    return {"filename": name, "code": code, "message": "private finding text",
            "location": {"row": line, "column": 1},
            "end_location": {"row": end_line or line, "column": end_column}}


def parse(entries, fmt="ruff"):
    return parse_report(json.dumps(entries).encode(), fmt)


def eslint(name="x.py", messages=None):
    return {"filePath": name, "messages": messages or []}


def sarif(uri, base_id=None, *, base_uri=None):
    artifact = {"uri": uri}
    if base_id is not None:
        artifact["uriBaseId"] = base_id
    run = {"tool": {"driver": {"name": "scanner"}}, "results": [
        {"ruleId": "R", "message": {"text": "private finding"}, "locations": [{"physicalLocation": {
            "artifactLocation": artifact, "region": {"startLine": 2}}}]}]}
    if base_uri is not None:
        run["originalUriBaseIds"] = {base_id: {"uri": base_uri}}
    return parse({"version": "2.1.0", "runs": [run]}, "sarif")


class ChangedQualityTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        (self.root / "x.py").write_text(SOURCE, encoding="utf-8")

    def run_report(self, report, **kwargs):
        options = dict(source_root=self.root, analyzed_files=MANIFEST, attest_complete_scope=True, max_changed_findings=0)
        options.update(kwargs)
        return compare_changed_quality(report, PATCH, **options)

    def test_distinguish_changed_range_and_outside_patch(self):
        report = parse([ruff(line=2), ruff(line=3), ruff(name="other.py", line=1), ruff(line=1, end_line=2)])
        r = self.run_report(report, max_changed_findings=2)
        self.assertEqual(r["counts"], {"changed": 2, "outside_changed_lines": 1, "outside_patch": 1, "unresolved": 0})
        self.assertEqual(r["observed_affected_changed_lines"], 1)
        self.assertEqual(r["attested_clean_changed_line_fraction"], [0, 1])
        self.assertEqual(r["changed_quality_gate"]["status"], "pass")
        self.assertNotIn("private finding", json.dumps(r))
        self.assertNotIn("other.py", json.dumps(r))
        shown = self.run_report(report, show_identifiers=True)
        self.assertEqual(shown["rows"][0]["path_text"], "x.py")
        self.assertEqual(shown["rows"][0]["rule"], "F821")
        self.assertNotIn("private finding", json.dumps(shown))

    def test_exclusive_end_column_does_not_claim_next_line(self):
        r = self.run_report(parse([ruff(line=1, end_line=2, end_column=1)]))
        self.assertEqual(r["counts"]["outside_changed_lines"], 1)
        self.assertEqual(r["changed_quality_gate"]["status"], "pass")

    def test_independent_range_overlap_and_distinct_line_oracle(self):
        rng = random.Random(171)
        source = "".join(f"x = {n}\n" for n in range(1, 11))
        (self.root / "x.py").write_text(source)
        additions = {2, 5, 8}
        patch = ("diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1,7 +1,10 @@\n" +
                 "".join(("+" if n in additions else " ") + f"x = {n}\n" for n in range(1, 11))).encode()
        for _ in range(100):
            findings = []
            touched = set()
            affected = 0
            for i in range(rng.randrange(9)):
                start = rng.randint(1, 10)
                end = rng.randint(start, 10)
                last_col = rng.randint(1, 2)
                findings.append(ruff(line=start, end_line=end, end_column=last_col, code=f"F{i}"))
                expected = {n for n in additions if start <= n <= end and not (n == end and end > start and last_col == 1)}
                touched |= expected
                affected += bool(expected)
            r = compare_changed_quality(parse(findings), patch, source_root=self.root, analyzed_files=MANIFEST, attest_complete_scope=True)
            self.assertEqual((r["counts"]["changed"], r["observed_affected_changed_lines"]), (affected, len(touched)))
            self.assertEqual(r["attested_clean_changed_line_fraction"], [3 - len(touched), 3])

    def test_exact_clean_line_threshold_incomplete_fails_closed(self):
        (self.root / "x.py").write_text("one\ntwo\nthree\n")
        patch = b"diff --git a/x.py b/x.py\n--- /dev/null\n+++ b/x.py\n@@ -0,0 +1,3 @@\n+one\n+two\n+three\n"
        report = parse([ruff(line=1), ruff(line=2)])
        for threshold, expected in (("33.33", "pass"), ("33.34", "fail"), ("100/3", "pass")):
            r = compare_changed_quality(report, patch, source_root=self.root, analyzed_files=MANIFEST,
                    attest_complete_scope=True, min_clean_changed_percent=threshold)
            self.assertEqual(r["attested_clean_changed_line_fraction"], [1, 3])
            self.assertEqual(r["changed_quality_gate"]["status"], expected)
        r = compare_changed_quality(report, patch, source_root=self.root, min_clean_changed_percent="0")
        self.assertEqual(r["changed_quality_gate"]["status"], "fail")
        self.assertIsNone(r["attested_clean_changed_line_fraction"])
        for threshold in ("nan", "1e99999", "101"):
            with self.assertRaises(ValueError):
                compare_changed_quality(report, patch, min_clean_changed_percent=threshold)

    def test_scope_attestation_and_manifest_required_for_ruff_sarif(self):
        for kwargs in ({"attest_complete_scope": False}, {"analyzed_files": None}, {"analyzed_files": b'[]'}, {"source_root": None}):
            r = self.run_report(parse([]), **kwargs)
            self.assertEqual(r["status"], "inconclusive")
            self.assertIsNone(r["attested_clean_changed_line_fraction"])
            self.assertEqual(r["changed_quality_gate"]["status"], "fail")
        r = self.run_report(parse([]))
        self.assertEqual(r["attested_clean_changed_line_fraction"], [1, 1])
        self.assertEqual(r["changed_quality_gate"]["status"], "pass")

    def test_eslint_clean_inventory_and_contradictory_manifest(self):
        r = self.run_report(parse([eslint()], "eslint"), analyzed_files=None)
        self.assertEqual(r["status"], "complete_attested")
        self.assertEqual(r["changed_quality_gate"]["status"], "pass")
        r = self.run_report(parse([eslint("other.py")], "eslint"))
        self.assertEqual(r["changed_files_without_scope_evidence"], 1)
        self.assertEqual(r["status"], "inconclusive")
        self.assertEqual(r["changed_quality_gate"]["status"], "fail")

    def test_absolute_root_and_duplicate_aliases(self):
        report = parse([ruff(name="C:\\repo\\x.py")])
        r = self.run_report(report, report_root="C:\\repo", normalize_separators=True)
        self.assertEqual(r["counts"]["changed"], 1)
        self.assertEqual(r["changed_quality_gate"]["status"], "fail")
        r = self.run_report(report)
        self.assertEqual(r["counts"]["unresolved"], 1)
        self.assertEqual(r["status"], "inconclusive")
        r = self.run_report(parse([ruff(name="/repo/x.py"), ruff()]), report_root="/repo")
        self.assertEqual((r["ambiguous_paths"], r["counts"]["unresolved"]), (1, 2))
        self.assertEqual(r["observed_affected_changed_lines"], 0)
        self.assertEqual(r["changed_quality_gate"]["status"], "fail")

    def test_sarif_base_exact_local_and_remote_unknown(self):
        for report in (sarif("x.py"), sarif("file:///repo/x.py"), sarif("x.py", "%SRCROOT%", base_uri="file:///repo/")):
            r = self.run_report(report, report_root="/repo")
            self.assertEqual(r["counts"]["changed"], 1)
        for report in (sarif("x.py", "%SRCROOT%"), sarif("x.py", "%SRCROOT%", base_uri="https://remote/repo/"),
                       sarif("file://server/repo/x.py"), sarif("sub%2fx.py"), sarif("../x.py")):
            r = self.run_report(report, report_root="/repo")
            self.assertEqual(r["counts"]["unresolved"], 1)
            self.assertEqual(r["status"], "inconclusive")

    def test_duplicate_findings_and_out_of_range(self):
        r = self.run_report(parse([ruff(), ruff(), ruff(line=900)]))
        self.assertEqual(r["counts"]["unresolved"], 3)
        self.assertEqual(r["changed_quality_gate"]["status"], "fail")

    def test_source_mismatch_and_symlink(self):
        (self.root / "x.py").write_text("a = 1\nwrong\nc = 3\n")
        with self.assertRaises(ValueError):
            self.run_report(parse([ruff()]))
        (self.root / "x.py").unlink()
        target = self.root / "other.py"
        target.write_text(SOURCE)
        try:
            (self.root / "x.py").symlink_to(target)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks not available")
        r = self.run_report(parse([ruff()]))
        self.assertEqual(r["changed_files_without_source_proof"], 1)
        self.assertEqual(r["changed_quality_gate"]["status"], "fail")

    def test_opaque_and_empty_patch_fail_gate(self):
        for patch in (b"", b"diff --git a/blob.bin b/blob.bin\nBinary files a/blob.bin and b/blob.bin differ\n"):
            r = compare_changed_quality(parse([]), patch, source_root=self.root, attest_complete_scope=True,
                                       analyzed_files=MANIFEST, max_changed_findings=0)
            self.assertIsNone(r["attested_clean_changed_line_fraction"])
            self.assertEqual(r["changed_quality_gate"]["status"], "fail")

    def test_cli_advisory_fail_and_parse_error(self):
        report = self.root / "report.json"
        patch = self.root / "patch.diff"
        scope = self.root / "scope.json"
        report.write_text(json.dumps([ruff()]))
        patch.write_bytes(PATCH)
        scope.write_bytes(MANIFEST)
        base = [sys.executable, "-B", "-m", "coverwhy_changed_quality", str(report), str(patch),
                "--source-root", str(self.root), "--analyzed-files", str(scope), "--attest-complete-scope"]
        for policy, rc in (([], 0), (["--max-changed-findings", "0"], 1), (["--max-changed-findings", "1"], 0)):
            run = subprocess.run(base + policy, cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(run.returncode, rc, run.stderr)
            self.assertEqual(json.loads(run.stdout)["counts"]["changed"], 1)
            self.assertNotIn("private finding text", run.stdout)
        patch.write_bytes(b"not a patch\n")
        run = subprocess.run(base, cwd=ROOT, capture_output=True, text=True)
        self.assertEqual((run.returncode, run.stdout), (2, ""))
        self.assertNotIn(str(self.root), run.stderr)


if __name__ == "__main__":
    unittest.main()


class QualityOutputTests(unittest.TestCase):
    def test_native_flake8_cli_all_formats_identical_gate_status(self):
        fixtures = ROOT / "examples" / "changed-quality-adapters"
        base = [sys.executable, "-m", "coverwhy_changed_quality", str(fixtures/"flake8.txt"),
                str(fixtures/"python.patch"), "--format", "flake8", "--source-root", str(fixtures),
                "--max-changed-findings", "0"]
        for fmt in ("json", "markdown", "html"):
            with self.subTest(fmt=fmt):
                r = subprocess.run(base+["--output-format",fmt], cwd=ROOT, capture_output=True, check=False)
                self.assertEqual(r.returncode, 1, r.stderr)
                output = r.stdout.decode("utf-8")
                self.assertNotIn("missing_new", output)
                if fmt == "json":
                    self.assertEqual(json.loads(output)["counts"]["changed"], 2)
                else:
                    self.assertIn("2 changed findings", output)
                    self.assertIn("FAIL", output)
                    self.assertIn("N/A (not established)", output)
                if fmt == "html":
                    self.assertIn("Content-Security-Policy", output)
                    self.assertNotIn("<script", output)
                    self.assertNotIn("<a ", output)

    def test_opt_in_untrusted_identifiers_escape_both_outputs(self):
        report = parse([ruff(name="untrusted<script>@name.py", code="R<script>@unsafe")])
        result = compare_changed_quality(report, PATCH, show_identifiers=True)
        for fmt in ("markdown", "html"):
            output = render_quality_output(result, fmt)
            self.assertNotIn("<script>", output)
            self.assertNotIn("@name", output)
            self.assertNotIn("@unsafe", output)
            self.assertIn("\\u003c", output)
            self.assertNotIn("private finding text", output)

    def test_cli_escapes_legacy_runner_introducer_without_changing_json_rule(self):
        probe = "##[warning]COVERWHY_LOCAL_ONLY_PROBE"
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            (root/"x.py").write_text(SOURCE,encoding="utf-8")
            (root/"patch.diff").write_bytes(PATCH)
            (root/"report.json").write_text(json.dumps([ruff(name="outside.py", code=probe)]),encoding="utf-8")
            command=[sys.executable,"-m","coverwhy_changed_quality",str(root/"report.json"),str(root/"patch.diff"),
                     "--format","ruff","--source-root",str(root),"--show-identifiers"]
            for fmt in ("json","markdown","html"):
                with self.subTest(fmt=fmt):
                    result=subprocess.run(command+["--output-format",fmt],cwd=ROOT,capture_output=True,check=False)
                    self.assertEqual(result.returncode,0,result.stderr)
                    self.assertNotIn(b"##[",result.stdout)
                    self.assertIn(b"COVERWHY_LOCAL_ONLY_PROBE",result.stdout)
                    if fmt=="json":
                        self.assertEqual(json.loads(result.stdout)["rows"][0]["rule"],probe)
