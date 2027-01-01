"use strict";
// Generated saved reports from prior exact-source native/controlled portfolio
// CLI replays. A local panel projection only, not hosted service or GUI proof.
const {test}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path");
const R=require("../src/report"),{renderPanel}=require("../src/panel");
const dir=process.env.CW_EDITOR_PORTFOLIO_RECEIPT_DIR;
const saved=name=>R.projectReport(fs.readFileSync(path.join(dir,name+".json")),null,true);
const metric=(m,label)=>m.metrics.find(row=>row[0]===label)?.[1];

test("saved native Go portfolio distinguishes a rising ratio from unchanged covered statement counts",{skip:!dir},()=>{
  const m=saved("native-coverage");
  assert.equal(m.title,"Saved coverage portfolio endpoints");
  assert.equal(metric(m,"Selected project members"),2);
  assert.equal(metric(m,"Go statements cohort"),"2/2 comparable; observed delta");
  assert.equal(metric(m,"Go statements weighted coverage"),"8/13 (61.538462%) → 8/11 (72.727273%)");
  assert.equal(metric(m,"Go statements covered / measured change"),"0 covered, -2 measured; denominator shrank");
  assert.equal(metric(m,"Go statements coverage change"),"11.188811 pp");
  assert.equal(metric(m,"Endpoint test records cohort"),"0/2 comparable; incomplete cohort");
  assert.equal(metric(m,"Endpoint test records"),"Unavailable (whole cohort withheld)");
  assert.match(R.summaryText(m),/summed covered and measured counts, not the mean of percentages/);
  assert.match(R.summaryText(m),/not synchronized CI/);
  assert.match(renderPanel(m),/Go statements weighted coverage/);
});
test("saved controlled endpoint portfolio separates line and statement weights and withholds incomplete cohorts",{skip:!dir},()=>{
  const m=saved("mixed");
  assert.equal(metric(m,"Lines cohort"),"2/2 comparable; observed delta");
  assert.equal(metric(m,"Lines weighted coverage"),"3/10 (30.000000%) → 6/10 (60.000000%)");
  assert.equal(metric(m,"Go statements weighted coverage"),"6/10 (60.000000%) → 5/8 (62.500000%)");
  assert.equal(metric(m,"Go statements covered / measured change"),"-1 covered, -2 measured; denominator shrank");
  assert.equal(metric(m,"Endpoint test records"),"6 → 6");
  const incomplete=saved("incomplete");
  assert.equal(metric(incomplete,"Lines cohort"),"1/2 comparable; incomplete cohort");
  assert.equal(metric(incomplete,"Lines weighted coverage"),"Unavailable (whole cohort withheld)");
  assert.equal(metric(incomplete,"Lines coverage change"),"Unavailable (whole cohort withheld)");
  assert.equal(metric(incomplete,"Go statements weighted coverage"),"6/10 (60.000000%) → 5/8 (62.500000%)");
  const overlapping=saved("overlap");
  assert.equal(metric(overlapping,"Lines cohort"),"2/2 comparable; overlapping endpoint windows");
  assert.equal(metric(overlapping,"Lines weighted coverage"),"Unavailable (whole cohort withheld)");
  assert.doesNotMatch(R.summaryText(m),/Combined coverage percentage/);
});
test("saved native JUnit portfolio preserves separate project scopes, report states and unknown independence",{skip:!dir},()=>{
  const m=saved("native-tests");
  assert.equal(m.title,"Saved project-scoped test portfolio");
  assert.equal(metric(m,"Recorded portfolio status"),"evidence incomplete");
  assert.equal(metric(m,"Selected project series"),3);
  assert.equal(metric(m,"Project-scoped test identities"),24);
  assert.equal(metric(m,"Project-scoped identities with missing or uncertain evidence"),6);
  assert.equal(metric(m,"Recorded adverse / known identity slots"),"9/38");
  assert.equal(metric(m,"Project #1 status"),"evidence incomplete");
  assert.equal(metric(m,"Project #1 identities"),7);
  assert.equal(metric(m,"Project #2 status"),"observations");
  assert.equal(metric(m,"Project #2 identities"),10);
  assert.equal(metric(m,"Project #3 identities"),7);
  assert.equal(metric(m,"Observed report slots"),6);
  assert.equal(metric(m,"Missing identity slots"),6);
  assert.equal(metric(m,"Positive passing record duration samples"),19);
  assert.match(R.summaryText(m),/not unique tests or independent execution counts/);
  assert.match(R.summaryText(m),/no cross-project timing percentile/);
  assert.doesNotMatch(R.summaryText(m),/playwright-named|pytest/);
  assert.match(renderPanel(m),/Project #2 identities/);
});
test("rejected saved test portfolio reports input rejection without fabricated counts",()=>{
  const m=R.projectReport(Buffer.from(JSON.stringify({schema:"coverwhy-local-test-portfolio-v1",
    advisory_only:true,status:"input_rejected",projects:[]})),null,true);
  assert.equal(metric(m,"Recorded portfolio status"),"input rejected");
  assert.equal(metric(m,"Project-scoped test identities"),undefined);
  assert.match(m.explanation,/No project observations are available/);
});
