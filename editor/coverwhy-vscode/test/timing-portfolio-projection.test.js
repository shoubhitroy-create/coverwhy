"use strict";
// Saved actual local timing JSON from retained native pytest reports. The
// editor reads its existing observations only; no timing backend runs here.
const {test}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path");
const R=require("../src/report"),{renderPanel}=require("../src/panel");
const dir=process.env.CW_EDITOR_TIMING_RECEIPT_DIR;
const saved=name=>R.projectReport(fs.readFileSync(path.join(dir,name+".json")),null,true);
const metric=(m,label)=>m.metrics.find(row=>row[0]===label)?.[1];

test("saved native timing portfolio shows separate project candidate counts and matched sample evidence",{skip:!dir},()=>{
  const m=saved("native-timing");
  assert.equal(m.title,"Saved project-scoped timing portfolio");
  assert.equal(metric(m,"Recorded timing portfolio status"),"observations");
  assert.equal(metric(m,"Matched unambiguous observed identities"),4);
  assert.equal(metric(m,"Earlier-only unambiguous observed identities"),0);
  assert.equal(metric(m,"Later-only unambiguous observed identities"),0);
  assert.equal(metric(m,"Eligible matched timing identities"),4);
  assert.equal(metric(m,"Slower candidates"),1);
  assert.equal(metric(m,"Faster candidates"),1);
  assert.equal(metric(m,"No separated shift identities"),2);
  assert.equal(metric(m,"Inconclusive timing evidence gaps"),0);
  assert.equal(metric(m,"Independent executions verified"),"No");
  assert.equal(metric(m,"Cross-project timing comparability verified"),"No");
  assert.equal(metric(m,"Project #1 status"),"observed window comparison");
  assert.equal(metric(m,"Project #1 timing dispositions"),"1 slower, 0 faster, 1 no separated shift, 0 inconclusive, 0 insufficient samples");
  assert.equal(metric(m,"Project #2 timing dispositions"),"0 slower, 1 faster, 1 no separated shift, 0 inconclusive, 0 insufficient samples");
  assert.equal(metric(m,"Project #1 slower candidate example"),"3 → 3 positive passing samples; recorded p50 delta 0.22 s");
  assert.equal(metric(m,"Project #2 faster candidate example"),"3 → 3 positive passing samples; recorded p50 delta -0.22 s");
  assert.match(R.summaryText(m),/no pooled cross-project percentile/);
  assert.match(R.summaryText(m),/not evidence of timing equivalence/);
  assert.match(renderPanel(m),/Earlier-only unambiguous observed identities/);
  assert.doesNotMatch(R.summaryText(m),/test_workload|test_timing|\*\*Combined p50/);
});
test("rejected saved timing portfolio does not display fabricated timing samples",()=>{
  const m=R.projectReport(Buffer.from(JSON.stringify({schema:"coverwhy-local-test-portfolio-timing-v1",
    advisory_only:true,status:"input_rejected",projects:[]})),null,true);
  assert.equal(metric(m,"Recorded timing portfolio status"),"input rejected");
  assert.equal(metric(m,"Eligible matched timing identities"),undefined);
  assert.match(m.explanation,/No timing observations are available/);
});
test("actual missing-window receipt blocks only that project and preserves the separate candidate",{skip:!dir},()=>{
  const m=saved("native-missing");
  assert.equal(metric(m,"Recorded timing portfolio status"),"evidence incomplete");
  assert.equal(metric(m,"Matched unambiguous observed identities"),4);
  assert.equal(metric(m,"Eligible matched timing identities"),2);
  assert.equal(metric(m,"Matched identities not compared due to project blockers"),2);
  assert.equal(metric(m,"Project #1 status"),"window comparison blocked");
  assert.equal(metric(m,"Project #1 comparison blockers"),"partial or unavailable report slots");
  assert.match(metric(m,"Project #1 later report slots"),/1 unavailable/);
  assert.equal(metric(m,"Project #1 slower candidate example"),undefined);
  assert.equal(metric(m,"Project #2 status"),"observed window comparison");
  assert.equal(metric(m,"Project #2 faster candidate example"),"3 → 3 positive passing samples; recorded p50 delta -0.22 s");
  assert.equal(metric(m,"Faster candidates"),1);
  assert.equal(metric(m,"Slower candidates"),0);
});
test("controlled one-sided timing projection does not label identities added or deleted",{skip:!dir},()=>{
  // Synthetic normal output shape only: change one-sided counts while the
  // actual retained matched timing observations and sample rows stay intact.
  const d=JSON.parse(fs.readFileSync(path.join(dir,"native-timing.json"),"utf8"));
  const p=d.projects[0], s=p.summary;
  s.before_only_unambiguous_observed_identities=1;
  s.after_only_unambiguous_observed_identities=2;
  p.before.unambiguous_observed_identities+=1;
  p.after.unambiguous_observed_identities+=2;
  p.status="observed_comparison_with_exclusions";
  d.status="observations_with_exclusions";
  d.totals.project_scoped_identity_counts.before_only_unambiguous_observed_identities=1;
  d.totals.project_scoped_identity_counts.after_only_unambiguous_observed_identities=2;
  d.totals.project_status_counts.observed_window_comparison=1;
  d.totals.project_status_counts.observed_comparison_with_exclusions=1;
  const m=R.projectReport(Buffer.from(JSON.stringify(d)),null,true);
  assert.equal(metric(m,"Recorded timing portfolio status"),"observations with exclusions");
  assert.equal(metric(m,"Earlier-only unambiguous observed identities"),1);
  assert.equal(metric(m,"Later-only unambiguous observed identities"),2);
  assert.equal(metric(m,"Project #1 matched and one-sided identities"),"2 matched, 1 earlier-only, 2 later-only");
  assert.match(R.summaryText(m),/One-sided observations are not proven additions or deletions/);
});
