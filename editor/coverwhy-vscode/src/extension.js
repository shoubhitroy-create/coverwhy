"use strict";

const backend = require("./backend");
const reports = require("./report");
const { renderPanel } = require("./panel");

const CONFIG = "coverwhyPreview";
const ERRORS = Object.freeze({
  unsafe_path: "Select an explicit local regular file or folder. Remote, ambiguous, linked or oversized report paths are not supported.",
  unsafe_location: "That reported location could not be validated as a regular file inside the selected workspace. Nothing opened.",
  backend_not_configured: "Choose a trusted local CoverWhy CLI executable or Python interpreter and source checkout first.",
  backend_unavailable: "The configured local CoverWhy CLI, interpreter or diagnostic module is unavailable. Check the selected backend; nothing is installed automatically.",
  cli_route_unavailable: "That diagnostic workflow requires a trusted CoverWhy source checkout (not available in installed CLI mode alone).",
  cli_version_unsupported: "The configured CoverWhy CLI version does not support that command. Upgrade locally (for example coverwhy>=0.8.0) or select a trusted source checkout.",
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
    const mode = value?.mode === "cli" || value?.mode === "source" ? value.mode : "";
    const cliPath = typeof value?.cliPath === "string" ? value.cliPath : "";
    const pythonPath = typeof value?.pythonPath === "string" ? value.pythonPath : "";
    const sourceRoot = typeof value?.sourceRoot === "string" ? value.sourceRoot : "";
    return { mode, cliPath, pythonPath, sourceRoot };
  }
  function hasConfiguredBackend(chosen) {
    return backend.backendMode(chosen) !== null;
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
      const modePick = await win.showQuickPick([
        { label: "Installed CoverWhy CLI (recommended for coverage & JUnit)", description: "Select your installed coverwhy executable (no source checkout required)", id: "cli" },
        { label: "Trusted CoverWhy Source Checkout + Python", description: "Supports all preview diagnostic routes from a local checkout", id: "source" }
      ], { title: "Choose how CoverWhy should run locally", placeHolder: "Select installed CLI or trusted source checkout" });
      if (!modePick || !localSession()) return false;
      if (modePick.id === "cli") {
        const cliPath = await pick("file", "Choose your installed CoverWhy executable (coverwhy or coverwhy.exe)");
        if (!cliPath || !localSession()) return false;
        const selected = await services.validatedBackend({ mode: "cli", cliPath }, "coverwhy", "coverageSingle", { probeVersion: false });
        if (!localSession()) return false;
        const decision = await win.showWarningMessage(
          "Use this installed CoverWhy CLI as trusted local executable code?",
          { modal: true, detail: "Approving runs the selected executable's version command. Future diagnostics execute this explicit CLI (and its sibling coverwhy-tests when reviewing JUnit) on files you choose. Stored for your local user account, not this workspace. Nothing will be installed.\n\nCLI: " + selected.cliPath },
          "Trust selected backend"
        );
        if (decision !== "Trust selected backend" || !localSession()) return false;
        const verified = await services.validatedBackend({ mode: "cli", cliPath: selected.cliPath }, "coverwhy", "coverageSingle");
        if (!localSession()) return false;
        const cfg = ws.getConfiguration(CONFIG);
        await cfg.update("backend", { mode: "cli", cliPath: verified.cliPath }, vscode.ConfigurationTarget.Global);
        win.showInformationMessage("Trusted CoverWhy CLI v" + verified.version + " configured. No diagnostic has run.");
        return true;
      }
      const python = await pick("file", "Choose your trusted Python interpreter executable");
      if (!python) return false;
      const root = await pick("folder", "Choose a trusted local CoverWhy source checkout");
      if (!root) return false;
      if (!localSession()) return false;
      const verified = await services.validatedBackend({ mode: "source", pythonPath: python, sourceRoot: root }, "coverwhy", "coverage");
      const decision = await win.showWarningMessage(
        "Use this interpreter and checkout as trusted executable code?",
        { modal: true, detail: "CoverWhy executes a fixed local Python module only when you request a diagnostic. Trust this interpreter and source checkout yourself; do not choose unfamiliar downloaded code. This setting is stored for your local user account, not this workspace. Nothing will be installed.\n\nInterpreter: " + verified.python + "\nCheckout: " + verified.root },
        "Trust selected backend"
      );
      if (decision !== "Trust selected backend" || !localSession()) return false;
      const cfg = ws.getConfiguration(CONFIG);
      await cfg.update("backend", { mode: "source", pythonPath: verified.python, sourceRoot: verified.root }, vscode.ConfigurationTarget.Global);
      win.showInformationMessage("Trusted backend configured. No diagnostic has run.");
      return true;
    } catch (error) { notify(error); return false; }
  }
  function notify(error) {
    const key = error instanceof backend.PreviewError ? error.code : "backend_failed";
    if (key === "cancelled") win.showInformationMessage(ERRORS.cancelled);
    else win.showWarningMessage(Object.hasOwn(ERRORS, key) ? ERRORS[key] : ERRORS.backend_failed);
  }
  function present(model) {
    if (disposed) return;
    clear();
    result = model;
    const view = win.createWebviewPanel(CONFIG + ".result", "CoverWhy — Local review", vscode.ViewColumn.Beside, {
      enableScripts: false, enableCommandUris: false, localResourceRoots: [], enableFindWidget: true, retainContextWhenHidden: false
    });
    panel = view;
    view.webview.html = renderPanel(model);
    view.onDidDispose(() => {
      if (panel === view) { panel = null; result = null; }
    });
  }
  async function executeSelected(routeId, files, ticket) {
    const route = backend.ROUTES[routeId];
    let chosen = settings();
    if (!hasConfiguredBackend(chosen)) {
      if (!await configure() || ticket !== generation) return;
      chosen = settings();
    }
    // Only inspect canonical paths/headers here; runRoute probes CLI version
    // after the diagnostic confirmation, so declining never starts the CLI.
    const checked = await services.validatedBackend(chosen, route.module, routeId, { probeVersion: false });
    const normalized = checked.mode === "cli"
      ? { mode: "cli", cliPath: checked.cliPath }
      : { mode: "source", pythonPath: checked.python, sourceRoot: checked.root };
    if (ticket !== generation || !localSession()) return;
    const targetInfo = checked.mode === "cli"
      ? "\n\nCLI: " + checked.executable + " (installed version checked after approval)"
      : "\n\nInterpreter: " + checked.python + "\nCheckout: " + checked.root;
    const approval = await win.showWarningMessage("Run the selected local diagnostic?",
      { modal: true, detail: "This runs a fixed local CoverWhy command on the explicitly selected report file(s) only; no project commands, scanner, network or CI gate. No claim is made that the reports match a completed scope." +
        (route.privatePaths ? " The selected workflow retains relative path hints in memory for optional local navigation. They are not shown or copied by default." : "") +
        targetInfo },
      "Run local diagnostic");
    if (approval !== "Run local diagnostic" || ticket !== generation || !localSession()) return;
    controller = new AbortController();
    const output = await win.withProgress({ title: "CoverWhy: reviewing saved reports", location: vscode.ProgressLocation.Notification, cancellable: true },
      async (_progress, token) => {
        const handle = token.onCancellationRequested(() => controller?.abort());
        try {
          if (token.isCancellationRequested) controller.abort();
          return await services.runRoute(routeId, files, normalized, controller.signal);
        } finally { handle.dispose(); }
      });
    if (controller.signal.aborted || ticket !== generation || !localSession()) throw new backend.PreviewError("cancelled");
    present(services.projectReport(output, route.kind, false));
  }
  async function analyze() {
    if (!localSession() || busy) {
      if (busy) win.showInformationMessage("A local diagnostic is already in progress.");
      return;
    }
    busy = true; clear(); const ticket = ++generation;
    try {
      let chosen = settings();
      const mode = backend.backendMode(chosen);
      const options = Object.entries(backend.ROUTES).map(([id, route]) => ({
        label: route.label, id,
        description: route.cliTool ? "Installed CLI or source checkout" : "Source checkout required",
        detail: !route.cliTool && mode === "cli"
          ? "Not available with the currently configured installed CLI; switch to a trusted source checkout."
          : (route.inputs.length === 1 ? "One saved report" : "Two saved reports (baseline, then candidate)")
      }));
      const selected = await win.showQuickPick(options, {
        title: "Review explicitly saved software reports",
        placeHolder: "Choose a workflow and check its backend requirements",
        matchOnDescription: true, matchOnDetail: true
      });
      if (!selected || !Object.hasOwn(backend.ROUTES, selected.id) || ticket !== generation || !localSession()) return;
      const route = backend.ROUTES[selected.id];
      // Resolve first-use backend compatibility before readers spend time
      // selecting reports. This uses the existing explicit backend approval
      // flow; it never installs, switches, or probes an untrusted backend.
      chosen = settings();
      if (!hasConfiguredBackend(chosen)) {
        if (!await configure() || ticket !== generation || !localSession()) return;
        chosen = settings();
      }
      if (backend.backendMode(chosen) === "cli" && !route.cliTool) {
        win.showInformationMessage("This workflow requires a trusted source checkout, not the installed CLI. Choose CoverWhy: Choose Trusted Local Backend to switch modes, then start again. No reports were selected.");
        return;
      }
      const files = [];
      for (const role of route.inputs) {
        const filename = await pick("file", "Select " + role);
        if (!filename || ticket !== generation) return;
        files.push(filename);
      }
      if (ticket !== generation || !localSession()) return;
      await executeSelected(selected.id, files, ticket);
    } catch (error) { clear(); notify(error); }
    finally { controller = null; busy = false; }
  }
  async function discoverReports() {
    if (!localSession() || busy) {
      if (busy) win.showInformationMessage("A local diagnostic is already in progress.");
      return;
    }
    busy = true; clear(); const ticket = ++generation;
    try {
      const folders = ws.workspaceFolders || [];
      if (!folders.length) {
        win.showInformationMessage("Open a trusted local workspace folder to discover saved coverage or JUnit reports.");
        return;
      }
      const folder = folders.length === 1 ? folders[0] : await win.showWorkspaceFolderPick({ placeHolder: "Choose the workspace folder to scan for saved reports" });
      if (!folder || ticket !== generation || !localSession()) return;
      const root = localUri(folder.uri);
      const found = await services.discoverWorkspaceReports(root);
      if (ticket !== generation || !localSession()) return;
      if (!found.reports.length) {
        win.showInformationMessage("No saved coverage or JUnit reports found in the bounded scan" + (found.partial ? " (partial scan limits reached)" : "") + ". Run your test suite locally to write coverage or JUnit XML first.");
        return;
      }
      const formatCounts = new Map();
      for (const item of found.reports) {
        formatCounts.set(item.format, (formatCounts.get(item.format) || 0) + 1);
      }
      const canCompare = [...formatCounts.values()].some(n => n >= 2);
      const items = found.reports.map((item, index) => ({
        label: item.relPath,
        description: item.label + " (" + Math.max(1, Math.round(item.size / 1024)) + " KiB)",
        detail: "Inspect this single saved report locally (no baseline assumed).",
        action: "single",
        index
      }));
      if (canCompare) {
        items.unshift({
          label: "$(git-compare) Compare two discovered reports (explicit baseline & candidate)",
          description: "Choose baseline first, then candidate of the same format",
          detail: "CoverWhy never guesses which report is older or newer; you pick both files explicitly.",
          action: "compare"
        });
      }
      const pickedItem = await win.showQuickPick(items, {
        title: "Discovered saved reports (" + found.reports.length + (found.partial ? ", scan partial" : "") + ")",
        placeHolder: "Choose one report to inspect, or explicitly compare two reports of the same format"
      });
      if (!pickedItem || ticket !== generation || !localSession()) return;
      if (pickedItem.action === "compare") {
        const pairable = found.reports.filter(r => (formatCounts.get(r.format) || 0) >= 2);
        const basePick = await win.showQuickPick(
          pairable.map((item, index) => ({
            label: item.relPath,
            description: item.label + " (" + Math.max(1, Math.round(item.size / 1024)) + " KiB)",
            detail: "Select as BASELINE (older run)",
            index
          })),
          { title: "Step 1 of 2: Choose baseline (older) report", placeHolder: "Select the older saved report" }
        );
        if (!basePick || !Number.isInteger(basePick.index) || basePick.index < 0 || basePick.index >= pairable.length || ticket !== generation || !localSession()) return;
        const baseReport = pairable[basePick.index];
        const candidates = pairable.filter(r => r.format === baseReport.format && r.fullPath !== baseReport.fullPath);
        const headPick = await win.showQuickPick(
          candidates.map((item, index) => ({
            label: item.relPath,
            description: item.label + " (" + Math.max(1, Math.round(item.size / 1024)) + " KiB)",
            detail: "Select as CANDIDATE (newer run, same format: " + baseReport.label + ")",
            index
          })),
          { title: "Step 2 of 2: Choose candidate (newer) report", placeHolder: "Select the newer saved report of matching format" }
        );
        if (!headPick || !Number.isInteger(headPick.index) || headPick.index < 0 || headPick.index >= candidates.length || ticket !== generation || !localSession()) return;
        const headReport = candidates[headPick.index];
        const routeId = baseReport.format === "junit" ? "tests" : "coverage";
        await executeSelected(routeId, [baseReport.fullPath, headReport.fullPath], ticket);
        return;
      }
      if (!Number.isInteger(pickedItem.index) || pickedItem.index < 0 || pickedItem.index >= found.reports.length) return;
      const chosenReport = found.reports[pickedItem.index];
      await executeSelected(chosenReport.routeId, [chosenReport.fullPath], ticket);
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
  async function copy(markdown = false) {
    if (!localSession()) return;
    const current = result;
    if (!current) { win.showInformationMessage("Open a local diagnostic review first."); return; }
    const text = markdown ? services.summaryMarkdown(current) : services.summaryText(current);
    const action = markdown ? "Copy Markdown summary" : "Copy summary";
    const choice = await win.showWarningMessage(markdown ? "Copy this advisory Markdown summary to the clipboard?" : "Copy this advisory summary to the clipboard?",
      { modal: true, detail: text + "\n\nReview before sharing; counts and observations can still be private." }, action);
    if (choice === action && current === result && localSession()) {
      await vscode.env.clipboard.writeText(text);
      win.showInformationMessage(markdown ? "Markdown summary copied. Nothing was submitted." : "Summary copied. Nothing was submitted.");
    }
  }
  async function openLocation() {
    if (!localSession()) return;
    const current = result;
    if (!current) {
      win.showInformationMessage("Open a local review first: choose CoverWhy: Review Saved Reports or CoverWhy: Discover Saved Reports in Workspace from the Command Palette.");
      return;
    }
    if (!current.locations.length) {
      win.showInformationMessage("No reported source-file hints are available from this review. Absence of a source hint does not establish coverage or complete test execution. Review a saved coverage report or a supported saved log with relative path hints.");
      return;
    }
    try {
      const folders = ws.workspaceFolders || [];
      if (!folders.length) { win.showInformationMessage("Open a trusted local workspace to validate source locations."); return; }
      const folder = folders.length === 1 ? folders[0] : await win.showWorkspaceFolderPick({ placeHolder: "Choose the workspace containing this reported path" });
      if (!folder || current !== result || !localSession()) return;
      const root = localUri(folder.uri);
      const coordinate = loc => loc.line === null || loc.line === undefined
        ? "File hint (no line supplied)"
        : "Reported line " + loc.line + (loc.column === null || loc.column === undefined ? "" : ", column " + loc.column);
      const options = current.locations.map((loc, index) => ({
        label: "Reported location " + (index + 1), description: coordinate(loc), index
      }));
      options.push({
        label: "Show private relative paths for this selection only",
        detail: "Reveal searchable report-relative paths in a local picker, not in the review panel or copied summary.",
        action: "revealPaths"
      });
      let selected = await win.showQuickPick(options, {
        title: "Select a private reported path hint", placeHolder: "Choose a numbered hint or explicitly reveal relative paths"
      });
      if (!selected || current !== result || !localSession()) return;
      if (selected.action === "revealPaths") {
        // Deliberate local-only reveal; still separate from opening a file and
        // never a proof of revision match or covered source coordinates.
        const revealed = current.locations.map((loc, index) => ({
          label: "Reported location " + (index + 1), description: loc.path,
          detail: coordinate(loc) + "; current file revision unverified", index
        }));
        selected = await win.showQuickPick(revealed, {
          title: "Private reported paths (current file revision unverified)",
          placeHolder: "Search or select a reported relative path", matchOnDescription: true, matchOnDetail: true
        });
      }
      if (!selected || !Number.isInteger(selected.index) || selected.index < 0 || selected.index >= current.locations.length ||
          current !== result || !localSession()) return;
      const loc = current.locations[selected.index];
      const validated = await services.validateLocation(root, loc.path, loc.line, loc.column);
      const consent = await win.showWarningMessage("Inspect this verified local file?",
        { modal: true, detail: validated.path + (validated.line ? ":" + validated.line : "") +
          "\nThe reported path was checked against the selected workspace. This is not proof it is the same revision or location from the originating report." }, "Open local file");
      if (consent !== "Open local file" || current !== result || !localSession()) return;
      const fresh = await services.validateLocation(root, loc.path, loc.line, loc.column);
      if (fresh.path !== validated.path) throw new backend.PreviewError("unsafe_location");
      if (current !== result || !localSession()) return;
      const document = await ws.openTextDocument(vscode.Uri.file(fresh.path));
      const showOptions = { preview: true };
      if (fresh.line !== null && fresh.line <= document.lineCount) {
        const line = fresh.line - 1, col = fresh.column === null ? 0 : Math.min(fresh.column - 1, document.lineAt(line).text.length);
        showOptions.selection = new vscode.Range(line, col, line, col);
      } else if (fresh.line !== null) {
        win.showInformationMessage("Recorded line was not present in this file; opening without a location selection.");
      }
      if (current === result && localSession()) await win.showTextDocument(document, showOptions);
    } catch (error) { notify(error); }
  }
  const commands = {
    start: analyze, discoverReports, importReport, configureBackend: configure,
    copySummary: async () => { try { await copy(); } catch (e) { notify(e); } },
    copyMarkdownSummary: async () => { try { await copy(true); } catch (e) { notify(e); } },
    openLocation,
    clear: () => { generation++; if (controller) controller.abort(); clear(); }
  };
  for (const [name, fn] of Object.entries(commands)) {
    // Ignore command invocation arguments. All paths and choices come from UI.
    context.subscriptions.push(vscode.commands.registerCommand(CONFIG + "." + name, () => fn()));
  }
  const lifetime = { dispose() { disposed = true; generation++; if (controller) controller.abort(); clear(); } };
  context.subscriptions.push(lifetime);
  return lifetime;
}

module.exports = { activate, activateWith };
