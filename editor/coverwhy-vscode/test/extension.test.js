"use strict";
const {test}=require("node:test"),assert=require("node:assert/strict");
const path=require("node:path");
const B=require("../src/backend"),R=require("../src/report");
const {activateWith}=require("../src/extension");
const packageData=require("../package.json");
const root=path.resolve(__dirname,"../../..");
const file=(...names)=>({scheme:"file",authority:"",query:"",fragment:"",fsPath:path.join(root,...names)});
const sample=Buffer.from(JSON.stringify({
  before:[8,20],after:[8,10],scope_changed:true,delta_pp:40,
  files:[{file:"src/private_CANARY.go",before:[0,10],after:[0,0]}]
}));
const tick=()=>new Promise(resolve=>setImmediate(resolve));

function mock(overrides={}){
  const calls={commands:new Map(),dialogs:[],warnings:[],info:[],updates:[],runs:[],reads:[],clipboard:[],panels:[],open:[],shown:[],validation:[],backend:[]};
  let globalBackend=overrides.globalBackend===false?undefined:{pythonPath:file("python.exe").fsPath,sourceRoot:root};
  let choices=[...(overrides.choices||[])],files=[...(overrides.files||[])],answers=[...(overrides.answers||[])];
  let cancelListener=null,progressActive=false;
  const uri=file();
  const vscode={
    commands:{registerCommand:(name,fn)=>{calls.commands.set(name,fn);return {dispose(){}};}},
    workspace:{
      isTrusted:overrides.trusted!==false,
      workspaceFolders:overrides.folders||[{uri}],
      getConfiguration:()=>({
        inspect:(key)=>{
          assert.equal(key,"backend");
          return {globalValue:globalBackend,workspaceValue:{pythonPath:"UNTRUSTED_SCRIPT",sourceRoot:"UNTRUSTED_ROOT"}};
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
      showWorkspaceFolderPick:async()=>null
    },
    ConfigurationTarget:{Global:1},ProgressLocation:{Notification:15},ViewColumn:{Beside:-2},
    Uri:{file:filename=>({scheme:"file",fsPath:filename})},
    Range:class Range{constructor(a,b,c,d){this.values=[a,b,c,d];}}
  };
  const services={
    ...B,...R,
    validatedBackend:async(settings,module)=>{calls.backend.push({settings,module});
      return {root:settings.sourceRoot,python:settings.pythonPath};},
    runRoute:async(id,files,settings,signal)=>{calls.runs.push({id,files,settings,signal});
      return overrides.run?overrides.run(signal):sample;},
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
});
test("activation registers commands without invoking backend, data access or dialogs",()=>{
  const m=mock();
  assert.equal(m.calls.commands.size,6);
  for(const k of ["runs","reads","dialogs","updates","panels","open"])assert.equal(m.calls[k].length,0);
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
test("trusted backend configuration is one atomic global update after explicit consent",async()=>{
  const m=mock({globalBackend:false,files:[file("python.exe"),file()],answers:["Trust selected backend"]});
  await m.command("configureBackend");
  assert.deepEqual(m.calls.updates,[{key:"backend",value:{pythonPath:file("python.exe").fsPath,sourceRoot:root},target:1}]);
  assert.equal(m.calls.runs.length,0);
  const no=mock({files:[file("python.exe"),file()],answers:[undefined]});
  await no.command("configureBackend");assert.equal(no.calls.updates.length,0);
});
test("restricted, remote and virtual workspaces cannot launch or read through direct command calls",async()=>{
  for(const options of [{trusted:false},{remoteName:"ssh-remote"},{folders:[{uri:{...file(),scheme:"git"}}]}]){
    const m=mock(options);await m.command("start");await m.command("importReport");await m.command("configureBackend");
    assert.equal(m.calls.runs.length+m.calls.reads.length+m.calls.updates.length+m.calls.dialogs.length,0);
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
  // Panel disposal is also an explicit privacy clear.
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
