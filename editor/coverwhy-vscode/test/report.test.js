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
test("JUnit editor projection marks unrecorded identity assumptions and retains recoveries",()=>{
  const counts=["passed","failure","error","skipped","unknown"];
  const outcomes=Object.fromEntries(counts.map(k=>[k,k==="passed"?1:0]));
  const changes=["ambiguous_identity","baseline_only","candidate_only","failure_kind_changed","newly_skipped",
    "persistent_failure","recovered","regression","resumed","unchanged","unknown_outcome"];
  const saved={schema_version:1,format:"junit-xml",baseline:{records:1,outcomes:{...outcomes,passed:0,failure:1}},
    candidate:{records:1,outcomes},change_counts:Object.fromEntries(changes.map(k=>[k,k==="recovered"?1:0])),
    scope:{comparable_asserted:false,gate_uncertainty:[]},changes:[]};
  const model=R.projectReport(buf(saved),null,true);
  const metric=label=>model.metrics.find(row=>row[0]===label)?.[1];
  assert.equal(metric("Test identity mode"),"No suite-hostname project opt-in recorded");
  assert.equal(metric("Matched identities"),"Not recorded");
  assert.equal(metric("Reported recoveries"),1);
  assert.match(R.summaryText(model),/Imported saved JSON/);
  assert.doesNotMatch(R.summaryText(model),/--suite-hostname-is-project/);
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

test("single coverage and single JUnit diagnosis project safely without leaking raw paths or errors",()=>{
  const singleCov={
    mode:"single",total:[8,20],pct:40.0,branch_data_ignored:true,
    files:[
      {file:"src/PRIVATE_CANARY.go",covered:8,total:10,pct:80.0},
      {file:"src/empty.go",covered:0,total:10,pct:0.0}
    ]
  };
  const m1=R.projectReport(buf(singleCov),"coverageSingle",false);
  assert.equal(m1.title,"Single coverage report");
  assert.equal(m1.metrics.find(x=>x[0]==="Covered units")[1],8);
  assert.equal(m1.metrics.find(x=>x[0]==="Files with zero covered units")[1],1);
  assert.equal(m1.locations.length,2);
  assert.doesNotMatch(R.summaryText(m1),/PRIVATE_CANARY/);
  assert.match(R.summaryText(m1),/line decorations are intentionally withheld/i);
  const singleJunit={
    schema:"coverwhy.tests.diagnose",schema_version:1,files:1,
    headline:"2 of 5 tests failed: PRIVATE_CANARY",
    counts:{tests:5,passed:3,failed:2,errors:0,skipped:0,unknown:0},
    clusters:[{count:2,signature:"PRIVATE_CANARY"}],
    completeness:{status:"consistent"}
  };
  const m2=R.projectReport(buf(singleJunit),"testsDiagnose",false);
  assert.equal(m2.title,"Single JUnit test diagnosis");
  assert.equal(m2.metrics.find(x=>x[0]==="Failure groups")[1],1);
  assert.doesNotMatch(R.summaryText(m2),/PRIVATE_CANARY/);
  assert.throws(()=>R.projectReport(buf({...singleJunit,counts:{tests:99,passed:3,failed:2,errors:0,skipped:0,unknown:0}}),"testsDiagnose"),invalid);
});

test("native adapter distinguishes Go statements, Python executable lines and LCOV lines",()=>{
  const observations = [
    [{mode:"single",total:[2,3],files:[{file:"app/pick.go",covered:2,total:3}]}, "statements (legacy Go convention)"],
    [{mode:"single",total:[3,4],format:"coverage-py",unit:"executable lines",files:[{file:"py/pick.py",covered:3,total:4}]}, "executable lines (coverage.py)"],
    [{mode:"single",total:[5,6],format:"lcov",unit:"lines",files:[{file:"js/pick.mjs",covered:5,total:6}]}, "lines (LCOV)"],
  ];
  for (const [report,unit] of observations) {
    const model=R.projectReport(buf(report),"coverageSingle",false);
    assert.equal(model.metrics.find(x=>x[0]==="Native measurement unit")[1],unit);
    assert.match(R.summaryText(model),new RegExp("Native measurement unit: "+unit.replace(/[()]/g,"\\$&")));
    assert.equal(model.locations[0].line,null);
  }
  const imported=R.projectReport(buf(observations[0][0]),"coverageSingle",true);
  assert.equal(imported.metrics.find(x=>x[0]==="Native measurement unit")[1],"Unknown (saved report omits unit and format)");
});
test("native adapter comparison labels recorded incomplete side and ignored branches",()=>{
  const model=R.projectReport(buf({...cov,format:"lcov",unit:"lines",incomplete:{head:["report scope needs review"]},branch_data_ignored:true}),"coverage",true);
  assert.match(model.explanation,/incomplete evidence/);
  assert.equal(model.metrics.find(x=>x[0]==="Native measurement unit")[1],"lines (LCOV)");
  assert.equal(model.metrics.find(x=>x[0]==="Incomplete report sides")[1],"candidate");
  assert.match(R.summaryText(model),/Branch data ignored: Yes/);
});
test("native adapter gate import separates failed and inconclusive and no configured gate",()=>{
  const saved = {schema_version:1,tool:"coverwhy-check",verdict:"pass",exit_code:0,
    gates_configured:1,checks:[{scope:"flag:go",kind:"project",rule:"min",status:"pass",threshold:"60",actual:"66.66"}],problems:[],
    scopes:{total:{covered:null,measured:null,unit:null,percent:null,status:"mixed_units"},
      "flag:go":{covered:2,measured:3,unit:"statements",percent:"66.66",status:"observed"},
      "flag:python":{covered:3,measured:4,unit:"lines",percent:"75.00",status:"observed",
        patch:{covered:1,uncovered:1,partial:0,unmeasured:1,measured:2,status:"observed"}}}};
  const pass=R.projectReport(buf(saved),null,true);
  assert.match(R.summaryText(pass),/Saved coverage policy verdict: pass/);
  assert.match(R.summaryText(pass),/2\/3 statements/);
  assert.match(R.summaryText(pass),/3\/4 lines/);
  assert.match(R.summaryText(pass),/1 covered, 1 uncovered, 0 partial, 1 unmeasured/);
  assert.match(pass.explanation,/not a native test-process result/);
  assert.deepEqual(pass.locations,[]);
  for (const status of ["fail","inconclusive"]) {
    const model=R.projectReport(buf({...saved,verdict:status,exit_code:1,checks:[{...saved.checks[0],status}]}),null,true);
    assert.equal(model.metrics.find(x=>x[0]===(status==="fail"?"Failed gates":"Inconclusive gates"))[1],1);
    assert.match(model.explanation,status==="fail"?/failed gate/:/inconclusive/);
  }
  const noGates=R.projectReport(buf({...saved,gates_configured:0,checks:[]}),null,true);
  assert.match(noGates.explanation,/no configured gates/);
});
test("native adapter selected-job scope distinguishes process exits and unknown line categories",()=>{
  const view={status:"observed",native_exits:{go:0,node:1,java:null},
    by_format:{go:{unit:"statements",covered:2,measured:3,status:"observed"},lcov:{unit:"lines",covered:5,measured:6,status:"observed"}},
    metrics:{go:{branches:null,functions:null},lcov:{branches:{covered:2,measured:3,status:"observed"},functions:{covered:1,measured:1,status:"observed"}}}};
  const saved={schema:"coverwhy-scope-evidence-preview-v1",project:view,flags:{local:view},components:{local:view},
    line_subset:{native:{covered:5,measured:6,status:"observed"},experimental:{hit:4,miss:1,partial:1,unknown:0,status:"observed"}}};
  const result=R.projectReport(buf(saved),null,true);
  assert.match(R.summaryText(result),/1 zero, 1 nonzero, 1 unavailable/);
  assert.match(R.summaryText(result),/Go native coverage: 2\/3 statements/);
  assert.match(R.summaryText(result),/LCOV native coverage: 5\/6 lines/);
  assert.match(R.summaryText(result),/4 hit, 1 miss, 1 partial, 0 unknown/);
  assert.match(result.explanation,/not a coverage gate failure/);
  assert.deepEqual(result.locations,[]);
  const noLine={...saved,line_subset:{native:{covered:0,measured:0,status:"not_applicable"},experimental:{hit:0,miss:0,partial:0,unknown:0,status:"not_applicable"}}};
  assert.match(R.summaryText(R.projectReport(buf(noLine),null,true)),/0\/0 lines; not_applicable/);
});
test("native adapter exact genuine producer and policy receipts", {skip:!process.env.CW_EDITOR_NATIVE_ADAPTER_FIXTURES},()=>{
  const fs=require("node:fs"),path=require("node:path");
  const read=name=>R.projectReport(fs.readFileSync(path.join(process.env.CW_EDITOR_NATIVE_ADAPTER_FIXTURES,name)),null,true);
  const metric=(m,label)=>m.metrics.find(row=>row[0]===label)[1];
  for (const [name,unit,covered,measured] of [
    ["native-go.json","Unknown (saved report omits unit and format)",2,3],
    ["native-python.json","executable lines (coverage.py)",3,4],
    ["native-lcov.json","lines (LCOV)",5,6]]) {
    const model=read(name);assert.equal(metric(model,"Native measurement unit"),unit);
    assert.equal(metric(model,"Covered units"),covered);assert.equal(metric(model,"Measured units"),measured);
  }
  const good=read("complete-strict-policy.stdout"), bad=read("failing-policy.json"),
    missing=read("missing-selected-report-strict-policy.stdout"), mixed=read("distinct-families-strict-policy.stdout"),
    scope=read("complete-scope-cli.stdout");
  assert.equal(metric(good,"Saved coverage policy verdict"),"pass");
  assert.equal(metric(bad,"Saved coverage policy verdict"),"fail");
  assert.equal(metric(bad,"Failed gates"),1);
  assert.match(R.summaryText(bad),/fail; minimum 73%, recorded 72.00%/);
  assert.equal(metric(missing,"Saved coverage policy verdict"),"inconclusive");
  assert.equal(metric(mixed,"Saved coverage policy verdict"),"inconclusive");
  assert.equal(metric(scope,"Project reported native process exits"),"4 zero, 1 nonzero, 0 unavailable");
  assert.equal(metric(scope,"Native line-only subset"),"18/25 lines; observed");
  assert.match(R.summaryText(scope),/6 hit, 7 miss, 2 partial, 10 unknown/);
  assert.equal(metric(scope,"Experimental line classification status"),"inconclusive");
  const goOnly=read("go-only-scope.json");
  assert.equal(metric(goOnly,"Native line-only subset"),"0/0 lines; not_applicable");
  assert.equal(metric(goOnly,"Experimental line classification status"),"not_applicable");
  assert.match(R.summaryText(scope),/Go native coverage: 2\/3 statements/);
  for (const m of [good,bad,missing,mixed,scope]) assert.deepEqual(m.locations,[]);
});
