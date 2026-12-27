"""Native report annotation replay, exact source binding and escaping."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from coverwhy_annotations import escape_property, project_annotations, workflow_commands
from coverwhy_changed_quality import compare_changed_quality
from coverwhy_quality_adapters import parse_saved_quality

ROOT = Path(__file__).resolve().parent
JAVA = ROOT / "examples" / "java-line-adapters"
QUAL = ROOT / "examples" / "changed-quality-adapters"
BRANCH = ROOT / "examples" / "branch-line-adapters"


class AnnotationTests(unittest.TestCase):
    def native_coverage(self, fmt, base, head, patch, source, opts):
        result = subprocess.run([sys.executable, "-m", "coverwhy", str(base), str(head), "--format", fmt,
            "--diff", str(patch), "--source-root", str(source), "--changed-branches", "--json"]+opts,
            cwd=ROOT, capture_output=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_native_java_line_and_branch_annotations(self):
        for fmt in ("jacoco", "clover"):
            with self.subTest(fmt=fmt):
                opts = ["--project-prefix","src"] if fmt == "jacoco" else ["--head-report-root","/tmp/diffcover-java-audit/repo"]
                report = self.native_coverage(fmt, JAVA/"base"/(fmt+".xml"), JAVA/"head"/(fmt+".xml"),
                    JAVA/"patch.diff", JAVA/"candidate", opts)
                projection = project_annotations(report, (JAVA/"patch.diff").read_bytes(), JAVA/"candidate")
                coords = [(r["path"], r["line"], r["kind"]) for r in projection["annotations"]]
                self.assertEqual(coords, [("src/fixtures/A.java",4,"branch"),("src/fixtures/A.java",10,"line"),("src/other/A.java",3,"line")])
                self.assertTrue(projection["annotated_hunks_verified"])
                self.assertFalse(projection["report_provenance_verified"])
                self.assertEqual(workflow_commands(projection).count("::warning file="), 3)
                corrupt = copy.deepcopy(report)
                row = next(r for r in corrupt["changed_line_evidence"]["files"] if r["uncovered"])
                row["uncovered"][0] = 999
                with self.assertRaises(ValueError):
                    project_annotations(corrupt, (JAVA/"patch.diff").read_bytes(), JAVA/"candidate")

    def test_native_lcov_and_cobertura_branch_reports(self):
        for fmt, ext in (("lcov","info"),("cobertura","xml")):
            with self.subTest(fmt=fmt):
                report = self.native_coverage(fmt, BRANCH/("base."+ext), BRANCH/("head."+ext), BRANCH/"patch.diff", BRANCH, [])
                projection = project_annotations(report, (BRANCH/"patch.diff").read_bytes(), BRANCH)
                self.assertTrue(any(r["kind"]=="branch" for r in projection["annotations"]))

    def quality(self, show=True):
        report = parse_saved_quality((QUAL/"flake8.txt").read_bytes(),"flake8")
        return compare_changed_quality(report, (QUAL/"python.patch").read_bytes(), source_root=QUAL,
            analyzed_files=b'["x.py"]', attest_complete_scope=True, show_identifiers=show)

    def test_native_quality_uses_exact_identifier_not_private_messages(self):
        projection = project_annotations(self.quality(), (QUAL/"python.patch").read_bytes(), QUAL, redacted_source_context=True)
        self.assertEqual(len(projection["annotations"]), 1)  # two findings on same line, one annotation
        annotation = projection["annotations"][0]
        self.assertEqual((annotation["path"], annotation["line"], annotation["kind"]), ("x.py",2,"quality"))
        self.assertEqual(annotation["context"]["snippet"], "[source text withheld]")
        self.assertNotIn("missing_new", json.dumps(projection))
        self.assertNotIn("source text withheld", workflow_commands(projection))
        with self.assertRaises(ValueError):
            project_annotations(self.quality(False), (QUAL/"python.patch").read_bytes(), QUAL)

    def test_no_forged_path_line_or_unverified_source(self):
        report = self.quality()
        for field, value in (("path_text","outside.py"),("start_line",999),("path_text","../private.py")):
            candidate = copy.deepcopy(report)
            row = next(r for r in candidate["rows"] if r["classification"]=="changed")
            row[field] = value
            with self.assertRaises(ValueError):
                project_annotations(candidate, (QUAL/"python.patch").read_bytes(), QUAL)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root/"x.py").write_text("different\ncontent\n")
            with self.assertRaises(ValueError):
                project_annotations(report, (QUAL/"python.patch").read_bytes(), root)
            (root/"x.py").unlink()
            try:
                (root/"x.py").symlink_to(QUAL/"x.py")
            except (OSError, NotImplementedError):
                return
            with self.assertRaises(ValueError):
                project_annotations(report, (QUAL/"python.patch").read_bytes(), root)

    def test_escape_workflow_property_and_no_arbitrary_command_data(self):
        self.assertEqual(escape_property("a%,b:c\r\n"),"a%25%2Cb%3Ac%0D%0A")
        payload = {"schema":"coverwhy-annotations-v1", "annotations":[{"kind":"line", "path":"src/a%,b.py", "line":1,
                   "message":"\n::error::secrets", "context":{"snippet":"secret"}}]}
        result = workflow_commands(payload)
        self.assertIn("file=src/a%25%2Cb.py,line=1",result)
        self.assertNotIn("secret",result)
        payload["annotations"][0]["line"] = "1\n::error::secret"
        with self.assertRaises(ValueError):
            workflow_commands(payload)

    def test_cli_no_posting_and_fixed_error(self):
        with tempfile.TemporaryDirectory() as folder:
            report = Path(folder)/"report.json"
            report.write_text(json.dumps(self.quality()), encoding="utf-8")
            command = [sys.executable,"-m","coverwhy_annotations",str(report),str(QUAL/"python.patch"),"--source-root",str(QUAL)]
            github = subprocess.run(command+["--output-format","github"],cwd=ROOT,capture_output=True,check=False)
            self.assertEqual(github.returncode,0,github.stderr)
            self.assertIn(b"::warning file=x.py,line=2",github.stdout)
            rejected = subprocess.run(command+["--output-format","github","--redacted-source-context"],cwd=ROOT,capture_output=True,check=False)
            self.assertEqual(rejected.returncode,2)
            self.assertEqual(rejected.stdout,b"")
            report.write_text('{"schema":"coverwhy-changed-quality-v1","schema":"forged"}')
            r = subprocess.run(command,cwd=ROOT,capture_output=True,check=False)
            self.assertEqual(r.returncode,2)
            self.assertEqual(r.stdout,b"")

    def test_candidate_only_wrapper_and_cap(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)
            values = ["v=1" for _ in range(101)]
            (source/"code%,file.py").write_text("\n".join(values)+"\n",encoding="utf-8")
            patch = ("diff --git a/code%,file.py b/code%,file.py\n--- /dev/null\n+++ b/code%,file.py\n@@ -0,0 +1,101 @@\n"+
                "".join("+"+v+"\n" for v in values)).encode()
            row = {"path":"code%,file.py","status":"observed","covered":[],"uncovered":list(range(1,102)),"unmeasured":[],"unknown":[]}
            report = {"mode":"candidate-diff","format":"lcov","baseline_supplied":False,"changed_line_evidence":{
                "format":"lcov","status":"complete","source_verified":True,
                "counts":{"covered":0,"uncovered":101,"unmeasured":0,"unknown":0,"opaque_files":0},
                "coverage_percent":"0.00","files":[row]}}
            projection = project_annotations(report,patch,source)
            self.assertEqual(len(projection["annotations"]),100)
            self.assertEqual(projection["omitted_annotations"],1)
            self.assertIn("file=code%25%2Cfile.py",workflow_commands(projection))
            row.update(uncovered=[],covered=list(range(1,102)))
            report["changed_line_evidence"]["counts"].update(covered=101,uncovered=0)
            report["changed_line_evidence"]["coverage_percent"]="100.00"
            empty=project_annotations(report,patch,source)
            self.assertFalse(empty["annotated_hunks_verified"])
            self.assertEqual(workflow_commands(empty),"")
