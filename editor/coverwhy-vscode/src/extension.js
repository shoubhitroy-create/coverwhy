"use strict";

const backend = require("./backend");
const reports = require("./report");

const CONFIG = "coverwhyPreview";
const ERRORS = Object.freeze({
  unsafe_path: "Select an explicit local regular file or folder. Remote, ambiguous, linked or oversized report paths are not supported.",
  unsafe_location: "That reported location could not be validated as a regular file inside the selected workspace. Nothing opened.",
  backend_not_configured: "Choose a trusted local Python interpreter and CoverWhy source checkout first.",
  backend_unavailable: "The configured local interpreter or diagnostic module is unavailable. Check the selected backend; experimental modules are not necessarily in a release.",
  backend_failed: "The backend could not produce a supported report. Check the input format/version in your trusted local tooling. Private process output is withheld.",
  unsupported_workflow: "That diagnostic workflow is not supported by this preview.",
  invalid_report: "The selected evidence is malformed or has an unsupported diagnostic shape. No result is shown.",
  unsupported_report: "This preview does not recognize that saved diagnostic JSON format. The file was not executed.",
  report_limit: "The saved report exceeds this preview's bounded JSON limits. Select a smaller result.",
  output_limit: "The diagnostic exceeded the bounded output limit; no partial result is shown.",
  timeout: "The local diagnostic timed out and was stopped. No partial result is shown.",
  cancelled: "Local diagnostic cancelled.",
});

function activate(context) { return activateWith(require("vscode"), context); }

function activateWith(vscode, context, services = { ...backend, ...reports }) {
  let panel = null, result = null, controller = null, busy = false, disposed = false, generation = 0;
  const win = vscode.window, ws = vscode.workspace;
  function clear() {
    result = null;
    if (panel) { const old = panel; panel = null; old.dispose(); }
  }
  function localSession() {
    if (disposed || ws.isTrusted !== true || vscode.env.remoteName ||
        (ws.workspaceFolders || []).some(f => f.uri.scheme !== "file")) {
      win.showWarningMessage("CoverWhy's local preview is unavailable in Restricted Mode, remote or virtual workspaces.");
      return false;
    }
    return true;
  }
  function localUri(uri) {
    if (!uri || uri.scheme !== "file" || uri.authority || uri.query || uri.fragment || typeof uri.fsPath !== "string") {
      throw new backend.PreviewError("unsafe_path");
    }
    services.localAbsolute(uri.fsPath);
    return uri.fsPath;
  }
  function settings() {
    // Ignore workspace and folder settings even in a trusted workspace.
    const config = ws.getConfiguration(CONFIG);
    const value = config.inspect("backend")?.globalValue;
    return { pythonPath: typeof value?.pythonPath === "string" ? value.pythonPath : "",
      sourceRoot: typeof value?.sourceRoot === "string" ? value.sourceRoot : "" };
  }
  async function pick(kind, title) {
    const chosen = await win.showOpenDialog({
      canSelectFiles: kind === "file", canSelectFolders: kind === "folder",
      canSelectMany: false, openLabel: "Select", title
    });
    return chosen && chosen.length === 1 ? localUri(chosen[0]) : null;
  }
  async function configure() {
    try {
      if (!localSession()) return false;
      const python = await pick("file", "Choose your trusted Python interpreter executable");
      if (!python) return false;
      const root = await pick("folder", "Choose a trusted local CoverWhy source checkout");
      if (!root) return false;
      if (!localSession()) return false;
      const verified = await services.validatedBackend({pythonPath: python, sourceRoot: root}, "coverwhy");
      const decision = await win.showWarningMessage(
        "Use this interpreter and checkout as trusted executable code?",
        { modal: true, detail: "CoverWhy executes a fixed local Python module only when you request a diagnostic. Trust this interpreter and source checkout yourself; do not choose unfamiliar downloaded code. This setting is stored for your local user account, not this workspace. Nothing will be installed.\n\nInterpreter: " + verified.python + "\nCheckout: " + verified.root },
        "Trust selected backend"
      );
      if (decision !== "Trust selected backend" || !localSession()) return false;
      const cfg = ws.getConfiguration(CONFIG);
      await cfg.update("backend", {pythonPath:verified.python,sourceRoot:verified.root}, vscode.ConfigurationTarget.Global);
      win.showInformationMessage("Trusted backend configured. No diagnostic has run.");
      return true;
    } catch (error) { notify(error); return false; }
  }
  function notify(error) {
    const key = error instanceof backend.PreviewError ? error.code : "backend_failed";
    if (key === "cancelled") win.showInformationMessage(ERRORS.cancelled);
    else win.showWarningMessage(Object.hasOwn(ERRORS,key) ? ERRORS[key] : ERRORS.backend_failed);
  }
  function present(model) {
    if (disposed) return;
    clear();
    result = model;
    const view = win.createWebviewPanel(CONFIG + ".result", "CoverWhy — Local review", vscode.ViewColumn.Beside, {
      enableScripts: false, enableCommandUris: false, localResourceRoots: [], enableFindWidget: true, retainContextWhenHidden: false
    });
    panel = view;
    view.webview.html = services.renderHtml(model);
    view.onDidDispose(() => {
      if (panel === view) { panel = null; result = null; }
    });
  }
  async function analyze() {
    if (!localSession() || busy) {
      if (busy) win.showInformationMessage("A local diagnostic is already in progress.");
      return;
    }
    busy = true; clear(); const ticket = ++generation;
    try {
      const options = Object.entries(backend.ROUTES).map(([id, route])=>({label: route.label, id}));
      const selected = await win.showQuickPick(options, {
        title: "Review explicitly saved software reports", placeHolder: "Choose what you want to understand"
      });
      if (!selected || !Object.hasOwn(backend.ROUTES, selected.id) || ticket !== generation || !localSession()) return;
      const route = backend.ROUTES[selected.id];
      let chosen = settings();
      if (!chosen.pythonPath || !chosen.sourceRoot) {
        if (!await configure() || ticket !== generation) return;
        chosen = settings();
      }
      const checked = await services.validatedBackend(chosen, route.module);
      chosen = {pythonPath:checked.python,sourceRoot:checked.root};
      if (ticket !== generation || !localSession()) return;
      const files = [];
      for (const role of route.inputs) {
        const filename = await pick("file", "Select " + role);
        if (!filename || ticket !== generation) return;
        files.push(filename);
      }
      if (ticket !== generation || !localSession()) return;
      const approval = await win.showWarningMessage("Run the selected local diagnostic?",
        { modal: true, detail: "This runs a fixed module from the configured trusted CoverWhy checkout. It reads only the explicitly selected report files; no project commands, scanner, network or CI gate. No claim is made that the reports match a completed scope." +
          (route.privatePaths ? " The selected workflow retains relative path hints in memory for optional local navigation. They are not shown or copied by default." : "") +
          "\n\nInterpreter: " + chosen.pythonPath + "\nCheckout: " + chosen.sourceRoot },
        "Run local diagnostic");
      if (approval !== "Run local diagnostic" || ticket !== generation || !localSession()) return;
      controller = new AbortController();
      const output = await win.withProgress({ title: "CoverWhy: reviewing saved reports", location: vscode.ProgressLocation.Notification, cancellable: true },
        async (_progress, token) => {
          const handle = token.onCancellationRequested(()=>controller?.abort());
          try {
            if (token.isCancellationRequested) controller.abort();
            return await services.runRoute(selected.id, files, chosen, controller.signal);
          } finally { handle.dispose(); }
        });
      if (controller.signal.aborted || ticket !== generation || !localSession()) throw new backend.PreviewError("cancelled");
      present(services.projectReport(output, route.kind, false));
    } catch (error) { clear(); notify(error); }
    finally { controller = null; busy = false; }
  }
  async function importReport() {
    if (!localSession() || busy) {
      if (busy) win.showInformationMessage("Wait for the current diagnostic or cancel it first.");
      return;
    }
    busy = true; clear(); const ticket = ++generation;
    try {
      const filename = await pick("file", "Select an existing CoverWhy diagnostic JSON or PR evidence summary");
      if (!filename || ticket !== generation || !localSession()) return;
      const data = await services.readBoundedJSONFile(filename);
      if (ticket === generation && localSession()) present(services.projectReport(data, null, true));
    } catch (error) { clear(); notify(error); }
    finally { busy = false; }
  }
  async function copy() {
    if (!localSession()) return;
    const current = result;
    if (!current) { win.showInformationMessage("Open a local diagnostic review first."); return; }
    const text = services.summaryText(current);
    const choice = await win.showWarningMessage("Copy this advisory summary to the clipboard?",
      {modal:true,detail:text+"\n\nReview before sharing; counts and observations can still be private."}, "Copy summary");
    if (choice === "Copy summary" && current === result && localSession()) {
      await vscode.env.clipboard.writeText(text);
      win.showInformationMessage("Summary copied. Nothing was submitted.");
    }
  }
  async function openLocation() {
    if (!localSession()) return;
    const current = result;
    if (!current || !current.locations.length) {
      win.showInformationMessage("No safe relative location hints are retained in this review.");
      return;
    }
    try {
      const folders = ws.workspaceFolders || [];
      if (!folders.length) { win.showInformationMessage("Open a trusted local workspace to validate source locations."); return; }
      const folder = folders.length === 1 ? folders[0] : await win.showWorkspaceFolderPick({placeHolder:"Choose the workspace containing this reported path"});
      if (!folder || current !== result || !localSession()) return;
      const root = localUri(folder.uri);
      const options = current.locations.map((loc,index)=>({
        label:"Reported location " + (index + 1), description:loc.line ? "Line " + loc.line : "File hint", index
      }));
      const selected = await win.showQuickPick(options,{title:"Select a private reported path hint"});
      if (!selected || !Number.isInteger(selected.index) || selected.index < 0 || selected.index >= current.locations.length ||
          current !== result) return;
      const loc = current.locations[selected.index];
      const validated = await services.validateLocation(root, loc.path, loc.line, loc.column);
      const consent = await win.showWarningMessage("Inspect this verified local file?",
        {modal:true,detail:validated.path + (validated.line ? ":" + validated.line : "") +
          "\nThe reported path was checked against the selected workspace. This is not proof it is the same revision or location from the originating report."}, "Open local file");
      if (consent !== "Open local file" || current !== result || !localSession()) return;
      const fresh = await services.validateLocation(root, loc.path, loc.line, loc.column);
      if (fresh.path !== validated.path) throw new backend.PreviewError("unsafe_location");
      if (current !== result || !localSession()) return;
      const document = await ws.openTextDocument(vscode.Uri.file(fresh.path));
      const showOptions = {preview:true};
      if (fresh.line !== null && fresh.line <= document.lineCount) {
        const line = fresh.line - 1, col = fresh.column === null ? 0 : Math.min(fresh.column - 1, document.lineAt(line).text.length);
        showOptions.selection = new vscode.Range(line,col,line,col);
      } else if (fresh.line !== null) {
        win.showInformationMessage("Recorded line was not present in this file; opening without a location selection.");
      }
      // No URL, vscode.open command, language-server request, or write.
      if (current === result && localSession()) await win.showTextDocument(document,showOptions);
    } catch (error) { notify(error); }
  }
  const commands = {
    start: analyze, importReport, configureBackend: configure,
    copySummary: async()=>{ try { await copy(); } catch (e) { notify(e); } },
    openLocation,
    clear: ()=>{ generation++; if (controller) controller.abort(); clear(); }
  };
  for (const [name, fn] of Object.entries(commands)) {
    // Ignore command invocation arguments. All paths and choices come from UI.
    context.subscriptions.push(vscode.commands.registerCommand(CONFIG+"."+name, ()=>fn()));
  }
  const lifetime = { dispose() { disposed = true; generation++; if (controller) controller.abort(); clear(); } };
  context.subscriptions.push(lifetime);
  return lifetime;
}

module.exports = { activate, activateWith };
