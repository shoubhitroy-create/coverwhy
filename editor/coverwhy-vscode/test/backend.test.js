"use strict";
const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const os = require("node:os");
const path = require("node:path");
const B = require("../src/backend");
const R = require("../src/report");
const ROOT = path.resolve(__dirname,"../../..");

async function temporary(t) {
  const root = await fs.realpath(await fs.mkdtemp(path.join(os.tmpdir(),"coverwhy-editor-")));
  t.after(()=>fs.rm(root,{recursive:true,force:true}));
  return root;
}
const isError = code=>err=>err instanceof B.PreviewError && err.code===code;
test("fixed argument allowlist ignores shell metacharacter semantics and no arbitrary modules",()=>{
  const a=path.join(ROOT,"name with spaces; $(ignored) α.json"),b=path.join(ROOT,"--pretend-flag.json");
  const call=B.fixedArguments("coverage",[a,b]);
  assert.deepEqual(call,{module:"coverwhy",cliTool:"coverwhy",args:[a,b,"--explain","--json"]});
  assert.deepEqual(B.fixedArguments("coverageSingle",[a]),{module:"coverwhy",cliTool:"coverwhy",args:[a,"--json"]});
  assert.deepEqual(B.fixedArguments("testsDiagnose",[a]),{module:"testhealth",cliTool:"coverwhy-tests",args:["diagnose",a,"--json"]});
  assert.throws(()=>B.fixedArguments("__proto__",[a]),isError("unsupported_workflow"));
  assert.throws(()=>B.fixedArguments("coverage",["--exec",b]),isError("unsafe_path"));
  assert.throws(()=>B.fixedArguments("coverage",[a]),isError("unsupported_workflow"));
});
test("Windows lexical safety preserves Unicode/spaces but refuses remote/device/ADS aliases",()=>{
  const safe="C:\\Users\\Developer\\资料\\my report.json";
  assert.equal(B.localAbsolute(safe,"win32"),safe);
  for(const v of ["C:relative","\\\\server\\share\\file","\\\\?\\C:\\file","\\\\.\\nul",
    "C:\\foo\\..\\file","C:\\foo\\NUL.txt","C:\\foo\\file:stream","C:\\foo\\name. ",
    "https://x/y","file:///tmp/x","C:\\foo\\bad\u202e.txt"]) {
    assert.throws(()=>B.localAbsolute(v,"win32"),isError("unsafe_path"),v);
  }
  assert.deepEqual(B.relativeLocation("src\\资料\\example.ts"),["src","资料","example.ts"]);
  for(const v of [".env",".git/config","src/secret.pem","folder/credentials.json","../secret","src/../secret","/absolute","C:\\foo","https://example.com/x","//remote/file","a//b","NUL.txt","a/b:stream","a/ .","a/\u202e.txt"]) {
    assert.throws(()=>B.relativeLocation(v),isError("unsafe_location"),v);
  }
  assert.equal(B.within("C:\\repo","C:\\repo-x\\a",path.win32),false);
  assert.equal(B.within("C:\\repo","C:\\repo\\sub\\资料.ts",path.win32),true);
});
test("process arguments are literal and inherited environment is minimized",async()=>{
  process.env.COVERWHY_PRIVATE_TEST_CANARY="SHOULD_NOT_LEAK";
  try {
    const out=await B.runProcess(process.execPath,["-e",
      "process.stdout.write(JSON.stringify({arg:process.argv[1],private:process.env.COVERWHY_PRIVATE_TEST_CANARY||null,path:process.env.PATH||null}))",
      "x; $(ignored) Ω"],{cwd:ROOT});
    assert.deepEqual(JSON.parse(out),{arg:"x; $(ignored) Ω",private:null,path:null});
    assert.deepEqual(B.processEnv("win32",{SystemRoot:"C:\\Windows",WINDIR:"C:\\Windows",PATH:"private",TOKEN:"private"}),
      {LANG:"C.UTF-8",LC_ALL:"C.UTF-8",SystemRoot:"C:\\Windows",WINDIR:"C:\\Windows",PATH:""});
    assert.deepEqual(B.processEnv("linux",{PATH:"private",TOKEN:"private"}),
      {LANG:"C.UTF-8",LC_ALL:"C.UTF-8"});
    await assert.rejects(B.runProcess("node",["-v"],{cwd:ROOT}),isError("backend_unavailable"));
  } finally { delete process.env.COVERWHY_PRIVATE_TEST_CANARY; }
});
test("absolute executable resolution works with empty PATH including paths with spaces",async t=>{
  const temp=await temporary(t);
  const spacedDir=path.join(temp,"dir with spaces Ω");
  await fs.mkdir(spacedDir,{recursive:true});
  const ext=path.extname(process.execPath);
  const copiedExe=path.join(spacedDir,"node copy"+ext);
  await fs.copyFile(process.execPath,copiedExe);
  const out=await B.runProcess(copiedExe,["-e","process.stdout.write(JSON.stringify({ok:true,path:process.env.PATH||null}))"],{cwd:spacedDir});
  assert.deepEqual(JSON.parse(out),{ok:true,path:null});
});
test("semver parsing and CLI version comparison",()=>{
  assert.equal(B.parseVersionString("coverwhy 0.8.0\n"),"0.8.0");
  assert.equal(B.parseVersionString("python.exe C:\\venv\\Scripts\\coverwhy\r\n0.8.0\r\n"),"0.8.0");
  assert.equal(B.parseVersionString("garbage"),null);
  assert.ok(B.compareSemver("0.8.0","0.7.2")>0);
  assert.equal(B.compareSemver("0.8.0","0.8.0"),0);
  assert.ok(B.compareSemver("0.7.2","0.8.0")<0);
});
test("process timeout kills child and never returns partial output",async()=>{
  await assert.rejects(B.runProcess(process.execPath,["-e","process.stdout.write('private');setInterval(()=>{},1000)"],
    {cwd:ROOT,timeoutMs:100}),isError("timeout"));
});
test("cancellation before or during process yields no partial report",async()=>{
  const already=new AbortController();already.abort();
  await assert.rejects(B.runProcess(process.execPath,["-e",""],{cwd:ROOT,signal:already.signal}),isError("cancelled"));
  const c=new AbortController();
  const running=B.runProcess(process.execPath,["-e","process.stdout.write('partial');setInterval(()=>{},1000)"],{cwd:ROOT,signal:c.signal});
  setTimeout(()=>c.abort(),100);
  await assert.rejects(running,isError("cancelled"));
});
test("stdout/stderr bounds and nonzero/missing process are safe generic errors",async()=>{
  await assert.rejects(B.runProcess(process.execPath,["-e","process.stdout.write('x'.repeat(10000));"],{cwd:ROOT,stdoutLimit:100}),isError("output_limit"));
  await assert.rejects(B.runProcess(process.execPath,["-e","process.stderr.write('x'.repeat(10000));"],{cwd:ROOT,stderrLimit:100}),isError("output_limit"));
  await assert.rejects(B.runProcess(process.execPath,["-e","console.error('SECRET_CANARY');process.exit(2)"],{cwd:ROOT}),isError("backend_failed"));
  await assert.rejects(B.runProcess(path.join(ROOT,"does-not-exist"),[],{cwd:ROOT}),isError("backend_unavailable"));
});
test("local JSON reads are bounded, exact and non-mutating; oversized and directory rejected",async t=>{
  const temp=await temporary(t),file=path.join(temp,"file Ω.json"),large=path.join(temp,"large.json");
  await fs.writeFile(file,'{"test":1}');
  const before=await fs.stat(file);
  assert.equal((await B.readBoundedJSONFile(file)).toString(),'{"test":1}');
  assert.equal((await fs.stat(file)).mtimeMs,before.mtimeMs);
  await fs.writeFile(large,Buffer.alloc(B.REPORT_BYTES+1));
  await assert.rejects(B.readBoundedJSONFile(large),isError("unsafe_path"));
  await assert.rejects(B.readBoundedJSONFile(temp),isError("unsafe_path"));
});
test("workspace discovery finds supported reports safely and ignores secrets/noise",async t=>{
  const root=await temporary(t);
  await fs.mkdir(path.join(root,"reports"),{recursive:true});
  await fs.mkdir(path.join(root,"node_modules"),{recursive:true});
  await fs.mkdir(path.join(root,".git"),{recursive:true});
  await fs.mkdir(path.join(root,"secrets"),{recursive:true});
  await fs.writeFile(path.join(root,"reports","coverage.out"),"mode: set\napp/a.go:1.1,2.1 2 1\n");
  await fs.writeFile(path.join(root,"reports","lcov.info"),"SF:src/a.ts\nDA:1,1\nend_of_record\n");
  await fs.writeFile(path.join(root,"reports","junit.xml"),'<testsuite name="s" tests="1"><testcase name="t"/></testsuite>');
  await fs.writeFile(path.join(root,"reports","cobertura.xml"),'<coverage lines-valid="2" lines-covered="1"></coverage>');
  await fs.writeFile(path.join(root,"reports","cov.json"),'{"meta":{"format":3},"files":{}}');
  await fs.writeFile(path.join(root,"package.json"),'{"name":"ignored"}');
  await fs.writeFile(path.join(root,"credentials.json"),'{"meta":{"format":3},"files":{}}');
  await fs.writeFile(path.join(root,".env"),"mode: set\na.go:1.1,2.1 1 1\n");
  await fs.writeFile(path.join(root,"node_modules","coverage.out"),"mode: set\na.go:1.1,2.1 1 1\n");
  await fs.writeFile(path.join(root,".git","coverage.out"),"mode: set\na.go:1.1,2.1 1 1\n");
  await fs.writeFile(path.join(root,"secrets","junit.xml"),'<testsuite name="s"/>');
  const found=await B.discoverWorkspaceReports(root);
  assert.equal(found.partial,false);
  assert.deepEqual(found.reports.map(r=>[r.relPath,r.format,r.routeId]),[
    ["reports/cobertura.xml","cobertura","coverageSingle"],
    ["reports/cov.json","coverage-py","coverageSingle"],
    ["reports/coverage.out","go","coverageSingle"],
    ["reports/junit.xml","junit","testsDiagnose"],
    ["reports/lcov.info","lcov","coverageSingle"]
  ]);
});
test("workspace navigation containment, stale link and invalid line",async t=>{
  const parent=await temporary(t),root=path.join(parent,"work"),outside=path.join(parent,"private.txt");
  await fs.mkdir(path.join(root,"src"),{recursive:true});
  const target=path.join(root,"src","资料.go");
  await fs.writeFile(target,"file\n");await fs.writeFile(outside,"private");
  assert.deepEqual(await B.validateLocation(root,"src/资料.go",1,1),{path:target,line:1,column:1});
  await assert.rejects(B.validateLocation(root,"../private.txt"),isError("unsafe_location"));
  await assert.rejects(B.validateLocation(root,"src/资料.go",0),isError("unsafe_location"));
  await assert.rejects(B.validateLocation(root,"missing.go"),isError("unsafe_location"));
  await fs.writeFile(path.join(root,".env"),"SECRET=synthetic");
  await assert.rejects(B.validateLocation(root,".env"),isError("unsafe_location"));
  if(process.platform!=="win32"){
    await fs.symlink(outside,path.join(root,"linked.go"));
    await assert.rejects(B.validateLocation(root,"linked.go"),isError("unsafe_location"));
    await assert.rejects(B.readBoundedJSONFile(path.join(root,"linked.go")),isError("unsafe_path"));
  }
});
test("native Python backend route entrypoints with explicitly configured absolute interpreter", {
  skip: !process.env.COVERWHY_TEST_PYTHON
}, async t=>{
  const temp=await temporary(t),py=process.env.COVERWHY_TEST_PYTHON;
  const settings={mode:"source",pythonPath:py,sourceRoot:ROOT};
  const example=(...parts)=>path.join(ROOT,"examples",...parts);
  const copy=path.join(temp,"report with space ; (literal) 资料.out");
  await fs.copyFile(example("base.out"),copy);
  const compiler=path.join(temp,"build log.txt");
  await fs.writeFile(compiler,"src/main.cpp:2:5: error: synthetic diagnostic only\n");
  const cases=[
    ["coverageSingle",[copy],"Single coverage report",m=>assert.equal(m.metrics.find(x=>x[0]==="Measured units")[1],20)],
    ["coverage",[copy,example("head.out")],"Coverage comparison",m=>assert.match(m.explanation,/No increase in covered units/)],
    ["testsDiagnose",[example("diagnosis-demos","04-real-regression","reports","head.junit.xml")],"Single JUnit test diagnosis",m=>assert.equal(m.metrics.find(x=>x[0]==="Recorded tests")[1],484)],
    ["tests",[example("diagnosis-demos","03-missing-ci-shard","reports","both.junit.xml"),example("diagnosis-demos","03-missing-ci-shard","reports","only-a.junit.xml")],"JUnit test-outcome comparison",m=>assert.equal(m.metrics.find(x=>x[0]==="Baseline-only identities")[1],35)],
    ["quality",[example("diagnostic-context","ruff-before.json"),example("diagnostic-context","ruff-after.json")],"Lint / static analysis comparison",m=>assert.equal(m.metrics.find(x=>x[0]==="Candidate-only")[1],1)],
    ["log",[example("ci-logs","base.txt")],"Saved CI log signals",m=>assert.equal(m.metrics.find(x=>x[0]==="Recognized marker lines")[1],1)],
    ["logCompare",[example("ci-logs","base.txt"),example("ci-logs","candidate.txt")],"Saved CI log signal comparison",m=>assert.equal(m.metrics.find(x=>x[0]==="Candidate-only marker types")[1],1)],
    ["locations",[compiler],"Reported source locations in saved CI log",m=>assert.deepEqual(m.locations,[{path:"src/main.cpp",line:2,column:5}])],
    ["package",[example("package-artifacts","base.whl"),example("package-artifacts","candidate.whl")],"Shipped package content comparison",m=>assert.equal(m.metrics.find(x=>x[0]==="Changed content")[1],3)]
  ];
  for(const [id,files,title,check] of cases){
    const bytes=await B.runRoute(id,files,settings);
    const model=R.projectReport(bytes,B.ROUTES[id].kind,false);
    assert.equal(model.title,title);check(model);
    assert.doesNotMatch(R.summaryText(model),/src\/main.cpp|report with space/);
    const imported=R.projectReport(bytes,null,true);
    assert.equal(imported.title,title);
  }
});
test("installed CoverWhy CLI mode detects version and runs coverage and JUnit routes", {
  skip: !process.env.COVERWHY_TEST_CLI
}, async()=>{
  const cliPath=process.env.COVERWHY_TEST_CLI;
  const settings={mode:"cli",cliPath};
  const example=(...parts)=>path.join(ROOT,"examples",...parts);
  const v=await B.validatedBackend(settings,"coverwhy","coverageSingle");
  assert.equal(v.mode,"cli");
  assert.match(v.version,/^\d+\.\d+\.\d+$/);
  const singleBytes=await B.runRoute("coverageSingle",[example("base.out")],settings);
  assert.equal(R.projectReport(singleBytes,"coverageSingle",false).metrics.find(x=>x[0]==="Covered units")[1],8);
  const diffBytes=await B.runRoute("coverage",[example("base.out"),example("head.out")],settings);
  assert.match(R.projectReport(diffBytes,"coverage",false).explanation,/No increase in covered units/);
  const diagBytes=await B.runRoute("testsDiagnose",[example("diagnosis-demos","04-real-regression","reports","head.junit.xml")],settings);
  assert.equal(R.projectReport(diagBytes,"testsDiagnose",false).metrics.find(x=>x[0]==="Recorded tests")[1],484);
  const junitBytes=await B.runRoute("tests",[example("diagnosis-demos","03-missing-ci-shard","reports","both.junit.xml"),example("diagnosis-demos","03-missing-ci-shard","reports","only-a.junit.xml")],settings);
  assert.equal(R.projectReport(junitBytes,"tests",false).metrics.find(x=>x[0]==="Baseline-only identities")[1],35);
  await assert.rejects(B.validatedBackend(settings,"coverwhy_logs","log"),isError("cli_route_unavailable"));
});
