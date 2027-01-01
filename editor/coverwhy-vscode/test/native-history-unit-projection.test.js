"use strict";
const {test}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path");
const R=require("../src/report"),{renderPanel}=require("../src/panel");
const dir=process.env.CW_EDITOR_NATIVE_HISTORY_UNITS_DIR;
const saved=name=>R.projectReport(fs.readFileSync(path.join(dir,name+".json")),null,true);
const metric=(m,label)=>m.metrics.find(row=>row[0]===label)?.[1];
test("actual native GCOV portfolio endpoints preserve distinct physical-line cohort",{skip:!dir},()=>{
  const m=saved("portfolio-endpoints");
  assert.equal(metric(m,"Lines weighted coverage"),"1/2 (50.000000%) → 1/2 (50.000000%)");
  assert.equal(metric(m,"GCOV physical source lines weighted coverage"),"0/9 (0.000000%) → 8/9 (88.888889%)");
  assert.equal(metric(m,"GCOV physical source lines coverage change"),"88.888889 pp");
  assert.match(R.summaryMarkdown(m),/GCOV physical source lines/);
  assert.match(renderPanel(m),/GCOV physical source lines/);
});
test("actual native GCOV fixed cohort history withholds changed format without pooling generic lines",{skip:!dir},()=>{
  const m=saved("portfolio-trend");
  assert.equal(metric(m,"Checkpoint #1 GCOV physical source lines weighted coverage"),"0/9 (0.000000%)");
  assert.equal(metric(m,"Checkpoint #2 GCOV physical source lines weighted coverage"),"8/9 (88.888889%)");
  assert.equal(metric(m,"Checkpoint #2 GCOV physical source lines adjacent delta"),"88.888889 pp; 8 covered, 0 measured");
  assert.equal(metric(m,"Checkpoint #3 GCOV physical source lines weighted coverage"),"Unavailable (whole cohort withheld)");
  assert.equal(metric(m,"Checkpoint #3 GCOV physical source lines adjacent delta"),"Unavailable (adjacent checkpoint incomplete)");
  assert.equal(metric(m,"Checkpoint #3 Lines weighted coverage"),"1/2 (50.000000%)");
});
test("actual mixed native history retains GCOV and LCOV format mismatch",{skip:!dir},()=>{
  const m=saved("stock");
  assert.match(metric(m,"Observation #1 coverage"),/reported physical source lines \(GCOV JSON\)/);
  assert.match(metric(m,"Observation #3 coverage"),/lines \(LCOV\)/);
  assert.equal(metric(m,"Observation #3 coverage delta"),"Withheld: incompatible coverage format");
});
test("retained native grouped JaCoCo history keeps group-qualified line evidence and denominator change",{skip:!dir},()=>{
  const m=saved("jacoco-trend"),compare=saved("jacoco-compare");
  assert.equal(metric(m,"Observation #1 coverage"),"observed; 8/12 reported group-qualified source lines (JaCoCo)");
  assert.equal(metric(m,"Observation #2 coverage"),"observed; 10/12 reported group-qualified source lines (JaCoCo)");
  assert.equal(metric(m,"Observation #3 coverage"),"observed; 10/13 reported group-qualified source lines (JaCoCo)");
  assert.equal(metric(m,"Observation #3 coverage delta"),"Observed delta: -6.410256 pp; 0 covered, 1 measured");
  assert.equal(metric(compare,"Selected endpoint coverage delta"),"Observed delta: 10.256410 pp; 2 covered, 1 measured");
  assert.equal(metric(compare,"Baseline observation coverage"),"observed; 8/12 reported group-qualified source lines (JaCoCo)");
  assert.equal(metric(compare,"Candidate observation coverage"),"observed; 10/13 reported group-qualified source lines (JaCoCo)");
  assert.match(R.summaryMarkdown(m),/group-qualified source-line members/);
  assert.doesNotMatch(R.summaryText(m),/jacoco-grouped:|java-main|Billing Core/);
  assert.match(renderPanel(m),/reported group-qualified source lines \(JaCoCo\)/);
});
test("actual distinct native grouped JaCoCo project cohort preserves weighted group-qualified lines",{skip:!dir},()=>{
  const m=saved("grouped-portfolio-endpoints");
  assert.equal(metric(m,"Lines weighted coverage"),"1/2 (50.000000%) → 1/2 (50.000000%)");
  assert.equal(metric(m,"JaCoCo group-qualified source lines weighted coverage"),"17/25 (68.000000%) → 21/25 (84.000000%)");
  assert.equal(metric(m,"JaCoCo group-qualified source lines coverage change"),"16.000000 pp");
  assert.match(R.summaryMarkdown(m),/JaCoCo group-qualified source lines/);
});
test("actual grouped JaCoCo fixed cohort checkpoints withhold absent member and changed scope",{skip:!dir},()=>{
  const m=saved("grouped-portfolio-trend");
  assert.equal(metric(m,"Checkpoint #1 JaCoCo group-qualified source lines weighted coverage"),"17/25 (68.000000%)");
  assert.equal(metric(m,"Checkpoint #2 JaCoCo group-qualified source lines weighted coverage"),"21/25 (84.000000%)");
  assert.equal(metric(m,"Checkpoint #2 JaCoCo group-qualified source lines adjacent delta"),"16.000000 pp; 4 covered, 0 measured");
  assert.equal(metric(m,"Checkpoint #3 JaCoCo group-qualified source lines weighted coverage"),"Unavailable (whole cohort withheld)");
  assert.equal(metric(m,"Checkpoint #4 JaCoCo group-qualified source lines weighted coverage"),"Unavailable (whole cohort withheld)");
  assert.equal(metric(m,"Checkpoint #3 Lines weighted coverage"),"1/2 (50.000000%)");
});
test("actual ungrouped JaCoCo history and grouped history preserve distinct native format labels",{skip:!dir},()=>{
  const m=saved("ungrouped-history"),compare=saved("ungrouped-compare"),grouped=saved("jacoco-trend");
  assert.equal(metric(m,"Observation #1 coverage"),"observed; 5/7 reported ungrouped source lines (JaCoCo)");
  assert.equal(metric(m,"Observation #2 coverage"),"observed; 9/11 reported ungrouped source lines (JaCoCo)");
  assert.equal(metric(m,"Observation #2 coverage delta"),"Observed delta: 10.389610 pp; 4 covered, 4 measured");
  assert.equal(metric(compare,"Selected endpoint coverage delta"),"Observed delta: 10.389610 pp; 4 covered, 4 measured");
  assert.equal(metric(grouped,"Observation #1 coverage"),"observed; 8/12 reported group-qualified source lines (JaCoCo)");
  assert.match(R.summaryText(m),/ungrouped JaCoCo history is a distinct native format/);
});
