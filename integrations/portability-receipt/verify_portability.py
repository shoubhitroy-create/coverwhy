#!/usr/bin/env python3
"""Offline acceptance against real released CoverWhy provider wrapper outputs."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

RECEIPT = Path(__file__).resolve().with_name("compare_receipts.py")
WHEEL = "e9fa8fd8c50bc62f0ee829223977741e0d1ae0476a1bc7d386c21da51388c40b"
PROVIDERS = ("gitlab", "buildkite", "jenkins")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def env(root: Path) -> dict[str, str]:
    return {"PATH": os.defpath, "HOME": str(root), "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
            "PYTHONDONTWRITEBYTECODE": "1", "PIP_NO_INDEX": "1", "PIP_DISABLE_PIP_VERSION_CHECK": "1"}


def real_run(a: argparse.Namespace, work: Path, fixture: Path, provider: str, case: str,
             params: dict[str, str], expected: int, log: list[dict]) -> Path:
    scripts = {"gitlab": a.source/"integrations/gitlab/scripts/run-coverwhy.sh",
               "buildkite": a.source/"integrations/buildkite/hooks/post-command",
               "jenkins": a.source/"integrations/jenkins/scripts/run-coverwhy.sh"}
    out = Path(params.get("out_dir", str(work/f"{provider}-{case}")))
    settings = {"report_kind":"both", "format":"cobertura", "mode":"advisory",
                "base_report":str(fixture/"failing-base.cobertura.xml"), "head_report":str(fixture/"failing-head.cobertura.xml"),
                "junit_base":str(fixture/"failing-base.junit.xml"), "junit_head":str(fixture/"failing-head.junit.xml"),
                "native_exit_code":"0", "out_dir":str(out), **params}
    keymap = {"report_kind":"REPORT_KIND", "format":"FORMAT", "mode":"MODE", "base_report":"BASE_REPORT",
              "head_report":"HEAD_REPORT", "junit_base":"JUNIT_BASE", "junit_head":"JUNIT_HEAD",
              "min_coverage":"MIN_COVERAGE", "max_drop_pp":"MAX_DROP_PP",
              "fail_on_test_regression":"FAIL_ON_TEST_REGRESSION", "out_dir":"OUT_DIR",
              "baseline_ref":"BASELINE_REF"}
    e = {**env(work), "COVERWHY_BIN":str(a.coverwhy_bin), "COVERWHY_TESTS_BIN":str(a.tests_bin),
         "COVERWHY_PYTHON":str(Path(sys.executable).absolute())}
    prefix="BUILDKITE_PLUGIN_COVERWHY_" if provider=="buildkite" else "CW_"
    for key, value in settings.items():
        if key=="native_exit_code":
            e["BUILDKITE_COMMAND_EXIT_STATUS" if provider=="buildkite" else "NATIVE_EXIT_CODE"]=value
        else:
            if value:
                e[prefix+keymap[key]]=value
    p=subprocess.run(["bash",str(scripts[provider])],cwd=work,env=e,check=False,capture_output=True,text=True)
    assert p.returncode==expected,(case,provider,p.returncode,expected,p.stderr[:500])
    status=json.loads((out/"status.json").read_text())
    assert status["effective_exit_code"]==expected
    log.append({"provider":provider,"case":case,"real_wrapper":str(scripts[provider]),"native_exit":settings["native_exit_code"],
                "params":settings,"actual_exit":p.returncode,"status":status,
                "artifact_digests":{x.name:sha(x.read_bytes()) for x in out.iterdir() if x.is_file()}})
    return out


def query(work: Path, dirs: list[Path], label: str, expected: int, state: str,
          records: list[dict], *, reason: str | None=None, differences: set[str] | None=None,
          confirmed: bool=True) -> bytes:
    cmd=[sys.executable,"-I","-B",str(RECEIPT)]
    if confirmed:
        cmd+=["--confirm-comparable"]
    for d in dirs:
        cmd+=["--artifact-dir",str(d)]
    p=subprocess.run(cmd,cwd=work,env=env(work),capture_output=True,check=False)
    result=json.loads(p.stdout)
    assert p.returncode==expected and result["exit_code"]==expected and result["status"]==state,(label,p.returncode,result)
    if reason:
        assert result["reason"]==reason,(label,result)
    if differences is not None:
        assert set(result["difference_fields"])==differences,(label,result)
    assert b"PRIVATE_CANARY" not in p.stdout and str(work).encode() not in p.stdout
    if result["status"].startswith("equivalent"):
        assert result["equivalent"] and result["shared_effective_exit_code"]==expected
        assert result["hosted_provider_verified"] is False and result["provenance_verified"] is False
    records.append({"case":label,"commands":cmd,"actual_exit":p.returncode,"receipt":result,"stderr":p.stderr.decode("utf-8")})
    print(label,p.returncode,state,flush=True)
    return p.stdout


def mutate(work: Path, source: Path, name: str) -> Path:
    dest=work/name
    shutil.copytree(source,dest)
    return dest


def status_update(root: Path, **kwargs) -> None:
    p=root/"status.json";s=json.loads(p.read_text());s.update(kwargs);p.write_text(json.dumps(s)+"\n")


def main() -> int:
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source",required=True,type=Path,help="absolute reviewed corrected W8 source checkout")
    p.add_argument("--coverwhy-bin",required=True,type=Path,help="trusted exact published 0.8.0 wheel launcher")
    p.add_argument("--tests-bin",required=True,type=Path,help="same trusted published 0.8.0 wheel's tests launcher")
    p.add_argument("--archived-root",type=Path,help="optional existing actual W8 wrapper output dirs (six scenarios)")
    p.add_argument("--receipts",required=True,type=Path,help="new private JSON evidence file")
    a=p.parse_args()
    published_python=a.coverwhy_bin.with_name("python")
    m=subprocess.check_output([str(published_python),"-I","-B","-c",
      "import importlib.metadata as m,json; d=m.distribution('coverwhy'); print(json.dumps({'version':d.version,'direct':json.loads(d.read_text('direct_url.json'))}))"],text=True)
    m=json.loads(m);assert m["version"]=="0.8.0" and m["direct"]["archive_info"]["hashes"]["sha256"]==WHEEL
    fixture=a.source/"examples/diagnosis-demos/05-tests-changed-too/reports"
    recorded=[];wrapper=[]
    with tempfile.TemporaryDirectory(prefix="cw-portability-verify.") as td:
        work=Path(td);archive={}
        archived_cases=[
            ("advisory",{},0,"equivalent_observed_diagnostics"),
            ("native_failure",{"native_exit_code":"7"},7,"equivalent_observed_diagnostics"),
            ("missing_head_report",{"head_report":str(work/"absent.xml")},2,"equivalent_unavailable_diagnostics"),
            ("strict_coverage",{"mode":"strict","min_coverage":"99"},1,"equivalent_observed_diagnostics"),
            ("strict_junit",{"mode":"strict","fail_on_test_regression":"true"},1,"equivalent_observed_diagnostics"),
            ("native_failure_with_missing_report",{"native_exit_code":"7","head_report":str(work/"absent.xml")},7,"equivalent_unavailable_diagnostics")]
        for label,params,expected,state in archived_cases:
            if a.archived_root:
                dirs=[a.archived_root/f"{provider}-{label}" for provider in PROVIDERS]
                assert all(d.is_dir() for d in dirs)
            else:
                dirs=[real_run(a,work,fixture,provider,label,params,expected,wrapper) for provider in PROVIDERS]
            archive[label]=dirs
            query(work,dirs,label,expected,state,recorded)
        old=archive["advisory"]
        before={str(f):sha(f.read_bytes()) for d in old for f in d.iterdir() if f.is_file()}
        first=query(work,old,"repeat-order-a",0,"equivalent_observed_diagnostics",recorded)
        second=query(work,list(reversed(old)),"repeat-order-b",0,"equivalent_observed_diagnostics",recorded)
        assert first==second and before=={str(f):sha(f.read_bytes()) for d in old for f in d.iterdir() if f.is_file()}
        # Fresh actual local wrapper runs on exact release and native fixtures.
        malformed=work/"malformed.xml";malformed.write_text("<coverage",encoding="utf-8")
        bad_junit=work/"bad-junit.xml";bad_junit.write_text("<testsuite",encoding="utf-8")
        fresh={}
        for label,params,rc,state in [
          ("coverage_only",{"report_kind":"coverage","junit_base":"","junit_head":""},0,"equivalent_observed_diagnostics"),
          ("junit_only",{"report_kind":"junit","base_report":"","head_report":"","format":"auto"},0,"equivalent_observed_diagnostics"),
          ("malformed_coverage",{"head_report":str(malformed)},2,"equivalent_unavailable_diagnostics"),
          ("malformed_junit",{"junit_head":str(bad_junit)},2,"equivalent_unavailable_diagnostics")]:
            params={"baseline_ref":"a"*40,**params}
            d=[real_run(a,work,fixture,provider,label,params,rc,wrapper) for provider in PROVIDERS]
            fresh[label]=d
            query(work,d,label,rc,state,recorded)
        cov=fresh["coverage_only"]
        other=real_run(a,work,fixture,"jenkins","different_native_pair",
          {"report_kind":"coverage","junit_base":"","junit_head":"","baseline_ref":"a"*40,
           "base_report":str(fixture/"skipped-base.cobertura.xml"),"head_report":str(fixture/"skipped-head.cobertura.xml")},0,wrapper)
        query(work,[*cov[:2],other],"real_diagnostic_mismatch",1,"different",recorded,differences={"coverage_diagnostic"})
        query(work,old,"scope_not_confirmed",2,"invalid_evidence",recorded,reason="comparable_scope_required",confirmed=False)
        query(work,[old[0],old[0],old[2]],"duplicate_directory",2,"invalid_evidence",recorded,reason="duplicate_artifact_directory")
        duplicate=mutate(work,old[0],"duplicate-provider")
        query(work,[old[0],duplicate,old[2]],"duplicate_provider",2,"invalid_evidence",recorded,reason="duplicate_provider")
        b=mutate(work,old[0],"no-status"); (b/"status.json").unlink()
        query(work,[b,*old[1:]],"missing_status",2,"invalid_evidence",recorded,reason="required_artifact_missing")
        b=mutate(work,old[0],"invalid-status")
        (b/"status.json").write_text('{"schema":1,"schema":2}')
        query(work,[b,*old[1:]],"duplicate_status_json_key",2,"invalid_evidence",recorded,reason="duplicate_json_key")
        failure=archive["native_failure"]
        b=mutate(work,failure[0],"false-green-native")
        status_update(b,effective_exit_code=0)
        query(work,[b,*failure[1:]],"native_status_contradiction",2,"invalid_evidence",recorded,reason="contradictory_status_exit")
        missing=archive["missing_head_report"]
        b=mutate(work,missing[0],"stale-coverage")
        shutil.copyfile(old[0]/"coverage.json",b/"coverage.json")
        query(work,[b,*missing[1:]],"stale_diagnostic_after_missing_input",2,"invalid_evidence",recorded,reason="unexpected_diagnostic_artifact")
        b=mutate(work,old[0],"missing-coverage"); (b/"coverage.json").unlink()
        query(work,[b,*old[1:]],"missing_required_diagnostic",2,"invalid_evidence",recorded,reason="required_artifact_missing")
        b=mutate(work,old[0],"linked-coverage");(b/"coverage.json").unlink(); (b/"coverage.json").symlink_to(old[0]/"coverage.json")
        query(work,[b,*old[1:]],"linked_artifact_refused",2,"invalid_evidence",recorded,reason="unsafe_artifact_type")
        b=mutate(work,old[0],"hardlinked-coverage");(b/"coverage.json").unlink()
        sibling=work/"hardlink-source.json";shutil.copyfile(old[0]/"coverage.json",sibling)
        os.link(sibling,b/"coverage.json")
        query(work,[b,*old[1:]],"hardlinked_artifact_refused",2,"invalid_evidence",recorded,reason="unsafe_artifact_type")
        b=mutate(work,old[0],"malformed-coverage");(b/"coverage.json").write_text("{broken")
        query(work,[b,*old[1:]],"malformed_diagnostic_json",2,"invalid_evidence",recorded,reason="invalid_json")
        b=mutate(work,old[0],"format-mismatch");status_update(b,format="lcov")
        query(work,[b,*old[1:]],"format_contradiction",2,"invalid_evidence",recorded,reason="format_mismatch")
        b=mutate(work,old[0],"baseline-mismatch"); status_update(b,baseline_ref="PRIVATE_CANARY_DIFFERENT")
        query(work,[b,*old[1:]],"baseline_metadata_mismatch",1,"different",recorded,differences={"baseline_metadata"})
        broken=fresh["malformed_coverage"]
        b=mutate(work,broken[0],"failed-nonempty-stdout");shutil.copyfile(cov[0]/"coverage.json",b/"coverage.json")
        query(work,[b,*broken[1:]],"stale_nonempty_failed_stdout",2,"invalid_evidence",recorded,reason="nonempty_failed_diagnostic_artifact")
        # Actual provider reuse boundary, not just a synthetic copied status:
        # wrappers allow existing directories. Force an early missing input in
        # the three previously successful coverage-only output directories.
        for provider,old_dir in zip(PROVIDERS,cov):
            d=real_run(a,work,fixture,provider,"reuse_after_success_missing_input",
                {"report_kind":"coverage","junit_base":"","junit_head":"","baseline_ref":"a"*40,
                 "head_report":str(work/"never-there.xml"),"out_dir":str(old_dir)},2,wrapper)
            assert d==old_dir and (d/"coverage.json").is_file() and (d/"coverage.json").stat().st_size>0
            current=json.loads((d/"status.json").read_text())
            assert current["diagnostic_status"]=="missing_artifact" and current["coverage_exit_code"] is None
        query(work,cov,"actual_three_wrapper_reused_output_stale_refused",2,"invalid_evidence",recorded,
              reason="unexpected_diagnostic_artifact")
    with a.receipts.open("x",encoding="utf-8") as f:
        json.dump({"actual_receipt_checks":recorded,"fresh_real_wrapper_executions":wrapper,
                   "count":len(recorded),"fresh_wrapper_count":len(wrapper),"archived_scenarios_reused":bool(a.archived_root)},f,indent=2)
        f.write("\n")
    print(len(recorded),"receipt controls matched;",len(wrapper),"fresh published-wheel wrapper executions matched",flush=True)
    return 0


if __name__=="__main__":
    raise SystemExit(main())
