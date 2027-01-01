"use strict";
// Replays saved composed report JSON from normal actual source CLI fixture
// runs. This is import and rendered text verification, not a VS Code GUI.
const {test}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path");
const R=require("../src/report"),{renderPanel}=require("../src/panel");
const dir=process.env.CW_EDITOR_COMPOSED_PORTFOLIO_DIR;
const saved=name=>R.projectReport(fs.readFileSync(path.join(dir,name+".json")),null,true);
const metric=(m,label)=>m.metrics.find(row=>row[0]===label)?.[1];

test("saved combined portfolio retains shared declared labels without claiming aligned run evidence",{skip:!dir},()=>{
  const m=saved("complete");
  assert.equal(m.title,"Saved combined local portfolio review");
  assert.equal(metric(m,"Recorded combined review status"),"observations");
  assert.equal(metric(m,"Shared caller-declared project labels"),2);
  assert.equal(metric(m,"Repository identity verified"),"No");
  assert.equal(metric(m,"Scope equivalence verified"),"No");
  assert.equal(metric(m,"Coverage endpoint / JUnit window alignment"),"Not established");
  assert.equal(metric(m,"Coverage endpoints: Lines weighted coverage"),"2/4 (50.000000%) → 4/4 (100.000000%)");
  assert.equal(metric(m,"Coverage endpoints: Endpoint test records"),"4 → 4");
  assert.equal(metric(m,"JUnit windows: Project-scoped test identities"),2);
  assert.equal(metric(m,"JUnit windows: Recorded adverse / known identity slots"),"0/6");
  assert.equal(metric(m,"Project #1 coverage / endpoint JUnit evidence"),"coverage: observed delta; endpoint JUnit: observed delta");
  assert.equal(metric(m,"Project #1 JUnit window"),"observations; 3 report slots; endpoint alignment not established");
  const text=R.summaryText(m);
  assert.match(text,/not joined by branch, commit, time range, scope or test population/);
  assert.match(text,/No combined score/);
  assert.match(text,/origin not verified/);
  assert.match(renderPanel(m),/Coverage endpoint \/ JUnit window alignment/);
});
test("saved combined portfolio leaves respective gaps unavailable instead of substituting separate evidence",{skip:!dir},()=>{
  const coverage=saved("coverage-gap"),window=saved("window-gap"),endpoint=saved("endpoint-junit-gap");
  for(const m of [coverage,window,endpoint]) assert.equal(metric(m,"Recorded combined review status"),"evidence incomplete");
  assert.equal(metric(coverage,"Coverage endpoints: Lines weighted coverage"),"Unavailable (whole cohort withheld)");
  assert.equal(metric(coverage,"JUnit windows: Recorded portfolio status"),"observations");
  assert.match(R.summaryText(coverage),/Recover selected coverage endpoint evidence/);
  assert.equal(metric(window,"Coverage endpoints: Lines weighted coverage"),"2/4 (50.000000%) → 4/4 (100.000000%)");
  assert.equal(metric(window,"JUnit windows: Recorded portfolio status"),"evidence incomplete");
  assert.equal(metric(window,"JUnit windows: Unprovided report slots (subset of unavailable)"),1);
  assert.match(R.summaryText(window),/Review each incomplete JUnit window/);
  assert.equal(metric(endpoint,"Coverage endpoints: Endpoint test records"),"Unavailable (whole cohort withheld)");
  assert.equal(metric(endpoint,"JUnit windows: Recorded adverse / known identity slots"),"0/6");
  assert.match(R.summaryText(endpoint),/not substitutes/);
});
test("actual composed retained Go coverage and pytest/Node window receipts remain distinct in editor",{skip:!dir},()=>{
  const m=saved("native-both");
  assert.equal(metric(m,"Recorded combined review status"),"evidence incomplete");
  assert.equal(metric(m,"Coverage endpoints: Go statements weighted coverage"),"8/13 (61.538462%) → 8/11 (72.727273%)");
  assert.equal(metric(m,"Coverage endpoints: Go statements covered / measured change"),"0 covered, -2 measured; denominator shrank");
  assert.equal(metric(m,"Coverage endpoints: Endpoint test records"),"Unavailable (whole cohort withheld)");
  assert.equal(metric(m,"JUnit windows: Project-scoped test identities"),14);
  assert.equal(metric(m,"JUnit windows: Recorded adverse / known identity slots"),"4/20");
  assert.equal(metric(m,"JUnit windows: Missing identity slots"),6);
  assert.doesNotMatch(R.summaryText(m),/postage|pytest/);
  assert.match(R.summaryText(m),/no cross-project timing percentile/);
});
test("saved combined portfolio label mismatch explains rejection without fake metrics",{skip:!dir},()=>{
  const m=saved("label-mismatch");
  assert.equal(metric(m,"Recorded combined review status"),"input rejected");
  assert.equal(metric(m,"Shared caller-declared project labels"),undefined);
  assert.match(m.explanation,/different declared project-label sets/);
  assert.match(R.summaryText(m),/same distinct project labels/);
});
