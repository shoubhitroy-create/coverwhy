"use strict";
// Replays retained genuine Playwright producer XML through real source/installed
// CoverWhy commands and imports the saved outputs. VS Code GUI is not involved.
const {test}=require("node:test");
const assert=require("node:assert/strict");
const {spawnSync}=require("node:child_process");
const path=require("node:path");
const R=require("../src/report");
const {renderPanel}=require("../src/panel");
const root=path.resolve(__dirname,"../../..");
const fixtures=path.join(root,"tests","fixtures","junit");
const files=["playwright-projects.base.junit","playwright-projects.head.junit"].map(name=>path.join(fixtures,name));
function checkNativePlaywrightEvidence(executable,prefix){
  for(const qualified of [false,true]){
    const args=[...prefix,...files,...(qualified?["--suite-hostname-is-project"]:[]),
      "--comparable","--fail-on-regression","--json"];
    const result=spawnSync(executable,args,{cwd:root,timeout:15_000});
    assert.ifError(result.error);
    assert.equal(result.status,qualified?1:2,result.stderr.toString());
    const raw=JSON.parse(result.stdout);
    assert.equal(raw.scope.suite_hostname_is_project,qualified?true:undefined);
    const model=R.projectReport(result.stdout,null,true);
    const metric=label=>model.metrics.find(row=>row[0]===label)?.[1];
    assert.equal(model.title,"JUnit test-outcome comparison");
    assert.equal(metric("Recorded tests"),"12 → 10");
    assert.equal(metric("Test identity mode"),qualified?
      "Suite hostnames as project labels (recorded opt-in)":"No suite-hostname project opt-in recorded");
    assert.equal(metric("Matched identities"),qualified?8:0);
    assert.equal(metric("Ambiguous identities"),qualified?0:7);
    assert.equal(metric("Reported regressions"),qualified?2:0);
    assert.equal(metric("Reported recoveries"),qualified?2:0);
    assert.equal(metric("Newly skipped"),qualified?2:0);
    assert.equal(metric("Baseline-only identities"),qualified?4:0);
    assert.equal(metric("Candidate-only identities"),qualified?2:0);
    const text=R.summaryText(model);
    assert.match(text,/origin not verified/);
    assert.match(text,/Comparable completion asserted by report author: Yes, not independently verified/);
    assert.match(text,qualified?/caller assertion, not verified/:/--suite-hostname-is-project/);
    assert.match(text,/stable project label/);
    const html=renderPanel(model);
    assert.match(html,/Test identity mode/);
    assert.match(html,/Matched identities/);
    assert.match(html,/What to check next/);
    assert.match(html,qualified?/caller assertion, not verified/:/--suite-hostname-is-project/);
    // Existing private projection remains intact: producer names aren't needed
    // to explain why matching counts changed.
    assert.doesNotMatch(text,/shop\.spec\.js|shop › breaks/);
    assert.doesNotMatch(html,/shop\.spec\.js|shop › breaks/);
  }
}
test("retained native Playwright project identity reports preserve assumptions from actual source CLI",{
  skip:!process.env.COVERWHY_TEST_PYTHON
},()=>checkNativePlaywrightEvidence(process.env.COVERWHY_TEST_PYTHON,[path.join(root,"testhealth.py")]));
test("retained native Playwright project identity reports preserve assumptions from actual installed CLI",{
  skip:!process.env.CW_EDITOR_PROJECT_IDENTITY_TEST_CLI
},()=>checkNativePlaywrightEvidence(process.env.CW_EDITOR_PROJECT_IDENTITY_TEST_CLI,[]));
