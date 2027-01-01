"use strict";
const {test}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path");
const R=require("../src/report"),{renderPanel}=require("../src/panel");
const dir=process.env.CW_EDITOR_GCOV_RECEIPT_DIR;
const saved=name=>R.projectReport(fs.readFileSync(path.join(dir,name+".json")),null,true);
const metric=(m,label)=>m.metrics.find(row=>row[0]===label)?.[1];
test("retained GCC13 v1 advisory report projects line instances and taken arc records separately",{skip:!dir},()=>{
  const m=saved("gcov-v1");
  assert.equal(metric(m,"Baseline reported source line instances"),"4/9");
  assert.equal(metric(m,"Candidate reported source line instances"),"11/13");
  assert.equal(metric(m,"Baseline reported taken arc records"),"3/6");
  assert.equal(metric(m,"Candidate reported taken arc records"),"5/8");
  assert.equal(metric(m,"Native branch identity evidence"),"Unavailable");
  assert.equal(metric(m,"Function-entry evidence"),"Unavailable");
  assert.equal(metric(m,"Strict policy gate supported"),"No");
  assert.match(R.summaryMarkdown(m),/not distinct physical line counts/);
  assert.doesNotMatch(R.summaryText(m),/\/work\/repo|stock\.c/);
  assert.match(renderPanel(m),/GCOV JSON v1/);
});
test("actual native GCC14 v2 history uses reported physical source lines, not advisory instances",{skip:!dir},()=>{
  const m=saved("gcov-history");
  assert.equal(metric(m,"Observation #1 coverage"),"observed; 0/4 reported physical source lines (GCOV JSON)");
  assert.equal(metric(m,"Observation #2 coverage"),"observed; 3/4 reported physical source lines (GCOV JSON)");
  assert.equal(metric(m,"Observation #2 coverage delta"),"Observed delta: 75.000000 pp; 3 covered, 0 measured");
  assert.equal(metric(m,"Observation #1 coverage delta"),"Withheld: no prior in window");
  assert.equal(metric(m,"Observation #2 JUnit records"),"Not collected");
  assert.match(R.summaryText(m),/not line-instance counts/);
  assert.match(R.summaryText(m),/No strict gate/);
  assert.doesNotMatch(R.summaryText(m),/native-c|calc|1111111111/);
});
test("actual native GCC14 v2 endpoint comparison retains explicit pair without continuous history",{skip:!dir},()=>{
  const m=saved("gcov-compare");
  assert.equal(metric(m,"Baseline observation coverage"),"observed; 0/4 reported physical source lines (GCOV JSON)");
  assert.equal(metric(m,"Candidate observation coverage"),"observed; 3/4 reported physical source lines (GCOV JSON)");
  assert.equal(metric(m,"Selected endpoint coverage delta"),"Observed delta: 75.000000 pp; 3 covered, 0 measured");
  assert.equal(metric(m,"Intervening records"),0);
  assert.match(R.summaryMarkdown(m),/not continuous history/);
});
