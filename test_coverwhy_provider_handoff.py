"""Pinned native Node -> policy -> provider status -> local service replay."""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import coverwhy_provider_handoff as handoff
import coverwhy_service_contract as contract

SOURCE = Path(__file__).resolve().parent
NODE = shutil.which("node")
GIT = shutil.which("git")
WHEEL_BIN = os.environ.get("COVERWHY_NATIVE_TEST_BIN")


def encode(obj):
    return json.dumps(obj, ensure_ascii=True, sort_keys=True).encode("ascii")


def entry(root, name):
    data = (root / name).read_bytes()
    return {"path": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}


@unittest.skipUnless(NODE and GIT and WHEEL_BIN, "requires actual Node/Git and trusted installed published wheel")
class TestNativeHandoff(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory(prefix="cw-provider-service-native.")
        cls.addClassCleanup(cls.folder.cleanup)
        cls.root = Path(cls.folder.name).resolve()
        root = cls.root
        cls.env = {**os.environ, "PYTHONPATH": str(SOURCE), "PYTHONDONTWRITEBYTECODE": "1"}
        def run(args, expected=0, cwd=root, env=cls.env):
            done = subprocess.run(list(map(str, args)), cwd=cwd, env=env,
                                  capture_output=True, check=False)
            if done.returncode != expected:
                raise AssertionError((args, done.returncode, expected, done.stdout, done.stderr))
            return done.stdout
        cls.run_tool = staticmethod(run)
        def py(module, *args, expected=0):
            return run([sys.executable, "-m", module, *args], expected)
        cls.py = staticmethod(py)
        def git(*args):
            return run([GIT, *args]).decode().strip()
        git("init", "-q")
        git("config", "user.name", "Controlled fixture")
        git("config", "user.email", "fixture@example.invalid")
        (root / "src.mjs").write_text("export function add(x) {\n  return x + 1;\n}\n")
        (root / "test.mjs").write_text("import test from 'node:test';\nimport assert from 'node:assert/strict';\nimport {add} from './src.mjs';\ntest('add',()=>assert.equal(add(1),2));\n")
        (root / "coverwhy.json").write_bytes(encode({"schema_version": 1, "flags":
            {"frontend":{"format":"lcov","reports":["head.info"],"expected_reports":1}},
            "project":{"min":"1"}}))
        git("add", "src.mjs", "test.mjs", "coverwhy.json")
        git("commit", "-qm", "base fixture")
        cls.base = git("rev-parse", "HEAD")
        def node_run(expected=0):
            run([NODE, "--test", "--experimental-test-coverage", "--test-coverage-include=src.mjs",
                 "--test-reporter=lcov", "--test-reporter-destination=head.info",
                 "--test-reporter=junit", "--test-reporter-destination=head.xml", "test.mjs"], expected)
        node_run()
        shutil.copyfile(root / "head.info", root / "base.info")
        shutil.copyfile(root / "head.xml", root / "base.xml")
        cfg_digest = handoff.policy_sha256((root / "coverwhy.json").read_bytes())
        py("coverwhy_policy", "--config", "coverwhy.json", "--expect-tested-commit", cls.base,
           "--expect-policy-sha256",cfg_digest, "--json","--save-snapshot","base-snapshot.json")
        cls.fixtures = {}
        for label, status in [("pass", 0), ("fail", 1)]:
            (root / "src.mjs").write_text("export function add(x) {\n  return x + " + ("2" if status else "1") + ";\n}\n// "+label+"\n")
            git("add","src.mjs");git("commit","-qm", label+" fixture")
            head=git("rev-parse","HEAD")
            node_run(status)
            policy = py("coverwhy_policy", "--config", "coverwhy.json", "--expect-tested-commit", head,
                        "--expect-policy-sha256",cfg_digest,"--baseline","base-snapshot.json",
                        "--expect-baseline-commit",cls.base,"--json")
            (root / "policy.json").write_bytes(policy)
            e={**cls.env, "CW_REPORT_KIND":"both","CW_MODE":"advisory","CW_FORMAT":"lcov",
               "CW_BASE_REPORT":str(root/"base.info"), "CW_HEAD_REPORT":str(root/"head.info"),
               "CW_JUNIT_BASE":str(root/"base.xml"), "CW_JUNIT_HEAD":str(root/"head.xml"),
               "CW_BASELINE_REF":cls.base,"CW_OUT_DIR":str(root/f"wrapper-{label}"),
               "NATIVE_EXIT_CODE":str(status),"COVERWHY_BIN":WHEEL_BIN,
               "COVERWHY_TESTS_BIN":str(Path(WHEEL_BIN).with_name("coverwhy-tests")),
               "COVERWHY_PYTHON":sys.executable}
            run(["bash",SOURCE/"integrations/gitlab/scripts/run-coverwhy.sh"],status,env=e)
            # Preserve an isolated immutable snapshot for each attempt.
            attempt=root/f"attempt-{label}"; attempt.mkdir()
            for name in ("head.info","head.xml","policy.json","coverwhy.json"):
                shutil.copyfile(root/name,attempt/name)
            shutil.copyfile(root/f"wrapper-{label}"/"status.json",attempt/"status.json")
            manifest={"schema":handoff.inventory.MANIFEST_SCHEMA,"project":"fixture","repository":"example/fixture",
                      "branch":"main","commit":head,"run_id":label+"-attempt-1","scope":"local",
                      "expected_flags":1,"flags":{"frontend":{"format":"lcov","expected_reports":1,
                                      "reports":{"node-shard-1":entry(attempt,"head.info")}}}}
            doc={"schema":handoff.SCHEMA,"inventory":manifest,"provider":"gitlab-ci",
                 "status":entry(attempt,"status.json"),"policy":entry(attempt,"policy.json"),
                 "config":entry(attempt,"coverwhy.json"),"policy_exit":0,"baseline_commit":cls.base,
                 "native_exit":status,"observed_at":"2026-01-01T00:00:00Z",
                 "junit":{"expected":1,"reports":{"node-shard-1":entry(attempt,"head.xml")}}}
            cls.fixtures[label]=(attempt,doc)

    def build(self, name="pass", change=None, expect=0, emit=False, stale_pin=False):
        root, original=self.fixtures[name]
        doc=copy.deepcopy(original)
        if change: change(doc)
        pin=encode(doc)
        path=root/"handoff.json"; path.write_bytes(pin)
        trusted=hashlib.sha256(encode(original) if stale_pin else pin).hexdigest()
        raw=self.py("coverwhy_provider_handoff",str(path),"--root",str(root),"--expect-sha256",trusted,
                    *(["--emit-evidence"] if emit else []),expected=expect)
        if expect:
            self.assertEqual(raw,b"")
            return None
        return json.loads(raw)

    def test_native_pass_and_failure_actual_service_ingest_query(self):
        db=self.root/"evidence.db"
        self.py("coverwhy_service","init","--db",db)
        for case, expected_gate, rc in [("pass","passed",0),("fail","native_failed",1)]:
            receipt=self.build(case)
            ev=receipt["evidence"]
            self.assertEqual(receipt["native_exit_code"],rc)
            self.assertEqual(receipt["service_evidence_sha256"],contract.evidence_digest(ev))
            self.assertEqual(receipt["service_gate"],expected_gate)
            self.assertEqual(self.build(case,emit=True),ev)
            out=self.root/f"{case}.json";out.write_bytes(encode(ev))
            self.py("coverwhy_service","ingest","--db",db,out)
            result=json.loads(self.py("coverwhy_service","query","run","--db",db,"--project","fixture","--repository",
                    "example/fixture", "--run-id",ev["identity"]["run_id"],"--require-gate",expected=rc))
            self.assertEqual(result["items"][0]["gate"], expected_gate)

    def test_stale_pin(self):
        self.build(change=lambda d:d["inventory"].update(run_id="different-attempt"),stale_pin=True,expect=2)

    def test_native_exit_mismatch(self):
        self.build("fail",lambda d:d.update(native_exit=0),expect=2)

    def test_baseline_mismatch(self):
        self.build(change=lambda d:d.update(baseline_commit="b"*40),expect=2)

    def test_wrong_commit(self):
        self.build(change=lambda d:d["inventory"].update(commit="c"*40),expect=2)

    def test_format_mismatch(self):
        self.build(change=lambda d:d["inventory"]["flags"]["frontend"].update(format="go"),expect=2)

    def test_junit_missing_or_same_bytes(self):
        self.build(change=lambda d:d["junit"].update(expected=2),expect=2)
        self.build(change=lambda d:d["junit"]["reports"].update(second=d["junit"]["reports"]["node-shard-1"]),expect=2)

    def test_wrong_flag_inventory(self):
        self.build(change=lambda d:d["inventory"]["flags"].update(other=d["inventory"]["flags"].pop("frontend")),expect=2)

    def test_raw_missing_corrupt_stale(self):
        root,_=self.fixtures["pass"]
        path=root/"head.info";old=path.read_bytes()
        try:
            path.unlink()
            self.build(expect=2)
            path.write_bytes(old+b"\n")
            self.build(expect=2)
            path.write_bytes((self.fixtures["fail"][0]/"head.info").read_bytes())
            if path.read_bytes()!=old:
                self.build(expect=2)
        finally:
            path.write_bytes(old)

    def test_derived_json_is_not_raw(self):
        root,_=self.fixtures["pass"]
        source=self.root/"wrapper-pass"/"coverage.json"
        shutil.copyfile(source,root/"derived.json")
        self.build(change=lambda d:d["inventory"]["flags"]["frontend"]["reports"].update(
            {"node-shard-1":entry(root,"derived.json")}),expect=2)

    def test_policy_digest_and_provenance_mismatch(self):
        root,_=self.fixtures["pass"]; p=root/"policy.json";old=p.read_bytes()
        try:
            obj=json.loads(old);obj["trust"]["tested_commit"]="d"*40;p.write_bytes(encode(obj))
            self.build(expect=2)
            self.build(change=lambda d:d.update(policy=entry(root,"policy.json")),expect=2)
        finally:p.write_bytes(old)

    def test_same_size_raw_corruption(self):
        root,_=self.fixtures["pass"]; path=root/"head.info";old=path.read_bytes()
        try:
            path.write_bytes(bytes([old[0]^1])+old[1:])
            self.build(expect=2)
        finally:path.write_bytes(old)

    def test_repin_wrong_policy_flag_report(self):
        root,_=self.fixtures["pass"]; p=root/"policy.json";old=p.read_bytes()
        try:
            obj=json.loads(old);obj["flags"]["frontend"]["reports"][0]["sha256"]="e"*64
            p.write_bytes(encode(obj))
            self.build(change=lambda d:d.update(policy=entry(root,"policy.json")),expect=2)
        finally:p.write_bytes(old)

    def test_repin_incomplete_junit_is_refused(self):
        root,_=self.fixtures["pass"]; p=root/"head.xml";old=p.read_bytes()
        try:
            p.write_bytes(b'<testsuite tests="2" failures="0" errors="0" skipped="0"><testcase name="one"/></testsuite>')
            self.build(change=lambda d:d["junit"]["reports"].update({"node-shard-1":entry(root,"head.xml")}),expect=2)
        finally:p.write_bytes(old)

    def test_repin_stale_pass_provider_for_failed_native(self):
        root,_=self.fixtures["fail"]; p=root/"status.json";old=p.read_bytes()
        try:
            p.write_bytes((self.fixtures["pass"][0]/"status.json").read_bytes())
            self.build("fail",lambda d:d.update(status=entry(root,"status.json")),expect=2)
        finally:p.write_bytes(old)

    def test_missing_junit_file(self):
        root,_=self.fixtures["pass"]; p=root/"head.xml";old=p.read_bytes()
        try:
            p.unlink();self.build(expect=2)
        finally:p.write_bytes(old)


if __name__=="__main__":
    unittest.main()
