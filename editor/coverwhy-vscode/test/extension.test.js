"use strict";
const {test}=require("node:test"),assert=require("node:assert/strict");
const path=require("node:path");
const fs=require("node:fs/promises"),os=require("node:os");
const B=require("../src/backend"),R=require("../src/report");
const {activateWith}=require("../src/extension");
const packageData=require("../package.json");
const root=path.resolve(__dirname,"../../..");
const file=(...names)=>({scheme:"file",authority:"",query:"",fragment:"",fsPath:path.join(root,...names)});
const sample=Buffer.from(JSON.stringify({
  before:[8,20],after:[8,10],scope_changed:true,delta_pp:40,
  files:[{file:"src/private_CANARY.go",before:[0,10],after:[0,0]}]
}));
const singleCovSample=Buffer.from(JSON.stringify({
  mode:"single",total:[8,20],pct:40.0,
  files:[{file:"src/private_CANARY.go",covered:8,total:20,pct:40.0}]
}));
const singleJunitSample=Buffer.from(JSON.stringify({
  schema:"coverwhy.tests.diagnose",schema_version:1,files:1,headline:"1 of 2 tests failed (PRIVATE_CANARY).",
  counts:{tests:2,passed:1,failed:1,errors:0,skipped:0,unknown:0},
  clusters:[{count:1,signature:"PRIVATE_CANARY"}],
  completeness:{status:"consistent"}
}));
const tick=()=>new Promise(resolve=>setImmediate(resolve));

function mock(overrides={}){
  const calls={commands:new Map(),dialogs:[],warnings:[],info:[],updates:[],runs:[],reads:[],clipboard:[],panels:[],open:[],shown:[],validation:[],backend:[],discoveries:[]};
  let globalBackend=overrides.globalBackend===false?undefined:(overrides.globalBackend||{mode:"source",pythonPath:file("python.exe").fsPath,sourceRoot:root});
  let choices=[...(overrides.choices||[])],files=[...(overrides.files||[])],answers=[...(overrides.answers||[])];
  let cancelListener=null,progressActive=false;
  const uri=file();
  const vscode={
    commands:{registerCommand:(name,fn)=>{calls.commands.set(name,fn);return {dispose(){}};}},
    workspace:{
      isTrusted:overrides.trusted!==false,
      workspaceFolders:overrides.folders!==undefined?overrides.folders:[{uri}],
      getConfiguration:()=>({
        inspect:(key)=>{
          assert.equal(key,"backend");
          return {globalValue:globalBackend,workspaceValue:{mode:"source",pythonPath:"UNTRUSTED_SCRIPT",sourceRoot:"UNTRUSTED_ROOT"}};
        },
        update:async(key,value,target)=>{calls.updates.push({key,value,target});globalBackend=value;}
      }),
      openTextDocument:async u=>{calls.open.push(u);return {lineCount:5,lineAt:()=>({text:"abc"})};}
    },
    env:{
      remoteName:overrides.remoteName,
      clipboard:{writeText:async text=>calls.clipboard.push(text)}
    },
    window:{
      showWarningMessage:async(message,options,...items)=>{
        calls.warnings.push({message,options,items});
        return items.length?answers.shift():undefined;
      },
      showInformationMessage:message=>calls.info.push(message),
      showOpenDialog:async options=>{
        calls.dialogs.push(options);
        return files.length?[files.shift()]:undefined;
      },
      showQuickPick:async(options,settings)=>{
        calls.choices=options;
        const chosen=choices.shift();
        return typeof chosen==="function"?chosen(options):chosen;
      },
      withProgress:async(options,cb)=>{
        calls.progress=options;progressActive=true;
        try {return await cb({},{
          isCancellationRequested:false,
          onCancellationRequested:fn=>{cancelListener=fn;return {dispose(){cancelListener=null;}};}
        });} finally {progressActive=false;}
      },
      createWebviewPanel:(name,title,column,options)=>{
        let dispose;
        const panel={name,title,column,options,webview:{html:""},onDidDispose:fn=>{dispose=fn;return {dispose(){}};},dispose(){if(dispose){const cb=dispose;dispose=null;cb();}}};
        calls.panels.push(panel);return panel;
      },
      showTextDocument:async(document,options)=>calls.shown.push(options),
      showWorkspaceFolderPick:async()=>overrides.folderPick||null
    },
    ConfigurationTarget:{Global:1},ProgressLocation:{Notification:15},ViewColumn:{Beside:-2},
    Uri:{file:filename=>({scheme:"file",fsPath:filename})},
    Range:class Range{constructor(a,b,c,d){this.values=[a,b,c,d];}}
  };
  const services={
    ...B,...R,
    validatedBackend:async(settings,module,routeId,options)=>{calls.backend.push({settings,module,routeId,options});
      if(overrides.validateBackend)return overrides.validateBackend(settings,module,routeId,options);
      if(settings.mode==="cli"||settings.cliPath) return {mode:"cli",cliPath:settings.cliPath,executable:settings.cliPath,cwd:root,version:"0.8.0"};
      return {mode:"source",root:settings.sourceRoot,python:settings.pythonPath};},
    runRoute:async(id,files,settings,signal)=>{calls.runs.push({id,files,settings,signal});
      return overrides.run?overrides.run(signal,id):sample;},
    discoverWorkspaceReports:async folder=>{calls.discoveries.push(folder);
      return overrides.discovered||{root:folder,reports:[],partial:false,skipped:0,probes:0};},
    readBoundedJSONFile:async filename=>{calls.reads.push(filename);return overrides.imported||sample;},
    validateLocation:async(root,loc,line,column)=>{
      calls.validation.push({root,loc,line,column});
      if(overrides.invalidLocation)throw new B.PreviewError("unsafe_location");
      return {path:path.join(root,loc),line,column};
    }
  };
  const ctx={subscriptions:[]};
  activateWith(vscode,ctx,services);
  function command(name,...args){
    const fn=calls.commands.get("coverwhyPreview."+name);assert.ok(fn);return fn(...args);
  }
  return {calls,vscode,ctx,command,pushAnswers:(...a)=>answers.push(...a),pushFiles:(...f)=>files.push(...f),
    pushChoices:(...c)=>choices.push(...c),cancel:()=>{assert.ok(progressActive&&cancelListener);cancelListener();}};
}
test("manifest exposes only explicit commands; no startup events, no dependency install, local desktop trust declared",()=>{
  assert.ok(packageData.private);
  assert.equal(packageData.capabilities.untrustedWorkspaces.supported,false);
  assert.equal(packageData.capabilities.virtualWorkspaces.supported,false);
  assert.deepEqual(packageData.extensionKind,["ui"]);
  assert.ok(packageData.activationEvents.every(x=>x.startsWith("onCommand:")));
  assert.equal(packageData.dependencies,undefined);
  assert.ok(packageData.activationEvents.includes("onCommand:coverwhyPreview.copyMarkdownSummary"));
  assert.ok(packageData.contributes.commands.some(c=>c.command==="coverwhyPreview.copyMarkdownSummary" &&
    c.title==="CoverWhy: Preview and Copy Markdown Summary"));
});
test("activation registers commands without invoking backend, data access or dialogs",()=>{
  const m=mock();
  assert.equal(m.calls.commands.size,8);
  assert.ok(m.calls.commands.has("coverwhyPreview.copyMarkdownSummary"));
  for(const k of ["runs","reads","dialogs","updates","panels","open","discoveries"])assert.equal(m.calls[k].length,0);
});
test("configured explicit compare ignores command arguments and workspace backend override",async()=>{
  const m=mock({choices:[o=>o.find(x=>x.id==="coverage")],files:[file("base.out"),file("head.out")],answers:["Run local diagnostic"]});
  await m.command("start","INJECTED_COMMAND",file("bad"));
  assert.equal(m.calls.runs.length,1);
  assert.equal(m.calls.runs[0].id,"coverage");
  assert.deepEqual(m.calls.runs[0].files,[file("base.out").fsPath,file("head.out").fsPath]);
  assert.equal(m.calls.runs[0].settings.pythonPath,file("python.exe").fsPath);
  assert.deepEqual(m.calls.panels[0].options,{enableScripts:false,enableCommandUris:false,localResourceRoots:[],enableFindWidget:true,retainContextWhenHidden:false});
  assert.match(m.calls.panels[0].webview.html,/No increase in covered units/);
  assert.doesNotMatch(m.calls.panels[0].webview.html,/private_CANARY|<script>/);
});
test("declined diagnostic and non-file URI never execute",async()=>{
  const m=mock({choices:[o=>o.find(x=>x.id==="log")],files:[file("base.txt")],answers:[undefined]});
  await m.command("start");assert.equal(m.calls.runs.length,0);
  const remote=mock({files:[{...file("result.json"),scheme:"https"}]});
  await remote.command("importReport");assert.equal(remote.calls.reads.length,0);
  const uri=mock({files:[{...file("result.json"),authority:"remote"}]});
  await uri.command("importReport");assert.equal(uri.calls.reads.length,0);
});
test("trusted backend configuration supports installed CLI mode and source mode atomically after consent",async()=>{
  const cli=mock({globalBackend:false,choices:[o=>o.find(x=>x.id==="cli")],files:[file("coverwhy.exe")],answers:["Trust selected backend"]});
  await cli.command("configureBackend");
  assert.deepEqual(cli.calls.updates,[{key:"backend",value:{mode:"cli",cliPath:file("coverwhy.exe").fsPath},target:1}]);
  assert.match(cli.calls.info[0],/v0\.8\.0/);
  const src=mock({globalBackend:false,choices:[o=>o.find(x=>x.id==="source")],files:[file("python.exe"),file()],answers:["Trust selected backend"]});
  await src.command("configureBackend");
  assert.deepEqual(src.calls.updates,[{key:"backend",value:{mode:"source",pythonPath:file("python.exe").fsPath,sourceRoot:root},target:1}]);
  assert.equal(src.calls.runs.length,0);
  const no=mock({choices:[o=>o.find(x=>x.id==="source")],files:[file("python.exe"),file()],answers:[undefined]});
  await no.command("configureBackend");assert.equal(no.calls.updates.length,0);
});
test("declined CLI backend trust and diagnostic do not execute even the version probe",{
  skip:process.platform==="win32"
},async t=>{
  const temp=await fs.mkdtemp(path.join(os.tmpdir(),"cw-cli-trust-"));
  t.after(()=>fs.rm(temp,{recursive:true,force:true}));
  const executable=path.join(temp,"coverwhy"),marker=path.join(temp,"version-called");
  const quote=value=>"'"+value.replace(/'/g,"'\"'\"'")+"'";
  await fs.writeFile(executable,"#!/bin/sh\nprintf ran > "+quote(marker)+"\nprintf 'coverwhy 0.8.0\\n'\n",{mode:0o755});
  const uri={...file(),fsPath:executable};
  const decline=mock({globalBackend:false,choices:[o=>o.find(x=>x.id==="cli")],
    files:[uri],answers:[undefined],validateBackend:B.validatedBackend});
  await decline.command("configureBackend");
  await assert.rejects(fs.stat(marker),{code:"ENOENT"});
  assert.equal(decline.calls.updates.length,0);
  const accepted=mock({globalBackend:false,choices:[o=>o.find(x=>x.id==="cli")],
    files:[uri],answers:["Trust selected backend"],validateBackend:B.validatedBackend});
  await accepted.command("configureBackend");
  assert.equal(await fs.readFile(marker,"utf8"),"ran");
  assert.equal(accepted.calls.updates.length,1);
  await fs.unlink(marker);
  const diagnostic=mock({globalBackend:{mode:"cli",cliPath:executable},
    choices:[o=>o.find(x=>x.id==="coverageSingle")],files:[file("examples","base.out")],
    answers:[undefined],validateBackend:B.validatedBackend});
  await diagnostic.command("start");
  await assert.rejects(fs.stat(marker),{code:"ENOENT"});
  assert.equal(diagnostic.calls.runs.length,0);
});
test("installed backend picker explains source-only workflow before requesting reports",async()=>{
  let descriptors;
  const m=mock({
    globalBackend:{mode:"cli",cliPath:file("coverwhy.exe").fsPath},
    choices:[options=>{descriptors=options;return options.find(o=>o.id==="log");}]
  });
  await m.command("start");
  assert.match(descriptors.find(o=>o.id==="coverage").description,/Installed CLI/);
  assert.match(descriptors.find(o=>o.id==="log").description,/Source checkout required/);
  assert.match(descriptors.find(o=>o.id==="log").detail,/currently configured installed CLI/);
  assert.equal(m.calls.dialogs.length,0);
  assert.equal(m.calls.backend.length,0);
  assert.equal(m.calls.runs.length,0);
  assert.match(m.calls.info.at(-1),/Choose Trusted Local Backend/);
});
test("new installation selects a compatible backend before requesting diagnostic reports",async()=>{
  const m=mock({
    globalBackend:false,
    choices:[o=>o.find(x=>x.id==="quality"),o=>o.find(x=>x.id==="source")],
    files:[file("python.exe"),file(),file("base.json"),file("head.json")],
    answers:["Trust selected backend","Run local diagnostic"],
    run:()=>Buffer.from(JSON.stringify({
      schema_version:1,advisory_only:true,
      base:{finding_count:0},candidate:{finding_count:1},
      counts:{only_in_base:0,only_in_candidate:1,changed_at_location:0,same_at_location:0,ambiguous_groups:0,omitted_rows:0},
      identity_comparison_performed:true,scope_attested_by_user:false,scope_verified:false,comparability_limits:[]
    }))
  });
  await m.command("start");
  assert.match(m.calls.dialogs[0].title,/Python interpreter/);
  assert.match(m.calls.dialogs[1].title,/source checkout/);
  assert.match(m.calls.dialogs[2].title,/baseline/);
  assert.match(m.calls.dialogs[3].title,/candidate/);
  assert.equal(m.calls.runs.length,1);
  assert.equal(m.calls.runs[0].id,"quality");
  assert.deepEqual(m.calls.runs[0].files,[file("base.json").fsPath,file("head.json").fsPath]);
  assert.equal(m.calls.panels.length,1);
  assert.match(m.calls.panels[0].webview.html,/Lint \/ static analysis comparison/);
});
test("new installation selecting installed CLI sees source-only guidance before report selection",async()=>{
  const m=mock({
    globalBackend:false,
    choices:[o=>o.find(x=>x.id==="package"),o=>o.find(x=>x.id==="cli")],
    files:[file("coverwhy.exe")],answers:["Trust selected backend"]
  });
  await m.command("start");
  assert.equal(m.calls.dialogs.length,1);
  assert.match(m.calls.dialogs[0].title,/installed CoverWhy executable/);
  assert.equal(m.calls.runs.length,0);
  assert.match(m.calls.info.at(-1),/Choose Trusted Local Backend/);
});
test("new installation can configure installed CLI and immediately inspect a compatible saved report",async()=>{
  const m=mock({
    globalBackend:false,
    choices:[options=>{
      assert.equal(options.filter(o=>o.description==="Installed CLI or source checkout").length,4);
      assert.equal(options.filter(o=>o.description==="Source checkout required").length,5);
      return options.find(o=>o.id==="coverageSingle");
    },o=>o.find(x=>x.id==="cli")],
    files:[file("coverwhy.exe"),file("coverage.json")],
    answers:["Trust selected backend","Run local diagnostic"],run:()=>singleCovSample
  });
  await m.command("start");
  assert.match(m.calls.dialogs[0].title,/installed CoverWhy executable/);
  assert.match(m.calls.dialogs[1].title,/saved coverage report/);
  assert.equal(m.calls.runs.length,1);
  assert.equal(m.calls.runs[0].settings.mode,"cli");
  assert.deepEqual(m.calls.runs[0].files,[file("coverage.json").fsPath]);
  assert.match(m.calls.panels[0].webview.html,/Single coverage report/);
});
test("new installation cancelling backend configuration never asks for report files",async()=>{
  const m=mock({globalBackend:false,choices:[o=>o.find(x=>x.id==="coverage"),undefined]});
  await m.command("start");
  assert.equal(m.calls.dialogs.length,0);
  assert.equal(m.calls.runs.length,0);
  assert.equal(m.calls.updates.length,0);
});
test("workspace report discovery inspects one explicitly selected report without guessing pairs",async()=>{
  const discovered={
    root,partial:false,skipped:0,probes:2,
    reports:[
      {relPath:"reports/coverage.out",fullPath:file("reports","coverage.out").fsPath,format:"go",label:"Go coverprofile",routeId:"coverageSingle",size:2048},
      {relPath:"reports/junit.xml",fullPath:file("reports","junit.xml").fsPath,format:"junit",label:"JUnit XML",routeId:"testsDiagnose",size:1024}
    ]
  };
  const m=mock({
    globalBackend:{mode:"cli",cliPath:file("coverwhy.exe").fsPath},
    discovered,
    choices:[o=>o[1]],
    answers:["Run local diagnostic"],
    run:(_sig,id)=>id==="testsDiagnose"?singleJunitSample:singleCovSample
  });
  await m.command("discoverReports");
  assert.equal(m.calls.discoveries.length,1);
  assert.equal(m.calls.runs.length,1);
  assert.equal(m.calls.runs[0].id,"testsDiagnose");
  assert.match(m.calls.panels[0].webview.html,/Single JUnit test diagnosis/);
  assert.doesNotMatch(m.calls.panels[0].webview.html,/PRIVATE_CANARY/);
});
test("restricted, remote and virtual workspaces cannot launch, discover or read through direct command calls",async()=>{
  for(const options of [{trusted:false},{remoteName:"ssh-remote"},{folders:[{uri:{...file(),scheme:"git"}}]}]){
    const m=mock(options);
    await m.command("start");await m.command("discoverReports");await m.command("importReport");await m.command("configureBackend");
    assert.equal(m.calls.runs.length+m.calls.reads.length+m.calls.updates.length+m.calls.dialogs.length+m.calls.discoveries.length,0);
  }
});
test("import does not execute backend; safe copy needs separate preview consent",async()=>{
  const m=mock({globalBackend:false,files:[file("result.json")],answers:[undefined,"Copy summary"]});
  await m.command("importReport","ignorable");assert.equal(m.calls.reads.length,1);assert.equal(m.calls.runs.length,0);
  await m.command("copySummary");assert.equal(m.calls.clipboard.length,0);
  await m.command("copySummary");assert.equal(m.calls.clipboard.length,1);
  assert.match(m.calls.clipboard[0],/origin not verified/);
  assert.doesNotMatch(m.calls.clipboard[0],/private_CANARY/);
  assert.match(m.calls.warnings.at(-1).options.detail,/Review before sharing/);
  await m.command("clear");await m.command("copySummary");assert.equal(m.calls.clipboard.length,1);
});
test("Markdown summary copies only the previewed format after explicit confirmation",async()=>{
  const m=mock({globalBackend:false,files:[file("comparison.json")],
    answers:[undefined,"Copy Markdown summary","Copy summary"]});
  await m.command("importReport");
  await m.command("copyMarkdownSummary");
  assert.equal(m.calls.clipboard.length,0);
  await m.command("copyMarkdownSummary");
  assert.equal(m.calls.clipboard.length,1);
  const expected=R.summaryMarkdown(R.projectReport(sample,null,true));
  assert.equal(m.calls.clipboard[0],expected);
  assert.equal(m.calls.warnings.at(-1).options.detail,expected+"\n\nReview before sharing; counts and observations can still be private.");
  assert.match(m.calls.info.at(-1),/Markdown summary copied. Nothing was submitted/);
  await m.command("copySummary");
  assert.equal(m.calls.clipboard[1],R.summaryText(R.projectReport(sample,null,true)));
  assert.equal(m.calls.reads.length,1);
  assert.equal(m.calls.runs.length,0);
  assert.equal(m.calls.open.length,0);
});
test("Markdown summary approval for a cleared review does not copy a stale result",async()=>{
  const m=mock({globalBackend:false,files:[file("comparison.json")]});
  await m.command("importReport");
  let finish;
  m.vscode.window.showWarningMessage=()=>new Promise(resolve=>{finish=resolve;});
  const copying=m.command("copyMarkdownSummary");
  while(!finish) await tick();
  await m.command("clear");
  finish("Copy Markdown summary");
  await copying;
  assert.equal(m.calls.clipboard.length,0);
});
test("location opening needs explicit selection, validation and confirmation; no raw path in general pick list",async()=>{
  const m=mock({files:[file("result.json")],choices:[o=>o[0]],answers:["Open local file"]});
  await m.command("importReport");await m.command("openLocation");
  assert.equal(m.calls.validation.length,2);
  assert.equal(m.calls.open.length,1);
  assert.doesNotMatch(JSON.stringify(m.calls.choices),/private_CANARY/);
  assert.equal(m.calls.shown.length,1);
  const bad=mock({files:[file("result.json")],choices:[o=>o[0]],invalidLocation:true});
  await bad.command("importReport");await bad.command("openLocation");assert.equal(bad.calls.open.length,0);
});
test("malformed imported diagnostic clears previously displayed result",async()=>{
  const m=mock({files:[file("result.json"),file("result2.json")],choices:[],answers:["Copy summary"]});
  await m.command("importReport");
  m.calls.panels[0].dispose();
  await m.command("copySummary");assert.equal(m.calls.clipboard.length,0);
  const invalid=mock({files:[file("bad.json")],imported:Buffer.from('{"secret":"CANARY","secret":"BAD"}')});
  await invalid.command("importReport");
  assert.equal(invalid.calls.panels.length,0);
  assert.doesNotMatch(JSON.stringify(invalid.calls.warnings),/CANARY|BAD/);
});
test("cancel or clear in flight never publishes a stale result",async()=>{
  const m=mock({choices:[o=>o.find(x=>x.id==="coverage")],files:[file("base.out"),file("head.out")],answers:["Run local diagnostic"],
    run:signal=>new Promise((resolve,reject)=>{
      if(signal.aborted)reject(new B.PreviewError("cancelled"));
      else signal.addEventListener("abort",()=>reject(new B.PreviewError("cancelled")),{once:true});
    })});
  const running=m.command("start");
  while(!m.calls.runs.length)await tick();
  m.cancel();await running;
  assert.equal(m.calls.panels.length,0);
  assert.ok(m.calls.info.includes("Local diagnostic cancelled."));
  let resolve;
  const waiting=mock({choices:[o=>o.find(x=>x.id==="coverage")],files:[file("base.out"),file("head.out")],answers:["Run local diagnostic"],
    run:()=>new Promise(done=>{resolve=done;})});
  const task=waiting.command("start");
  while(!resolve)await tick();
  await waiting.command("clear");resolve(sample);await task;
  assert.equal(waiting.calls.panels.length,0);
});

test("workspace discovery allows explicit baseline and candidate comparison of matching formats without guessing",async()=>{
  const discovered={
    root,partial:false,skipped:0,probes:3,
    reports:[
      {relPath:"base/coverage.json",fullPath:file("base","coverage.json").fsPath,format:"coverage-py",label:"coverage.py JSON",routeId:"coverageSingle",size:2048},
      {relPath:"head/coverage.json",fullPath:file("head","coverage.json").fsPath,format:"coverage-py",label:"coverage.py JSON",routeId:"coverageSingle",size:2048},
      {relPath:"head/junit.xml",fullPath:file("head","junit.xml").fsPath,format:"junit",label:"JUnit XML",routeId:"testsDiagnose",size:1024}
    ]
  };
  let seenCandidates=null;
  const m=mock({
    globalBackend:{mode:"cli",cliPath:file("coverwhy.exe").fsPath},
    discovered,
    choices:[
      o=>o.find(x=>x.action==="compare"),
      o=>o.find(x=>x.label==="base/coverage.json"),
      o=>{seenCandidates=o.map(x=>x.label);return o.find(x=>x.label==="head/coverage.json");}
    ],
    answers:["Run local diagnostic"]
  });
  await m.command("discoverReports");
  assert.deepEqual(seenCandidates,["head/coverage.json"]);
  assert.equal(m.calls.runs.length,1);
  assert.equal(m.calls.runs[0].id,"coverage");
  assert.deepEqual(m.calls.runs[0].files,[file("base","coverage.json").fsPath,file("head","coverage.json").fsPath]);
});
