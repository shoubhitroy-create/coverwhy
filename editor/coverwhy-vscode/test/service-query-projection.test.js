"use strict";
const {test}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path");
const R=require("../src/report"),{renderPanel}=require("../src/panel");
const dir=process.env.CW_EDITOR_SERVICE_QUERY_DIR;
const saved=name=>R.projectReport(fs.readFileSync(path.join(dir,name+".json")),null,true);
const metric=(m,label)=>m.metrics.find(row=>row[0]===label)?.[1];
test("actual local service run snapshots retain reported gate and distinct unavailable scope evidence",{skip:!dir},()=>{
  const pass=saved("run-1"),carry=saved("run-2"),skip=saved("run-3");
  assert.equal(metric(pass,"Run #1 recorded gate"),"passed");
  assert.equal(metric(pass,"Run #1 total coverage"),"observed; 4/4 lines");
  assert.equal(metric(pass,"Run #1 JUnit records"),"observed; 3 listed records (2 passed, 0 failed, 0 errors, 1 skipped, 0 unknown)");
  assert.equal(metric(carry,"Run #1 recorded gate"),"policy inconclusive");
  assert.equal(metric(carry,"Run #1 flag #1 coverage"),"carried; current counts unavailable (lines)");
  assert.equal(metric(carry,"Run #1 total coverage"),"incomplete; current counts unavailable (lines)");
  assert.equal(metric(skip,"Run #1 recorded gate"),"skipped");
  assert.equal(metric(skip,"Run #1 JUnit records"),"not collected; record counts unavailable");
  for (const m of [pass,carry,skip]) {
    assert.match(R.summaryMarkdown(m),/not a hosted result/);
    assert.doesNotMatch(R.summaryText(m),/example\/calc|flag:integration|run-1|run-2|run-3|1111111111/);
    assert.match(renderPanel(m),/Saved local service run/);
  }
});
test("actual service history page keeps missing, carried and observed counts and withheld deltas",{skip:!dir},()=>{
  const m=saved("history");
  assert.equal(metric(m,"Runs on saved page"),3);
  assert.equal(metric(m,"Run #1 coverage"),"missing; current counts unavailable; scope not recorded");
  assert.equal(metric(m,"Run #2 coverage"),"carried; current counts unavailable (lines)");
  assert.equal(metric(m,"Run #3 coverage"),"observed; 3/4 lines");
  assert.equal(metric(m,"Run #1 coverage delta"),"Withheld: current not observed");
  assert.equal(metric(m,"Run #2 coverage delta"),"Withheld: current not observed");
  assert.equal(metric(m,"Run #3 coverage delta"),"Withheld: no previous run in window");
  assert.equal(metric(m,"Next page indicated"),"No");
  assert.match(R.summaryText(m),/No gap-bridging/);
});
test("actual local service test series preserves native outcomes and missing record counts",{skip:!dir},()=>{
  const m=saved("tests");
  assert.equal(metric(m,"Run #1 native status"),"skipped");
  assert.equal(metric(m,"Run #1 JUnit records"),"missing; record counts unavailable");
  assert.equal(metric(m,"Run #2 native status"),"passed");
  assert.equal(metric(m,"Run #2 JUnit records"),"missing; record counts unavailable");
  assert.equal(metric(m,"Run #3 JUnit records"),"observed; 3 listed records (2 passed, 0 failed, 0 errors, 1 skipped, 0 unknown)");
  assert.match(R.summaryText(m),/not unique tests or independent executions/);
});
test("actual service absent run and paginated scope retain explicit availability and saved comparison",{skip:!dir},()=>{
  const absent=saved("absent"),page=saved("history-limited"),unit=saved("history-unit");
  assert.equal(metric(absent,"Runs on saved page"),0);
  assert.equal(metric(absent,"Run #1 recorded gate"),undefined);
  assert.match(absent.explanation,/No passing or zero-coverage result/);
  assert.equal(metric(page,"Runs on saved page"),1);
  assert.equal(metric(page,"Next page indicated"),"Yes (select next page locally)");
  assert.equal(metric(page,"Run #1 coverage delta"),"Withheld: current not observed");
  const cursor=JSON.parse(fs.readFileSync(path.join(dir,"history-limited.json"))).next_cursor;
  assert.ok(!R.summaryText(page).includes(cursor));
  assert.equal(metric(unit,"Run #2 coverage delta"),"Compared: 0 covered, 0 measured; 0.00 pp; unchanged");
  assert.equal(metric(unit,"Run #3 coverage delta"),"Withheld: no previous run in window");
});
