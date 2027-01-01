"""Native report annotation replay, exact source binding and escaping."""
from __future__ import annotations

import copy
from hashlib import sha256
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

    def checks_cli(self, report, patch, source, *extra, rc=0):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root/"saved.json").write_text(json.dumps(report), encoding="utf-8")
            (root/"change.patch").write_bytes(patch)
            command = [sys.executable, "-m", "coverwhy_annotations", str(root/"saved.json"),
                       str(root/"change.patch"), "--source-root", str(source),
                       "--output-format", "github-checks", *extra]
            result = subprocess.run(command, cwd=ROOT, capture_output=True, check=False)
        self.assertEqual(result.returncode, rc, result.stderr)
        if rc:
            self.assertEqual(result.stdout, b"")
            self.assertNotIn(b"Traceback", result.stderr)
            return None
        self.assertEqual(result.stderr, b"")
        payload = json.loads(result.stdout)
        self.assertEqual(payload["schema"], "coverwhy-github-check-annotations-v1")
        self.assertEqual(payload["batch_limit"], 50)
        self.assertEqual(payload["annotation_count"],
                         sum(len(b["annotations"]) for b in payload["batches"]))
        self.assertTrue(all(set(b) == {"annotations"} and 0 < len(b["annotations"]) <= 50
                            for b in payload["batches"]))
        self.assertEqual(payload["supplied_patch_sha256"], sha256(patch).hexdigest())
        self.assertIs(payload["report_provenance_verified"], False)
        self.assertFalse(set(payload) & {"conclusion", "status", "head_sha", "output"})
        for batch in payload["batches"]:
            for item in batch["annotations"]:
                self.assertEqual(set(item), {"path", "start_line", "end_line", "annotation_level", "message"})
                self.assertEqual(item["start_line"], item["end_line"])
                self.assertEqual(item["annotation_level"], "warning")
                self.assertTrue(0 < len(item["message"].encode("utf-8")) < 64 * 1024)
        return payload

    def test_checks_api_native_reports_written_as_separate_batches(self):
        for fmt in ("jacoco", "clover", "lcov", "cobertura"):
            with self.subTest(fmt=fmt):
                if fmt in ("jacoco", "clover"):
                    opts = ["--project-prefix","src"] if fmt == "jacoco" else ["--head-report-root","/tmp/diffcover-java-audit/repo"]
                    patch, source = JAVA/"patch.diff", JAVA/"candidate"
                    report = self.native_coverage(fmt, JAVA/"base"/(fmt+".xml"), JAVA/"head"/(fmt+".xml"),
                                                  patch, source, opts)
                    count = 3
                else:
                    ext = "info" if fmt == "lcov" else "xml"
                    patch, source = BRANCH/"patch.diff", BRANCH
                    report = self.native_coverage(fmt, BRANCH/("base."+ext), BRANCH/("head."+ext),
                                                  patch, source, [])
                    count = 1
                payload = self.checks_cli(report, patch.read_bytes(), source)
                self.assertEqual(payload["annotation_count"], count)
                self.assertEqual(payload["withheld_metrics"], [])
                self.assertEqual(payload["withheld_observed_targets"], 0)
                self.assertTrue(payload["annotated_hunks_verified"])
                prior = project_annotations(report, patch.read_bytes(), source)
                self.assertEqual(
                    [(x["path"], x["start_line"], x["message"]) for x in payload["batches"][0]["annotations"]],
                    [(x["path"], x["line"], x["message"]) for x in prior["annotations"]])
        python = BRANCH/"python-exits"
        result = subprocess.run([sys.executable, "-m", "coverwhy_candidate_diff", str(python/"report.json"),
            "--format", "coverage-py", "--diff", str(python/"patch.diff"), "--source-root", str(python),
            "--changed-branches", "--json"], cwd=ROOT, capture_output=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = self.checks_cli(json.loads(result.stdout), (python/"patch.diff").read_bytes(), python)
        self.assertEqual(payload["annotation_count"], 3)
        self.assertEqual(payload["withheld_metrics"], [])
        quality = self.checks_cli(self.quality(), (QUAL/"python.patch").read_bytes(), QUAL)
        self.assertEqual(quality["annotation_count"], 1)
        self.assertEqual(quality["source_report_omitted_rows"], 0)
        self.assertEqual(quality["batches"][0]["annotations"][0]["path"], "x.py")
        self.assertNotIn("missing_new", json.dumps(quality))

    def test_checks_batch_boundaries_cap_literal_paths_and_determinism(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)
            name = "code%,file.py"
            values = ["v=1" for _ in range(101)]
            (source/name).write_text("\n".join(values)+"\n", encoding="utf-8")
            patch = (f"diff --git a/{name} b/{name}\n--- /dev/null\n+++ b/{name}\n@@ -0,0 +1,101 @@\n"+
                     "".join("+"+v+"\n" for v in values)).encode()
            for n in (0, 49, 50, 51, 100, 101):
                with self.subTest(n=n):
                    row = {"path":name,"status":"observed","covered":list(range(n+1,102)),
                           "uncovered":list(range(n,0,-1)),"unmeasured":[],"unknown":[]}
                    report = {"mode":"candidate-diff","format":"lcov","baseline_supplied":False,
                        "changed_line_evidence":{"format":"lcov","status":"complete","source_verified":True,
                        "report_note_count":0,"report_incomplete_count":0,
                        "counts":{"covered":101-n,"uncovered":n,"unmeasured":0,"unknown":0,"opaque_files":0},
                        "coverage_percent":f"{100*(101-n)/101:.2f}","files":[row]}}
                    payload = self.checks_cli(report, patch, source)
                    self.assertEqual(payload["annotation_count"], min(100,n))
                    self.assertEqual(payload["omitted_annotations"], max(0,n-100))
                    self.assertEqual([len(batch["annotations"]) for batch in payload["batches"]],
                                     [min(50,min(100,n)-i) for i in range(0,min(100,n),50)])
                    flat = [a for b in payload["batches"] for a in b["annotations"]]
                    self.assertEqual([(a["path"],a["start_line"]) for a in flat],
                                     [(name,i) for i in range(1,min(100,n)+1)])
                    self.assertIs(payload["annotated_hunks_verified"], bool(n))
                    if n == 51:
                        row["uncovered"].reverse()
                        self.assertEqual(payload, self.checks_cli(report, patch, source))
                        self.assertIn("file=code%25%2Cfile.py",workflow_commands(project_annotations(report,patch,source)))

    def test_checks_withholds_incomplete_metrics_independently_and_legacy(self):
        patch = (JAVA/"patch.diff").read_bytes()
        source = JAVA/"candidate"
        report = self.native_coverage("jacoco", JAVA/"base/jacoco.xml", JAVA/"head/jacoco.xml",
                                      JAVA/"patch.diff", source, ["--project-prefix","src"])
        branch = copy.deepcopy(report)
        branch["changed_branch_evidence"].update(status="inconclusive", coverage_percent=None, report_note_count=1)
        line = copy.deepcopy(report)
        line["changed_line_evidence"].update(status="inconclusive", coverage_percent=None,
                                             observed_subset_coverage_percent="50.00", report_note_count=1)
        head = copy.deepcopy(report)
        head["incomplete"] = {"head":["private tool message withheld"]}
        legacy = copy.deepcopy(report)
        del legacy["changed_line_evidence"]["report_note_count"]
        boolean = copy.deepcopy(report)
        boolean["changed_line_evidence"]["report_note_count"] = False  # not an integer receipt
        for candidate, names, count, withheld in ((branch,["branch"],2,1),(line,["line"],1,2),
                (head,["branch","line"],0,3),(legacy,["line"],1,2),(boolean,["line"],1,2)):
            with self.subTest(names=names, count=count):
                payload = self.checks_cli(candidate, patch, source)
                self.assertEqual(payload["withheld_metrics"], names)
                self.assertEqual(payload["annotation_count"], count)
                self.assertEqual(payload["withheld_observed_targets"], withheld)
                self.assertNotIn("private tool message",json.dumps(payload))
                if not count:
                    self.assertFalse(payload["annotated_hunks_verified"])
                    self.assertNotIn("src/fixtures",json.dumps(payload))
        q = self.quality()
        q.update(status="inconclusive", scope_attested_by_caller=False)
        payload = self.checks_cli(q, (QUAL/"python.patch").read_bytes(), QUAL)
        self.assertEqual((payload["annotation_count"],payload["withheld_observed_targets"]), (0,1))
        self.assertEqual(payload["withheld_metrics"], ["quality"])
        self.assertNotIn("x.py", json.dumps(payload))
        old = ROOT/"examples/walkthrough/python-swapped-lines"
        result = subprocess.run([sys.executable,"-m","coverwhy",str(old/"base.json"),str(old/"head.json"),
            "--diff",str(old/"diff.patch"),"--source-root",str(old/"head"),"--json"],
            cwd=ROOT,capture_output=True,check=False)
        self.assertEqual(result.returncode,0,result.stderr)
        payload = self.checks_cli(json.loads(result.stdout), (old/"diff.patch").read_bytes(), old/"head")
        self.assertEqual(payload["annotation_count"],0)
        self.assertEqual(payload["withheld_metrics"],["line"])

    def test_checks_scope_receipt_source_binding_and_privacy(self):
        patch = (QUAL/"python.patch").read_bytes()
        report = self.quality()
        for field, value in (("path_text","outside.py"),("start_line",999),("path_text","../private.py"),
                             ("path_text","##[secret].py"),("path_text","x.py\n::error::secret")):
            candidate = copy.deepcopy(report)
            row = next(r for r in candidate["rows"] if r["classification"]=="changed")
            row[field] = value
            with self.subTest(field=field,value=value):
                self.checks_cli(candidate,patch,QUAL,rc=2)
        self.checks_cli(report,patch,QUAL,"--redacted-source-context",rc=2)
        self.checks_cli(self.quality(False),patch,QUAL,rc=2)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root/"x.py").write_text("different\ncontent\n",encoding="utf-8")
            self.checks_cli(report,patch,root,rc=2)
            (root/"x.py").unlink()
            self.checks_cli(report,patch,root,rc=2)
            try:
                (root/"x.py").symlink_to(QUAL/"x.py")
            except (OSError,NotImplementedError):
                pass
            else:
                self.checks_cli(report,patch,root,rc=2)
        native_patch = (JAVA/"patch.diff").read_bytes()
        source = JAVA/"candidate"
        native = self.native_coverage("jacoco",JAVA/"base/jacoco.xml",JAVA/"head/jacoco.xml",
                                      JAVA/"patch.diff",source,["--project-prefix","src"])
        native["git_patch"]={"mode":"working-tree","sha256":sha256(native_patch).hexdigest(),
            "untracked_paths_omitted":False,"report_provenance_verified":False}
        self.assertEqual(self.checks_cli(native,native_patch,source)["annotation_count"],3)
        native["git_patch"]["untracked_paths_omitted"] = True
        withheld = self.checks_cli(native,native_patch,source)
        self.assertEqual(withheld["annotation_count"],0)
        self.assertEqual(withheld["withheld_metrics"],["branch","line"])
        native["git_patch"]["sha256"] = "0"*64
        self.checks_cli(native,native_patch,source,rc=2)
