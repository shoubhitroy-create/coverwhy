"use strict";
// Retained actual source CLI checkpoint JSON; no backend or hosted checks
// are executed by the editor projection.
const {test}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path");
const R=require("../src/report"),{renderPanel}=require("../src/panel");
const dir=process.env.CW_EDITOR_TREND_RECEIPT_DIR;
const saved=name=>R.projectReport(fs.readFileSync(path.join(dir,name+".json")),null,true);
const metric=(m,label)=>m.metrics.find(row=>row[0]===label)?.[1];

test("saved native Go checkpoint trend shows complete endpoints without bridging missing middle",{skip:!dir},()=>{
  const m=saved("native-go");
  assert.equal(m.title,"Saved fixed-cohort portfolio checkpoints");
  assert.equal(metric(m,"Recorded trend status"),"evidence incomplete");
  assert.equal(metric(m,"Selected project members"),2);
  assert.equal(metric(m,"Selected checkpoints"),3);
  assert.equal(metric(m,"Checkpoint #1 Go statements weighted coverage"),"8/13 (61.538462%)");
  assert.equal(metric(m,"Checkpoint #2 Go statements weighted coverage"),"Unavailable (whole cohort withheld)");
  assert.equal(metric(m,"Checkpoint #2 Go statements cohort"),"1/2 observed; incomplete cohort");
  assert.equal(metric(m,"Checkpoint #2 Go statements unavailable members"),"1 not selected");
  assert.equal(metric(m,"Checkpoint #3 Go statements weighted coverage"),"10/11 (90.909091%)");
  assert.equal(metric(m,"Checkpoint #1 Go statements adjacent delta"),"No prior checkpoint");
  assert.equal(metric(m,"Checkpoint #2 Go statements adjacent delta"),"Unavailable (adjacent checkpoint incomplete)");
  assert.equal(metric(m,"Checkpoint #3 Go statements adjacent delta"),"Unavailable (adjacent checkpoint incomplete)");
  assert.equal(metric(m,"Checkpoint #1 Go statements observation window"),"2026-01-01T00:00:00Z → 2026-12-01T00:00:00Z");
  assert.equal(metric(m,"Checkpoint #2 Go statements observation window"),"Unavailable");
  assert.equal(metric(m,"Checkpoint #3 Endpoint JUnit records"),"Unavailable (whole cohort withheld)");
  assert.match(R.summaryText(m),/No interpolation, carried observation or gap-bridging delta/);
  assert.match(R.summaryText(m),/not synchronized CI or continuous history/);
  assert.match(renderPanel(m),/Checkpoint #3 Go statements weighted coverage/);
  const md=R.summaryMarkdown(m);
  assert.match(md,/^## Checkpoint #3$/m);
  assert.match(md,/\*\*Go statements adjacent delta:\*\* Unavailable \(adjacent checkpoint incomplete\)/);
  assert.equal(md.split("\n").filter(line=>line.startsWith("- **")).length,m.metrics.length);
  assert.doesNotMatch(R.summaryText(m),/postage/);
});
test("saved controlled mixed cohort keeps weighted units and endpoint JUnit deltas independent",{skip:!dir},()=>{
  const m=saved("mixed-gap");
  assert.equal(metric(m,"Selected checkpoints"),4);
  assert.equal(metric(m,"Checkpoint #1 Lines weighted coverage"),"3/10 (30.000000%)");
  assert.equal(metric(m,"Checkpoint #1 Go statements weighted coverage"),"6/10 (60.000000%)");
  assert.equal(metric(m,"Checkpoint #2 Lines weighted coverage"),"Unavailable (whole cohort withheld)");
  assert.equal(metric(m,"Checkpoint #2 Lines unavailable members"),"1 expected run not recorded");
  assert.equal(metric(m,"Checkpoint #2 Go statements adjacent delta"),"2.500000 pp; -1 covered, -2 measured");

  assert.equal(metric(m,"Checkpoint #3 Lines weighted coverage"),"6/10 (60.000000%)");
  assert.equal(metric(m,"Checkpoint #3 Lines adjacent delta"),"Unavailable (adjacent checkpoint incomplete)");
  assert.equal(metric(m,"Checkpoint #4 Lines adjacent delta"),"-10.000000 pp; -1 covered, 0 measured");
  assert.equal(metric(m,"Checkpoint #3 Endpoint JUnit adjacent delta"),"Unavailable (adjacent checkpoint incomplete)");
  assert.equal(metric(m,"Checkpoint #4 Endpoint JUnit adjacent delta"),"0 records, -1 passed, 1 failed, 0 errors, 0 skipped, 0 unknown");
  assert.match(R.summaryText(m),/Test-record counts are not unique tests or independent executions/);
});
test("saved controlled overlapping time ranges preserve totals but withhold adjacent delta",{skip:!dir},()=>{
  const m=saved("overlap");
  assert.equal(metric(m,"Checkpoint #2 Lines weighted coverage"),"6/10 (60.000000%)");
  assert.equal(metric(m,"Checkpoint #2 Lines observation window"),"2026-01-02T00:00:00Z → 2026-01-04T00:00:00Z");
  assert.equal(metric(m,"Checkpoint #2 Lines adjacent delta"),"Unavailable (overlapping endpoint windows)");
  assert.equal(metric(m,"Checkpoint #2 Endpoint JUnit adjacent delta"),"Unavailable (overlapping endpoint windows)");
  assert.equal(metric(m,"Checkpoint #2 Go statements adjacent delta"),"2.500000 pp; -1 covered, -2 measured");
  assert.match(R.summaryText(m),/strictly forward, disjoint time ranges/);
});
