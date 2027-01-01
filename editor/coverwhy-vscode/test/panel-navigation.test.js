"use strict";
// Ordinary native report -> local mock editor command flow. No actual VS
// Code host is implied; the real backend/approved files are used on disk.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const os = require("node:os");
const path = require("node:path");
const { createHash } = require("node:crypto");
const B = require("../src/backend");
const R = require("../src/report");
const { activateWith } = require("../src/extension");
const ROOT=path.resolve(__dirname,"../../..");
const native=path.join(ROOT,"tests","service-native");
const fixture=path.join(native,"out","base","py","coverage.json");
const localUri=filename=>({scheme:"file",authority:"",query:"",fragment:"",fsPath:filename});
const sourceRelative="py/shop/pricing.py";
const digest=bytes=>createHash("sha256").update(bytes).digest("hex");

async function setup(t){
  const tmp=await fs.mkdtemp(path.join(os.tmpdir(),"cw-ordinary-editor-"));
  t.after(()=>fs.rm(tmp,{recursive:true,force:true}));
  const other=path.join(tmp,"other-workspace"),chosen=path.join(tmp,"chosen-workspace");
  await fs.mkdir(other);
  await fs.cp(path.join(native,"src","base","py"),path.join(chosen,"py"),{recursive:true});
  const raw=await fs.readFile(fixture);
  const manifest=JSON.parse(await fs.readFile(path.join(native,"manifest.json"),"utf8"));
  assert.equal(digest(raw),manifest.files["out/base/py/coverage.json"].sha256);
  const settings={mode:"source",pythonPath:process.env.COVERWHY_TEST_PYTHON,sourceRoot:process.env.COVERWHY_EDITOR_NATIVE_SOURCE||ROOT};
  const input=path.join(tmp,"native-selected-coverage.json");await fs.writeFile(input,raw);
  const bytes=await B.runRoute("coverageSingle",[input],settings);
  const actual=JSON.parse(bytes);
  assert.deepEqual(actual.total,[16,19]);
  assert.equal(actual.unit,"executable lines");
  const report=path.join(tmp,"diagnostic.json");await fs.writeFile(report,bytes);
  return {tmp,other,chosen,report,bytes};
}

function editor(selected, choices=[], answers=[], imported=null) {
  const calls={commands:new Map(),infos:[],warnings:[],picks:[],panels:[],open:[],shown:[],clipboard:[],workspace:[]};
  const folders=[{name:"other",uri:localUri(selected.other)},{name:"chosen",uri:localUri(selected.chosen)}];
  const queue=choices.slice(), decisions=answers.slice();
  const vscode={
    workspace:{
      isTrusted:true,workspaceFolders:folders,
      async openTextDocument(uri){
        calls.open.push(uri.fsPath);
        const lines=(await fs.readFile(uri.fsPath,"utf8")).split(/\r?\n/u);
        return {lineCount:lines.length,lineAt:line=>({text:lines[line]})};
      }
    },
    commands:{registerCommand(name,fn){calls.commands.set(name,fn);return {dispose(){}};}},
    env:{clipboard:{async writeText(text){calls.clipboard.push(text);}}},
    Uri:{file:localUri},
    Range:class Range{constructor(...v){this.values=v;}},
    ViewColumn:{Beside:-2},
    window:{
      async showOpenDialog(){return [localUri(imported||selected.report)];},
      async showWorkspaceFolderPick(options){calls.workspace.push(options);return folders[1];},
      async showQuickPick(options,settings){calls.picks.push({options,settings});const q=queue.shift();return q?q(options):undefined;},
      async showWarningMessage(message,options,...items){calls.warnings.push({message,options,items});return decisions.shift();},
      showInformationMessage(message){calls.infos.push(message);},
      createWebviewPanel(name,title,column,options){
        let disposer;const panel={name,title,column,options,webview:{html:""},onDidDispose(fn){disposer=fn;return {dispose(){}};},
          dispose(){if(disposer){const callback=disposer;disposer=null;callback();}}};
        calls.panels.push(panel);return panel;
      },
      async showTextDocument(document,options){calls.shown.push({document,options});}
    }
  };
  const context={subscriptions:[]};
  activateWith(vscode,context);
  return {calls,command(name){return calls.commands.get("coverwhyPreview."+name)();}};
}

test("native coverage source hints are discoverable by explicit private picker, not the default panel",{
  skip:!process.env.COVERWHY_TEST_PYTHON
},async t=>{
  const selected=await setup(t);
  const m=editor(selected,[
    options=>options.find(item=>item.action==="revealPaths"),
    options=>options.find(item=>item.description===sourceRelative),
  ],["Open local file","Copy summary"]);
  await m.command("importReport");
  const html=m.calls.panels[0].webview.html;
  assert.match(html,/CoverWhy: Inspect a Reported Source File/);
  assert.match(html,/Recorded evidence/);
  assert.match(html,/role="region"/);
  assert.match(html,/tabindex="0"/);
  assert.doesNotMatch(html,/py\/shop\/pricing\.py|py\/shop\/__init__\.py/);
  await m.command("openLocation");
  assert.equal(m.calls.workspace.length,1);
  assert.equal(m.calls.picks.length,2);
  assert.doesNotMatch(JSON.stringify(m.calls.picks[0]),/py\/shop\//);
  assert.match(JSON.stringify(m.calls.picks[1].options),/py\/shop\/pricing\.py/);
  assert.equal(m.calls.picks[1].settings.matchOnDescription,true);
  assert.match(m.calls.picks[1].settings.title,/Private reported paths/);
  const expected=path.join(selected.chosen,sourceRelative);
  assert.deepEqual(m.calls.open,[expected]);
  assert.equal(m.calls.shown.length,1);
  assert.equal(m.calls.shown[0].options.selection,undefined);
  assert.match(m.calls.warnings[0].options.detail,/not proof it is the same revision/);
  await m.command("copySummary");
  assert.equal(m.calls.clipboard.length,1);
  assert.doesNotMatch(m.calls.clipboard[0],/py\/shop\/pricing\.py/);
  console.log(JSON.stringify({nativeCoverage:[16,19],workspace:"explicit second",location:"native report file hint",panelPathHidden:true,mockVscode:true}));
});

test("native coverage optional revealed path selection can cancel without opening a file",{
  skip:!process.env.COVERWHY_TEST_PYTHON
},async t=>{
  const selected=await setup(t);
  const m=editor(selected,[options=>options.find(item=>item.action==="revealPaths"),()=>undefined],[]);
  await m.command("importReport");
  await m.command("openLocation");
  assert.equal(m.calls.picks.length,2);
  assert.deepEqual(m.calls.open,[]);
  assert.deepEqual(m.calls.warnings,[]);
});

test("empty source navigation states tell the reader which action is useful next",{
  skip:!process.env.COVERWHY_TEST_PYTHON
},async t=>{
  const selected=await setup(t);
  const m=editor(selected);
  await m.command("openLocation");
  assert.match(m.calls.infos.at(-1),/Review Saved Reports/);
  const junit=path.join(selected.tmp,"native-selected-junit.xml");
  await fs.copyFile(path.join(native,"out","failing","py","junit-a.xml"),junit);
  const settings={mode:"source",pythonPath:process.env.COVERWHY_TEST_PYTHON,sourceRoot:process.env.COVERWHY_EDITOR_NATIVE_SOURCE||ROOT};
  const data=await B.runRoute("testsDiagnose",[junit],settings);
  const actual=JSON.parse(data);
  assert.equal(actual.counts.failed,1);
  const report=path.join(selected.tmp,"failed-test.json");await fs.writeFile(report,data);
  const failure=editor(selected,[],[],report);
  await failure.command("importReport");
  assert.match(failure.calls.panels[0].webview.html,/Recorded failing|failed|Failed/);
  assert.match(failure.calls.panels[0].webview.html,/No reported source-file hints/);
  await failure.command("openLocation");
  assert.match(failure.calls.infos.at(-1),/No reported source-file hints/);
  assert.match(failure.calls.infos.at(-1),/does not establish coverage|not a coverage result/);
  assert.deepEqual(failure.calls.open,[]);
});

test("native GCC line/column hint opens that selected current file and withholds obsolete line selection",{
  skip:!process.env.COVERWHY_TEST_PYTHON || !process.env.COVERWHY_TEST_GCC
},async t=>{
  const selected=await setup(t);
  const gcc=process.env.COVERWHY_TEST_GCC,relative="src/native.c";
  const { execFile }=require("node:child_process");
  const { promisify }=require("node:util");
  await fs.mkdir(path.join(selected.chosen,"src"));
  const current=path.join(selected.chosen,relative);
  await fs.writeFile(current,"int own(void) {\n    int spare = 9;\n    return 1;\n}\n");
  const nativeRun=await promisify(execFile)(gcc,["-Wall","-Wextra","-fsyntax-only",relative],{cwd:selected.chosen,encoding:"utf8"});
  assert.match(nativeRun.stderr,/src\/native\.c:2:9: warning:/);
  const log=path.join(selected.tmp,"native-gcc.log");await fs.writeFile(log,nativeRun.stderr);
  const settings={mode:"source",pythonPath:process.env.COVERWHY_TEST_PYTHON,sourceRoot:process.env.COVERWHY_EDITOR_NATIVE_SOURCE||ROOT};
  const data=await B.runRoute("locations",[log],settings);
  const evidence=JSON.parse(data);
  assert.ok(evidence.diagnostics.some(item=>item.source_line===2&&item.column===9));
  const report=path.join(selected.tmp,"native-gcc.json");await fs.writeFile(report,data);
  const pickReveal=options=>options.find(item=>item.action==="revealPaths");
  const pickLocation=options=>{
    const loc=options.find(item=>item.description===relative);
    assert.match(loc.detail,/Reported line 2, column 9; current file revision unverified/);
    return loc;
  };
  const m=editor(selected,[pickReveal,pickLocation,pickReveal,pickLocation],
    ["Open local file","Open local file"],report);
  await m.command("importReport");
  await m.command("openLocation");
  assert.deepEqual(m.calls.open,[current]);
  assert.deepEqual(m.calls.shown[0].options.selection.values,[1,8,1,8]);
  // The same saved diagnostic is now for an older current-file shape;
  // preserve the file destination but withhold its obsolete line selection.
  await fs.writeFile(current,"int own(void){return 1;}");
  await m.command("openLocation");
  assert.deepEqual(m.calls.open,[current,current]);
  assert.equal(m.calls.shown[1].options.selection,undefined);
  assert.match(m.calls.infos.at(-1),/Recorded line was not present/);
  console.log(JSON.stringify({nativeGccDiagnostic:{path:relative,line:2,column:9},range:[1,8,1,8],obsoleteLineWithheld:true,mockVscode:true}));
});
