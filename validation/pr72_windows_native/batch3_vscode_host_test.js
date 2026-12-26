"use strict";

/**
 * Real VS Code Extension Development Host acceptance runner for CoverWhy PR #72.
 * Executed directly inside desktop VS Code's Electron Extension Host process via:
 *   Code.exe --user-data-dir <tmp> --extensions-dir <tmp> --disable-workspace-trust
 *            --extensionDevelopmentPath=<repo>/editor/coverwhy-vscode
 *            --extensionTestsPath=<this-file> <repo>
 */

const fs = require("fs");
const path = require("path");
const vscode = require("vscode");

const REPO_ROOT = path.resolve(__dirname, "..", "..");
const EXT_ROOT = path.join(REPO_ROOT, "editor", "coverwhy-vscode");
const RESULTS_FILE = path.join(__dirname, "results", "batch3_native_vscode.json");
const GENUINE_DIR = path.resolve(REPO_ROOT, "..", "coverwhy-pr69", "validation", "product_platform_windows_ux", "fixtures", "genuine");

const backend = require(path.join(EXT_ROOT, "src", "backend.js"));
const reports = require(path.join(EXT_ROOT, "src", "report.js"));

async function run() {
  const checks = [];
  const rec = (id, title, passed, details) => {
    checks.push({ id, title, status: passed ? "PASS" : "FAIL", details });
  };

  const t0 = Date.now();
  const pyExe = process.env.COVERWHY_VSCODE_TEST_PYTHON || "";
  const codeCmd = process.env.COVERWHY_VSCODE_CODE_CMD || "";

  // VSC-01: Confirm real desktop VS Code Extension Development Host (not a mock)
  const isRealElectronHost = Boolean(
    vscode.version &&
    process.versions &&
    process.versions.electron &&
    vscode.workspace.isTrusted === true
  );
  rec(
    "VSC-01",
    "Real native desktop VS Code Extension Development Host active",
    isRealElectronHost,
    `vscode=${vscode.version}, electron=${process.versions.electron}, appName=${vscode.env.appName}, trusted=${vscode.workspace.isTrusted}`
  );

  // VSC-02: Extension discovery, activation, and all 6 contributed commands registered
  const ext = vscode.extensions.getExtension("coverwhy-local-preview.coverwhy-local-diagnostics-preview");
  let activated = false;
  if (ext) {
    await ext.activate();
    activated = ext.isActive;
  }
  const allCommands = await vscode.commands.getCommands(true);
  const expectedCmds = [
    "coverwhyPreview.start",
    "coverwhyPreview.importReport",
    "coverwhyPreview.configureBackend",
    "coverwhyPreview.copySummary",
    "coverwhyPreview.openLocation",
    "coverwhyPreview.clear",
  ];
  const missingCmds = expectedCmds.filter((c) => !allCommands.includes(c));
  rec(
    "VSC-02",
    "Extension activates cleanly & registers all 6 commands",
    Boolean(ext && activated && missingCmds.length === 0),
    `found=${Boolean(ext)}, isActive=${activated}, missing=${JSON.stringify(missingCmds)}`
  );

  // VSC-03: Isolated user setting storage & trusted local backend validation (.exe accepted, .cmd rejected)
  let cfgSaved = false;
  let validExeOk = false;
  let cmdWrapperRejected = false;
  try {
    const verified = await backend.validatedBackend({ pythonPath: pyExe, sourceRoot: REPO_ROOT }, "coverwhy");
    validExeOk = Boolean(verified.python && verified.root);
    const cfg = vscode.workspace.getConfiguration("coverwhyPreview");
    await cfg.update(
      "backend",
      { pythonPath: verified.python, sourceRoot: verified.root },
      vscode.ConfigurationTarget.Global
    );
    const stored = vscode.workspace.getConfiguration("coverwhyPreview").inspect("backend")?.globalValue;
    cfgSaved = Boolean(stored && stored.pythonPath === verified.python && stored.sourceRoot === verified.root);
  } catch (err) {
    validExeOk = false;
  }
  try {
    await backend.validatedBackend({ pythonPath: codeCmd, sourceRoot: REPO_ROOT }, "coverwhy");
    cmdWrapperRejected = false;
  } catch (err) {
    cmdWrapperRejected = err instanceof backend.PreviewError;
  }
  rec(
    "VSC-03",
    "Trusted local Python .exe validated & saved in isolated profile; .cmd script wrapper rejected",
    validExeOk && cfgSaved && cmdWrapperRejected,
    `validExeOk=${validExeOk}, cfgSaved=${cfgSaved}, cmdWrapperRejected=${cmdWrapperRejected}`
  );

  // VSC-04: Saved diagnostic JSON import (coverage-result.json & pr-health-result.json) + real WebviewPanel render
  let importOk = false;
  let webviewOk = false;
  try {
    const covData = await backend.readBoundedJSONFile(path.join(EXT_ROOT, "examples", "coverage-result.json"));
    const covModel = reports.projectReport(covData, null, true);
    const prData = await backend.readBoundedJSONFile(path.join(EXT_ROOT, "examples", "pr-health-result.json"));
    const prModel = reports.projectReport(prData, null, true);
    const html = reports.renderHtml(prModel);
    const panel = vscode.window.createWebviewPanel(
      "coverwhyPreview.validation",
      "CoverWhy Validation Host",
      vscode.ViewColumn.Beside,
      { enableScripts: false, enableCommandUris: false, localResourceRoots: [] }
    );
    panel.webview.html = html;
    webviewOk = panel.visible !== undefined && html.includes("Content-Security-Policy") && html.includes("default-src 'none'");
    panel.dispose();
    importOk = Boolean(covModel && prModel && reports.summaryText(covModel).length > 20 && reports.summaryText(prModel).length > 20);
  } catch (err) {
    importOk = false;
  }
  rec(
    "VSC-04",
    "Import saved coverage & PR-health JSON + render read-only CSP WebviewPanel in real host",
    importOk && webviewOk,
    `importOk=${importOk}, webviewOk=${webviewOk}`
  );

  // VSC-05: Execute live backend route (coverage comparison) via real Python 3.13 from inside VS Code host
  let liveCovOk = false;
  let liveCovSummary = "";
  try {
    const out = await backend.runRoute(
      "coverage",
      [path.join(REPO_ROOT, "examples", "base.out"), path.join(REPO_ROOT, "examples", "head.out")],
      { pythonPath: pyExe, sourceRoot: REPO_ROOT },
      new AbortController().signal
    );
    const model = reports.projectReport(out, backend.ROUTES.coverage.kind, false);
    liveCovSummary = reports.summaryText(model);
    liveCovOk = liveCovSummary.length > 20 && model.locations.length >= 1;
  } catch (err) {
    liveCovSummary = String(err);
  }
  rec(
    "VSC-05",
    "Live backend coverage route via real Python 3.13 inside VS Code host",
    liveCovOk,
    `ok=${liveCovOk}, summary_preview=${liveCovSummary.slice(0, 120)}`
  );

  // VSC-06: Execute live backend route on genuine local Ruff SARIF & genuine pytest CI log
  let liveQualityOk = false;
  let liveLogOk = false;
  try {
    const qOut = await backend.runRoute(
      "quality",
      [path.join(GENUINE_DIR, "base-ruff.sarif.json"), path.join(GENUINE_DIR, "head-ruff.sarif.json")],
      { pythonPath: pyExe, sourceRoot: REPO_ROOT },
      new AbortController().signal
    );
    const qModel = reports.projectReport(qOut, backend.ROUTES.quality.kind, false);
    liveQualityOk = Boolean(qModel && reports.summaryText(qModel).length > 10);
  } catch (err) {
    liveQualityOk = false;
  }
  try {
    const lOut = await backend.runRoute(
      "log",
      [path.join(GENUINE_DIR, "head-pytest-ci.log")],
      { pythonPath: pyExe, sourceRoot: REPO_ROOT },
      new AbortController().signal
    );
    const lModel = reports.projectReport(lOut, backend.ROUTES.log.kind, false);
    liveLogOk = Boolean(lModel && reports.summaryText(lModel).length > 10);
  } catch (err) {
    liveLogOk = false;
  }
  rec(
    "VSC-06",
    "Live backend quality (genuine Ruff SARIF) & ci_log (genuine pytest log) routes",
    liveQualityOk && liveLogOk,
    `liveQualityOk=${liveQualityOk}, liveLogOk=${liveLogOk}`
  );

  // VSC-07: Cancellation via real AbortController
  let cancelledOk = false;
  try {
    const ac = new AbortController();
    ac.abort();
    await backend.runRoute(
      "coverage",
      [path.join(REPO_ROOT, "examples", "base.out"), path.join(REPO_ROOT, "examples", "head.out")],
      { pythonPath: pyExe, sourceRoot: REPO_ROOT },
      ac.signal
    );
  } catch (err) {
    cancelledOk = err instanceof backend.PreviewError && err.code === "cancelled";
  }
  rec(
    "VSC-07",
    "Cancellation via AbortController aborts cleanly with PreviewError('cancelled')",
    cancelledOk,
    `cancelledOk=${cancelledOk}`
  );

  // VSC-08: Source navigation security boundaries + real openTextDocument on valid file
  let validNavOk = false;
  let traversalBlocked = false;
  let envFileBlocked = false;
  let absPathBlocked = false;
  try {
    const vloc = await backend.validateLocation(REPO_ROOT, "coverwhy.py", 1, 1);
    const doc = await vscode.workspace.openTextDocument(vscode.Uri.file(vloc.path));
    validNavOk = doc.lineCount > 10;
  } catch (_) {
    validNavOk = false;
  }
  for (const [label, badPath] of [
    ["traversal", "../outside.py"],
    ["env", ".env"],
    ["abs", "C:\\Windows\\System32\\drivers\\etc\\hosts"],
  ]) {
    try {
      await backend.validateLocation(REPO_ROOT, badPath, 1, 1);
    } catch (err) {
      const blocked = err instanceof backend.PreviewError && err.code === "unsafe_location";
      if (label === "traversal") traversalBlocked = blocked;
      if (label === "env") envFileBlocked = blocked;
      if (label === "abs") absPathBlocked = blocked;
    }
  }
  rec(
    "VSC-08",
    "Source navigation opens valid workspace file & blocks traversal, .env, and absolute paths",
    validNavOk && traversalBlocked && envFileBlocked && absPathBlocked,
    `validNavOk=${validNavOk}, traversalBlocked=${traversalBlocked}, envFileBlocked=${envFileBlocked}, absPathBlocked=${absPathBlocked}`
  );

  // VSC-09: Invalid input recovery (malformed JSON & unsupported JSON shape)
  const tmpBad = path.join(REPO_ROOT, "validation", "pr72_windows_native", "results", "_tmp_bad.json");
  const tmpUnsupported = path.join(REPO_ROOT, "validation", "pr72_windows_native", "results", "_tmp_unsupported.json");
  fs.mkdirSync(path.dirname(tmpBad), { recursive: true });
  fs.writeFileSync(tmpBad, '{"broken": [', "utf8");
  fs.writeFileSync(tmpUnsupported, '{"hello": "world"}', "utf8");
  let malformedRejected = false;
  let unsupportedRejected = false;
  try {
    const rawBad = await backend.readBoundedJSONFile(tmpBad);
    reports.projectReport(rawBad, null, true);
  } catch (err) {
    malformedRejected = err instanceof backend.PreviewError && err.code === "invalid_report";
  }
  try {
    const obj = await backend.readBoundedJSONFile(tmpUnsupported);
    reports.projectReport(obj, null, true);
  } catch (err) {
    unsupportedRejected = err instanceof backend.PreviewError && err.code === "unsupported_report";
  }
  fs.unlinkSync(tmpBad);
  fs.unlinkSync(tmpUnsupported);
  rec(
    "VSC-09",
    "Invalid input recovery rejects malformed JSON & unrecognized report shapes cleanly",
    malformedRejected && unsupportedRejected,
    `malformedRejected=${malformedRejected}, unsupportedRejected=${unsupportedRejected}`
  );

  // VSC-10: Clear command executes cleanly in real host without error
  let clearOk = false;
  try {
    await vscode.commands.executeCommand("coverwhyPreview.clear");
    clearOk = true;
  } catch (_) {
    clearOk = false;
  }
  rec("VSC-10", "coverwhyPreview.clear command executes cleanly in real host", clearOk, `clearOk=${clearOk}`);

  const payload = {
    candidate_sha: "8a2ed91a3e4dd0d042b447a6d9e122b21bf40f9a",
    candidate_tree: "91a857dabe06faf34439926dc9fe4c2e0be532ec",
    vscode_version: vscode.version,
    electron_version: process.versions.electron,
    elapsed_ms: Date.now() - t0,
    passed: checks.filter((c) => c.status === "PASS").length,
    total: checks.length,
    checks,
  };
  fs.mkdirSync(path.dirname(RESULTS_FILE), { recursive: true });
  fs.writeFileSync(RESULTS_FILE, JSON.stringify(payload, null, 2) + "\n", "utf8");

  if (payload.passed !== payload.total) {
    throw new Error(`VS Code host acceptance failed: ${payload.passed}/${payload.total}`);
  }
}

module.exports = { run };
