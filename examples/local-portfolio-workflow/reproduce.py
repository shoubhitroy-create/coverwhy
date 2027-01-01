"""Generate native reports from two separate toy Git repos and run the portfolio previews."""
from __future__ import annotations
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
from xml.etree import ElementTree

SOURCE = Path(__file__).resolve().parents[2]
CONFIG = {"schema_version":1,"flags":{"unit":{"format":"coverage-py","reports":["head.report"]}},"project":{"min":"1"}}
CASES = [
    ("discount", "def discount(total):\n    if total > 100:\n        return 10\n    return 0\n",
     "import unittest\nfrom src.main import discount\nclass Discount(unittest.TestCase):\n    def test_low(self): self.assertEqual(discount(20), 0)\n    def test_high(self): {high}\n",
     {"high":'self.skipTest("pending")'}, {"high":"self.assertEqual(discount(150), 10)"},
     [3,4,2,1,0,1], [4,4,2,2,0,0], 0),
    ("shipping", 'def charge(weight):\n    if weight < 0:\n        return 0\n    if weight > 10:\n        return 9\n    return 3\ndef label(express):\n    if express:\n        return "A"\n    return "B"\n',
     "import unittest\nfrom src.main import charge, label\nclass Shipping(unittest.TestCase):\n    def test_standard(self): self.assertEqual(charge(2), 3)\n    def test_expensive(self): {expensive}\n    def test_express(self): {express}\n",
     {"expensive":'self.skipTest("pending")',"express":'self.skipTest("pending")'},
     {"expensive":"self.assertEqual(charge(20), 8)","express":'self.assertEqual(label(True), "A")'},
     [5,10,3,1,0,2], [8,10,3,2,1,0], 1),
]


def save(path, value):
    with path.open("xb") as stream:
        stream.write(value if isinstance(value, bytes) else (json.dumps(value, sort_keys=True, indent=2)+"\n").encode())
    return path


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def native_counts(root):
    cov=json.loads((root/"head.report").read_bytes())
    files=cov["files"].values()
    covered=sum(len(f["executed_lines"]) for f in files)
    measured=covered+sum(len(f["missing_lines"]) for f in files)
    assert [covered,measured]==[cov["totals"]["covered_lines"],cov["totals"]["num_statements"]]
    cases=list(ElementTree.parse(root/"head.xml").getroot().iter("testcase"))
    skipped=sum(c.find("skipped") is not None for c in cases)
    failed=sum(c.find("failure") is not None or c.find("error") is not None for c in cases)
    return [covered,measured,len(cases),len(cases)-skipped-failed,failed,skipped]


def demo(out):
    git=shutil.which("git")
    if not __debug__ or os.name!="posix" or not git or importlib.util.find_spec("coverage") is None:
        raise RuntimeError("Requires enabled assertions, local POSIX Git and coverage.py; no downloads.")
    out.mkdir(mode=0o700)
    logs=out/"commands";logs.mkdir()
    home=out/"empty-home";home.mkdir()
    tmp=out/"temp";tmp.mkdir()
    env={"PATH":os.environ.get("PATH",os.defpath),"HOME":str(home),"TMPDIR":str(tmp),"LANG":"C.UTF-8",
         "PYTHONPATH":str(SOURCE),"PYTHONDONTWRITEBYTECODE":"1","GIT_CONFIG_NOSYSTEM":"1",
         "GIT_CONFIG_GLOBAL":os.devnull,"GIT_TERMINAL_PROMPT":"0","GIT_ALLOW_PROTOCOL":"",
         "GIT_AUTHOR_NAME":"Local fixture","GIT_AUTHOR_EMAIL":"fixture@example.invalid",
         "GIT_COMMITTER_NAME":"Local fixture","GIT_COMMITTER_EMAIL":"fixture@example.invalid","PIP_NO_INDEX":"1"}
    actions=[]
    def run(label,cwd,command,expected=0):
        argv=list(map(str,command));p=subprocess.run(argv,cwd=cwd,env=env,capture_output=True,timeout=120)
        row={"argv":argv,"cwd":str(cwd),"exit":p.returncode,"expected":expected};actions.append(row)
        for suffix,value in (("json",row),("stdout",p.stdout),("stderr",p.stderr)):save(logs/(label+"."+suffix),value)
        if p.returncode!=expected:raise RuntimeError(f"{label}: expected {expected}, got {p.returncode}; see logs")
        return p.stdout
    def py(label,cwd,module,*args,expected=0):
        return run(label,cwd,[sys.executable,"-B","-m",module,*args],expected)
    producer=json.loads(py("identify",out,"coverwhy_local_run_proof","identify"))
    endpoints={};series=[];raw={}
    for project,source_body,template,base_args,head_args,base_counts,head_counts,status in CASES:
        root=out/project;root.mkdir();repo=root/"repo";repo.mkdir();spool=root/"runs";spool.mkdir()
        def g(label,*args):return run(project+"-"+label,repo,[git,"-c","commit.gpgsign=false",*args]).decode().strip()
        (repo/"src").mkdir();(repo/"tests").mkdir()
        source=repo/"src/main.py";tests=repo/"tests/test_main.py";config=save(repo/"coverwhy.json",CONFIG)
        source.write_text(source_body,encoding="utf-8");tests.write_text(template.format(**base_args),encoding="utf-8")
        g("init","init","-q","-b","main");g("add","add","--all");g("ancestor","commit","-qm","reviewed source")
        ancestor=g("ancestor-id","rev-parse","HEAD")
        source.write_text(source_body+"# baseline revision\n",encoding="utf-8")
        g("base-add","add","-u");g("base-commit","commit","-qm","baseline")
        db=root/"history.sqlite";py(project+"-init-history",root,"coverwhy_history","init","--db",db)
        raw[project]={}
        def collect(side,sequence,parent,date,expected,counts):
            head=g(side+"-id","rev-parse","HEAD");nonce=secrets.token_hex(32)
            req=save(root/(side+"-request.json"),{"schema":"coverwhy-local-run-request-v1","nonce":nonce,
                     "reviewed_config_sha256":sha(config),"producer":producer,"project":project,
                     "repository":"example/"+project,"branch":"main","head":head,"base":parent,
                     "pull_request":1,"workflow_id":1,"run_number":sequence,"run_attempt":1,"author_id":1})
            proof=save(root/(side+"-native.json"),py(project+"-"+side+"-native",repo,"coverwhy_local_run_proof","run",
                       "--request",req,"--expect-request-sha256",sha(req),"--expect-nonce",nonce,
                       "--source-repo",repo,"--output-parent",spool,expected=expected))
            assert json.loads(proof.read_bytes())["native_exit"]==expected
            folder=spool/("run-"+nonce);assert native_counts(folder)==counts
            raw[project][side]={"counts":counts,"native_exit":expected,"commit":head,
                                "coverage":str((folder/"head.report").relative_to(out)),
                                "junit":str((folder/"head.xml").relative_to(out))}
            py(project+"-"+side+"-record",root,"coverwhy_history","record","--db",db,"--project",project,
               "--branch","main","--scope","unit","--run-id",side,"--commit",head,"--observed-at",date,
               "--ci-state","failed" if expected else "passed","--complete","--coverage",folder/"head.report","--tests",folder/"head.xml")
            return head,folder/"head.xml"
        base,base_xml=collect("base",1,ancestor,"2026-01-01T00:00:00Z",0,base_counts)
        tests.write_text(template.format(**head_args),encoding="utf-8");g("head-add","add","-u");g("head-commit","commit","-qm","candidate test revision")
        _,head_xml=collect("head",2,base,"2026-01-03T00:00:00Z",status,head_counts)
        before=sha(db);args=["compare","--db",db,"--project",project,"--branch","main","--scope","unit","--base-run-id","base"]
        endpoints[project]=save(root/"endpoints.json",py(project+"-endpoints",root,"coverwhy_history",*args,"--head-run-id","head"))
        if project=="shipping":
            missing=save(root/"missing-endpoint.json",py(project+"-missing",root,"coverwhy_history",*args,"--head-run-id","expected-unavailable"))
        assert sha(db)==before and g("clean","status","--porcelain")==""
        series.append({"project":project,"reports":[str(base_xml.relative_to(out)),str(head_xml.relative_to(out))]})
    def member(name,path,head="head"):
        return ["--member",name,"main","unit","-","lines","base",head,path]
    full=save(out/"coverage-portfolio.json",py("coverage-portfolio",out,"coverwhy_portfolio_analytics",
              *member("discount",endpoints["discount"]),*member("shipping",endpoints["shipping"])))
    document=json.loads(full.read_bytes());cohort,=document["coverage_cohorts"];assert cohort["status"]=="observed_delta"
    assert [cohort["base"]["covered"],cohort["base"]["measured"]]==[8,14] and [cohort["head"]["covered"],cohort["head"]["measured"]]==[12,14]
    assert cohort["delta"]["percentage_points_display"]=="28.571429"
    t=document["test_cohort"];assert t["base"]["records"]==t["head"]["records"]==5
    assert t["base"]["passed"]==2 and t["head"]["passed"]==4 and t["head"]["failure"]==1
    withheld=save(out/"coverage-missing.json",py("coverage-missing",out,"coverwhy_portfolio_analytics",
                   *member("discount",endpoints["discount"]),*member("shipping",missing,"expected-unavailable")))
    incomplete=json.loads(withheld.read_bytes())
    for row in (*incomplete["coverage_cohorts"],incomplete["test_cohort"]):
        assert row["status"]=="incomplete_cohort" and row["base"] is None and row["head"] is None and row["delta"] is None
    manifest=save(out/"tests-manifest.json",{"projects":series})
    full_tests=save(out/"tests-portfolio.json",py("tests-portfolio",out,"coverwhy_test_portfolio",manifest,"--same-scope-per-project","--json"))
    observed=json.loads(full_tests.read_bytes());assert observed["status"]=="observations"
    assert observed["totals"]["recorded_known_pass_or_adverse"]=={"adverse":1,"known":7}
    gap=[series[0],{"project":"shipping","reports":[series[1]["reports"][0],None,series[1]["reports"][1]]}]
    gap_manifest=save(out/"tests-gap-manifest.json",{"projects":gap})
    gap_result=save(out/"tests-gap.json",py("tests-gap",out,"coverwhy_test_portfolio",gap_manifest,"--same-scope-per-project","--json",expected=2))
    assert json.loads(gap_result.read_bytes())["status"]=="evidence_incomplete"
    result={"coverage":{"baseline":[8,14],"head":[12,14],"weighted_delta_pp":"28.571429"},
            "test_records":{"baseline":5,"head":5,"head_failing":1},"actual_native":raw,"commands":len(actions),
            "hosted_provider_verified":False,"coverage_missing_cohort":"withheld","test_missing_slot_exit":2}
    save(out/"summary.json",result)
    return result


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,required=True)
    print(json.dumps(demo(parser.parse_args().output.absolute()),indent=2))
