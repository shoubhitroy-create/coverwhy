"use strict";
const {test}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path");
const R=require("../src/report");
const dir=process.env.CW_EDITOR_MARKDOWN_NATIVE_DIR;
const saved=name=>R.projectReport(fs.readFileSync(path.join(dir,name+".json")),null,true);

test("Markdown handoff groups retained native v4 evidence without dropping projected rows",{skip:!dir},()=>{
  const m=saved("native-v4"),md=R.summaryMarkdown(m);
  assert.match(md,/^# Saved combined local portfolio review/m);
  assert.match(md,/^## Recorded evidence$/m);
  assert.match(md,/^## Coverage endpoints$/m);
  assert.match(md,/^## JUnit windows$/m);
  assert.match(md,/^## Per-project evidence$/m);
  assert.match(md,/\*\*Confirmed flaky tests:\*\* Not established/);
  assert.match(md,/\*\*Repeated outcome change candidates:\*\* 1/);
  assert.match(md,/\*\*Project #1 head endpoint JUnit records:\*\* observed; 2 records/);
  assert.match(md,/\*\*Coverage endpoint \/ JUnit window alignment:\*\* Not established/);
  assert.match(md,/origin not verified/);
  assert.match(md,/not confirmed flaky/);
  assert.match(md,/^## What to check next$/m);
  assert.match(md,/^## Review before sharing$/m);
  assert.equal(md.split("\n").filter(line=>line.startsWith("- **")).length,m.metrics.length);
  assert.equal(md.split("\n").filter(line=>line.startsWith("- ")&&!line.startsWith("- **")).length,m.limits.length);
  assert.doesNotMatch(md,/evidence-head|test_shop|\*\*Combined score:\*\*/);
});
test("Markdown handoff preserves withheld endpoint evidence and weighted native counts",{skip:!dir},()=>{
  const m=saved("native-both"),md=R.summaryMarkdown(m);
  assert.match(md,/8\/13 \(61\.538462%\) → 8\/11 \(72\.727273%\)/);
  assert.match(md,/\*\*Endpoint test records:\*\* Unavailable \(whole cohort withheld\)/);
  assert.match(md,/\*\*Recorded adverse \/ known identity slots:\*\* 4\/20/);
  assert.match(md,/\*\*Recorded combined review status:\*\* evidence incomplete/);
  assert.match(md,/no cross-project timing percentile/);
  assert.doesNotMatch(md,/postage|pytest|\*\*Combined coverage percentage:\*\*/);
});
test("Markdown handoff formats ordinary coverage observations and retains every limit",()=>{
  const m=R.projectReport(fs.readFileSync(path.join(__dirname,"../examples/coverage-result.json")),null,true);
  const md=R.summaryMarkdown(m);
  assert.match(md,/^# Coverage comparison$/m);
  assert.match(md,/\*\*Covered units:\*\* 8 → 8/);
  assert.match(md,/\*\*Measured units:\*\* 20 → 10/);
  assert.match(md,/No increase in covered units/);
  assert.equal(md.split("\n").filter(line=>line.startsWith("- **")).length,m.metrics.length);
  assert.equal(md.split("\n").filter(line=>line.startsWith("- ")&&!line.startsWith("- **")).length,m.limits.length);
});
