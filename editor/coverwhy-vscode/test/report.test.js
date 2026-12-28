"use strict";
const {test}=require("node:test"), assert=require("node:assert/strict");
const R=require("../src/report"),B=require("../src/backend");
const buf=value=>Buffer.from(JSON.stringify(value));
const invalid=e=>e instanceof B.PreviewError && ["invalid_report","report_limit","unsupported_report"].includes(e.code);
const cov={
  before:[8,20],after:[8,10],scope_changed:true,delta_pp:40,
  files:[{file:"src/secret_CANARY.go",before:[0,10],after:[0,0],scope:"base-only"}],
  diagnosis:{headline:"<script>SECRET_CANARY</script>",facts:["private"]}
};
const pr={
  schema:"coverwhy-pr-health-v1",advisory_only:true,scope_attested_by_user:false,overall_status:"review_observations_present",
  rows:[
    {slot:1,family:"coverage",status:"review_observed",provenance:"unavailable",metrics:[{code:"<script>",label:"SECRET_CANARY",value:"SECRET_CANARY"}],review_reasons:["SECRET_CANARY"],change_reasons:[],uncertainty_reasons:["unknown"]},
    {slot:2,family:"SECRET_CANARY",status:"missing",provenance:"not_requested",metrics:[],review_reasons:[],change_reasons:[],uncertainty_reasons:["SECRET_CANARY"]}
  ],
  counts:{review_observed:1,needs_evidence:0,changes_observed:0,no_selected_change_observed:0,missing:1,invalid:0}
};
test("strict JSON rejects duplicate keys/deep malformed/oversized/infinite input",()=>{
  for(const raw of ['{"a":1,"a":2}','{"x":[1,]}','{"x":1e999}','{"x":01}','{"x":0} garbage','{"x":"\\uZZZZ"}',
    '{"x":'+ "[".repeat(50)+"0"+"]".repeat(50)+"}",'{"x":"'+ "x".repeat(65537)+'"}']){
    assert.throws(()=>R.decodeReport(Buffer.from(raw)),invalid);
  }
  assert.throws(()=>R.decodeReport(Buffer.alloc(B.REPORT_BYTES+1)),invalid);
  assert.throws(()=>R.decodeReport(Buffer.from([0xff,0xfe])),invalid);
  const obj=R.decodeReport(Buffer.from('{"__proto__":{"polluted":true},"constructor":"not invoked"}'));
  assert.equal(Object.getPrototypeOf(obj),null); assert.equal({}.polluted,undefined);
});
test("coverage scope counterexample, no false clean or raw text, safe location hint retained",()=>{
  const m=R.projectReport(buf(cov),"coverage");
  assert.match(m.explanation,/No increase in covered units/);
  assert.equal(m.locations[0].path,"src/secret_CANARY.go");
  assert.doesNotMatch(R.summaryText(m),/secret_CANARY|SECRET_CANARY|<script>/);
  assert.doesNotMatch(R.renderHtml(m),/secret_CANARY|SECRET_CANARY|<script>/);
  assert.match(R.renderHtml(m),/default-src 'none'/);
  assert.match(R.summaryText(m),/not a coverage gate/);
});
test("zero denominator explicitly unavailable; inconsistent counts invalid",()=>{
  assert.match(R.projectReport(buf({...cov,before:[0,0],files:[{file:"new.go",before:[0,0],after:[8,10],scope:"head-only"}]})).explanation,/unavailable/);
  assert.throws(()=>R.projectReport(buf({...cov,before:[2,1]})),invalid);
  assert.throws(()=>R.projectReport(buf({...cov,after:[1.5,10]})),invalid);
  assert.throws(()=>R.projectReport(Buffer.from(JSON.stringify(cov).replace("[8,20]","[8.00000000000000001,20]"))),invalid);
  assert.throws(()=>R.projectReport(buf(cov),"tests"),invalid);
  assert.throws(()=>R.projectReport(buf({arbitrary:"SECRET_CANARY"})),invalid);
});
test("unversioned native coverage output rejects explicit versions and impossible per-side sums",()=>{
  // Actual ordinary coverage.py 7.18 controlled comparison shape: only
  // one branch arm exercised in the candidate of a four-line function.
  const native={before:[4,4],after:[3,4],delta_pp:-25,scope_changed:false,
    format:"coverage-py",unit:"executable lines",excluded_before:0,excluded_after:0,
    files:[{file:"PRIVATE_BOUNDARY_CANARY.py",scope:"both",before:[4,4],after:[3,4],
      impact_pp:-25,excluded_before:0,excluded_after:0}]};
  const m=R.projectReport(buf(native),"coverage",true);
  assert.match(m.explanation,/decreased/);
  assert.doesNotMatch(R.summaryText(m),/PRIVATE_BOUNDARY_CANARY/);
  for(const marker of [{schema_version:2},{schema_version:1},{schema_version:null},{schema:"future-comparison-v2"}])
    assert.throws(()=>R.projectReport(buf({...native,...marker})),invalid);
  for(const [before,after] of [[[4,100],[3,100]],[[100,100],[99,100]]])
    assert.throws(()=>R.projectReport(buf({...native,files:[{...native.files[0],before,after}]})),invalid);
  assert.throws(()=>R.projectReport(buf({...native,files:[...native.files,{file:"extra.py",before:[1,1],after:[1,1]}]})),invalid);
  // These individually valid lexical counts overflow a JS number when
  // added; exact accumulated counts must not wrap/round to acceptance.
  assert.throws(()=>R.projectReport(buf({...native,before:[0,Number.MAX_SAFE_INTEGER],after:[0,Number.MAX_SAFE_INTEGER],
    files:[{file:"a.py",before:[0,Number.MAX_SAFE_INTEGER],after:[0,Number.MAX_SAFE_INTEGER]},
      {file:"b.py",before:[0,1],after:[0,1]}]})),invalid);
});
test("saved JUnit aggregate mismatch remains explicit even when scope uncertainty array is empty",()=>{
  const counts=["passed","failure","error","skipped","unknown"];
  const outcomes=Object.fromEntries(counts.map(k=>[k,k==="passed"?2:0]));
  const changes=["ambiguous_identity","baseline_only","candidate_only","failure_kind_changed","newly_skipped",
    "persistent_failure","recovered","regression","resumed","unchanged","unknown_outcome"];
  const clean={schema_version:1,format:"junit-xml",baseline:{records:2,outcomes},candidate:{records:2,outcomes},
    change_counts:Object.fromEntries(changes.map(k=>[k,k==="unchanged"?2:0])),
    scope:{comparable_asserted:true,gate_uncertainty:[]},changes:[]};
  const cleanModel=R.projectReport(buf(clean),"tests",true);
  assert.match(cleanModel.explanation,/No selected regression marker/);
  assert.doesNotMatch(R.summaryText(cleanModel),/inconsistent declared totals|totals disagree/);
  for(const [baseline,candidate] of [[1,1],[1,0],[0,1],[1,2]]) {
    const saved={...clean,baseline:{...clean.baseline,summary_mismatches:baseline},
      candidate:{...clean.candidate,summary_mismatches:candidate,unused_message:"PRIVATE_BOUNDARY_CANARY"}};
    for(const [expectedKind,imported] of [[null,true],["tests",false]]) {
      const model=R.projectReport(buf(saved),expectedKind,imported);
      assert.match(model.explanation,/test changes are uncertain/);
      assert.equal(model.metrics.find(x=>x[0]==="Suites with inconsistent declared totals")[1],baseline+" → "+candidate);
      assert.equal(model.metrics.find(x=>x[0]==="Recorded scope uncertainty items")[1],0);
      assert.equal(model.metrics.find(x=>x[0]==="Newly skipped")[1],0);
      assert.doesNotMatch(R.summaryText(model),/PRIVATE_BOUNDARY_CANARY/);
      assert.doesNotMatch(R.renderHtml(model),/PRIVATE_BOUNDARY_CANARY/);
    }
  }
  // Nullable, negative, fractional, exponent or overlarge counts are not
  // coerced into an apparently usable saved report.
  for(const value of [null,-1,1.5,"1",Number.MAX_SAFE_INTEGER+1])
    assert.throws(()=>R.projectReport(buf({...clean,candidate:{...clean.candidate,summary_mismatches:value}})),invalid);
  assert.throws(()=>R.projectReport(Buffer.from(JSON.stringify({...clean,candidate:{...clean.candidate,summary_mismatches:1}}).replace('"summary_mismatches":1','"summary_mismatches":1e0'))),invalid);
  const explicitZero=R.projectReport(buf({...clean,baseline:{...clean.baseline,summary_mismatches:0}}),"tests",true);
  assert.deepEqual(explicitZero,cleanModel);
});
test("only validated relative hints retained; HTML escaping is defense in depth",()=>{
  const m=R.projectReport(buf({...cov,files:["../../secret","https://evil.com/x","C:\\a","src/good.go"].map(file=>({file,before:[0,1],after:[0,0]}))}));
  assert.deepEqual(m.locations,[{path:"src/good.go",line:null,column:null}]);
  assert.equal(R.escapeHtml("<img src=x onerror='x'>&"),"&lt;img src=x onerror=&#39;x&#39;&gt;&amp;");
});
test("PR summary preserves separate uncertainty/missing evidence, cannot echo raw labels or claim approval",()=>{
  const m=R.projectReport(buf(pr),null,true);
  assert.equal(m.title,"Unified PR evidence review");
  assert.match(m.origin,/origin not verified/);
  assert.match(R.summaryText(m),/1 review, 0 change, 1 uncertainty item/);
  assert.match(R.summaryText(m),/Missing: 1/);
  assert.doesNotMatch(R.summaryText(m),/SECRET_CANARY|<script>/);
  assert.doesNotMatch(R.renderHtml(m),/SECRET_CANARY|<script>/);
  assert.match(m.explanation,/evidence gaps/);
  assert.throws(()=>R.projectReport(buf({...pr,counts:{...pr.counts,missing:0}})),invalid);
});

test("exact bundled real-producer saved evidence imports without backend",()=>{
  const fs=require("node:fs"),path=require("node:path");
  const samples=path.join(__dirname,"../examples");
  const c=R.projectReport(fs.readFileSync(path.join(samples,"coverage-result.json")),"coverage",true);
  const h=R.projectReport(fs.readFileSync(path.join(samples,"pr-health-result.json")),"prHealth",true);
  assert.match(c.explanation,/No increase/);
  assert.equal(h.metrics.find(x=>x[0]==="Review observations")[1],11);
  assert.equal(h.metrics.find(x=>x[0]==="Missing")[1],1);
  assert.ok(h.metrics.some(x=>x[0].includes(": Covered units")&&x[1]==="8 → 8"));
  assert.ok(h.metrics.some(x=>typeof x[1]==="string"&&x[1].includes("coverage scope comparability unverified")));
  assert.ok(Buffer.byteLength(R.summaryText(h))<12000);
});
