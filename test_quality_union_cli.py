"""Standalone saved quality union CLI using genuine archived checker reports."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
FIX = ROOT/"examples/quality-union"
REV = "a"*40
ALL = ["app.py", "clean.py"]


def receipt(path, fmt, version, revision=REV, scope=None):
    return dict(report_sha256=sha256(path.read_bytes()).hexdigest(), format=fmt, producer_version=version,
                configuration_sha256=sha256((version+" controlled settings").encode()).hexdigest(),
                source_revision=revision, analyzed_files=ALL if scope is None else scope, scope_complete=True,
                report_root="/tmp/cw-quality-union-native" if fmt in ("ruff","sarif") else None)


class QualityUnionCLI(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.file = self.root/"receipts.json"
        self.reports = [FIX/"both.json", FIX/"both.pyflakes"]
        self.receipts = [receipt(self.reports[0],"ruff","0.17.8"),receipt(self.reports[1],"pyflakes","3.2.0")]
        self.file.write_text(json.dumps(self.receipts),encoding="utf-8")

    def run_cli(self, *flags, reports=None, source=True, patch=True, attest=True):
        report_paths=self.reports if reports is None else reports
        command=[sys.executable,"-B",str(ROOT/"coverwhy_quality_union_cli.py"),*map(str,report_paths),
                 "--receipts",str(self.file)]
        if attest:
            command += ["--attest-receipts"]
        if source:
            command += ["--source-root",str(FIX)]
        if patch:
            command += ["--diff",str(FIX/"patch.diff")]
        return subprocess.run(command+list(flags),capture_output=True,text=True)

    def result(self, proc, rc):
        self.assertEqual(proc.returncode,rc,proc.stderr)
        return json.loads(proc.stdout)

    def test_native_reports_and_distinct_tool_scope_gate(self):
        data=self.result(self.run_cli("--max-changed-findings","4","--min-clean-changed-percent","60"),0)
        self.assertEqual(data["status"],"complete_attested")
        self.assertEqual(data["counts"]["changed"],4)
        self.assertEqual(data["attested_clean_changed_line_fraction"],[3,5])
        self.assertFalse(data["report_provenance_verified"])
        self.assertTrue(data["receipt_attestation_explicit"])
        self.assertEqual(data["changed_quality_gate"]["status"],"pass")
        failed=self.result(self.run_cli("--min-clean-changed-percent","60.0000001"),1)
        self.assertEqual(failed["changed_quality_gate"]["status"],"fail")

    def test_unknown_scope_no_source_or_missing_attestation_cannot_pass(self):
        for changes in (dict(source=False),dict(attest=False)):
            data=self.result(self.run_cli("--max-changed-findings","100",**changes),1)
            self.assertEqual(data["status"],"inconclusive")
            self.assertIsNone(data["attested_clean_changed_line_fraction"])
        for scope in (["app.py"],None):
            self.receipts[1]["analyzed_files"]=scope
            self.file.write_text(json.dumps(self.receipts),encoding="utf-8")
            data=self.result(self.run_cli("--max-changed-findings","100"),1)
            self.assertEqual(data["status"],"inconclusive")
            self.assertIsNone(data["attested_clean_changed_line_fraction"])
        data=self.result(self.run_cli(attest=False),0)
        self.assertNotIn("changed_quality_gate",data)
        self.assertIsNone(data["attested_clean_changed_line_fraction"])

    def test_receipt_wrong_hash_malformed_or_reordered_rejected(self):
        for value in (self.receipts[::-1],self.receipts[:1],[dict(self.receipts[0],report_sha256="0"*64),self.receipts[1]],
                      [dict(self.receipts[0],unexpected=True),self.receipts[1]]):
            self.file.write_text(json.dumps(value),encoding="utf-8")
            proc=self.run_cli()
            self.assertEqual(proc.returncode,2)
            self.assertEqual(proc.stdout,"")
        self.file.write_text('[{"format":"ruff","format":"sarif"},{}]')
        self.assertEqual(self.run_cli().returncode,2)

    def test_incompatible_dialects_and_revision_scope(self):
        reports=[FIX/"both.json",FIX/"both.sarif"]
        self.file.write_text(json.dumps([self.receipts[0],receipt(reports[1],"sarif","0.17.8")]))
        data=self.result(self.run_cli("--max-changed-findings","100",reports=reports),1)
        self.assertIn("incompatible_checker_report_semantics",data["incomplete_reasons"])
        self.assertIsNone(data["attested_clean_changed_line_fraction"])
        self.receipts[1]["source_revision"]="b"*40
        self.file.write_text(json.dumps(self.receipts))
        data=self.result(self.run_cli("--max-changed-findings","100"),1)
        self.assertIn("source_revision_receipt_conflict",data["incomplete_reasons"])

    @unittest.skipUnless(shutil.which("git"), "native Git required")
    def test_one_receipt_native_scope_filters_match_duplicate_and_fail_closed(self):
        repo = self.root / "one-receipt-repo"
        repo.mkdir()
        def git(*args):
            return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()
        git("init", "-q")
        git("config", "user.name", "Fixture")
        git("config", "user.email", "fixture@example.invalid")
        git("config", "core.autocrlf", "false")
        git("commit", "--allow-empty", "-qm", "base")
        base = git("rev-parse", "HEAD")
        for name in ALL:
            (repo / name).write_bytes((FIX / name).read_bytes())
        (repo / "unscoped.py").write_text("unscoped = 1\n", encoding="utf-8")
        git("add", ".")
        git("commit", "-qm", "head")
        head = git("rev-parse", "HEAD")
        checked = dict(self.receipts[0], source_revision=head)
        request = dict(source=False, patch=False, reports=[self.reports[0]])
        flags = ["--git-root", str(repo), "--git-mode", "committed", "--git-base", base,
                 "--git-head", head, "--source-root", str(repo), "--min-clean-changed-percent", "100",
                 "--diff-include", "clean.py"]
        self.file.write_text(json.dumps([checked]), encoding="utf-8")
        single = self.result(self.run_cli(*flags, **request), 0)
        self.assertEqual(single["attested_clean_changed_line_fraction"], [1, 1])
        self.assertEqual(single["diff_scope"]["selected"]["entries"], 1)
        self.assertFalse(single["report_provenance_verified"])
        self.assertEqual(single["duplicate_observations"], 0)
        unattested = self.result(self.run_cli(*flags, attest=False, **request), 1)
        self.assertIsNone(unattested["attested_clean_changed_line_fraction"])
        self.file.write_text(json.dumps([dict(checked, source_revision="0"*40)]), encoding="utf-8")
        self.assertEqual(self.run_cli(*flags, **request).returncode, 2)
        self.file.write_text(json.dumps([dict(checked, analyzed_files=["app.py"])]), encoding="utf-8")
        invalid_scope = self.result(self.run_cli(*flags, **request), 1)
        self.assertIsNone(invalid_scope["attested_clean_changed_line_fraction"])
        self.file.write_text(json.dumps([checked, checked]), encoding="utf-8")
        duplicate = self.result(self.run_cli(*flags, source=False, patch=False,
            reports=[self.reports[0], self.reports[0]]), 0)
        self.assertEqual(single["counts"], duplicate["counts"])
        self.assertEqual(single["attested_clean_changed_line_fraction"],
                         duplicate["attested_clean_changed_line_fraction"])

    def test_filters_use_validated_entry_selection_and_scope_receipts(self):
        for flag, pattern in (("--diff-include","clean.py"),("--diff-exclude","app.py")):
            data=self.result(self.run_cli(flag,pattern,"--min-clean-changed-percent","100"),0)
            self.assertEqual(data["attested_clean_changed_line_fraction"],[1,1])
            self.assertEqual(data["diff_scope"]["selected"]["entries"],1)
            self.assertNotIn("include",data["diff_scope"])
        data=self.result(self.run_cli("--diff-exclude","*","--min-clean-changed-percent","0"),1)
        self.assertIsNone(data["attested_clean_changed_line_fraction"])
        self.assertEqual(data["diff_scope"]["selected"]["entries"],0)

    def test_output_legacy_workflow_command_escaped_and_native_reports_stay_private(self):
        report=self.root/"controlled.json"
        raw=json.loads(self.reports[0].read_bytes())
        raw[0]["code"]="##[warning]fixture-control"
        report.write_text(json.dumps(raw),encoding="utf-8")
        self.file.write_text(json.dumps([receipt(report,"ruff","0.17.8"),receipt(report,"ruff","0.17.8")]))
        proc=self.run_cli("--show-identifiers",reports=[report,report])
        result=self.result(proc,0)
        self.assertIn("##[warning]fixture-control",[row["rule"] for row in result["rows"]])
        self.assertNotIn("##[",proc.stdout)
        self.assertNotIn("missing_name",proc.stdout)
        for fmt in ("markdown","html"):
            proc=self.run_cli("--show-identifiers","--output-format",fmt,reports=[report,report])
            self.assertEqual(proc.returncode,0,proc.stderr)
            self.assertNotIn("##[",proc.stdout)
            self.assertIn("CoverWhy saved quality union",proc.stdout)
            self.assertNotIn("missing_name",proc.stdout)

    @unittest.skipUnless(shutil.which("git"),"native Git required")
    def test_native_immutable_scope_binds_receipts_and_filter(self):
        repo=self.root/"repo"
        repo.mkdir()
        def git(*args):
            return subprocess.check_output(["git","-C",str(repo),*args],text=True).strip()
        git("init","-q");git("config","user.name","test")
        git("config","user.email","test@example.invalid")
        git("config","core.autocrlf","false")
        git("commit","--allow-empty","-qm","base")
        base=git("rev-parse","HEAD")
        for name in ALL:
            (repo/name).write_bytes((FIX/name).read_bytes())
        git("add",".");git("commit","-qm","head")
        head=git("rev-parse","HEAD")
        flags=["--git-root",str(repo),"--git-mode","committed","--git-base",base,"--git-head",head,
               "--source-root",str(repo),"--min-clean-changed-percent","100","--diff-include","clean.py"]
        self.assertEqual(self.run_cli(*flags,source=False,patch=False).returncode,2)
        for x in self.receipts:
            x["source_revision"]=head
        self.file.write_text(json.dumps(self.receipts))
        data=self.result(self.run_cli(*flags,source=False,patch=False),0)
        self.assertEqual(data["git_patch"]["head_commit"],head)
        self.assertFalse(data["git_patch"]["report_provenance_verified"])
        self.assertEqual(data["attested_clean_changed_line_fraction"],[1,1])
        self.assertEqual(self.run_cli("--git-root",str(repo),"--git-mode","unstaged",source=False,patch=False).returncode,2)

    def test_report_symlink_and_hardlink_denied(self):
        original=self.root/"original.json"
        original.write_bytes(self.reports[0].read_bytes())
        link=self.root/"link.json"
        try:
            link.symlink_to(original)
        except (OSError,NotImplementedError):
            self.skipTest("symlinks unavailable")
        self.assertEqual(self.run_cli(reports=[link,self.reports[1]]).returncode,2)
        link.unlink()
        import os
        try:
            os.link(original,link)
        except (OSError,NotImplementedError):
            self.skipTest("hardlinks unavailable")
        self.assertEqual(self.run_cli(reports=[link,self.reports[1]]).returncode,2)
