"""One local native Python PR review walkthrough on the demo's own toy Git project."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

SOURCE = Path(__file__).resolve().parents[2]
BASE_CODE = "def quote(quantity):\n    if quantity < 0:\n        return 0\n    return quantity * 2\n"
HEALTHY = BASE_CODE.replace("* 2", "* 3")
UNCOVERED = HEALTHY.replace("    return quantity * 3", "    if quantity == 99:\n        # ordinary explanatory line\n        return 1\n    return quantity * 3")
CONFIG = {"schema_version":1,"flags":{"unit":{"format":"coverage-py","reports":["coverage.json"],"expected_reports":1}},
          "project":{"min":"100"},"patch":{"min":"100"},"ignore":["test_app.py"]}


def test_code(expectation:int)->str:
    return f"from app import quote\n\ndef test_positive():\n    assert quote(3) == {expectation}\n\ndef test_negative():\n    assert quote(-1) == 0\n"


def sha(path:Path)->str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def put_bytes(path:Path,data:bytes)->Path:
    with path.open("xb") as stream:stream.write(data)
    return path


def put_json(path:Path,data)->Path:
    return put_bytes(path,(json.dumps(data,indent=2,sort_keys=True)+"\n").encode("utf-8"))


def demo(output:Path)->dict:
    git_binary=shutil.which("git")
    if not git_binary or importlib.util.find_spec("coverage") is None or importlib.util.find_spec("pytest") is None:
        raise ValueError("This source example needs an existing local Git, coverage.py and pytest installation. No dependencies are downloaded.")
    output.mkdir(mode=0o700)
    import coverage,pytest
    put_json(output/"native-producers.json",{"coverage_py":coverage.__version__,"pytest":pytest.__version__,"python":sys.version.split()[0]})
    repo=output/"fixture";repo.mkdir();logs=output/"commands";logs.mkdir();reports=output/"reports";reports.mkdir()
    env={k:v for k,v in os.environ.items() if not k.startswith(("GIT_","PYTEST_","COVERAGE_"))}
    env.update(GIT_CONFIG_NOSYSTEM="1",GIT_CONFIG_GLOBAL=os.devnull,GIT_TERMINAL_PROMPT="0",GIT_ALLOW_PROTOCOL="",
               GIT_AUTHOR_NAME="CoverWhy local demo",GIT_AUTHOR_EMAIL="demo@example.invalid",GIT_COMMITTER_NAME="CoverWhy local demo",
               GIT_COMMITTER_EMAIL="demo@example.invalid",PYTHONDONTWRITEBYTECODE="1",PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
    env["PYTHONPATH"]=os.pathsep.join([str(SOURCE)]+([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))

    def git(*args)->str:
        cmd=[git_binary,"-c","core.hooksPath="+os.devnull,"-c","commit.gpgsign=false",*args]
        p=subprocess.run(cmd,cwd=repo,env=env,capture_output=True,timeout=30,check=False)
        if p.returncode:raise RuntimeError(f"Local Git step failed ({p.returncode}).")
        return p.stdout.decode("utf-8").strip()

    def invoke(tag,module,*args,expected=0,require_stdout=False):
        command=list(map(str,[sys.executable,"-B","-m",module,*args]))
        put_json(logs/(tag+".command.json"),{"argv":command,"cwd":str(repo)})
        p=subprocess.run(command,cwd=repo,env=env,capture_output=True,timeout=120,check=False)
        for suffix,data in (("stdout",p.stdout),("stderr",p.stderr),("exit",(str(p.returncode)+"\n").encode())):
            put_bytes(logs/(tag+"."+suffix),data)
        if p.returncode!=expected or (require_stdout and not p.stdout):
            raise RuntimeError(f"{tag}: expected exit {expected}{' and output' if require_stdout else ''}, got {p.returncode}. Check saved command stdout/stderr.")
        return p.returncode,p.stdout

    git("init","-q")
    app=repo/"app.py";tests=repo/"test_app.py";cfg=repo/"coverwhy.json"
    app.write_text(BASE_CODE,encoding="utf-8");tests.write_text(test_code(6),encoding="utf-8")
    put_json(cfg,CONFIG)
    (repo/".gitignore").write_text("coverage.json\n.coverage*\n__pycache__/\n.pytest_cache/\n",encoding="utf-8")
    git("add","--all");git("commit","-qm","reviewed toy baseline quote and tests");base=git("rev-parse","HEAD");cfg_sha=sha(cfg)

    def native(label,wanted):
        folder=reports/label;folder.mkdir();junit=folder/"junit.xml";data=folder/".coverage"
        actual,_=invoke(label+"-native","coverage","run","--data-file",data,"--source=app","-m","pytest","-q","-p","no:cacheprovider","--junitxml",junit,"test_app.py",expected=wanted)
        invoke(label+"-coverage-export","coverage","json","--data-file",data,"-o",repo/"coverage.json")
        cov=put_bytes(folder/"coverage.json",(repo/"coverage.json").read_bytes())
        return actual,cov,junit

    _,before,junit_before=native("base",0)
    snapshot=reports/"base.snapshot.json"
    # Baseline capture only: patch gates have no base yet. This advisory
    # snapshot capture is not a candidate check and is clearly separate.
    _,baseline_report=invoke("baseline-snapshot","coverwhy_policy","--json","--advisory","--expect-tested-commit",base,
                            "--expect-policy-sha256",cfg_sha,"--save-snapshot",snapshot,require_stdout=True)
    put_bytes(reports/"base-policy-advisory.json",baseline_report)
    cases=[]
    for label,code,expect,native_wanted,policy_wanted,reason in (("healthy",HEALTHY,9,0,0,"passed"),
            ("coverage-regression",UNCOVERED,9,0,1,"failed_policy"),("native-regression",HEALTHY,8,1,0,"native_failed")):
        app.write_text(code,encoding="utf-8");tests.write_text(test_code(expect),encoding="utf-8");git("add","-u");git("commit","-qm",label)
        head=git("rev-parse","HEAD");native_exit,current,junit_current=native(label,native_wanted);folder=reports/label
        policy_exit,strict=invoke(label+"-strict-policy","coverwhy_policy","--json","--policy-commit",base,"--expect-tested-commit",head,
            "--expect-policy-sha256",cfg_sha,"--baseline",snapshot,"--expect-baseline-commit",base,"--git-base",base,
            expected=policy_wanted,require_stdout=True)
        policy=put_bytes(folder/"policy.json",strict);policy_doc=json.loads(strict)
        _,cov_pair=invoke(label+"-coverage-pair","coverwhy","--format","coverage-py","--json",before,current,require_stdout=True)
        cov=put_bytes(folder/"coverage-comparison.json",cov_pair)
        _,tests_pair=invoke(label+"-tests-pair","testhealth",junit_before,junit_current,"--json","--comparable","--base-revision",base,
                             "--head-revision",head,require_stdout=True)
        junit=put_bytes(folder/"test-comparison.json",tests_pair)
        selection=put_json(folder/"selected-local-evidence.json",{"base":base,"head":head,"native_exit":native_exit,"policy_exit":policy_exit,
                             "policy_sha256":sha(policy),"coverage_sha256":sha(cov),"tests_sha256":sha(junit)})
        wanted=native_exit or policy_exit
        check_exit,plan_raw=invoke(label+"-check-plan","coverwhy_pr_check_preview","--head",head,"--native-exit",native_exit,"--policy-exit",policy_exit,
            "--report",policy,"--report-sha256",sha(policy),expected=wanted,require_stdout=True)
        plan=put_bytes(folder/"check-plan.json",plan_raw);plan_doc=json.loads(plan_raw)
        review_exit,review_raw=invoke(label+"-local-review","coverwhy_pr_local_summary","--base",base,"--head",head,"--native-exit",native_exit,"--policy-exit",policy_exit,
            "--policy-report",policy,"--policy-sha256",sha(policy),"--coverage",cov,"--coverage-sha256",sha(cov),"--tests",junit,"--tests-sha256",sha(junit),
            "--patch-git-root",repo,expected=wanted,require_stdout=True)
        review=put_bytes(folder/"local-review.md",review_raw);text=review_raw.decode("utf-8")
        if plan_doc["reason"]!=reason or f"Outcome: `{reason}`" not in text:
            raise RuntimeError("The observed strict result and local review differ from the demo's expected case.")
        if "Policy-reported changed coordinates match" not in text:
            raise RuntimeError("Expected local immutable changed coordinates were unavailable.")
        patch=policy_doc["scopes"]["total"]["patch"]
        total=policy_doc["scopes"]["total"]
        if label=="coverage-regression":
            if "| ` app.py ` | Reported uncovered | 6 |" not in text or "| ` app.py ` | Unmeasured (not classified as uncovered) | 5 |" not in text:
                raise RuntimeError("The demo's expected native changed-line evidence is absent.")
        elif "No uncovered, partial or unmeasured locations were recorded" not in text:
            raise RuntimeError("Unexpected reported patch locations in the fully covered demo case.")
        cases.append({"case":label,"head":head,"actual_native_exit":native_exit,"strict_policy_exit":policy_exit,"check_plan_exit":check_exit,"local_review_exit":review_exit,
                      "reason":reason,"project_observed":{"covered":total["covered"],"measured":total["measured"],"percent":total["percent"]},
                      "patch_observed":{"covered":patch["covered"],"measured":patch["measured"],"percent":patch["percent"],"uncovered":patch["uncovered"],"partial":patch["partial"],"unmeasured":patch["unmeasured"]},
                      "selected_evidence":str(selection.relative_to(output)),"check_plan":str(plan.relative_to(output)),"local_review":str(review.relative_to(output))})
    summary={"demo_expected_outcomes_matched":True,"scope":"own synthetic local fixture; no independent adoption or hosted check", "baseline_commit":base,
             "baseline_snapshot":"reports/base.snapshot.json","baseline_capture":"advisory snapshot only, not a candidate pass", "cases":cases,
             "meaning":"The demo exits 0 because all expected outcomes matched, not because the two ordinary failure cases are green. Their actual native/policy/check/review exit statuses remain saved."}
    put_json(output/"summary.json",summary);return summary


def main(argv=None)->int:
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument("--output",required=True,type=Path,help="new directory with existing parent; never overwrite")
    args=parser.parse_args(argv)
    try:print(json.dumps(demo(args.output.absolute()),indent=2,sort_keys=True));return 0
    except (OSError,ValueError,RuntimeError,KeyError,TypeError,subprocess.SubprocessError) as exc:
        print(f"Demo stopped: {exc}",file=sys.stderr);return 2


if __name__=="__main__":
    sys.exit(main())
