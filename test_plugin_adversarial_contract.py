"""Independent plugin integration and trusted-executable safety probes.

Synthetic local inputs only; no actual credentials, network calls or repository
checker configuration execution. The compiled checker is an explicit test
fixture, never an untrusted plugin.
"""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
CUSTOM = "coverwhy-custom-diagnostics-v1"

def digest(data):
    return sha256(data).hexdigest()


class CustomPluginAdversarial(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root = Path(holder.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "app.py").write_text("a=2\n", encoding="utf-8")
        (self.source / "other.py").write_text("b=2\n", encoding="utf-8")
        self.patch = self.root / "change.patch"
        self.patch.write_text("".join(
            f"diff --git a/{name} b/{name}\n--- a/{name}\n+++ b/{name}\n"
            f"@@ -1 +1 @@\n-{var}=1\n+{var}=2\n"
            for name,var in (("app.py","a"),("other.py","b"))), encoding="utf-8")
        self.report = {
            "schema":CUSTOM,"tool":{"id":"oracle-linter","version":"1.0"},
            "coordinate_system":"one-based-end-exclusive",
            "source_revision":"a"*40,"configuration_sha256":"b"*64,
            "scope":{"complete":True,"analyzed_files":["app.py","other.py"]},
            "findings":[]
        }

    def save(self, name, value):
        path = self.root / name
        path.write_text(json.dumps(value, ensure_ascii=True), encoding="utf-8")
        return path

    def cli(self, report, *extra, attest=True, fmt="custom-json"):
        path = report if isinstance(report,Path) else self.save("custom.json",report)
        args=[sys.executable,"-B","-m","coverwhy_changed_quality",str(path),str(self.patch),
              "--format",fmt,"--source-root",str(self.source),"--max-changed-findings","0"]
        if attest: args += ["--attest-complete-scope"]
        return subprocess.run([*args,*map(str,extra)],cwd=ROOT,capture_output=True,text=True)

    def union(self, report, *extra, receipt_change=None, attest=True):
        path=self.save("union-report.json",report)
        receipt=dict(report_sha256=digest(path.read_bytes()),format="custom-json",producer_version="1.0",
                     source_revision=report["source_revision"],configuration_sha256=report["configuration_sha256"],
                     analyzed_files=report["scope"]["analyzed_files"],scope_complete=True,report_root=None)
        if receipt_change:
            receipt.update(receipt_change)
        manifest=self.save("receipt.json",[receipt])
        args=[sys.executable,"-B","-m","coverwhy_quality_union_cli",str(path),"--receipts",str(manifest),
              "--diff",str(self.patch),"--source-root",str(self.source),"--max-changed-findings","0"]
        if attest: args += ["--attest-receipts"]
        return subprocess.run([*args,*map(str,extra)],cwd=ROOT,capture_output=True,text=True)

    def assert_closed(self,p):
        self.assertNotEqual(p.returncode,0,p.stdout)
        if p.stdout.lstrip().startswith("{"):
            obj=json.loads(p.stdout)
            self.assertNotEqual(obj.get("changed_quality_gate",{}).get("status"),"pass")

    def finding(self,path="app.py",line=1,message="secret fixture text"):
        return dict(path=path,line=line,column=1,end_line=line,end_column=2,
                    code="R1",severity="warning",message=message)

    def test_complete_empty_requires_explicit_attestation_and_full_inventory(self):
        valid=self.cli(self.report)
        self.assertEqual(valid.returncode,0,valid.stderr)
        result=json.loads(valid.stdout)
        self.assertEqual(result["changed_quality_gate"]["status"],"pass")
        self.assertFalse(result.get("report_provenance_verified",False))
        self.assert_closed(self.cli(self.report,attest=False))
        for inventory in ([],["app.py"],None):
            bad=deepcopy(self.report);bad["scope"]["analyzed_files"]=inventory
            self.assert_closed(self.cli(bad))
        bad=deepcopy(self.report);bad["scope"]["complete"]=False
        self.assert_closed(self.cli(bad))

    def test_source_scope_and_external_inventory_conflicts(self):
        # Both inventories cover changed files, but one includes an unrelated path.
        # A caller cannot substitute conflicting inventory assertions.
        different=self.save("different-inventory.json",["app.py","other.py","extra.py"])
        self.assert_closed(self.cli(self.report,"--analyzed-files",different))
        self.assert_closed(self.cli(self.report,"--report-root",str(self.source)))
        self.assert_closed(self.cli(self.report,"--normalize-separators"))
        (self.source/"app.py").write_text("a=3\n",encoding="utf-8")
        self.assert_closed(self.cli(self.report))

    def test_canonical_path_aliases_and_unresolved_coordinates_never_clean(self):
        for path in ("../app.py","C:app.py","C:/app.py","//server/share/a.py","file:///a.py",
                     "app.py:stream","./app.py","foo//app.py","app\\py"):
            with self.subTest(path=path):
                bad=deepcopy(self.report);bad["findings"]=[self.finding(path)]
                self.assert_closed(self.cli(bad))
        for alias in ("APP.PY","app.py","e\u0301.py"):
            bad=deepcopy(self.report)
            if alias=="e\u0301.py":
                bad["scope"]["analyzed_files"] += ["\u00e9.py",alias]
            else: bad["scope"]["analyzed_files"].append(alias)
            self.assert_closed(self.cli(bad))
        for line in (0,-1,True,None,2**32):
            bad=deepcopy(self.report);bad["findings"]=[self.finding(line=line)]
            self.assert_closed(self.cli(bad))
        bad=deepcopy(self.report);bad["findings"]=[self.finding("extra.py")]
        self.assert_closed(self.cli(bad))

    def test_digest_and_receipt_conflicts_are_not_complete(self):
        honest=self.union(self.report)
        self.assertEqual(honest.returncode,0,honest.stderr)
        self.assert_closed(self.union(self.report,attest=False))
        for change in ({"source_revision":"c"*40},{"configuration_sha256":"d"*64},
                       {"producer_version":"2.0"},{"analyzed_files":["app.py","other.py","extra.py"]},
                       {"report_sha256":"0"*64},{"scope_complete":False},{"report_root":str(self.source)}):
            with self.subTest(change=change):
                self.assert_closed(self.union(self.report,receipt_change=change))
        for field in ("source_revision","configuration_sha256"):
            bad=deepcopy(self.report);bad[field]=None
            self.assert_closed(self.cli(bad))

    def test_native_union_cannot_rebind_embedded_revision(self):
        def git(*args):
            return subprocess.check_output(["git","-C",str(self.source),*args],text=True).strip()
        git("init","-q")
        git("config","user.name","Fixture")
        git("config","user.email","fixture@example.invalid")
        for path,var in (("app.py","a"),("other.py","b")):
            (self.source/path).write_text(var+"=1\n",encoding="utf-8")
        git("add",".");git("commit","-qm","base");base=git("rev-parse","HEAD")
        for path,var in (("app.py","a"),("other.py","b")):
            (self.source/path).write_text(var+"=2\n",encoding="utf-8")
        git("add",".");git("commit","-qm","head");head=git("rev-parse","HEAD")
        report=deepcopy(self.report);report["source_revision"]=head
        for valid in (True,False):
            if not valid: report["source_revision"]="f"*40
            path=self.save("native-report.json",report)
            receipt=self.save("native-receipts.json",[dict(report_sha256=digest(path.read_bytes()),
                format="custom-json",producer_version="1.0",source_revision=head,
                configuration_sha256=report["configuration_sha256"],analyzed_files=report["scope"]["analyzed_files"],
                scope_complete=True,report_root=None)])
            args=[sys.executable,"-B","-m","coverwhy_quality_union_cli",str(path),"--receipts",str(receipt),
                  "--git-root",str(self.source),"--git-mode","committed","--git-base",base,"--git-head",head,
                  "--source-root",str(self.source),"--max-changed-findings","0","--attest-receipts"]
            p=subprocess.run(args,cwd=ROOT,capture_output=True,text=True)
            if valid: self.assertEqual(p.returncode,0,p.stderr)
            else: self.assert_closed(p)

    def test_messages_never_render_and_no_metadata_execution(self):
        canary="CW_TEST_PRIVATE_MESSAGE_123"
        bad=deepcopy(self.report);bad["findings"]=[self.finding(message=canary+"\n::error::hidden")]
        for fmt in ("json","markdown","html"):
            p=self.cli(bad,"--output-format",fmt,"--show-identifiers")
            self.assert_closed(p)
            self.assertNotIn(canary,p.stdout+p.stderr)
            self.assertNotIn("::error::hidden",p.stdout+p.stderr)
        # Executable-looking metadata is never a command. Use a synthetic
        # marker path, not a real secret or network destination.
        marker=self.root/"unexpected"
        bad=deepcopy(self.report);bad["command"]=["touch",str(marker)]
        self.assert_closed(self.cli(bad))
        self.assertFalse(marker.exists())
        bad=deepcopy(self.report);bad["tool"]["executable"]="touch"
        self.assert_closed(self.cli(bad))
        self.assertFalse(marker.exists())

    def test_mapped_native_fields_cannot_attest_scope_or_execute(self):
        from coverwhy_checker_mapping import map_checker_report
        selector=lambda field: {"path":[field],"allow_missing":False}
        mapping={"schema":"coverwhy-checker-map-v1","tool":{"id":"mapped-oracle","version":"1"},
                 "rows":["rows"],"fields":{"path":selector("file"),"line":selector("line"),
                    "column":None,"end_line":None,"end_column":None,"code":None,"severity":None,
                    "message":selector("message")},
                 "coordinate_system":{"line_base":1,"column_base":1,"end":"exclusive"},
                 "report_root":None,"normalize_separators":False,"severity_map":{},
                 "analyzed_files":["inventory"]}
        native={"rows":[],"inventory":["app.py","other.py"],"scope":{"complete":True},
                "source_revision":"a"*40,"configuration_sha256":"b"*64,
                "command":["sh","-c","untrusted"]}
        raw=json.dumps(native).encode(); mp=json.dumps(mapping).encode()
        with patch("subprocess.Popen",side_effect=AssertionError("mapper must not execute")):
            neutral=json.loads(map_checker_report(raw,mp))
        self.assertFalse(neutral["scope"]["complete"])
        self.assertIsNone(neutral["source_revision"])
        self.assertIsNone(neutral["configuration_sha256"])
        self.assert_closed(self.cli(self.save("native.json",native),"--checker-map",
                                    self.save("map.json",mapping),fmt="mapped-json"))
        forged=deepcopy(mapping);forged["command"]=["sh","-c","untrusted"]
        with self.assertRaises((ValueError,TypeError)):
            map_checker_report(raw,json.dumps(forged).encode())

    def test_saved_writer_cannot_claim_complete_when_custom_metadata_contradicts(self):
        from coverwhy_report_writer import ReportWriteError, write_reports
        p=self.cli(self.report)
        self.assertEqual(p.returncode,0,p.stderr)
        result=json.loads(p.stdout)
        write_reports(result,{"markdown":self.root/"honest.md"})
        for key,value in (("report_complete",False),("scope_attested_by_caller",False),
                          ("changed_files_without_scope_evidence",1)):
            bad=deepcopy(result);bad[key]=value
            dest=self.root/"contradictory.md"
            with self.subTest(key=key),self.assertRaises(ReportWriteError):
                write_reports(bad,{"markdown":dest})
            self.assertFalse(dest.exists())
        for key,value in (("decoded_report_complete",False),("report_provenance_verified",True),
                          ("mapping_sha256","a"*64),("neutral_report_sha256","f"*64),
                          ("source_revision",None),("configuration_sha256",None),
                          ("declared_inventory_files",0)):
            bad=deepcopy(result);bad["custom_report_receipt"][key]=value
            dest=self.root/"forged-custom-receipt.md"
            with self.subTest(key=key),self.assertRaises(ReportWriteError):
                write_reports(bad,{"markdown":dest})
            self.assertFalse(dest.exists())
        bad=deepcopy(result)
        bad["external_execution_receipt"]={
            "kind":"explicit_trusted_external_executable","executable_sha256":"a"*64,
            "argv_sha256":"b"*64,"source_scope_sha256":"c"*64,"stdout_sha256":"d"*64,
            "exit_code":0,"source_snapshot_verified":True,"caller_attested_execution":True,
            "report_provenance_verified":False,"isolation":"copied_sources_not_os_sandbox",
            "source_file_count":2
        }
        with self.assertRaises(ReportWriteError):
            write_reports(bad,{"markdown":self.root/"forged-execution.md"})


@unittest.skipUnless(os.name=="posix" and hasattr(os,"waitid") and shutil.which("cc"),
                     "explicit trusted POSIX checker fixtures need waitid and a native C compiler")
class ExternalPluginAdversarial(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.holder=tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.holder.cleanup)
        cls.root=Path(cls.holder.name)
        code=cls.root/"checker.c"
        code.write_text(r'''
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/stat.h>
#include <sys/types.h>
int main(int argc,char **argv) {
    if(argc<2) return 3;
    if(!strcmp(argv[1],"neutral") || !strcmp(argv[1],"wrong-scope")) {
        const char *path = !strcmp(argv[1],"neutral") ? "app.py" : "other.py";
        printf("{\"schema\":\"coverwhy-custom-diagnostics-v1\",\"tool\":{\"id\":\"native-fixture\",\"version\":\"1\"},"
               "\"coordinate_system\":\"one-based-end-exclusive\",\"source_revision\":\"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\","
               "\"configuration_sha256\":\"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb\","
               "\"scope\":{\"complete\":true,\"analyzed_files\":[\"%s\"]},\"findings\":[ ]}\n",path);
        return 0;
    }
    if(!strcmp(argv[1],"raw")) {
        puts("{\"rows\":[],\"inventory\":[\"app.py\"]}");return 0;
    }
    if(!strcmp(argv[1],"marker")) {
        FILE *f=fopen(argv[2],"w"); if(!f) return 3;
        fputs("unexpected",f);fclose(f);puts("ran");return 0;
    }
    if(!strcmp(argv[1],"literal")) {
        if(argc!=4 || strcmp(argv[2],";echo do-not-run") || strcmp(argv[3],"./app.py")) return 3;
        if(getenv("CW_TEST_INHERITED_SECRET")) return 3;
        puts("literal-and-environment-ok");return 0;
    }
    if(!strcmp(argv[1],"mutation")) {
        if(chmod(argv[2],0600)) return 3;
        FILE *f=fopen(argv[2],"a");if(!f) return 3;
        fputs("mutated",f);fclose(f);puts("mutation-attempted");return 0;
    }
    if(!strcmp(argv[1],"stderr")) {
        fputs("CW_TEST_STDERR_SECRET",stderr);return 0;
    }
    if(!strcmp(argv[1],"overflow")) {
        char buf[4096];memset(buf,'x',sizeof buf);
        for(int i=0;i<4352;i++) if(fwrite(buf,1,sizeof buf,stdout)!=sizeof buf) return 3;
        return 0;
    }
    if(!strcmp(argv[1],"timeout")) {
        pid_t child=fork();if(child<0) return 3;
        sleep(child?4:3);
        if(!child) {FILE *f=fopen(argv[2],"w");if(f)fclose(f);}
        return 0;
    }
    return 3;
}
''',encoding="utf-8")
        cls.exe=cls.root/"checker"
        subprocess.run([shutil.which("cc"),str(code),"-o",str(cls.exe)],
                       check=True,capture_output=True)
        cls.pin=digest(cls.exe.read_bytes())

    def setUp(self):
        holder=tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.case=Path(holder.name)
        self.source=self.case/"source"
        self.source.mkdir()
        (self.source/"app.py").write_text("a=2\n",encoding="utf-8")

    def run_external(self,*argv,pin=None,attest=True,timeout=5,source_paths=("app.py",)):
        from coverwhy_external_adapter import run_trusted_external
        return run_trusted_external(self.exe,self.pin if pin is None else pin,argv,source_paths,self.source,
                                    attest_execution=attest,timeout_seconds=timeout)

    def test_attestation_and_executable_pin_fail_before_launch(self):
        marker=self.case/"marker"
        for pin,attest in ((self.pin,False),("0"*64,True)):
            with self.subTest(pin=pin,attest=attest),self.assertRaises((ValueError,OSError,RuntimeError)):
                self.run_external("marker",str(marker),pin=pin,attest=attest)
            self.assertFalse(marker.exists())

    def test_literal_arguments_sanitized_environment_and_snapshot_receipt(self):
        with patch.dict(os.environ,{"CW_TEST_INHERITED_SECRET":"synthetic-canary"}):
            res=self.run_external("literal",";echo do-not-run")
        self.assertEqual(res.stdout,b"literal-and-environment-ok\n")
        self.assertEqual(res.receipt["executable_sha256"],self.pin)
        self.assertEqual(res.receipt["stdout_sha256"],digest(res.stdout))
        self.assertFalse(res.receipt["report_provenance_verified"])
        self.assertTrue(res.receipt["source_snapshot_verified"])
        self.assertEqual(res.receipt["isolation"],"copied_sources_not_os_sandbox")

    def test_copy_mutation_duplicate_aliases_and_unsafe_source_scope(self):
        before=(self.source/"app.py").read_bytes()
        with self.assertRaises((ValueError,OSError,RuntimeError)):
            self.run_external("mutation")
        self.assertEqual((self.source/"app.py").read_bytes(),before)
        marker=self.case/"unexpected"
        for paths in (("app.py","app.py"),("app.py","APP.PY"),("../app.py",),("C:app.py",)):
            with self.subTest(paths=paths),self.assertRaises((ValueError,OSError,RuntimeError)):
                self.run_external("marker",str(marker),source_paths=paths)
            self.assertFalse(marker.exists())

    def test_stderr_never_leaks_and_output_cap_is_failure(self):
        with self.assertRaises((ValueError,OSError,RuntimeError)) as caught:
            self.run_external("stderr")
        self.assertNotIn("CW_TEST_STDERR_SECRET",str(caught.exception))
        with self.assertRaises((ValueError,OSError,RuntimeError)):
            self.run_external("overflow",timeout=10)

    def external_cli(self,*tokens,fmt="custom-json",mapping=None,attest_scope=True,patchfile=None):
        if patchfile is None:
            patchfile=self.case/"external.patch"
            patchfile.write_text("diff --git a/app.py b/app.py\n--- a/app.py\n+++ b/app.py\n"
                                 "@@ -1 +1 @@\n-a=1\n+a=2\n",encoding="utf-8")
        args=[sys.executable,"-B","-m","coverwhy_external_quality_cli",str(patchfile),
              "--trusted-executable",str(self.exe),"--trusted-executable-sha256",self.pin,
              "--trusted-source","app.py","--source-root",str(self.source),
              "--attest-trusted-execution","--format",fmt,"--max-changed-findings","0"]
        args += ["--trusted-arg="+token for token in tokens]
        if attest_scope: args.append("--attest-complete-scope")
        if mapping is not None: args += ["--checker-map",str(mapping)]
        return subprocess.run(args,cwd=ROOT,capture_output=True,text=True)

    def test_external_cli_requires_scope_and_snapshot_binding(self):
        from coverwhy_report_writer import write_reports
        p=self.external_cli("neutral")
        self.assertEqual(p.returncode,0,p.stderr)
        report=json.loads(p.stdout)
        external=report["external_execution_receipt"]
        self.assertEqual(report["changed_quality_gate"]["status"],"pass")
        self.assertEqual(external["source_file_count"],1)
        self.assertEqual(external["stdout_sha256"],report["custom_report_receipt"]["report_sha256"])
        self.assertFalse(external["report_provenance_verified"])
        self.assertNotIn("source_files",external)
        self.assertEqual(write_reports(report,{"markdown":self.case/"real-execution.md"}).analyzer_status,0)
        p=self.external_cli("neutral",attest_scope=False)
        self.assertNotEqual(p.returncode,0,p.stdout)
        p=self.external_cli("wrong-scope")
        self.assertNotEqual(p.returncode,0,p.stdout)
        # Valid mapping yields advisory scope even over a genuine trusted run.
        selector=lambda field: {"path":[field],"allow_missing":False}
        mapping={"schema":"coverwhy-checker-map-v1","tool":{"id":"mapped-native","version":"1"},
                 "rows":["rows"],"fields":{"path":selector("file"),"line":None,"column":None,
                    "end_line":None,"end_column":None,"code":None,"severity":None,"message":selector("message")},
                 "coordinate_system":{"line_base":1,"column_base":1,"end":"exclusive"},
                 "report_root":None,"normalize_separators":False,"severity_map":{},
                 "analyzed_files":["inventory"]}
        mp=self.case/"native-map.json";mp.write_text(json.dumps(mapping),encoding="utf-8")
        p=self.external_cli("raw",fmt="mapped-json",mapping=mp)
        self.assertEqual(p.returncode,1,p.stderr)
        report=json.loads(p.stdout)
        self.assertFalse(report["report_complete"])
        self.assertFalse(report["external_execution_receipt"]["report_provenance_verified"])

    def test_invalid_mapping_and_patch_preflight_before_trusted_execution(self):
        marker=self.case/"invalid-input-launch"
        mp=self.case/"invalid-map.json"
        mp.write_text('{"schema":"coverwhy-checker-map-v1","command":["not-allowed"]}',encoding="utf-8")
        p=self.external_cli("marker",str(marker),fmt="mapped-json",mapping=mp)
        self.assertNotEqual(p.returncode,0,p.stdout)
        self.assertFalse(marker.exists(),"invalid declarative mapping triggered avoidable trusted execution")
        malformed=self.case/"bad.patch";malformed.write_text("not a Git patch",encoding="utf-8")
        p=self.external_cli("marker",str(marker),patchfile=malformed)
        self.assertNotEqual(p.returncode,0,p.stdout)
        self.assertFalse(marker.exists(),"malformed patch triggered avoidable trusted execution")

    def test_group_descendant_timeout_cleanup(self):
        marker=self.case/"orphan"
        start=time.monotonic()
        with self.assertRaises((ValueError,OSError,RuntimeError)):
            self.run_external("timeout",str(marker),timeout=1)
        self.assertLess(time.monotonic()-start,8)
        time.sleep(3)
        self.assertFalse(marker.exists())


if __name__=="__main__":
    unittest.main()
