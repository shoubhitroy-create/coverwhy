"use strict";
const {test}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path");
const R=require("../src/report"),{renderPanel}=require("../src/panel");
const metric=(model,label)=>model.metrics.find(row=>row[0]===label)?.[1];

test("native local PR review plans distinguish native failures and policy failures in editor handoff",{
  skip:!process.env.CW_EDITOR_LOCAL_PR_DEMO_DIR
},()=>{
  const demo=process.env.CW_EDITOR_LOCAL_PR_DEMO_DIR;
  const receipt=JSON.parse(fs.readFileSync(path.join(demo,"summary.json"),"utf8"));
  assert.equal(receipt.demo_expected_outcomes_matched,true);
  const expectations=[
    ["healthy","success",0,0,0,2,0,"passed"],
    ["coverage-regression","failure",0,1,1,0,2,"failed policy"],
    ["native-regression","failure",1,0,1,2,0,"native failed"]
  ];
  for(const [label,conclusion,native,policy,preview,passed,failed,reason] of expectations){
    const item=receipt.cases.find(row=>row.case===label);
    assert.equal(item.actual_native_exit,native);
    assert.equal(item.strict_policy_exit,policy);
    assert.equal(item.check_plan_exit,preview);
    assert.equal(item.local_review_exit,preview);
    const model=R.projectReport(fs.readFileSync(path.join(demo,item.check_plan)),null,true);
    assert.equal(model.title,"Saved local PR check preview");
    assert.equal(metric(model,"Saved local check conclusion"),conclusion);
    assert.equal(metric(model,"Recorded head (abbreviated)"),item.head.slice(0,12)+"…");
    assert.equal(metric(model,"Native test process exit"),native);
    assert.equal(metric(model,"Coverage policy process exit"),policy);
    assert.equal(metric(model,"Recorded preview exit"),preview);
    assert.equal(metric(model,"Passed gates"),passed);
    assert.equal(metric(model,"Failed gates"),failed);
    assert.equal(metric(model,"Primary recorded reason"),reason);
    assert.equal(metric(model,"Reported policy problems"),0);
    assert.deepEqual(model.locations,[]);
    const summary=R.summaryText(model),html=renderPanel(model);
    assert.match(summary,/origin not verified/);
    assert.match(summary,/not a hosted check/);
    assert.match(summary,/full head and baseline/);
    assert.match(summary,/matching saved policy JSON/);
    assert.match(html,/Native test process exit/);
    assert.match(html,/Coverage policy process exit/);
    assert.doesNotMatch(summary,new RegExp(item.head));
    if(label==="native-regression") assert.match(model.explanation,/native test process failed despite/);
  }
});

const basePlan={schema_version:1,kind:"coverwhy-pr-check-preview",name:"CoverWhy / native tests and coverage policy",
  head_sha:"a".repeat(40),conclusion:"failure",native_exit:0,policy_exit:0,policy_verdict:"pass",
  policy_result:"no_applicable_gate",reason:"no_applicable_gate",exit_code:1,
  gates:{pass:0,fail:0,inconclusive:0,not_applicable:1},problem_count:0};
const saved=plan=>R.projectReport(Buffer.from(JSON.stringify(plan)),null,true);
test("local PR plan with no applicable gate remains a failure despite zero process exits",()=>{
  const model=saved(basePlan);
  assert.equal(metric(model,"Saved local check conclusion"),"failure");
  assert.equal(metric(model,"Recorded policy verdict"),"pass");
  assert.equal(metric(model,"Recorded policy result"),"no applicable gate");
  assert.equal(metric(model,"Native test process exit"),0);
  assert.equal(metric(model,"Coverage policy process exit"),0);
  assert.equal(metric(model,"Recorded preview exit"),1);
  assert.equal(metric(model,"Not applicable gates"),1);
  assert.match(model.explanation,/No applicable coverage gate passed/);
});
test("local PR plan with unavailable policy report preserves unavailable counts instead of zero",()=>{
  const model=saved({...basePlan,policy_exit:2,policy_verdict:"unavailable",
    policy_result:"policy_execution_error",reason:"policy_execution_error",exit_code:2,gates:null,problem_count:null});
  assert.equal(metric(model,"Saved local check conclusion"),"failure");
  assert.equal(metric(model,"Recorded policy verdict"),"unavailable");
  assert.equal(metric(model,"Recorded policy result"),"policy execution error");
  assert.equal(metric(model,"Passed gates"),"Unavailable");
  assert.equal(metric(model,"Failed gates"),"Unavailable");
  assert.equal(metric(model,"Reported policy problems"),"Unavailable");
  assert.match(model.explanation,/did not produce a usable policy result/);
});
