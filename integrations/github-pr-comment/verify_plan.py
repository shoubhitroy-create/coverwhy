#!/usr/bin/env python3
"""Local saved-event/comment lifecycle controls with real recipe outputs."""
from __future__ import annotations
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

PLANNER=Path(__file__).resolve().with_name("plan_comment.py")
REPO="local-fixture/coverwhy-proof"
PR=7
AUTHOR=101
WORKFLOW=11
ENV={"PATH":os.defpath,"HOME":"/tmp","LANG":"C.UTF-8","LC_ALL":"C.UTF-8","GIT_CONFIG_NOSYSTEM":"1",
     "GIT_CONFIG_GLOBAL":"/dev/null","GIT_TERMINAL_PROMPT":"0"}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def put(path: Path, val: dict) -> Path:
    path.write_text(json.dumps(val,sort_keys=True)+"\n",encoding="utf-8")
    return path


def status(gate: Path) -> dict:
    s=json.loads((gate/"status.json").read_text())
    assert s["check_ready"] and s["check_payload_sha256"]==sha((gate/"check-run.json").read_bytes())
    return s


def event(s:dict,action="synchronize",state="open") -> dict:
    return {"action":action,"number":PR,"repository":{"full_name":REPO},
            "pull_request":{"number":PR,"state":state,"head":{"sha":s["tested_commit"]},
                            "base":{"sha":s["policy_commit"],"repo":{"full_name":REPO}}}}


def item(body: str, cid: int=1001, author: int=AUTHOR, issue: int=PR) -> dict:
    return {"id":cid,"body":body,"user":{"id":author},"issue_url":f"https://api.github.com/repos/{REPO}/issues/{issue}"}


def inventory(s:dict,comments:list[dict],complete=True) -> dict:
    return {"schema":"coverwhy-saved-pr-comment-inventory-v1","repository":REPO,
            "pull_request":PR,"current_head_sha":s["tested_commit"],"complete":complete,"comments":comments}


def invoke(work:Path, gate:Path, label:str, seq:tuple[int,int], comments:list[dict], expected:int, action:str, reason:str,
           rows:list[dict], *, event_data:dict|None=None, inventory_data:dict|None=None, author:int=AUTHOR,
           workflow:int=WORKFLOW, native:int|None=None, digest:str|None=None, check_status:dict|None=None,
           body_bytes:bytes|None=None, head:str|None=None, base:str|None=None, confirmed:bool=True) -> dict:
    s=status(gate);pdir=work/label;pdir.mkdir()
    ev=put(pdir/"event.json",event_data if event_data is not None else event(s))
    inv=put(pdir/"inventory.json",inventory_data if inventory_data is not None else inventory(s,comments))
    sf=put(pdir/"status.json",check_status if check_status is not None else s)
    bf=pdir/"check.json";bf.write_bytes(body_bytes if body_bytes is not None else (gate/"check-run.json").read_bytes())
    command=[sys.executable,"-I","-B",str(PLANNER),"--repository",REPO,"--pr",str(PR),"--head",head or s["tested_commit"],
             "--policy-commit",base or s["policy_commit"],"--workflow-id",str(workflow),"--run-number",str(seq[0]),
             "--run-attempt",str(seq[1]),"--author-id",str(author),"--native-exit",str(s["native_exit"] if native is None else native),
             "--expect-body-sha256",digest if digest is not None else s["check_payload_sha256"],
             "--event",str(ev),"--inventory",str(inv),"--status",str(sf),"--check-body",str(bf)]
    if confirmed: command+=["--confirm-trusted-inputs"]
    old={x:sha(x.read_bytes()) for x in (ev,inv,sf,bf)}
    p=subprocess.run(command,cwd=work,env=ENV,text=True,capture_output=True)
    plan=json.loads(p.stdout)
    assert (p.returncode,plan["action"],plan["reason"])==(expected,action,reason),(label,p.returncode,plan,p.stderr)
    assert plan["exit_code"]==expected and plan["publisher_authorized"] is False
    assert old=={x:sha(x.read_bytes()) for x in old}
    assert "PRIVATE_CANARY" not in p.stdout
    if action not in ("create","update"):
        assert plan["request_body"] is None
    else:
        assert set(plan["request_body"])=={"body"}
        text=plan["request_body"]["body"]
        assert text.startswith("<!-- coverwhy-pr-summary-v1 key=") and "Native test exit:" in text
    rows.append({"case":label,"args":command,"exit":p.returncode,"plan":plan,"stdout_sha256":sha(p.stdout.encode("utf-8"))})
    print(label,expected,action,reason,flush=True)
    return plan


def create_native_gate(work:Path, source:Path, fixtures:Path, name:str, native_code:int, minimum:str|None) -> Path:
    # Reuse the exact independently reviewed local recipe acceptance fixture
    # (self-authored actual Git commits plus native saved report bytes).
    spec=importlib.util.spec_from_file_location("trusted_recipe_fixture",source/"integrations/github-checks/verify_recipe.py")
    mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
    repo,base,head=mod.fixture(work,fixtures,name,minimum=minimum)
    if native_code==0:
        native_result=subprocess.run([sys.executable,"-I","-B","-c",
            "import sys;sys.path.insert(0,sys.argv[1]);import app;assert app.f(1)==3",str(repo)],env=ENV).returncode
    else:
        # Controlled exact process failure (not claimed as an unrelated native suite).
        native_result=subprocess.run([sys.executable,"-I","-B","-c",f"raise SystemExit({native_code})"],env=ENV).returncode
    assert native_result==native_code
    out=work/(name+"-check")
    cmd=[sys.executable,"-I","-B",str(source/"integrations/github-checks/prepare_check.py"),
         "--repo",str(repo),"--tested-commit",head,"--policy-commit",base,"--native-exit",str(native_result),
         "--python",sys.executable,"--tool-source",str(source),"--output-dir",str(out),"--summary"]
    p=subprocess.run(cmd,env=ENV,capture_output=True,text=True)
    s=status(out)
    assert p.returncode==s["exit_code"] and s["native_exit"]==native_code
    return out


def main() -> int:
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--source",type=Path,required=True,help="reviewed corrected W8 integrated check exporter + recipe source")
    ap.add_argument("--native-fixtures",type=Path,required=True)
    ap.add_argument("--saved-success",type=Path,required=True,help="actual earlier local recipe gate output")
    ap.add_argument("--saved-failure",type=Path,required=True,help="actual earlier local native failed recipe gate output")
    ap.add_argument("--receipts",type=Path,required=True)
    a=ap.parse_args()
    good,bad=a.saved_success,a.saved_failure
    sg,sb=status(good),status(bad)
    assert sg["native_exit"]==sg["exit_code"]==0 and sb["native_exit"]==sb["exit_code"]==1
    rows=[]
    with tempfile.TemporaryDirectory(prefix="cw-comment-plan-verify.") as tmp:
        w=Path(tmp)
        create=invoke(w,good,"fresh-create",(1,1),[],0,"create","no_managed_comment",rows)
        mk=item(create["request_body"]["body"])
        repeat_create=invoke(w,good,"deterministic-fresh-plan",(1,1),[],0,"create","no_managed_comment",rows)
        assert create==repeat_create
        noop=invoke(w,good,"retry-after-create-observed",(1,1),[mk],0,"noop","already_exact_comment",rows)
        assert noop["comment_id"]==mk["id"] and noop["expected_previous_body_sha256"]==sha(mk["body"].encode())
        update=invoke(w,bad,"new-head-native-failure-updates",(2,1),[mk],1,"update","newer_managed_run",rows)
        assert update["comment_id"]==mk["id"] and "`native_failed`" in update["request_body"]["body"]
        failure_comment=item(update["request_body"]["body"])
        retry=invoke(w,bad,"retry-after-failure-update",(2,1),[failure_comment],1,"noop","already_exact_comment",rows)
        assert retry["comment_id"]==mk["id"]
        retried=invoke(w,good,"later-attempt-same-head",(1,2),[mk],0,"update","newer_managed_run",rows)
        attempt_comment=item(retried["request_body"]["body"])
        invoke(w,good,"older-attempt-refused",(1,1),[attempt_comment],2,"skip","newer_managed_run_exists",rows)
        newer_failure=invoke(w,bad,"newer-failure-attempt",(2,2),[failure_comment],1,"update","newer_managed_run",rows)
        invoke(w,bad,"stale-native-failure-priority",(2,1),[item(newer_failure["request_body"]["body"])],1,"skip","newer_managed_run_exists",rows)
        spoof=invoke(w,good,"other-author-marker-not-updated",(1,1),[item(mk["body"],cid=2002,author=666)],0,"create","no_managed_comment",rows)
        assert spoof["ignored_other_author_markers"]==1 and spoof["comment_id"] is None
        invoke(w,good,"multiple-managed-comments-refused",(1,2),[mk,item(mk["body"],cid=1002)],2,"block","multiple_managed_comments",rows)
        invoke(w,good,"duplicate-comment-id-refused",(1,2),[mk,item("ordinary text",cid=mk["id"])],2,"block","duplicate_comment_id",rows)
        invoke(w,good,"manually-modified-managed-body",(1,2),[item(mk["body"]+"PRIVATE_CANARY edit")],2,"block","managed_body_modified",rows)
        invoke(w,good,"marker-not-at-start-refused",(1,2),[item("manual intro\n"+mk["body"])],2,"block","managed_marker_malformed",rows)
        invoke(w,bad,"same-attempt-conflicting-head-artifact",(1,1),[mk],1,"block","same_run_conflicting_body",rows)
        stale=event(sb);stale["pull_request"]["head"]["sha"]=sg["tested_commit"]
        invoke(w,bad,"stale-event-head-native-priority",(3,1),[mk],1,"skip","stale_event_head",rows,event_data=stale)
        stale_inventory=inventory(sb,[mk]);stale_inventory["current_head_sha"]=sg["tested_commit"]
        invoke(w,bad,"stale-inventory-head",(3,1),[mk],1,"block","stale_inventory_head",rows,inventory_data=stale_inventory)
        invoke(w,good,"closed-event-no-action",(3,1),[mk],2,"skip","inactive_event",rows,event_data=event(sg,"closed","closed"))
        invoke(w,good,"incomplete-inventory-no-create",(3,1),[],2,"block","incomplete_comment_inventory",rows,inventory_data=inventory(sg,[],False))
        invoke(w,good,"cross-pr-comment-list",(3,1),[item("unrelated",issue=99)],2,"block","invalid_comment_item",rows)
        wrong=event(sg);wrong["repository"]["full_name"]="unrelated/other"
        invoke(w,good,"wrong-event-repository",(3,1),[],2,"block","event_target_mismatch",rows,event_data=wrong)
        wrong=event(sg);wrong["pull_request"]["base"]["sha"]="f"*40
        invoke(w,good,"wrong-event-policy-commit",(3,1),[],2,"block","event_policy_commit_mismatch",rows,event_data=wrong)
        invoke(w,good,"trusted-policy-commit-mismatch",(3,1),[],2,"block","check_policy_commit_mismatch",rows,base="f"*40)
        invoke(w,bad,"check-head-mismatch-native-priority",(3,1),[],1,"block","check_head_mismatch",rows,head=sg["tested_commit"])
        invoke(w,bad,"wrong-check-digest-native-priority",(3,1),[],1,"block","check_digest_mismatch",rows,digest="0"*64)
        unavailable=dict(sb,check_ready=False)
        invoke(w,bad,"not-ready-check-native-priority",(3,1),[],1,"block","check_not_ready",rows,check_status=unavailable)
        invoke(w,bad,"native-exit-metadata-mismatch",(3,1),[],7,"block","check_exit_mismatch",rows,native=7)
        invoke(w,good,"no-confirmed-trust-no-action",(3,1),[],2,"block","trusted_inputs_not_confirmed",rows,confirmed=False)
        other=invoke(w,good,"other-workflow-marker-not-reused",(1,1),[mk],0,"create","no_managed_comment",rows,workflow=WORKFLOW+1)
        assert other["managed_key"]!=create["managed_key"] and other["comment_id"] is None
        # Deliberately canary-bearing check summary from a controlled faulty
        # producer: even if caller supplies the matching digest, never copy
        # arbitrary summary text into the managed comment body.
        altered=json.loads((good/"check-run.json").read_text());altered["output"]["summary"]="PRIVATE_CANARY"
        raw=(json.dumps(altered,sort_keys=True)+"\n").encode();mod_status=dict(sg,check_payload_sha256=sha(raw))
        noleak=invoke(w,good,"controlled-summary-content-not-copied",(4,1),[],0,"create","no_managed_comment",rows,
                      body_bytes=raw,check_status=mod_status,digest=sha(raw))
        assert "PRIVATE_CANARY" not in noleak["request_body"]["body"]
        # Actual independently captured process exits and strict local policy
        # from the trusted corrected source recipe, not fabricated statuses.
        seven=create_native_gate(w,a.source,a.native_fixtures,"actual-native-seven",7,"75")
        first=invoke(w,seven,"actual-native-seven-create-failure",(5,1),[],7,"create","no_managed_comment",rows)
        assert "Native test exit: 7" in first["request_body"]["body"]
        invoke(w,seven,"actual-native-seven-retry",(5,1),[item(first["request_body"]["body"])],7,"noop","already_exact_comment",rows)
        no_gate=create_native_gate(w,a.source,a.native_fixtures,"actual-no-gate",0,None)
        failure=invoke(w,no_gate,"actual-no-applicable-gate-failure",(6,1),[],1,"create","no_managed_comment",rows)
        assert "`no_applicable_gate`" in failure["request_body"]["body"]
        below=create_native_gate(w,a.source,a.native_fixtures,"actual-strict-failure",0,"80")
        fail=invoke(w,below,"actual-strict-policy-failure",(7,1),[],1,"create","no_managed_comment",rows)
        assert "`failed_policy`" in fail["request_body"]["body"]
        duplicate=rows[0]["args"]+["--head",sb["tested_commit"]]
        proc=subprocess.run(duplicate,cwd=w,env=ENV,text=True,capture_output=True)
        assert proc.returncode==2 and not proc.stdout
        rows.append({"case":"duplicate-command-metadata-refused","exit":proc.returncode,"args":duplicate})
    with a.receipts.open("x",encoding="utf-8") as f:
        json.dump({"count":len(rows),"cases":rows,"scope":"controlled saved events and comment inventories; actual earlier and fresh local recipe native/policy results"},f,indent=2);f.write("\n")
    print(len(rows),"comment lifecycle controls matched",flush=True)
    return 0

if __name__=="__main__":
    raise SystemExit(main())
