"""Explicit plugin interoperability entrypoints and saved receipt integrity."""
from __future__ import annotations

import copy
from hashlib import sha256
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from coverwhy_report_writer import ReportWriteError, write_reports

ROOT = Path(__file__).resolve().parent


def encoded(value):
    return json.dumps(value).encode("utf-8")


def finding(line=2):
    return {"path":"app.py","line":line,"column":1,"end_line":line,"end_column":2,
            "code":"C001","severity":"warning","message":"PRIVATE CUSTOM MESSAGE"}


def neutral(*findings, complete=True):
    return {"schema":"coverwhy-custom-diagnostics-v1",
            "tool":{"id":"example","version":"1.0"},"coordinate_system":"one-based-end-exclusive",
            "source_revision":"a"*40,"configuration_sha256":"b"*64,
            "scope":{"complete":complete,"analyzed_files":["app.py"]},"findings":list(findings)}


def field(name):
    return {"path":[name],"allow_missing":False}


def mapping():
    return {"schema":"coverwhy-checker-map-v1","tool":{"id":"example","version":"1.0"},
            "rows":["rows"],"fields":{"path":field("file"),"line":field("line"),"column":None,
                "end_line":None,"end_column":None,"code":field("rule"),"severity":field("severity"),
                "message":field("text")},
            "coordinate_system":{"line_base":1,"column_base":1,"end":"exclusive"},
            "report_root":None,"normalize_separators":False,"severity_map":{"warn":"warning"},
            "analyzed_files":["inventory"]}


class CustomQualityIntegration(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.source=self.root/"app.py"
        self.source.write_text("x = 2\ny = 2\n",encoding="utf-8")
        self.patch=self.root/"change.patch"
        self.patch.write_text("diff --git a/app.py b/app.py\n--- a/app.py\n+++ b/app.py\n@@ -1,2 +1,2 @@\n-x = 1\n-y = 1\n+x = 2\n+y = 2\n",encoding="utf-8")
        self.report=self.root/"report.json"
        self.report.write_bytes(encoded(neutral(finding())))
        self.map=self.root/"map.json"
        self.map.write_bytes(encoded(mapping()))

    def run_cli(self,*flags,fmt="custom-json",module="coverwhy_changed_quality"):
        if module=="coverwhy_changed_quality":
            argv=[sys.executable,"-m",module,str(self.report),str(self.patch),"--format",fmt,"--source-root",str(self.root)]
        else:
            argv=[sys.executable,"-m",module,*map(str,flags)]
            flags=()
        return subprocess.run(argv+list(flags),cwd=ROOT,capture_output=True,text=True)

    def result(self,proc,rc):
        self.assertEqual(proc.returncode,rc,proc.stderr)
        self.assertNotIn("PRIVATE CUSTOM MESSAGE",proc.stdout+proc.stderr)
        return json.loads(proc.stdout)

    def test_explicit_neutral_attestation_budget_and_saved_writer(self):
        advisory=self.result(self.run_cli("--min-clean-changed-percent","0"),1)
        self.assertIsNone(advisory["attested_clean_changed_line_fraction"])
        result=self.result(self.run_cli("--attest-complete-scope","--max-changed-findings","1"),0)
        self.assertEqual(result["attested_clean_changed_line_fraction"],[1,2])
        receipt=result["custom_report_receipt"]
        self.assertEqual(receipt["report_sha256"],sha256(self.report.read_bytes()).hexdigest())
        self.assertFalse(receipt["report_provenance_verified"])
        targets={"json":self.root/"saved.json","markdown":self.root/"saved.md","html":self.root/"saved.html"}
        written=write_reports(result,targets)
        self.assertEqual(written.analyzer_status,0)
        self.assertEqual(json.loads(targets["json"].read_text()),result)
        for path in targets.values():
            self.assertNotIn("PRIVATE CUSTOM MESSAGE",path.read_text())
        for key,value in (("decoded_report_complete",False),("source_revision",None),("mapping_sha256","c"*64)):
            forged=copy.deepcopy(result)
            forged["custom_report_receipt"][key]=value
            with self.subTest(key=key),self.assertRaises(ReportWriteError):
                write_reports(forged,{"json":self.root/"forged.json"})
        forged=copy.deepcopy(result)
        forged["scope_attested_by_caller"]=False
        with self.assertRaises(ReportWriteError):
            write_reports(forged,{"json":self.root/"forged.json"})
        self.assertFalse((self.root/"forged.json").exists())

    def test_inventory_and_override_fail_closed(self):
        inventory=self.root/"inventory.json"
        for paths in (["app.py","other.py"],[]):
            inventory.write_bytes(encoded(paths))
            self.assertEqual(self.run_cli("--attest-complete-scope","--analyzed-files",str(inventory)).returncode,2)
        inventory.write_bytes(encoded(["app.py"]))
        result=self.result(self.run_cli("--attest-complete-scope","--analyzed-files",str(inventory),"--max-changed-findings","1"),0)
        self.assertEqual(result["status"],"complete_attested")
        for flags in (("--report-root","/tmp"),("--normalize-separators",),("--checker-map",str(self.map))):
            self.assertEqual(self.run_cli(*flags).returncode,2)

    def test_mapping_cannot_assert_clean_scope(self):
        self.report.write_bytes(encoded({"rows":[{"file":"app.py","line":2,"rule":"C001","severity":"warn","text":"PRIVATE CUSTOM MESSAGE"}],"inventory":["app.py"]}))
        args=("--checker-map",str(self.map),"--attest-complete-scope","--max-changed-findings","100")
        result=self.result(self.run_cli(*args,fmt="mapped-json"),1)
        self.assertEqual(result["counts"]["changed"],1)
        self.assertIsNone(result["attested_clean_changed_line_fraction"])
        self.assertEqual(result["custom_report_receipt"]["mapping_sha256"],sha256(self.map.read_bytes()).hexdigest())
        self.assertFalse(result["custom_report_receipt"]["decoded_report_complete"])
        self.assertEqual(write_reports(result,{"markdown":self.root/"mapped.md"}).analyzer_status,1)
        self.assertIn("advisory only",(self.root/"mapped.md").read_text())
        self.assertEqual(self.run_cli(fmt="mapped-json").returncode,2)

    def test_union_exact_embedded_receipt_binding(self):
        receipt=self.root/"receipts.json"
        entry={"report_sha256":sha256(self.report.read_bytes()).hexdigest(),"format":"custom-json","producer_version":"1.0",
            "configuration_sha256":"b"*64,"source_revision":"a"*40,"analyzed_files":["app.py"],"scope_complete":True,"report_root":None}
        argv=[self.report,"--receipts",receipt,"--attest-receipts","--diff",self.patch,"--source-root",self.root,"--max-changed-findings","1"]
        receipt.write_bytes(encoded([entry]))
        result=self.result(self.run_cli(*argv,module="coverwhy_quality_union_cli"),0)
        self.assertTrue(result["receipts"][0]["scope_accepted"])
        self.assertFalse(result["receipts"][0]["embedded_custom_receipt"]["report_provenance_verified"])
        for key,value in (("source_revision","c"*40),("configuration_sha256","c"*64),("producer_version","2.0"),
                          ("analyzed_files",["app.py","other.py"]),("report_root","/tmp")):
            changed=dict(entry); changed[key]=value; receipt.write_bytes(encoded([changed]))
            proc=self.run_cli(*argv,module="coverwhy_quality_union_cli")
            self.assertEqual(proc.returncode,2,(key,proc.stderr))
            self.assertEqual(proc.stdout,"")
        # Union writer is intentionally unsupported; do not mis-project receipt.
        with self.assertRaises(ReportWriteError):
            write_reports(result,{"json":self.root/"union-writer.json"})

    def test_malformed_mapping_or_patch_does_not_launch_external(self):
        from contextlib import redirect_stderr
        from io import StringIO
        from unittest.mock import patch
        from coverwhy_external_quality_cli import main
        common=["--trusted-executable",str(self.root/"unavailable"),"--trusted-executable-sha256","a"*64,
                "--trusted-source","app.py","--source-root",str(self.root),"--attest-trusted-execution"]
        self.map.write_text('{"schema":"coverwhy-checker-map-v1"}',encoding="utf-8")
        with patch("coverwhy_external_quality_cli.run_trusted_external") as runner,redirect_stderr(StringIO()):
            self.assertEqual(main([str(self.patch),*common,"--format","mapped-json","--checker-map",str(self.map)]),2)
            runner.assert_not_called()
        self.patch.write_text("diff --git a/app.py b/app.py\n@@ unsupported malformed hunk\n",encoding="utf-8")
        with patch("coverwhy_external_quality_cli.run_trusted_external") as runner,redirect_stderr(StringIO()):
            self.assertEqual(main([str(self.patch),*common,"--format","custom-json"]),2)
            runner.assert_not_called()

    @unittest.skipUnless(os.name=="posix","explicit trusted external route is POSIX only")
    def test_external_cli_explicit_receipt_and_no_raw_paths(self):
        from coverwhy_external_adapter import _platform_supported
        if not _platform_supported():
            self.skipTest("trusted external process-group cleanup primitives unavailable")
        compiler=shutil.which("cc")
        if compiler is None:
            self.skipTest("native C compiler unavailable")
        # Real self-contained synthetic trusted executable, no project config,
        # plugin discovery, network or real external service. Verify the
        # explicit copied-source argv appended by the runner.
        source=self.root/"adapter.c"
        executable=self.root/"adapter"
        payload=json.dumps(neutral(finding()))
        source.write_text('#include <stdio.h>\n#include <string.h>\nint main(int argc,char **argv){'
                          'if(argc!=2 || strcmp(argv[1],"./app.py"))return 2;'
                          'puts('+json.dumps(payload)+');return 0;}\n',encoding="utf-8")
        compiled=subprocess.run([compiler,str(source),"-o",str(executable)],capture_output=True,text=True)
        self.assertEqual(compiled.returncode,0,compiled.stderr)
        digest=sha256(executable.read_bytes()).hexdigest()
        args=[self.patch,"--trusted-executable",executable,"--trusted-executable-sha256",digest,
            "--trusted-source","app.py","--source-root",self.root,"--format","custom-json",
            "--attest-trusted-execution","--attest-complete-scope","--max-changed-findings","1"]
        proc=self.run_cli(*args,module="coverwhy_external_quality_cli")
        result=self.result(proc,0)
        ext=result["external_execution_receipt"]
        self.assertEqual(ext["source_file_count"],1)
        self.assertNotIn("source_files",ext)
        self.assertFalse(ext["report_provenance_verified"])
        self.assertEqual(write_reports(result,{"markdown":self.root/"external.md"}).analyzer_status,0)
        self.assertIn("not an operating-system sandbox",(self.root/"external.md").read_text())
        forged=copy.deepcopy(result)
        forged["external_execution_receipt"]["stdout_sha256"]="d"*64
        with self.assertRaises(ReportWriteError):
            write_reports(forged,{"json":self.root/"forged.json"})


if __name__=="__main__":
    unittest.main()
