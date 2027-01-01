"use strict";
const {test}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path");
const R=require("../src/report"),{renderPanel}=require("../src/panel");
const dir=process.env.CW_EDITOR_PARTIAL_REVIEW_DIR;
const saved=name=>R.projectReport(fs.readFileSync(path.join(dir,name+".json")),null,true);
const metric=(m,label)=>m.metrics.find(row=>row[0]===label)?.[1];
test("native partial portfolio records observed parent rows without inferring missing subtests",{skip:!dir},()=>{
  const m=saved("native-partial");
  assert.equal(metric(m,"Partial-record review status"),"inconclusive");
  assert.equal(metric(m,"Partial-review eligible aggregate samples contributed"),0);
  assert.equal(metric(m,"Project #1 partial slot 1 observed records"),"3 listed records (3 passed, 0 failed, 0 errors, 0 skipped, 0 unknown); testsuite declared 9 / recorded 3");
  assert.equal(metric(m,"Project #1 partial slot 2 observed records"),"3 listed records (1 passed, 2 failed, 0 errors, 0 skipped, 0 unknown); testsuite declared 9 / recorded 3");
  assert.match(metric(m,"Project #1 adjacent partial review 1–2"),/2 regression, 1 unchanged/);
  assert.equal(metric(m,"Recorded adverse / known identity slots"),"5/18");
  assert.match(R.summaryText(m),/not individual subtest comparisons/);
  assert.doesNotMatch(R.summaryText(m),/test_parameter_cases|fresh-pytest-subtests/);
  assert.match(renderPanel(m),/Partial-record review status/);
  assert.match(R.summaryMarkdown(m),/Partial-review eligible aggregate samples contributed/);
});
test("native combined standalone outcome and partial review retain separate observations",{skip:!dir},()=>{
  const m=saved("native-both");
  assert.equal(metric(m,"Confirmed flaky tests"),"Not established");
  assert.equal(metric(m,"Partial-record review status"),"inconclusive");
  assert.equal(metric(m,"Partial-review eligible aggregate samples contributed"),0);
  assert.match(metric(m,"Project #1 adjacent partial review 1–2"),/2 regression/);
  assert.equal(metric(m,"Recorded adverse / known identity slots"),"5/18");
});
test("actual combined v5 partial-only and all-options preserve partial observations apart from endpoint evidence",{skip:!dir},()=>{
  const partial=saved("native-v5-partial"),all=saved("native-v5-all");
  for (const m of [partial,all]) {
    assert.equal(metric(m,"Coverage endpoint / JUnit window alignment"),"Not established");
    assert.equal(metric(m,"JUnit windows: Partial-record review status"),"inconclusive");
    assert.equal(metric(m,"JUnit windows: Partial-review eligible aggregate samples contributed"),0);
    assert.match(metric(m,"JUnit windows: Project #1 adjacent partial review 1–2"),/2 regression/);
    assert.match(metric(m,"JUnit windows: Project #1 partial slot 1 observed records"),/declared 9 \/ recorded 3/);
    assert.match(R.summaryMarkdown(m),/not individual subtest comparisons/);
  }
  assert.equal(metric(partial,"Project #1 head endpoint JUnit records"),undefined);
  assert.ok(metric(all,"Project #1 head endpoint JUnit records"));
  assert.equal(metric(partial,"JUnit windows: Confirmed flaky tests"),undefined);
  assert.equal(metric(all,"JUnit windows: Confirmed flaky tests"),"Not established");
});
