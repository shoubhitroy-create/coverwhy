"use strict";

const fs = require("node:fs");
const fsp = fs.promises;
const path = require("node:path");
const { spawn } = require("node:child_process");

const INPUT_BYTES = 16 * 1024 * 1024;
const REPORT_BYTES = 2 * 1024 * 1024;
const STDERR_BYTES = 64 * 1024;
const TIMEOUT_MS = 30_000;
const VERSION_TIMEOUT_MS = 10_000;
const MAX_PATH = 4096;
const CONTROL = /[\u0000-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069]/u;
const SOURCE_SUFFIX = /\.(?:py|pyi|go|rs|c|h|cc|cpp|cxx|hpp|hxx|m|mm|java|kt|kts|cs|fs|fsx|vb|scala|swift|rb|php|pl|pm|lua|r|R|sql|sh|bash|zsh|ps1|ts|tsx|js|jsx|mjs|cjs|mts|cts|dart|vue|svelte|html|css|scss)$/iu;
const DEVICE = /^(con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³])(?:\.|$)/iu;
const SEMVER_RE = /(?:^|[\sv])(\d+\.\d+\.\d+)(?:[-+][0-9A-Za-z.-]+)?(?:\s|$)/m;

const DISCOVERY_SKIP_DIRS = new Set([
  ".git", ".hg", ".svn", "node_modules", ".venv", "venv", "env",
  "__pycache__", ".tox", ".nox", ".mypy_cache", ".ruff_cache",
  ".pytest_cache", ".cache", "secrets", ".secrets", ".ssh", ".aws",
  ".idea", ".vscode", ".vscode-test", "dist", "out", "obj"
]);
const DISCOVERY_SECRET_NAME = /(?:^|[._-])(?:env|pem|key|p12|pfx|jks|keystore|kdbx|secret|secrets|credential|credentials|token|tokens|kubeconfig|id_rsa|id_ed25519|npmrc|pypirc|netrc|passwd|password)(?:$|[._-])/iu;
const DISCOVERY_SKIP_BASENAME = /^(?:package|package-lock|tsconfig|jsconfig|composer|appsettings(?:\.[^.]+)?|settings|launch|tasks|extensions|pom|build|gradle|project|nuget)\.?(?:json|xml|config)?$/iu;
const DISCOVERY_REPORT_EXT = /\.(?:out|cov|info|lcov|json|xml|junit|cobertura)$/iu;

const ROUTES = Object.freeze({
  coverageSingle: { label: "Inspect one coverage report", module: "coverwhy", cliTool: "coverwhy", kind: "coverageSingle", inputs: ["saved coverage report"], prefix: [], flags: ["--json"] },
  coverage: { label: "Why did coverage change?", module: "coverwhy", cliTool: "coverwhy", kind: "coverage", inputs: ["baseline coverage report", "candidate coverage report"], prefix: [], flags: ["--explain", "--json"] },
  testsDiagnose: { label: "Diagnose one JUnit XML test run", module: "testhealth", cliTool: "coverwhy-tests", kind: "testsDiagnose", inputs: ["saved JUnit XML report"], prefix: ["diagnose"], flags: ["--json"] },
  tests: { label: "What changed in test outcomes?", module: "testhealth", cliTool: "coverwhy-tests", kind: "tests", inputs: ["baseline JUnit XML report", "candidate JUnit XML report"], prefix: [], flags: ["--json"] },
  quality: { label: "What changed in lint findings?", module: "coverwhy_quality", cliTool: null, kind: "quality", inputs: ["baseline SARIF, ESLint or Ruff JSON", "candidate SARIF, ESLint or Ruff JSON"], prefix: [], flags: ["--json"] },
  log: { label: "What signals appear in this CI log?", module: "coverwhy_logs", cliTool: null, kind: "log", inputs: ["saved CI job log"], prefix: ["diagnose"], flags: ["--json"] },
  logCompare: { label: "What signals changed between two logs?", module: "coverwhy_logs", cliTool: null, kind: "logCompare", inputs: ["baseline CI job log", "candidate CI job log"], prefix: ["compare"], flags: ["--json"] },
  locations: { label: "Locate source diagnostics in a saved log (private path hints)", module: "log_locations", cliTool: null, kind: "locations", inputs: ["saved CI job log"], prefix: [], flags: ["--show-paths", "--json"], privatePaths: true },
  package: { label: "What changed in shipped package contents?", module: "coverwhy_package_artifacts", cliTool: null, kind: "package", inputs: ["baseline wheel or npm archive", "candidate wheel or npm archive"], prefix: ["compare"], flags: ["--json"] },
});

class PreviewError extends Error {
  constructor(code) { super(code); this.name = "PreviewError"; this.code = code; }
}
function fail(code) { throw new PreviewError(code); }

function localAbsolute(value, flavor = process.platform === "win32" ? "win32" : "posix") {
  if (typeof value !== "string" || !value || value.length > MAX_PATH || CONTROL.test(value) || /[\uD800-\uDFFF]/u.test(value)) fail("unsafe_path");
  if (/^[a-z][a-z0-9+.-]*:\/\//iu.test(value) || /^[\\/]{2}/u.test(value)) fail("unsafe_path");
  if (flavor === "win32") {
    if (!/^[a-z]:[\\/]/iu.test(value) || /[:*?"<>|]/u.test(value.slice(2))) fail("unsafe_path");
    for (const part of value.slice(3).split(/[\\/]/u)) {
      if (part === "." || part === ".." || (part && (DEVICE.test(part) || /[. ]$/u.test(part)))) fail("unsafe_path");
    }
  } else {
    if (!value.startsWith("/") || value.includes("\\") || value.split("/").some(p => p === "." || p === "..")) fail("unsafe_path");
  }
  return value;
}

function relativeLocation(value) {
  if (typeof value !== "string" || !value || value.length > 1024 || CONTROL.test(value) || /[\uD800-\uDFFF]/u.test(value) ||
      /^[\\/]/u.test(value) || /[:*?"<>|]/u.test(value)) fail("unsafe_location");
  const parts = value.split(/[\\/]/u);
  if (parts.some(p => !p || p.startsWith(".") || DEVICE.test(p) || /[. ]$/u.test(p)) ||
      !SOURCE_SUFFIX.test(parts[parts.length - 1])) fail("unsafe_location");
  return parts;
}

function samePath(a, b) {
  const left = path.normalize(a), right = path.normalize(b);
  return process.platform === "win32" ? left.toLowerCase() === right.toLowerCase() : left === right;
}
function within(root, target, paths = path) {
  const rel = paths.relative(root, target);
  return rel !== "" && !paths.isAbsolute(rel) && rel !== ".." && !rel.startsWith(".." + paths.sep);
}

async function realDirectory(filename) {
  localAbsolute(filename);
  try {
    const real = await fsp.realpath(filename);
    localAbsolute(real);
    if (!(await fsp.lstat(real)).isDirectory()) fail("unsafe_path");
    return real;
  } catch (err) { if (err instanceof PreviewError) throw err; fail("unsafe_path"); }
}
async function regularFile(filename, { maxBytes = INPUT_BYTES, allowSymlink = false } = {}) {
  localAbsolute(filename);
  try {
    const initial = await fsp.lstat(filename);
    if (!(initial.isFile() || allowSymlink && initial.isSymbolicLink())) fail("unsafe_path");
    const real = await fsp.realpath(filename);
    localAbsolute(real);
    if (!allowSymlink && !samePath(real, filename)) fail("unsafe_path");
    const info = await fsp.lstat(real);
    if (!info.isFile() || info.size > maxBytes || info.size < 0) fail("unsafe_path");
    return { real, info };
  } catch (err) { if (err instanceof PreviewError) throw err; fail("unsafe_path"); }
}

function fixedArguments(id, files) {
  const route = Object.hasOwn(ROUTES, id) ? ROUTES[id] : undefined;
  if (!route || !Array.isArray(files) || files.length !== route.inputs.length) fail("unsupported_workflow");
  files.forEach(f => localAbsolute(f));
  return { module: route.module, cliTool: route.cliTool, args: [...route.prefix, ...files, ...route.flags] };
}

async function nativeInterpreter(filename, { allowPosixScript = false } = {}) {
  // Avoid accidentally selecting a shell/script wrapper on Windows.
  // On POSIX, installed pip console_scripts are executable #! Python scripts.
  let h;
  try {
    h = await fsp.open(filename, fs.constants.O_RDONLY | (fs.constants.O_NOFOLLOW || 0) | (fs.constants.O_NONBLOCK || 0));
    const info = await h.stat();
    const magic = Buffer.alloc(4);
    if (!info.isFile() || (await h.read(magic, 0, 4, 0)).bytesRead !== 4) fail("backend_unavailable");
    const hex = magic.toString("hex");
    const supported = process.platform === "win32" ? hex.startsWith("4d5a") :
      process.platform === "darwin" ? (["feedface", "cefaedfe", "feedfacf", "cffaedfe", "cafebabe", "bebafeca", "cafebabf", "bfbafeca"].includes(hex) || (allowPosixScript && hex.startsWith("2321"))) :
        (hex === "7f454c46" || (allowPosixScript && hex.startsWith("2321")));
    if (!supported) fail("backend_unavailable");
  } catch (_) { fail("backend_unavailable"); }
  finally { if (h) await h.close(); }
}

function backendMode(settings) {
  if (!settings || typeof settings !== "object") return null;
  if (settings.mode === "cli" || (!settings.mode && settings.cliPath && !settings.sourceRoot)) return "cli";
  if (settings.mode === "source" || (settings.pythonPath && settings.sourceRoot)) return "source";
  return null;
}

function parseVersionString(text) {
  const m = SEMVER_RE.exec(String(text || ""));
  return m ? m[1] : null;
}

function compareSemver(a, b) {
  const pa = a.split(".").map(Number), pb = b.split(".").map(Number);
  for (let i = 0; i < 3; i++) {
    if ((pa[i] || 0) !== (pb[i] || 0)) return (pa[i] || 0) - (pb[i] || 0);
  }
  return 0;
}

async function detectCliVersion(cliExe, cwd, signal, runFn = runProcess) {
  const out = await runFn(cliExe, ["--version"], {
    cwd, signal, timeoutMs: VERSION_TIMEOUT_MS, stdoutLimit: 4096, stderrLimit: 4096
  });
  const version = parseVersionString(out.toString("utf-8"));
  if (!version) fail("backend_unavailable");
  return version;
}

async function validatedBackend(settings, module, routeId = null, { detectVersion = detectCliVersion, probeVersion = true, signal } = {}) {
  const mode = backendMode(settings);
  if (!mode) fail("backend_not_configured");
  if (!Object.values(ROUTES).some(route => route.module === module)) fail("unsupported_workflow");
  if (mode === "cli") {
    const route = routeId && Object.hasOwn(ROUTES, routeId) ? ROUTES[routeId] : Object.values(ROUTES).find(r => r.module === module);
    if (!route || !route.cliTool) fail("cli_route_unavailable");
    if (!settings.cliPath) fail("backend_not_configured");
    try {
      const { real: cliExe } = await regularFile(settings.cliPath, { maxBytes: 256 * 1024 * 1024, allowSymlink: true });
      if (process.platform === "win32" && path.extname(cliExe).toLowerCase() !== ".exe") fail("backend_unavailable");
      await nativeInterpreter(cliExe, { allowPosixScript: true });
      const cliDir = await realDirectory(path.dirname(cliExe));
      const base = path.basename(cliExe).toLowerCase();
      if (!/^coverwhy(?:\.exe)?$/iu.test(base)) fail("backend_unavailable");
      let targetExe = cliExe;
      if (route.cliTool !== "coverwhy") {
        const siblingName = route.cliTool + (process.platform === "win32" ? ".exe" : "");
        const candidate = path.join(cliDir, siblingName);
        const { real: sib } = await regularFile(candidate, { maxBytes: 256 * 1024 * 1024, allowSymlink: true });
        if (!within(cliDir, sib) && !samePath(path.dirname(sib), cliDir)) fail("backend_unavailable");
        await nativeInterpreter(sib, { allowPosixScript: true });
        targetExe = sib;
      }
      // A #! console-script or even a native executable can run arbitrary
      // code under --version. The UI uses non-executing preflight to show
      // canonical paths before the explicit trust/diagnostic confirmation.
      const version = probeVersion ? await detectVersion(cliExe, cliDir, signal) : null;
      if (probeVersion && routeId === "testsDiagnose" && compareSemver(version, "0.8.0") < 0) fail("cli_version_unsupported");
      return { mode: "cli", cliPath: cliExe, executable: targetExe, cwd: cliDir, version };
    } catch (err) {
      if (err instanceof PreviewError && ["unsupported_workflow", "cli_route_unavailable", "cli_version_unsupported", "cancelled"].includes(err.code)) throw err;
      fail("backend_unavailable");
    }
  }
  if (!settings.pythonPath || !settings.sourceRoot) fail("backend_not_configured");
  try {
    const root = await realDirectory(settings.sourceRoot);
    const { real: python } = await regularFile(settings.pythonPath, { maxBytes: 256 * 1024 * 1024, allowSymlink: true });
    if (process.platform === "win32" && path.extname(python).toLowerCase() !== ".exe") fail("backend_unavailable");
    await nativeInterpreter(python);
    const moduleFile = path.join(root, module + ".py");
    const { real: source } = await regularFile(moduleFile);
    if (!within(root, source) || !samePath(source, moduleFile)) fail("backend_unavailable");
    return { mode: "source", root, python, source };
  } catch (err) {
    if (err instanceof PreviewError && err.code === "unsupported_workflow") throw err;
    fail("backend_unavailable");
  }
}

// Fixed bootstrap; no interpolation of project paths, user arguments, input text or module names.
// The selected checkout and interpreter are trusted by the user. -I/-S excludes ambient site/PYTHONPATH.
const BOOTSTRAP = "import runpy,sys; root,entry=sys.argv[1:3]; sys.path.insert(0,root); sys.argv=[entry]+sys.argv[3:]; runpy.run_path(entry,run_name='__main__')";
function processEnv(platform = process.platform, source = process.env) {
  const env = { LANG: "C.UTF-8", LC_ALL: "C.UTF-8" };
  if (platform === "win32") {
    for (const name of ["SystemRoot", "WINDIR"]) {
      const key = Object.keys(source).find(k => k.toLowerCase() === name.toLowerCase());
      if (key && typeof source[key] === "string") env[name] = source[key];
    }
    // On Windows, Node/libuv inherits the parent PATH when env omits PATH.
    // Explicitly setting PATH="" suppresses ambient PATH inheritance while
    // keeping explicit absolute executables runnable (not a full OS sandbox).
    env.PATH = "";
  }
  return env;
}

function runProcess(executable, args, options = {}) {
  const { cwd, signal, timeoutMs = TIMEOUT_MS, stdoutLimit = REPORT_BYTES, stderrLimit = STDERR_BYTES, spawnFn = spawn } = options;
  if (signal && signal.aborted) return Promise.reject(new PreviewError("cancelled"));
  return new Promise((resolve, reject) => {
    let child, timer, grace, finished = false, reason = null, total = 0, errTotal = 0;
    const chunks = [];
    function settle(error, value) {
      if (finished) return;
      finished = true;
      clearTimeout(timer); clearTimeout(grace);
      if (signal) signal.removeEventListener("abort", abort);
      if (error) reject(new PreviewError(error)); else resolve(value);
    }
    function stop(code) {
      if (finished || reason) return;
      reason = code;
      chunks.length = 0;
      try { child.kill("SIGKILL"); } catch (_) { /* report cancellation/failure even if already closed */ }
      grace = setTimeout(() => settle(reason), 1500);
    }
    function abort() { stop("cancelled"); }
    try {
      child = spawnFn(executable, args, {
        cwd, env: processEnv(), shell: false, windowsHide: true,
        detached: false, stdio: ["ignore", "pipe", "pipe"]
      });
      child.on("error", () => settle(reason || "backend_unavailable"));
      child.stdout.on("error", () => stop("backend_failed"));
      child.stderr.on("error", () => stop("backend_failed"));
      child.stdout.on("data", data => {
        if (reason || finished) return;
        const b = Buffer.isBuffer(data) ? data : Buffer.from(data);
        total += b.length;
        if (total > stdoutLimit) stop("output_limit"); else chunks.push(b);
      });
      child.stderr.on("data", data => {
        if (reason || finished) return;
        errTotal += Buffer.byteLength(data);
        if (errTotal > stderrLimit) stop("output_limit");
      });
      child.on("close", (code) => {
        if (reason || code !== 0) settle(reason || "backend_failed");
        else settle(null, Buffer.concat(chunks, total));
      });
      if (signal) {
        signal.addEventListener("abort", abort, { once: true });
        if (signal.aborted) abort();
      }
      timer = setTimeout(() => stop("timeout"), timeoutMs);
    } catch (_) { if (child) stop("backend_failed"); else settle("backend_unavailable"); }
  });
}

async function runRoute(id, inputFiles, settings, signal) {
  const route = Object.hasOwn(ROUTES, id) ? ROUTES[id] : undefined;
  if (!route || !Array.isArray(inputFiles) || inputFiles.length !== route.inputs.length) fail("unsupported_workflow");
  const files = [];
  for (const filename of inputFiles) {
    if (signal && signal.aborted) fail("cancelled");
    files.push((await regularFile(filename)).real);
  }
  const invocation = fixedArguments(id, files);
  const backend = await validatedBackend(settings, invocation.module, id, { signal });
  if (backend.mode === "cli") {
    return runProcess(backend.executable, invocation.args, { cwd: backend.cwd, signal });
  }
  const argv = ["-I", "-B", "-S", "-X", "utf8", "-c", BOOTSTRAP, backend.root, backend.source, ...invocation.args];
  return runProcess(backend.python, argv, { cwd: backend.root, signal });
}

function sniffReportHeader(buf) {
  if (!buf || !buf.length) return null;
  // Reject binary NUL bytes in text report headers.
  const limit = Math.min(buf.length, 4096);
  for (let i = 0; i < limit; i++) {
    if (buf[i] === 0) return null;
  }
  const text = buf.subarray(0, limit).toString("utf-8").replace(/^\uFEFF/u, "").trimStart();
  if (!text) return null;
  if (/^mode:\s*(?:set|count|atomic)\r?\n/u.test(text)) return { format: "go", label: "Go coverprofile", routeId: "coverageSingle" };
  if (/^(?:TN:|SF:)/mu.test(text) && /(?:^|\n)(?:SF:|DA:|LF:|LH:|end_of_record)/mu.test(text)) {
    return { format: "lcov", label: "LCOV tracefile", routeId: "coverageSingle" };
  }
  if (text.startsWith("{")) {
    if (/"meta"\s*:/u.test(text) && (/"files"\s*:/u.test(text) || /"format"\s*:\s*[23]/u.test(text) || /"version"\s*:/u.test(text))) {
      return { format: "coverage-py", label: "coverage.py JSON", routeId: "coverageSingle" };
    }
    return null;
  }
  if (text.startsWith("<")) {
    const head = text.slice(0, 1200);
    if (/<(?:!DOCTYPE\s+coverage|coverage(?:\s|>))/iu.test(head)) return { format: "cobertura", label: "Cobertura XML", routeId: "coverageSingle" };
    if (/<(?:testsuites|testsuite)(?:\s|>|\/)/iu.test(head)) return { format: "junit", label: "JUnit XML", routeId: "testsDiagnose" };
  }
  return null;
}

async function discoverWorkspaceReports(rootFolder, options = {}) {
  const maxDepth = Number.isInteger(options.maxDepth) ? options.maxDepth : 5;
  const maxEntries = Number.isInteger(options.maxEntries) ? options.maxEntries : 2000;
  const maxProbes = Number.isInteger(options.maxProbes) ? options.maxProbes : 64;
  const maxMs = Number.isInteger(options.maxMs) ? options.maxMs : 2500;
  const root = await realDirectory(rootFolder);
  const started = Date.now();
  const reports = [];
  let entries = 0, probes = 0, partial = false, skipped = 0;

  async function walk(dir, relPrefix, depth) {
    if (partial) return;
    if (Date.now() - started > maxMs) { partial = true; return; }
    let dirents;
    try { dirents = await fsp.readdir(dir, { withFileTypes: true }); }
    catch (_) { skipped++; return; }
    dirents.sort((a, b) => a.name.localeCompare(b.name));
    for (const d of dirents) {
      if (partial) return;
      if (++entries > maxEntries || Date.now() - started > maxMs) { partial = true; return; }
      const name = d.name;
      if (!name || CONTROL.test(name) || DEVICE.test(name) || /[. ]$/u.test(name)) { skipped++; continue; }
      const full = path.join(dir, name);
      const rel = relPrefix ? relPrefix + "/" + name : name;
      let info;
      try { info = await fsp.lstat(full); } catch (_) { skipped++; continue; }
      if (info.isSymbolicLink()) { skipped++; continue; }
      if (info.isDirectory()) {
        if (name.startsWith(".") || DISCOVERY_SKIP_DIRS.has(name.toLowerCase())) { skipped++; continue; }
        if (depth >= maxDepth) { partial = true; continue; }
        await walk(full, rel, depth + 1);
      } else if (info.isFile()) {
        if (name.startsWith(".") || DISCOVERY_SECRET_NAME.test(name) || DISCOVERY_SKIP_BASENAME.test(name)) { skipped++; continue; }
        if (!DISCOVERY_REPORT_EXT.test(name)) continue;
        if (info.size === 0 || info.size > INPUT_BYTES) { skipped++; continue; }
        if (process.platform !== "win32" && info.nlink > 1) { skipped++; continue; }
        if (++probes > maxProbes) { partial = true; return; }
        let handle;
        try {
          handle = await fsp.open(full, fs.constants.O_RDONLY | (fs.constants.O_NOFOLLOW || 0) | (fs.constants.O_NONBLOCK || 0));
          const buf = Buffer.alloc(Math.min(4096, info.size));
          const rd = await handle.read(buf, 0, buf.length, 0);
          const detected = sniffReportHeader(buf.subarray(0, rd.bytesRead));
          if (detected) {
            const real = await fsp.realpath(full);
            if (within(root, real) && samePath(real, full)) {
              reports.push({ relPath: rel, fullPath: real, format: detected.format, label: detected.label, routeId: detected.routeId, size: info.size });
            }
          }
        } catch (_) { skipped++; }
        finally { if (handle) await handle.close(); }
      }
    }
  }
  await walk(root, "", 0);
  return { root, reports, partial, skipped, probes };
}

async function readBoundedJSONFile(filename) {
  const { real, info } = await regularFile(filename, { maxBytes: REPORT_BYTES });
  let handle;
  try {
    handle = await fsp.open(real, fs.constants.O_RDONLY | (fs.constants.O_NOFOLLOW || 0) | (fs.constants.O_NONBLOCK || 0));
    const opened = await handle.stat();
    if (!opened.isFile() || opened.dev !== info.dev || opened.ino !== info.ino || opened.size > REPORT_BYTES) fail("unsafe_path");
    const buffer = Buffer.alloc(REPORT_BYTES + 1);
    let total = 0;
    while (total < buffer.length) {
      const result = await handle.read(buffer, total, buffer.length - total, total);
      if (!result.bytesRead) break;
      total += result.bytesRead;
    }
    const end = await handle.stat();
    if (total > REPORT_BYTES || opened.size !== end.size || opened.mtimeMs !== end.mtimeMs ||
        opened.ctimeMs !== end.ctimeMs || total !== end.size) fail("report_limit");
    return buffer.subarray(0, total);
  } catch (err) { if (err instanceof PreviewError) throw err; fail("unsafe_path"); }
  finally { if (handle) await handle.close(); }
}

async function validateLocation(rootFolder, reportedPath, line = null, column = null) {
  const parts = relativeLocation(reportedPath);
  if (line !== null && (!Number.isSafeInteger(line) || line < 1 || line > 1_000_000)) fail("unsafe_location");
  if (column !== null && (!Number.isSafeInteger(column) || column < 1 || column > 1_000_000)) fail("unsafe_location");
  try {
    const root = await realDirectory(rootFolder);
    let candidate = root;
    for (const [i, part] of parts.entries()) {
      candidate = path.join(candidate, part);
      const info = await fsp.lstat(candidate);
      if (info.isSymbolicLink() || (i === parts.length - 1 ? !info.isFile() : !info.isDirectory())) fail("unsafe_location");
      if (i === parts.length - 1 && info.size > REPORT_BYTES) fail("unsafe_location");
    }
    const canonical = await fsp.realpath(candidate);
    if (!within(root, canonical) || !samePath(canonical, candidate)) fail("unsafe_location");
    return { path: canonical, line, column };
  } catch (_) { fail("unsafe_location"); }
}

module.exports = {
  PreviewError, ROUTES, INPUT_BYTES, REPORT_BYTES, TIMEOUT_MS, localAbsolute,
  relativeLocation, within, realDirectory, regularFile, fixedArguments,
  backendMode, parseVersionString, compareSemver, detectCliVersion, validatedBackend,
  processEnv, runProcess, runRoute, sniffReportHeader, discoverWorkspaceReports,
  readBoundedJSONFile, validateLocation
};
