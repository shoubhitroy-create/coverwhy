"""Atomic exclusive multi-output tests on native saved report evidence."""
from __future__ import annotations

import copy
import json
from pathlib import Path, PureWindowsPath
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from coverwhy_changed_quality import compare_changed_quality
from coverwhy_quality_adapters import parse_saved_quality
from coverwhy_report_writer import ReportWriteError, write_reports

ROOT=Path(__file__).resolve().parent
FIX=ROOT/"examples"/"changed-quality-adapters"


class WriterTests(unittest.TestCase):
    def setUp(self):
        holder=tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root=Path(holder.name)
        raw=parse_saved_quality((FIX/"flake8.txt").read_bytes(),"flake8")
        self.patch=(FIX/"python.patch").read_bytes()
        self.report=compare_changed_quality(raw,self.patch,source_root=FIX,analyzed_files=b'["x.py"]',
            attest_complete_scope=True,max_changed_findings=0,show_identifiers=True)

    def test_all_four_outputs_native_and_gate_receipt(self):
        targets={fmt:self.root/name for fmt,name in (("json","review.json"),("markdown","review.md"),("html","review.html"),("annotations","warnings.txt"))}
        receipt=write_reports(self.report,targets,patch=self.patch,source_root=FIX)
        self.assertEqual(receipt.written,tuple(targets))
        self.assertEqual(receipt.analyzer_status,1)
        self.assertEqual(json.loads(targets["json"].read_bytes()),self.report)
        self.assertIn("FAIL",targets["markdown"].read_text())
        page=targets["html"].read_text()
        self.assertIn("Content-Security-Policy",page)
        self.assertNotIn("<script",page)
        warning=targets["annotations"].read_text()
        self.assertIn("::warning file=x.py,line=2",warning)
        self.assertNotIn("missing_new",warning)
        self.assertEqual(set(self.root.iterdir()),set(targets.values()))

    def test_invalid_target_preflight_writes_nothing(self):
        existing=self.root/"existing.md"
        existing.write_text("preserve")
        for bad in (existing,self.root/"wrong.py",self.root/"missing"/"review.md"):
            with self.subTest(bad=bad),self.assertRaises(ReportWriteError):
                write_reports(self.report,{"json":self.root/"new.json","markdown":bad})
            self.assertFalse((self.root/"new.json").exists())
        self.assertEqual(existing.read_text(),"preserve")

    def test_forbidden_worktree_ancestry_is_identity_bound_before_any_output(self):
        # On Windows a resolved long root and a short-name spelling of
        # a destination have unequal PureWindowsPath ancestors, even with
        # Windows case-insensitive comparison. Opened filesystem identity,
        # not textual ancestry, must decide whether a target can be written.
        long_root=PureWindowsPath(r"C:\Users\Long Folder Name\repo")
        short_target=PureWindowsPath(r"C:/Users/LONGFO~1/repo/report.md")
        self.assertNotIn(long_root,short_target.parents)
        worktree=self.root/"Long Folder Name"
        nested=worktree/"nested"
        nested.mkdir(parents=True)
        outside=self.root/"outside.json"
        for target in (worktree/"report.md",nested/"report.md"):
            with self.subTest(target=target),self.assertRaises(ReportWriteError):
                write_reports(self.report,{"json":outside,"markdown":target},forbidden_worktree=worktree)
            self.assertFalse(outside.exists())
            self.assertFalse(target.exists())
            self.assertEqual(list(nested.iterdir()),[])
            self.assertEqual(list(worktree.iterdir()),[nested])
        sibling=self.root/"Long Folder Name-other"
        sibling.mkdir()
        receipt=write_reports(self.report,{"json":sibling/"outside.json"},forbidden_worktree=worktree)
        self.assertEqual(receipt.written,("json",))
        self.assertEqual(receipt.analyzer_status,1)
        self.assertEqual(json.loads((sibling/"outside.json").read_text()),self.report)

    def test_dangling_link_and_parent_link_rejected(self):
        target=self.root/"link.md"
        real=self.root/"real"
        real.mkdir()
        folder=self.root/"linked-folder"
        try:
            target.symlink_to(self.root/"missing.md")
            folder.symlink_to(real,target_is_directory=True)
        except (OSError,NotImplementedError):
            self.skipTest("symlink creation unavailable")
        for bad in (target,folder/"report.md"):
            with self.subTest(bad=bad),self.assertRaises(ReportWriteError):
                write_reports(self.report,{"markdown":bad})
        self.assertTrue(target.is_symlink())
        self.assertFalse((real/"report.md").exists())

    def test_input_and_existing_hardlink_not_replaced(self):
        source=self.root/"input.json"
        source.write_text(json.dumps(self.report))
        with self.assertRaises(ReportWriteError):
            write_reports(self.report,{"json":source})
        self.assertEqual(json.loads(source.read_text()),self.report)
        alias=self.root/"alias.md"
        try:
            alias.hardlink_to(source)
        except AttributeError:  # Python 3.9 pathlib lacks hardlink_to
            import os
            os.link(source,alias)
        except OSError:
            self.skipTest("hardlinks unavailable")
        with self.assertRaises(ReportWriteError):
            write_reports(self.report,{"markdown":alias})
        self.assertEqual(json.loads(source.read_text()),self.report)

    def test_late_target_collision_does_not_overwrite_or_rollback_earlier(self):
        import coverwhy_report_writer as writer
        original=writer._publish
        final=self.root/"race.md"
        count=0
        def collide(parent,stage,name,destination,forbidden=None):
            nonlocal count
            count+=1
            if count==2:
                final.write_text("late independent writer")
            original(parent,stage,name,destination,forbidden)
        with patch.object(writer,"_publish",side_effect=collide),self.assertRaisesRegex(ReportWriteError,"after writing 1 complete"):
            write_reports(self.report,{"json":self.root/"complete.json","markdown":final})
        self.assertEqual(json.loads((self.root/"complete.json").read_bytes()),self.report)
        self.assertEqual(final.read_text(),"late independent writer")
        self.assertEqual({p.name for p in self.root.iterdir()},{"complete.json","race.md"})

    def test_saved_gate_tamper_and_original_status(self):
        with self.assertRaises(ReportWriteError):
            write_reports(self.report,{"json":self.root/"bad.json"},original_status=0)
        good=copy.deepcopy(self.report)
        good["changed_quality_gate"].update(max_changed_findings=2,status="pass",failures=[])
        receipt=write_reports(good,{"json":self.root/"pass.json"},original_status=1)
        self.assertEqual(receipt.analyzer_status,1)  # additional analyzer gate not in saved result
        altered=copy.deepcopy(self.report)
        altered["rows"][0]["path"]="::error::malicious"
        with self.assertRaises(ReportWriteError):
            write_reports(altered,{"markdown":self.root/"unsafe.md"})
        self.assertFalse((self.root/"unsafe.md").exists())

    def test_quality_report_cannot_hide_incompatible_coverage_gate(self):
        altered = copy.deepcopy(self.report)
        altered["changed_line_gate"] = {"status": "pass"}
        with self.assertRaises(ReportWriteError):
            write_reports(altered, {"markdown": self.root / "hidden-coverage.md"})

    def test_explicit_outputs_escape_legacy_workflow_intro(self):
        report=copy.deepcopy(self.report)
        report["rows"][0]["rule"]="##[error]untrusted"
        targets={"json":self.root/"a.json","markdown":self.root/"a.md","html":self.root/"a.html"}
        write_reports(report,targets)
        for target in targets.values():
            self.assertNotIn("##[",target.read_text())
        self.assertEqual(json.loads(targets["json"].read_bytes()),report)

    def test_cli_exit_gate_and_existing_dest(self):
        src=self.root/"input.json"
        src.write_text(json.dumps(self.report))
        args=[sys.executable,"-m","coverwhy_report_writer",str(src),"--markdown",str(self.root/"a.md"),"--json",str(self.root/"a.json")]
        result=subprocess.run(args,cwd=ROOT,capture_output=True,check=False)
        self.assertEqual(result.returncode,1,result.stderr)
        self.assertTrue((self.root/"a.md").exists())
        self.assertTrue((self.root/"a.json").exists())
        result=subprocess.run(args,cwd=ROOT,capture_output=True,check=False)
        self.assertEqual(result.returncode,2,result.stderr)

    def test_native_java_saved_coverage_multioutput_without_pairing_fabrication(self):
        fixture=ROOT/"examples"/"java-line-adapters"
        r=subprocess.run([sys.executable,"-m","coverwhy",str(fixture/"base/jacoco.xml"),str(fixture/"head/jacoco.xml"),
            "--format","jacoco","--project-prefix","src","--source-root",str(fixture/"candidate"),"--diff",str(fixture/"patch.diff"),
            "--changed-branches","--min-changed-branch-coverage","51","--json"],cwd=ROOT,capture_output=True,check=False)
        self.assertEqual(r.returncode,1,r.stderr)
        targets={"markdown":self.root/"java.md","html":self.root/"java.html","annotations":self.root/"java.txt"}
        receipt=write_reports(json.loads(r.stdout),targets,patch=(fixture/"patch.diff").read_bytes(),source_root=fixture/"candidate")
        self.assertEqual(receipt.analyzer_status,1)
        self.assertIn("1/2 (50.000%)",targets["markdown"].read_text())
        self.assertIn("Changed-branch gate",targets["html"].read_text())
        self.assertEqual(targets["annotations"].read_text().count("::warning file="),3)
