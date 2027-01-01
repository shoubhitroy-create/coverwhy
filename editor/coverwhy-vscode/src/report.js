"use strict";

const { TextDecoder } = require("node:util");
const { PreviewError, REPORT_BYTES, relativeLocation } = require("./backend");

const MAX_NODES = 150_000;
const MAX_DEPTH = 48;
const MAX_STRING = 65_536;
const MAX_LOCATIONS = 60;
const NON_INTEGER = Symbol("non-integer JSON numeric literal");
const PRIVACY = "Local advisory review. Saved observations only; completeness, runtime cause and merge safety are not established. Names, paths and producer text are withheld from the panel and copy summary; even counts may be private.";
function invalid() { throw new PreviewError("invalid_report"); }

// Bounded strict parser for untrusted report JSON; no duplicate keys, infinite
// numbers or prototype lookups. Only a narrow producer projection is displayed.
function decodeReport(buffer) {
  if (!Buffer.isBuffer(buffer) || buffer.length > REPORT_BYTES) throw new PreviewError("report_limit");
  let text;
  try { text = new TextDecoder("utf-8", { fatal: true }).decode(buffer); } catch (_) { invalid(); }
  let pos = 0, nodes = 0;
  function space() { while (pos < text.length && /[ \t\r\n]/u.test(text[pos])) pos++; }
  function string() {
    if (text[pos] !== '"') invalid();
    const start = pos++;
    while (pos < text.length) {
      const c = text[pos++];
      if (c === '"') {
        if (pos - start > MAX_STRING * 6 + 2) invalid();
        let value;
        try { value = JSON.parse(text.slice(start, pos)); } catch (_) { invalid(); }
        if (value.length > MAX_STRING) invalid();
        return value;
      }
      if (c === "\\") pos++;
      else if (c.charCodeAt(0) < 32) invalid();
    }
    invalid();
  }
  const number = /-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?/y;
  function value(depth) {
    if (++nodes > MAX_NODES || depth > MAX_DEPTH) throw new PreviewError("report_limit");
    space();
    const c = text[pos];
    if (c === '"') return string();
    if (c === "{") {
      const object = Object.create(null);
      pos++; space();
      if (text[pos] === "}") { pos++; return object; }
      while (true) {
        space(); const key = string();
        if (Object.hasOwn(object, key) || ++nodes > MAX_NODES) invalid();
        space(); if (text[pos++] !== ":") invalid();
        object[key] = value(depth + 1);
        space(); const separator = text[pos++];
        if (separator === "}") return object;
        if (separator !== ",") invalid();
      }
    }
    if (c === "[") {
      const array = [];
      pos++; space();
      if (text[pos] === "]") { pos++; return array; }
      while (true) {
        array.push(value(depth + 1));
        space(); const separator = text[pos++];
        if (separator === "]") return array;
        if (separator !== ",") invalid();
      }
    }
    for (const [token, parsed] of [["true", true], ["false", false], ["null", null]]) {
      if (text.startsWith(token, pos)) { pos += token.length; return parsed; }
    }
    number.lastIndex = pos;
    const match = number.exec(text);
    if (match) {
      pos = number.lastIndex;
      const n = Number(match[0]);
      if (!Number.isFinite(n)) invalid();
      return /[.eE]/u.test(match[0]) ? NON_INTEGER : n;
    }
    invalid();
  }
  const result = value(0);
  space();
  if (pos !== text.length || !obj(result)) invalid();
  return result;
}

function obj(value) { return value !== null && typeof value === "object" && !Array.isArray(value); }
function record(value) { if (!obj(value)) invalid(); return value; }
function list(value, max = MAX_NODES) { if (!Array.isArray(value) || value.length > max) invalid(); return value; }
function count(value) { if (!Number.isSafeInteger(value) || value < 0 || Object.is(value, -0)) invalid(); return value; }
function bool(value) { if (typeof value !== "boolean") invalid(); return value; }
function fixed(value, allowed) { if (!allowed.includes(value)) invalid(); return value; }
function tally(object, keys) {
  record(object);
  return Object.fromEntries(keys.map(key => [key, count(object[key])]));
}
function pair(value) {
  list(value, 2); if (value.length !== 2) invalid();
  const a = count(value[0]), b = count(value[1]); if (a > b) invalid(); return [a, b];
}
function location(path, line = null, column = null) {
  try {
    relativeLocation(path);
    if (line !== null && (!Number.isSafeInteger(line) || line < 1 || line > 1_000_000)) return null;
    if (column !== null && (!Number.isSafeInteger(column) || column < 1 || column > 1_000_000)) return null;
    return { path, line, column };
  } catch (_) { return null; }
}
function uniqueLocations(items) {
  const result = [], seen = new Set();
  for (const item of items) {
    if (!item) continue;
    const key = JSON.stringify([item.path, item.line, item.column]);
    if (seen.has(key)) continue;
    seen.add(key); result.push(item);
    if (result.length >= MAX_LOCATIONS) break;
  }
  return result;
}

function base(title, explanation, metrics, limits, locations = []) {
  return { title, explanation, metrics, limits, locations: uniqueLocations(locations), advisory: PRIVACY };
}
function compareRatio(a, b) {
  if (a[1] === 0 || b[1] === 0) return null;
  const delta = BigInt(b[0]) * BigInt(a[1]) - BigInt(a[0]) * BigInt(b[1]);
  return delta > 0n ? 1 : delta < 0n ? -1 : 0;
}

// The saved comparison format predates explicit format/unit labels for Go.
function measurementUnit(r, localRoute) {
  if (!Object.hasOwn(r, "format") && !Object.hasOwn(r, "unit"))
    return localRoute ? "statements (legacy Go convention)" : "Unknown (saved report omits unit and format)";
  const labels = {go: ["statements", "statements (Go)"],
    "coverage-py": ["executable lines", "executable lines (coverage.py)"],
    lcov: ["lines", "lines (LCOV)"], cobertura: ["lines", "lines (Cobertura)"]};
  const pair = Object.hasOwn(labels, r.format) ? labels[r.format] : null;
  return pair && pair[0] === r.unit ? pair[1] : "Unknown or unsupported measurement unit";
}
function incompleteSides(r) {
  if (!Object.hasOwn(r, "incomplete")) return [];
  const data = record(r.incomplete), sides = [];
  for (const side of ["base", "head"]) {
    if (!Object.hasOwn(data, side)) continue;
    const reasons = list(data[side], 5);
    if (reasons.some(reason => typeof reason !== "string")) invalid();
    if (reasons.length) sides.push(side === "base" ? "baseline" : "candidate");
  }
  return sides;
}

function coverageSingle(r, localRoute) {
  if (Object.hasOwn(r, "schema_version") || Object.hasOwn(r, "schema")) invalid();
  if (r.mode !== "single") invalid();
  const total = pair(r.total), files = list(r.files);
  const findings = [];
  let sumCov = 0n, sumTot = 0n, uncoveredFiles = 0;
  for (const file of files) {
    record(file);
    const cov = count(file.covered), tot = count(file.total);
    if (cov > tot) invalid();
    sumCov += BigInt(cov); sumTot += BigInt(tot);
    if (sumCov > BigInt(total[0]) || sumTot > BigInt(total[1])) invalid();
    if (tot > 0 && cov === 0) uncoveredFiles++;
    if (typeof file.file !== "string") invalid();
    const candidate = location(file.file);
    if (candidate && findings.length < MAX_LOCATIONS) findings.push(candidate);
  }
  const hasIncomplete = incompleteSides(r).length > 0;
  const branchIgnored = r.branch_data_ignored === true;
  const explanation = hasIncomplete
    ? "Single coverage report has incomplete records; full-run coverage is unknown."
    : total[1] === 0
      ? "Single coverage report has zero measured units."
      : "Single coverage snapshot recorded. Save a comparable baseline report to explain what changed.";
  const metrics = [
    ["Covered units", total[0]],
    ["Measured units", total[1]],
    ["Listed files", files.length],
    ["Native measurement unit", measurementUnit(r, localRoute)],
    ["Files with zero covered units", uncoveredFiles]
  ];
  if (branchIgnored) metrics.push(["Branch data ignored", "Yes (line/statement summary only)"]);
  if (hasIncomplete) metrics.push(["Incomplete report flag", "Yes"]);
  return base(
    "Single coverage report",
    explanation,
    metrics,
    [
      "This is a single saved report, not a comparison or coverage gate.",
      "Editor line decorations are intentionally withheld because report revision and line identity are not proven.",
      "Save a comparable baseline report with the same test selection and settings to compare changes."
    ],
    findings
  );
}

function coverage(r, localRoute) {
  if (Object.hasOwn(r, "schema_version") || Object.hasOwn(r, "schema")) invalid();
  if (["directory", "diff", "single"].includes(r.mode)) invalid();
  const a = pair(r.before), b = pair(r.after), scope = bool(r.scope_changed), files = list(r.files);
  const trend = compareRatio(a, b);
  const findings = [];
  const listedBefore = [0n, 0n], listedAfter = [0n, 0n];
  for (const file of files) {
    record(file);
    const old = pair(file.before), current = pair(file.after);
    for (let i = 0; i < 2; i++) {
      listedBefore[i] += BigInt(old[i]); listedAfter[i] += BigInt(current[i]);
      if (listedBefore[i] > BigInt(a[i]) || listedAfter[i] > BigInt(b[i])) invalid();
    }
    if (typeof file.file !== "string") invalid();
    const candidate = location(file.file);
    if (candidate && findings.length < MAX_LOCATIONS) findings.push(candidate);
  }
  let explanation = trend === null ? "Coverage direction is unavailable because a measured total is zero." :
    "Recorded coverage fraction " + (trend > 0 ? "increased" : trend < 0 ? "decreased" : "did not change") + ".";
  if (trend > 0 && b[0] <= a[0]) explanation += " No increase in covered units was recorded.";
  if (trend !== null && b[1] !== a[1]) explanation += " The measured scope size changed.";
  const incomplete = incompleteSides(r);
  if (incomplete.length) explanation += " The saved comparison records incomplete evidence; this direction describes only the recorded counts, not full-run coverage.";
  const metrics = [["Covered units", a[0] + " → " + b[0]], ["Measured units", a[1] + " → " + b[1]],
    ["Native measurement unit", measurementUnit(r, localRoute)],
    ["Recorded file scope changed", scope ? "Yes" : "Not reported"], ["Listed file rows", files.length]];
  if (incomplete.length) metrics.push(["Incomplete report sides", incomplete.join(" and ")]);
  if (r.branch_data_ignored === true) metrics.push(["Branch data ignored", "Yes (line/statement summary only)"]);
  return base("Coverage comparison", explanation, metrics,
    ["Counts refer to the reports' native measurement units. File-list equality is not proof every CI shard ran.",
      "Compare the same coverage tool, test selection and instrumentation. This is not a coverage gate."], findings);
}

const TEST_COUNTS = ["ambiguous_identity", "baseline_only", "candidate_only", "failure_kind_changed", "newly_skipped",
  "persistent_failure", "recovered", "regression", "resumed", "unchanged", "unknown_outcome"];
const OUTCOMES = ["error", "failure", "passed", "skipped", "unknown"];

function testsDiagnose(r) {
  if (r.schema !== "coverwhy.tests.diagnose" || r.schema_version !== 1) invalid();
  const c = tally(r.counts, ["tests", "passed", "failed", "errors", "skipped", "unknown"]);
  if (BigInt(c.passed) + BigInt(c.failed) + BigInt(c.errors) + BigInt(c.skipped) + BigInt(c.unknown) !== BigInt(c.tests)) invalid();
  const clusters = list(r.clusters, 10_000);
  const comp = record(r.completeness);
  const status = fixed(comp.status, ["consistent", "not_declared", "incomplete", "inconsistent", "incomplete_and_inconsistent"]);
  const files = count(r.files);
  const failing = c.failed + c.errors;
  const incomplete = status !== "consistent";
  const explanation = failing > 0
    ? "Recorded failing or errored tests grouped by similar error signatures."
    : incomplete
      ? "No failures were recorded, but report completeness is unverified or inconsistent."
      : "No failures were recorded in this report; this does not prove every expected test ran.";
  const compLabel = {
    consistent: "Declared totals match listed testcases",
    not_declared: "Unknown (no declared suite totals)",
    incomplete: "Incomplete",
    inconsistent: "Inconsistent declared totals",
    incomplete_and_inconsistent: "Incomplete and inconsistent"
  }[status];
  return base(
    "Single JUnit test diagnosis",
    explanation,
    [
      ["Report files inspected", files],
      ["Recorded tests", c.tests],
      ["Passed", c.passed],
      ["Failed", c.failed],
      ["Errors", c.errors],
      ["Skipped", c.skipped],
      ["Unknown", c.unknown],
      ["Failure groups", clusters.length],
      ["Completeness check", compLabel]
    ],
    [
      "Based only on this saved JUnit XML report. Shared error text does not prove a single root cause.",
      "Private test names and failure messages are withheld from this panel; run coverwhy-tests diagnose locally in a terminal for full names.",
      "Compare two saved runs to detect newly failing, newly skipped, or missing tests."
    ]
  );
}

function junit(r) {
  if (r.schema_version !== 1 || r.format !== "junit-xml") invalid();
  function snapshot(s) {
    record(s); const records = count(s.records), outcomes = tally(s.outcomes, OUTCOMES);
    if (OUTCOMES.reduce((n, k) => n + BigInt(outcomes[k]), 0n) !== BigInt(records)) invalid();
    const mismatches = Object.hasOwn(s, "summary_mismatches") ? count(s.summary_mismatches) : 0;
    return { records, outcomes, mismatches };
  }
  const a = snapshot(r.baseline), b = snapshot(r.candidate), c = tally(r.change_counts, TEST_COUNTS);
  record(r.scope); const scope = bool(r.scope.comparable_asserted);
  const uncertainty = list(r.scope.gate_uncertainty, 10_000).length;
  const projectQualified = Object.hasOwn(r.scope, "suite_hostname_is_project")
    ? bool(r.scope.suite_hostname_is_project) : false;
  const matched = Object.hasOwn(r.scope, "matched_identities")
    ? count(r.scope.matched_identities) : "Not recorded";
  const identityMode = projectQualified
    ? "Suite hostnames as project labels (recorded opt-in)"
    : "No suite-hostname project opt-in recorded";
  const identityGuidance = projectQualified
    ? ["Suite hostnames were treated as stable project labels by caller assertion, not verified project identity. Do not treat changing machine hostnames as project labels."]
    : c.ambiguous_identity
      ? ["If your producer stores stable project labels in suite hostname, a trusted CoverWhy CLI supporting --suite-hostname-is-project can generate a project-qualified comparison for import. Do not enable this for changing machine hostnames."]
      : [];
  const risks = c.regression || c.newly_skipped || c.baseline_only || c.ambiguous_identity || c.unknown_outcome;
  const locations = [];
  for (const row of list(r.changes)) {
    if (obj(row) && obj(row.identity) && typeof row.identity.file === "string") {
      const result = location(row.identity.file);
      if (result && locations.length < MAX_LOCATIONS) locations.push(result);
    }
  }
  const mismatched = a.mismatches > 0 || b.mismatches > 0;
  const explanation = risks ? "Recorded outcome, presence or identity changes warrant review." :
    "No selected regression marker was recorded; this does not establish passing tests or complete execution.";
  return base("JUnit test-outcome comparison",
    mismatched ? "Test-report totals disagree with listed records; test changes are uncertain. " + explanation : explanation,
    [["Recorded tests", a.records + " → " + b.records], ["Failures", a.outcomes.failure + " → " + b.outcomes.failure],
      ["Errors", a.outcomes.error + " → " + b.outcomes.error], ["Skipped", a.outcomes.skipped + " → " + b.outcomes.skipped],
      ["Test identity mode", identityMode], ["Matched identities", matched],
      ["Reported regressions", c.regression], ["Reported recoveries", c.recovered],
      ["Newly skipped", c.newly_skipped], ["Baseline-only identities", c.baseline_only],
      ["Candidate-only identities", c.candidate_only], ["Ambiguous identities", c.ambiguous_identity],
      ["Unknown outcomes", c.unknown_outcome], ["Recorded scope uncertainty items", uncertainty],
      ...(mismatched ? [["Suites with inconsistent declared totals", a.mismatches + " → " + b.mismatches]] : []),
      ["Comparable completion asserted by report author", scope ? "Yes, not independently verified" : "No"]],
    ["An absent identity may have been renamed, omitted or not collected; it is not proven removed.",
      "Compare producer/test collection and completed scope before interpreting outcome changes.", ...identityGuidance], locations);
}

function quality(r) {
  if (r.schema_version !== 1 || r.advisory_only !== true) invalid();
  const left = record(r.base), right = record(r.candidate);
  const a = count(left.finding_count), b = count(right.finding_count);
  const c = tally(r.counts, ["only_in_base", "only_in_candidate", "changed_at_location", "same_at_location", "ambiguous_groups", "omitted_rows"]);
  const compared = bool(r.identity_comparison_performed);
  const attested = bool(r.scope_attested_by_user), scope = bool(r.scope_verified);
  const uncertainty = list(r.comparability_limits, 10_000).length;
  return base("Lint / static analysis comparison",
    !compared ? "Identity comparison was unavailable; do not interpret missing findings as fixed." :
      c.only_in_candidate || c.changed_at_location || c.ambiguous_groups ? "Changed or candidate-only reported findings warrant review." :
        "No selected finding-change marker observed in the supplied evidence; complete analysis scope is not established.",
    [["Reported findings", a + " → " + b], ["Candidate-only", c.only_in_candidate], ["Base-only", c.only_in_base],
      ["Changed at location", c.changed_at_location], ["Ambiguous groups", c.ambiguous_groups], ["Omitted rows", c.omitted_rows],
      ["Scope uncertainty items", uncertainty], ["Comparable asserted", attested ? "Yes" : "No"],
      ["Report scope verified", scope ? "Recorded, not independently verified" : "No"]],
    ["A finding absent from one report is not proof a defect was fixed. Location shifts can change report identity."]);
}

const LOG_CATEGORIES = Object.freeze({ dependency: "Dependency markers", network: "Network markers", timeout: "Timeout markers", compile: "Compiler markers", test: "Test markers", build: "Build markers", resource: "Resource markers", permission: "Permission markers", annotation: "Runner annotations", runtime: "Runtime markers", exit: "Exit markers" });
function markerCategories(rows, compare = false) {
  const totals = new Map();
  for (const row of list(rows, 10000)) {
    record(row);
    if (typeof row.category !== "string") invalid();
    const label = Object.hasOwn(LOG_CATEGORIES, row.category) ? LOG_CATEGORIES[row.category] : "Other reported markers";
    const entry = totals.get(label) || [0n, 0n];
    if (compare) { entry[0] += BigInt(count(row.base_count)); entry[1] += BigInt(count(row.candidate_count)); }
    else entry[1] += BigInt(count(row.count));
    totals.set(label, entry);
  }
  return [...totals].sort((a, b) => a[0].localeCompare(b[0])).map(([label, [a, b]]) =>
    [label, compare ? a.toString() + " → " + b.toString() : b.toString()]);
}
function log(r, kind) {
  if (r.schema_version !== 1 || r.advisory_only !== true) invalid();
  if (kind === "log") {
    if (r.mode !== "diagnose") invalid();
    const s = record(r.signals), matched = count(s.matched_lines), uninspected = count(s.uninspected_lines),
      total = count(r.line_count), unmatched = count(s.unmatched_lines), limited = bool(s.limited);
    if (BigInt(matched) + BigInt(unmatched) > BigInt(total)) invalid();
    return base("Saved CI log signals", matched ? "Recognized diagnostic marker lines were recorded." :
      "No recognized marker lines were observed; the job outcome and unknown patterns are not assessed.",
    [["Recorded lines", total], ["Recognized marker lines", matched], ["Unmatched lines", unmatched],
      ["Uninspected lines", uninspected], ["Limited evidence", limited ? "Yes" : "Not reported"],
      ...markerCategories(s.clusters)],
    ["Matching lines can repeat or represent retries, not distinct failures. No raw log text is displayed."]);
  }
  if (r.mode !== "compare") invalid();
  const c = record(r.comparison), totals = tally(c.counts, ["only_in_candidate", "only_in_base", "count_increased", "count_decreased", "same_count"]),
    limited = bool(c.partial), a = count(r.base_line_count), b = count(r.candidate_line_count);
  return base("Saved CI log signal comparison",
    totals.only_in_candidate || totals.count_increased ? "Newly observed or more frequent marker types warrant review." :
      "No selected increase marker was observed; log contents do not establish job success or completeness.",
    [["Recorded lines", a + " → " + b], ["Candidate-only marker types", totals.only_in_candidate],
      ["Base-only marker types", totals.only_in_base], ["Increased marker types", totals.count_increased],
      ["Decreased marker types", totals.count_decreased], ["Base uninspected lines", count(r.base_uninspected_lines)],
      ["Candidate uninspected lines", count(r.candidate_uninspected_lines)], ["Partial comparison", limited ? "Yes" : "Not reported"],
      ...markerCategories(c.changes, true)],
    ["An absent marker is not evidence of fixed bugs. Compare the same job, options, steps and logging level."]);
}

function sourceLocations(r) {
  const c = tally(r.counts, ["diagnostic_occurrences", "retained_diagnostic_occurrences", "omitted_diagnostic_occurrences",
    "withheld_locations", "tracebacks_seen", "omitted_tracebacks", "traceback_frames_seen", "omitted_frames", "uninspected_lines"]);
  const limited = bool(r.limited), included = bool(r.paths_included), paths = new Map(), locations = [];
  const sources = list(r.sources, 10_000);
  for (const item of sources) {
    record(item);
    if (typeof item.id !== "string" || paths.has(item.id)) invalid();
    paths.set(item.id, included && typeof item.path === "string" ? item.path : null);
  }
  function add(item) {
    record(item);
    if (locations.length >= MAX_LOCATIONS) return;
    const p = paths.get(item.source_id), l = count(item.source_line), col = item.column === undefined || item.column === null ? null : count(item.column);
    const found = p ? location(p, l, col) : null;
    if (found) locations.push(found);
  }
  for (const item of list(r.diagnostics, 10_000)) add(item);
  for (const trace of list(r.tracebacks, 10_000)) for (const frame of list(record(trace).frames, 10_000)) add(frame);
  return base("Reported source locations in saved CI log",
    c.diagnostic_occurrences || c.traceback_frames_seen ? "Recorded diagnostic locations can be inspected individually in the workspace." :
      "No recognized diagnostic location was recorded; this is not a successful-build verdict.",
    [["Diagnostic occurrences", c.diagnostic_occurrences], ["Retained occurrences", c.retained_diagnostic_occurrences],
      ["Omitted occurrences", c.omitted_diagnostic_occurrences], ["Traceback headers", c.tracebacks_seen],
      ["Recorded traceback frames", c.traceback_frames_seen], ["Withheld locations", c.withheld_locations],
      ["Uninspected lines", c.uninspected_lines], ["Limited evidence", limited ? "Yes" : "Not reported"]],
    ["Reported paths/locations are unverified producer observations. Navigation requires an explicit safe relative path inside a selected workspace.",
      "No log messages or source paths appear in this panel or copy summary."], locations);
}

function packageReview(r) {
  if (r.schema_version !== 1 || r.mode !== "compare" || r.advisory_only !== true) invalid();
  const a = record(r.base), b = record(r.candidate), c = tally(r.counts, ["added", "removed", "content_changed", "same_bytes", "content_withheld"]);
  const leftComplete = bool(a.content_hashing_complete), rightComplete = bool(b.content_hashing_complete);
  const status = fixed(r.status, ["observed", "incomplete_content_observation"]);
  const complete = status === "observed" && leftComplete && rightComplete && c.content_withheld === 0;
  return base("Shipped package content comparison",
    !complete ? "Some file content was withheld or unavailable; equal content cannot be concluded." :
      c.added || c.removed || c.content_changed ? "Recorded archive member inventory or bytes changed." :
        "No selected member-content change observed; this does not certify package safety or reproducibility.",
    [["Recorded member files", count(a.file_members) + " → " + count(b.file_members)], ["Added members", c.added],
      ["Removed members", c.removed], ["Changed content", c.content_changed], ["Same bytes", c.same_bytes],
      ["Withheld content", c.content_withheld], ["Complete content hashing observed", complete ? "Yes" : "No"]],
    ["The preview never installs or executes a package. Sensitive member types and parser limits may leave incomplete observations."]);
}

const PR_VOCAB = require("./pr-health-vocabulary.json");
const PR_STATUS = PR_VOCAB.statuses;
const PR_STATUS_TEXT = ["Review observations", "Needs evidence", "Observed changes", "No selected change observed", "Missing", "Invalid"];
const PR_FAMILIES = new Set(PR_VOCAB.families), PR_REASONS = new Set(PR_VOCAB.reason_codes);
const PR_OVERALL = PR_VOCAB.overall_statuses;
const PR_PROVENANCE = { recorded_match: "Recorded revision match", recorded_mismatch: "Recorded revision mismatch", unavailable: "Revision evidence unavailable", not_requested: "Revision check not requested" };
function metricValue(value) {
  if (typeof value === "number") return count(value);
  if (typeof value !== "string" || !/^(?:0|[1-9][0-9]{0,15}) -> (?:0|[1-9][0-9]{0,15})$/u.test(value)) invalid();
  const [a, b] = value.split(" -> ").map(BigInt);
  if (a > BigInt(Number.MAX_SAFE_INTEGER) || b > BigInt(Number.MAX_SAFE_INTEGER)) invalid();
  return a.toString() + " → " + b.toString();
}
function reasonPreview(items) {
  return items.filter(item => PR_REASONS.has(item)).slice(0, 1).map(item => item.replaceAll("_", " ")).join("");
}
function prHealth(r) {
  if (r.schema !== PR_VOCAB.schema || r.advisory_only !== true) invalid();
  const overall = fixed(r.overall_status, PR_OVERALL);
  const attested = bool(r.scope_attested_by_user), rows = list(r.rows, PR_VOCAB.maximum_rows), totals = tally(r.counts, PR_STATUS);
  const calculated = Object.fromEntries(PR_STATUS.map(s => [s, 0])), used = new Set();
  const metrics = PR_STATUS.map((s, i) => [PR_STATUS_TEXT[i], totals[s]]);
  metrics.push(["Same PR scope asserted by report author", attested ? "Yes, not independently verified" : "No"]);
  const extra = [];
  let detailCount = 0, omitted = 0, unsure = !attested;
  for (const row of rows) {
    record(row);
    const slot = count(row.slot);
    if (slot < 1 || used.has(slot)) invalid();
    used.add(slot);
    const status = fixed(row.status, PR_STATUS); calculated[status]++;
    const provenance = fixed(row.provenance, PR_VOCAB.provenance);
    const family = PR_FAMILIES.has(row.family) ? row.family : "Unrecognized family";
    const reviews = list(row.review_reasons, 200), changed = list(row.change_reasons, 200), uncertainties = list(row.uncertainty_reasons, 200);
    const review = reviews.length, changes = changed.length, uncertain = uncertainties.length;
    unsure ||= uncertain > 0;
    const inferred = review ? "review_observed" : uncertain ? "needs_evidence" : changes ? "changes_observed" : "no_selected_change_observed";
    if (!["invalid", "missing"].includes(status) && status !== inferred) invalid();
    const hints = [reasonPreview(reviews), reasonPreview(uncertainties)].filter(Boolean);
    extra.push([family + " #" + slot, PR_STATUS_TEXT[PR_STATUS.indexOf(status)] + "; " + review +
      " review, " + changes + " change, " + uncertain + " uncertainty item(s); " + PR_PROVENANCE[provenance] +
      (hints.length ? "; " + hints.join("; ") : "")]);
    const seenMetrics = new Set();
    let perRow = 0;
    for (const metric of list(row.metrics, 200)) {
      record(metric);
      if (typeof metric.code !== "string") invalid();
      if (!Object.hasOwn(PR_VOCAB.metrics, metric.code)) { omitted++; continue; }
      if (seenMetrics.has(metric.code)) invalid();
      seenMetrics.add(metric.code);
      const value = metricValue(metric.value);
      if (detailCount >= 24 || perRow >= 2) { omitted++; continue; }
      extra.push([family + " #" + slot + ": " + PR_VOCAB.metrics[metric.code], value]);
      detailCount++; perRow++;
    }
  }
  if (PR_STATUS.some(s => calculated[s] !== totals[s])) invalid();
  const inferredOverall = calculated.review_observed ? PR_OVERALL[0] : unsure ? PR_OVERALL[1] : PR_OVERALL[2];
  if (overall !== inferredOverall) invalid();
  metrics.push(["Metric details withheld or omitted", omitted]);
  return base("Unified PR evidence review",
    overall === PR_OVERALL[0] ? "The saved summary records review observations; evidence gaps can still coexist." :
      overall === PR_OVERALL[1] ? "The saved summary records incomplete evidence." :
        "The saved summary lists observations only, not a clean, approved or merge-ready verdict.",
    [...metrics, ...extra],
    ["The saved summary is not an independently verified PR or CI result. Missing, invalid and uncertain rows remain visible.",
      "Only fixed known reason hints and exact count metrics are shown. Producer text, labels and revisions are not copied; inspect the original report privately for complete detail."]);
}

// An already saved local check plan, not a hosted check or an independently
// verified policy evaluation. Keep its declared native and coverage outcomes
// separate; the plan has no complete policy detail or baseline revision.
function prCheckPreview(r) {
  if (r.kind !== "coverwhy-pr-check-preview" || r.schema_version !== 1 ||
      r.name !== "CoverWhy / native tests and coverage policy") invalid();
  if (typeof r.head_sha !== "string" || !/^(?:[0-9a-f]{40}|[0-9a-f]{64})$/u.test(r.head_sha)) invalid();
  const native = count(r.native_exit), policy = count(r.policy_exit), preview = count(r.exit_code);
  if (native > 255 || policy > 255 || preview > 255) invalid();
  const verdict = fixed(r.policy_verdict, ["pass","fail","inconclusive","unavailable"]);
  let expectedResult, gates = null, problems = null;
  if (policy > 1) {
    if (verdict !== "unavailable" || r.gates !== null || r.problem_count !== null) invalid();
    expectedResult = "policy_execution_error";
  } else {
    gates = tally(r.gates, ["pass","fail","inconclusive","not_applicable"]);
    problems = count(r.problem_count);
    const gateVerdict = gates.fail ? "fail" : gates.inconclusive || problems ? "inconclusive" : "pass";
    if (verdict !== gateVerdict || policy !== Number(verdict !== "pass")) invalid();
    expectedResult = verdict === "fail" ? "failed_policy" : verdict === "inconclusive" ? "inconclusive" :
      gates.pass === 0 ? "no_applicable_gate" : "passed";
  }
  const expectedReason = native ? "native_failed" : expectedResult;
  const expectedExit = native || policy || Number(expectedResult !== "passed");
  const conclusion = fixed(r.conclusion, ["success","failure"]);
  if (r.policy_result !== expectedResult || r.reason !== expectedReason ||
      preview !== expectedExit || conclusion !== (expectedExit ? "failure" : "success")) invalid();
  const explanation = {
    passed:"The saved local plan records zero native exit and applicable passing coverage gates.",
    native_failed:expectedResult === "passed" ? "The native test process failed despite passing coverage policy gates." :
      "The saved local plan records a native test process failure; that exit takes precedence over the policy result.",
    failed_policy:"The saved local plan records failed coverage gates even though the native test process exited zero.",
    inconclusive:"The saved local plan records inconclusive coverage policy evidence.",
    no_applicable_gate:"No applicable coverage gate passed; zero native and policy process exits do not establish a passing gate.",
    policy_execution_error:"The coverage policy process did not produce a usable policy result."
  }[expectedReason];
  return base("Saved local PR check preview", explanation,
    [["Saved local check conclusion",conclusion],
      ["Recorded head (abbreviated)",r.head_sha.slice(0,12)+"…"],
      ["Primary recorded reason",expectedReason.replaceAll("_"," ")],
      ["Native test process exit",native],["Coverage policy process exit",policy],
      ["Recorded preview exit",preview],["Recorded policy verdict",verdict],
      ["Recorded policy result",expectedResult.replaceAll("_"," ")],
      ["Passed gates",gates?.pass ?? "Unavailable"],["Failed gates",gates?.fail ?? "Unavailable"],
      ["Inconclusive gates",gates?.inconclusive ?? "Unavailable"],
      ["Not applicable gates",gates?.not_applicable ?? "Unavailable"],
      ["Reported policy problems",problems ?? "Unavailable"]],
    ["This is a saved local plan, not a hosted check, CI receipt, merge approval or evidence of complete execution. Its producer and revision are not independently verified here.",
      "Only the abbreviated recorded head is displayed and copied; check the full head and baseline in the original saved artifacts against the intended revisions. A prefix alone is not exact revision verification.",
      "Open the matching saved policy JSON for evaluated gate thresholds and changed-line counts; this saved plan does not contain them or source coordinates.",
      "Before sharing, review the abbreviated revision and counts; even these may be private."]);
}

const GATE_STATUS = ["pass", "fail", "inconclusive", "not_applicable"];
const SCOPE_STATUS = ["observed", "inconclusive", "mixed_units", "not_applicable"];
function safeCountText(row, unit) {
  record(row);
  if (row.covered === null && row.measured === null) return "Unavailable";
  const a = count(row.covered), b = count(row.measured);
  if (a > b) invalid();
  return a + "/" + b + " " + unit;
}
function scopeUnit(value) {
  return value === "lines" ? "lines" : value === "statements" ? "statements" : value === null ? null : invalid();
}
function scopeLabels(scopes) {
  const labels = new Map();
  let flag = 0, component = 0;
  for (const name of Object.keys(record(scopes))) {
    const label = name === "total" ? "Project total" :
      name.startsWith("flag:") ? "Flag #" + (++flag) :
      name.startsWith("component:") ? "Component #" + (++component) : invalid();
    labels.set(name, label);
  }
  return labels;
}
function scopeRows(r, labels) {
  const scopes = record(r), rows = [];
  for (const [name, row] of Object.entries(scopes)) {
    const label = labels.get(name);
    record(row);
    const status = fixed(row.status, SCOPE_STATUS), unit = scopeUnit(row.unit);
    if (unit === null && (row.covered !== null || row.measured !== null)) invalid();
    if (unit !== null && (row.covered === null || row.measured === null)) invalid();
    const counts = safeCountText(row, unit || "units");
    rows.push([label + " native coverage", counts + "; " + status.replaceAll("_", " ")]);
    if (Object.hasOwn(row, "patch")) {
      const patch = record(row.patch), pstatus = fixed(patch.status, SCOPE_STATUS);
      const c = tally(patch, ["covered", "uncovered", "partial", "unmeasured", "measured"]);
      if (BigInt(c.covered)+BigInt(c.uncovered)+BigInt(c.partial)!==BigInt(c.measured)) invalid();
      rows.push([label + " changed-line evidence", c.covered+" covered, "+c.uncovered+" uncovered, "+
        c.partial+" partial, "+c.unmeasured+" unmeasured; "+pstatus.replaceAll("_"," ")]);
    }
    if (Object.hasOwn(row, "metrics")) {
      for (const [metric, family] of Object.entries(record(row.metrics))) {
        const kind = fixed(metric, ["branches", "functions"]);
        for (const [key, value] of Object.entries(record(family))) {
          fixed(key, ["project", "patch"]);
          const status = fixed(record(value).status, GATE_STATUS);
          rows.push([label + " " + key + " " + kind,
            safeCountText(value, kind) + "; " + status.replaceAll("_"," ")]);
        }
      }
    }
  }
  return rows;
}
function boundedRows(rows, maximum = 80) {
  return rows.length <= maximum ? rows : [...rows.slice(0, maximum),
    ["Additional evidence rows not displayed", rows.length-maximum]];
}
function policyEvidence(r) {
  if (r.tool !== "coverwhy-check" || r.schema_version !== 1) invalid();
  const verdict = fixed(r.verdict, ["pass", "fail", "inconclusive"]);
  const code = count(r.exit_code), checks = list(r.checks), problems = list(r.problems);
  if (code !== (verdict === "pass" ? 0 : 1) || count(r.gates_configured) !== checks.length) invalid();
  const statusCounts = {pass:0, fail:0, inconclusive:0, not_applicable:0};
  const labels = scopeLabels(r.scopes), gateRows = [];
  const kinds = {project:"project coverage",patch:"changed-line coverage",
    branch_project:"project branch coverage",branch_patch:"changed-line branch coverage",
    function_project:"project function coverage",function_patch:"changed-line function coverage",
    indirect:"indirect lost lines"};
  function decimal(value) {
    if (value === null) return "Unavailable";
    if (typeof value !== "string") invalid();
    // Core policy accepts decimal, exponent and rational threshold strings.
    // Preserve ordinary numeric text only; don't reinterpret its gate decision.
    const text = value.trim();
    return text.length <= 100 && /^(?:[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?|[+-]?\d+\/\d+)$/u.test(text)
      ? text : "Not displayed";
  }
  for (const entry of checks) {
    const status = fixed(record(entry).status, GATE_STATUS);
    statusCounts[status]++;
    if (!labels.has(entry.scope) || !Object.hasOwn(kinds,entry.kind)) invalid();
    const rule = fixed(entry.rule, ["min","max_drop_pp","max_lost_lines"]);
    const suffix = rule === "min" ? "%" : rule === "max_drop_pp" ? " pp" : " lines";
    const threshold = decimal(entry.threshold), actual = decimal(entry.actual);
    const unit = v => ["Unavailable","Not displayed"].includes(v) ? v : v + suffix;
    const description = rule === "min" ? "minimum" : rule === "max_drop_pp" ? "maximum drop" : "maximum lost";
    gateRows.push({status, row:[labels.get(entry.scope)+" "+kinds[entry.kind]+" gate",
      status.replaceAll("_"," ")+"; "+description+" "+unit(threshold)+", recorded "+unit(actual)]});
  }
  for (const problem of problems) record(problem);
  const inferred = statusCounts.fail ? "fail" : statusCounts.inconclusive || problems.length ? "inconclusive" : "pass";
  if (inferred !== verdict) invalid();
  const rows = scopeRows(r.scopes, labels);
  // Preserve failed/uncertain gates first even when many ordinary scopes are present.
  const priority = ["fail","inconclusive","not_applicable","pass"];
  gateRows.sort((a,b)=>priority.indexOf(a.status)-priority.indexOf(b.status));
  const metrics = [["Saved coverage policy verdict", verdict],["Gate checks configured", checks.length],
    ["Passed gates", statusCounts.pass],["Failed gates", statusCounts.fail],
    ["Inconclusive gates", statusCounts.inconclusive],["Not applicable gates", statusCounts.not_applicable],
    ["Recorded evidence problems", problems.length]];
  const explanation = verdict === "fail" ? "The saved coverage policy records a failed gate." :
    verdict === "inconclusive" ? "The saved coverage policy is inconclusive; required evidence is incomplete or uncertain." :
    checks.length ? "The saved coverage policy records a passing verdict." :
      "The saved coverage policy records no configured gates; a passing verdict is not evidence of an enforced threshold.";
  return base("Saved coverage policy", explanation + " This is not a native test-process result.",
    [...metrics,...boundedRows([...gateRows.map(entry=>entry.row),...rows])],
    ["Imported diagnostic only: scope names are represented by ordinal labels. Open the saved JSON privately for full names and remediation.",
     "Overlapping flag and component rows are not additive. Different native measurement units are not combined.",
     "A passing coverage gate is not proof of passing tests or CI. No coverage gate or test is run during this review.",
     "Line navigation and decorations are withheld: the saved policy result does not establish the current source revision."]);
}

const FORMAT_NAMES = {go:"Go", "coverage-py":"coverage.py", lcov:"LCOV", cobertura:"Cobertura",
  jacoco:"JaCoCo", "jacoco-grouped":"Grouped JaCoCo", "gcov-json":"GCOV JSON"};
function scopeViewRows(label, row) {
  record(row);
  const status = fixed(row.status, ["observed","partial","unmeasured"]), formats = record(row.by_format),
    metrics = record(row.metrics), exits = record(row.native_exits), counts = {zero:0, nonzero:0, unavailable:0};
  for (const value of Object.values(exits)) {
    if (value === null) counts.unavailable++;
    else { const code = count(value); if (code > 255) invalid(); counts[code === 0 ? "zero" : "nonzero"]++; }
  }
  const rows = [[label + " saved scope evidence", status],
    [label + " reported native process exits", counts.zero+" zero, "+counts.nonzero+" nonzero, "+counts.unavailable+" unavailable"]];
  for (const [fmt, values] of Object.entries(formats)) {
    if (!Object.hasOwn(FORMAT_NAMES, fmt)) invalid();
    const unit = scopeUnit(record(values).unit);
    if ((fmt === "go" ? "statements" : "lines") !== unit) invalid();
    const name = label+" "+FORMAT_NAMES[fmt];
    const coverageStatus = fixed(values.status, ["observed","not_applicable","inconclusive"]);
    rows.push([name+" native coverage",safeCountText(values,unit)+"; "+coverageStatus]);
    for (const [metric, value] of Object.entries(record(metrics[fmt]))) {
      const kind = fixed(metric, ["branches","functions"]);
      if (value === null) rows.push([name+" "+kind,"Unavailable"]);
      else rows.push([name+" "+kind,safeCountText(value,kind)+"; "+fixed(value.status,["observed","not_applicable","inconclusive"])]);
    }
  }
  return rows;
}
function scopeEvidence(r) {
  if (r.schema !== "coverwhy-scope-evidence-preview-v1") invalid();
  const project = scopeViewRows("Project", r.project);
  const lines = record(r.line_subset), native = record(lines.native), experimental = record(lines.experimental);
  const lineStatus = fixed(native.status, ["observed","not_applicable","inconclusive"]);
  const categories = tally(experimental, ["hit","miss","partial","unknown"]);
  const scoreStatus = fixed(experimental.status, ["observed","not_applicable","inconclusive"]);
  const rows = [...project,
    ["Native line-only subset",safeCountText(native,"lines")+"; "+lineStatus],
    ["Experimental line categories",categories.hit+" hit, "+categories.miss+" miss, "+
      categories.partial+" partial, "+categories.unknown+" unknown"],
    ["Experimental line classification status",scoreStatus]];
  let number = 0;
  for (const value of Object.values(record(r.flags))) rows.push(...scopeViewRows("Flag #"+(++number),value));
  number = 0;
  for (const value of Object.values(record(r.components))) rows.push(...scopeViewRows("Component #"+(++number),value));
  return base("Saved selected-job coverage evidence",
    "This source-checkout preview reports separate native coverage and caller-recorded process exits. A nonzero native exit is not a coverage gate failure, and a coverage count is not a native test pass.",
    boundedRows(rows),
    ["Selection, commit, configuration and native exit records are caller assertions; the saved JSON is not independently verified here.",
     "No gate or CI result is computed. A producer can emit coverage despite a nonzero exit. Unknown and partial line categories are never silently counted as hits.",
     "Flag and component names are represented by ordinal labels. Overlapping scope counts are not additive; native metric formats may differ.",
     "Source line hints and overlays are withheld; the currently opened editor file is not verified against the selected report."]);
}

// Import-only projections of already selected local portfolio results. Native
// measurement units, completeness and project-local identity semantics stay
// separate; no portfolio selection or recomputation runs in the extension.
const PORTFOLIO_COHORT_STATUS = ["observed_delta","incomplete_cohort","overlapping_endpoint_windows"];
const PORTFOLIO_WITHHELD = "Unavailable (whole cohort withheld)";
const PORTFOLIO_UNIT_LABELS={lines:"Lines",statements:"Go statements","gcov-source-lines":"GCOV physical source lines",
  "jacoco-group-lines":"JaCoCo group-qualified source lines"};
const PORTFOLIO_UNITS=Object.keys(PORTFOLIO_UNIT_LABELS);
function emptyPortfolioUnits(){return Object.fromEntries(PORTFOLIO_UNITS.map(unit=>[unit,0]));}
function cohortStatus(c, expected) {
  record(c);
  const status = fixed(c.status, PORTFOLIO_COHORT_STATUS);
  const comparable = count(c.comparable_members);
  if (count(c.expected_members) !== expected || comparable > expected ||
      list(c.unavailable_members,16).length !== expected-comparable) invalid();
  if (status === "incomplete_cohort" ? comparable === expected : comparable !== expected) invalid();
  if (status !== "observed_delta" && (c.base !== null || c.head !== null || c.delta !== null)) invalid();
  return {status, label:comparable+"/"+expected+" comparable; "+status.replaceAll("_"," ")};
}
function fixedPercentDisplay(value, signed = false) {
  if (typeof value !== "string" ||
      !(signed ? /^-?(?:0|[1-9][0-9]{0,2})\.[0-9]{6}$/u : /^(?:0|[1-9][0-9]{0,2})\.[0-9]{6}$/u).test(value) ||
      Math.abs(Number(value)) > 100) invalid();
  return value;
}
function coverageEndpoint(value) {
  record(value);
  const covered = count(value.covered), measured = count(value.measured);
  if (!measured || covered > measured) invalid();
  return {covered,measured,display:fixedPercentDisplay(value.percentage_display)};
}
function signedCount(value) {
  if (!Number.isSafeInteger(value) || Object.is(value,-0)) invalid();
  return value;
}
function coveragePortfolio(r) {
  if (r.schema !== "coverwhy-portfolio-endpoints-v1") invalid();
  const members = list(r.members,16), memberCounts = emptyPortfolioUnits();
  if (members.length < 2 || count(r.member_count) !== members.length) invalid();
  for (const row of members) memberCounts[fixed(record(row).unit,PORTFOLIO_UNITS)]++;
  const rows = [["Selected project members",members.length]], seen = new Set(), statuses = [];
  for (const c of list(r.coverage_cohorts,PORTFOLIO_UNITS.length)) {
    const unit = fixed(record(c).unit,PORTFOLIO_UNITS);
    if (!memberCounts[unit] || seen.has(unit)) invalid();
    seen.add(unit);
    const {status,label} = cohortStatus(c,memberCounts[unit]);
    statuses.push(status);
    const name = PORTFOLIO_UNIT_LABELS[unit];
    rows.push([name+" cohort",label]);
    if (status !== "observed_delta") {
      rows.push([name+" weighted coverage",PORTFOLIO_WITHHELD],[name+" coverage change",PORTFOLIO_WITHHELD]);
      continue;
    }
    const old = coverageEndpoint(c.base), head = coverageEndpoint(c.head), delta = record(c.delta);
    const covered = signedCount(delta.covered), measured = signedCount(delta.measured);
    if (delta.status !== status || covered !== head.covered-old.covered || measured !== head.measured-old.measured ||
        bool(delta.denominator_shrank) !== (measured < 0)) invalid();
    const fmt = v=>v.covered+"/"+v.measured+" ("+v.display+"%)";
    rows.push([name+" weighted coverage",fmt(old)+" → "+fmt(head)],
      [name+" covered / measured change",covered+" covered, "+measured+" measured; "+
        (measured<0?"denominator shrank":measured>0?"denominator grew":"denominator unchanged")],
      [name+" coverage change",fixedPercentDisplay(delta.percentage_points_display,true)+" pp"]);
  }
  if (PORTFOLIO_UNITS.some(unit=>Boolean(memberCounts[unit])!==seen.has(unit))) invalid();
  const tests = record(r.test_cohort);
  if (tests.unit !== "reported_test_records") invalid();
  const t = cohortStatus(tests,members.length);
  statuses.push(t.status);
  rows.push(["Endpoint test records cohort",t.label]);
  if (t.status === "observed_delta") {
    const fields = ["records",...OUTCOMES], a = tally(tests.base,fields), b = tally(tests.head,fields);
    for (const x of [a,b]) if (OUTCOMES.reduce((sum,k)=>sum+BigInt(x[k]),0n)!==BigInt(x.records)) invalid();
    rows.push(["Endpoint test records",a.records+" → "+b.records],
      ["Endpoint failed test records",a.failure+" → "+b.failure],
      ["Endpoint errored test records",a.error+" → "+b.error],
      ["Endpoint skipped test records",a.skipped+" → "+b.skipped]);
  } else rows.push(["Endpoint test records",PORTFOLIO_WITHHELD]);
  return base("Saved coverage portfolio endpoints",
    statuses.some(status=>status!=="observed_delta")
      ? "One or more recorded cohorts are unavailable for a complete comparison; no comparable-subset aggregate is shown."
      : "The saved comparison records separate weighted coverage and test-record endpoint cohorts.",
    rows,
    ["Coverage uses summed covered and measured counts, not the mean of percentages or a combined source union. Lines, Go weighted statements, GCOV reported physical source lines and grouped JaCoCo reported source lines are never blended.",
     "Each unit must retain exactly the same selected project cohort at both endpoints. Missing or incompatible evidence withholds the whole unit; overlapping observation windows are also unavailable.",
     "Endpoint observations are not synchronized CI, continuous history, authenticated project identity or independently verified execution. Test-record counts are not unique tests or users.",
     "Project labels, revision IDs and branch details are withheld; review the full saved comparison locally for member-specific evidence. This is not a hosted dashboard or quality gate."]);
}

const TEST_PORTFOLIO_STATUSES = ["observations","evidence_incomplete","insufficient_distinct_observed_reports"];
const IDENTITY_SLOT_LABELS = {passed:"Passed identity slots",failure:"Failed identity slots",error:"Errored identity slots",
  skipped:"Skipped identity slots",unknown:"Unknown identity slots",retry:"Retry identity slots",ambiguous:"Ambiguous identity slots",
  missing:"Missing identity slots",partial:"Partial identity slots",unavailable:"Unavailable identity slots",duplicate:"Duplicate identity slots"};
const REPORT_SLOT_LABELS = {observed:"Observed report slots",partial:"Partial report slots",unavailable:"Unavailable report slots",duplicate:"Duplicate report slots"};
function knownSlots(value) {
  const v=tally(value,["adverse","known"]);
  if (v.adverse>v.known) invalid();
  return v.adverse+"/"+v.known;
}
function testPortfolio(r, schema="coverwhy-local-test-portfolio-v1") {
  if (r.schema!==schema || r.advisory_only!==true) invalid();
  const projects = list(r.projects,8);
  if (r.status==="input_rejected") {
    if (projects.length!==0) invalid();
    return base("Saved project-scoped test portfolio","Input rejected by the saved report producer. No project observations are available.",
      [["Recorded portfolio status","input rejected"]],
      ["Review the originating manifest and selected project report slots locally. No quality gate or hosted result is inferred."]);
  }
  const status=fixed(r.status,["observations","evidence_incomplete"]);
  if (!projects.length || count(r.project_count)!==projects.length ||
      r.caller_comparable_within_each_project_asserted!==true || r.cross_project_comparability_verified!==false ||
      r.independent_executions_verified!==false || r.whole_run_completeness!=="unverified") invalid();
  const totals=record(r.totals), statusCounts=tally(totals.project_status_counts,TEST_PORTFOLIO_STATUSES);
  const totalSlots=tally(totals.project_report_slot_counts,Object.keys(REPORT_SLOT_LABELS));
  const identities=tally(totals.project_scoped_identity_run_slot_counts,Object.keys(IDENTITY_SLOT_LABELS));
  const n=count(totals.project_scoped_test_identities), uncertain=count(totals.project_scoped_identities_with_missing_or_uncertain_evidence);
  if (uncertain>n || statusCounts.observations+statusCounts.evidence_incomplete+statusCounts.insufficient_distinct_observed_reports!==projects.length ||
      status!==(statusCounts.observations===projects.length?"observations":"evidence_incomplete")) invalid();
  const samples=tally(totals.passing_record_timing_sample_counts,["positive_samples","zero_duration_passing_records","missing_duration_passing_records"]);
  const rows=[["Recorded portfolio status",status.replaceAll("_"," ")],["Selected project series",projects.length],
    ["Projects with incomplete evidence",statusCounts.evidence_incomplete],
    ["Projects with insufficient distinct reports",statusCounts.insufficient_distinct_observed_reports],
    ["Project-scoped test identities",n],["Project-scoped identities with missing or uncertain evidence",uncertain],
    ["Recorded adverse / known identity slots",knownSlots(totals.recorded_known_pass_or_adverse)],
    ...Object.entries(totalSlots).map(([key,v])=>[REPORT_SLOT_LABELS[key],v]),
    ["Unprovided report slots (subset of unavailable)",count(totals.unprovided_report_slots_subset_of_unavailable)],
    ...Object.entries(identities).map(([key,v])=>[IDENTITY_SLOT_LABELS[key],v]),
    ["Project-scoped alternation candidates",count(totals.project_scoped_alternation_candidate_identities)],
    ["Project-scoped recurrent adverse candidates",count(totals.project_scoped_recurrent_adverse_candidate_identities)],
    ["Positive passing record duration samples",samples.positive_samples],
    ["Zero-duration passing records",samples.zero_duration_passing_records],
    ["Missing-duration passing records",samples.missing_duration_passing_records]];
  let sumIdentities=0n,sumUncertain=0n;
  for (const [index,p] of projects.entries()) {
    record(p);
    const prefix="Project #"+(index+1), localStatus=fixed(p.status,TEST_PORTFOLIO_STATUSES);
    const local=count(p.distinct_project_test_identities), gaps=count(p.identities_with_missing_or_uncertain_evidence);
    if (gaps>local) invalid();
    sumIdentities+=BigInt(local); sumUncertain+=BigInt(gaps);
    const slots=tally(p.run_counts,Object.keys(REPORT_SLOT_LABELS));
    rows.push([prefix+" status",localStatus.replaceAll("_"," ")],[prefix+" identities",local],
      [prefix+" identities with missing or uncertain evidence",gaps],
      [prefix+" adverse / known identity slots",knownSlots(p.recorded_known_pass_or_adverse)],
      [prefix+" report slots",slots.observed+" observed, "+slots.partial+" partial, "+slots.unavailable+" unavailable, "+slots.duplicate+" duplicate"]);
  }
  if (sumIdentities!==BigInt(n) || sumUncertain!==BigInt(uncertain)) invalid();
  return base("Saved project-scoped test portfolio",
    status==="evidence_incomplete" ? "The saved portfolio records incomplete evidence in at least one declared project."
      : "The saved portfolio records project-local observations; whole-run completeness remains unverified.",
    boundedRows(rows),
    ["Within-project identity matching and byte-copy handling are scoped separately to each caller-declared project. These are project-labeled observations, not unique tests or independent execution counts.",
     "Caller-assumed comparable scope within each project is not verified cross-project comparability. Whole-run completeness and execution independence remain unverified. Missing identities are not proven deleted.",
     "Adverse / known counts describe only known pass or adverse identity slots. Timing sample counts are descriptive; no cross-project timing percentile, reliability ranking or causal flakiness is inferred.",
     "Project names are ordinal placeholders; review the original report privately for per-project details. This is not a native test exit, CI quality gate or hosted dashboard."]);
}

const OUTCOME_REVIEW_SCHEMA = "coverwhy-local-test-portfolio-outcome-review-v1";
const OUTCOME_COUNTS = {scoped_identities:"Outcome-review scoped identities",
  matched_known_identities_at_least_two:"Identities with at least two known observations",
  minimum_known_sample_identities:"Identities meeting minimum known sample count",
  mixed_known_outcome_identities:"Mixed known outcome identities",
  mixed_with_insufficient_samples:"Mixed identities with insufficient samples",
  identities_with_uncertain_slots:"Identities with uncertain slots"};
const OUTCOME_DISPOSITIONS = {insufficient_known_samples:"Insufficient known sample identities",
  only_one_known_polarity:"Only one known outcome polarity identities",
  mixed_without_repeated_pattern:"Mixed without repeated pattern identities",
  repeated_outcome_change_candidate:"Repeated outcome change candidates"};
function outcomePortfolio(r, schema=OUTCOME_REVIEW_SCHEMA) {
  const ordinary = testPortfolio(r,schema);
  if (r.status==="input_rejected") return {...ordinary,title:"Saved project-scoped test outcome review"};
  const review=record(r.outcome_change_review);
  if (review.confirmed_flaky_tests!==null || review.minimum_known_samples!==4 ||
      review.minimum_each_polarity_in_one_known_segment!==2 || review.minimum_polarity_changes_in_one_known_segment!==2 ||
      review.detail_rows_per_project!==20) invalid();
  const ic=tally(review.project_scoped_identity_counts,Object.keys(OUTCOME_COUNTS));
  const dc=tally(review.project_scoped_disposition_counts,Object.keys(OUTCOME_DISPOSITIONS));
  const rows=[["Confirmed flaky tests","Not established"],
    ["Candidate known-segment requirement","At least 4 known records, 2 passes, 2 adverse outcomes and 2 polarity changes"],
    ...Object.entries(ic).map(([key,v])=>[OUTCOME_COUNTS[key],v]),
    ...Object.entries(dc).map(([key,v])=>[OUTCOME_DISPOSITIONS[key],v])];
  const sum=(items)=>Object.values(items).reduce((total,v)=>total+BigInt(v),0n);
  if (ic.scoped_identities!==r.totals.project_scoped_test_identities ||
      sum(dc)!==BigInt(ic.scoped_identities) || dc.repeated_outcome_change_candidate>ic.mixed_known_outcome_identities) invalid();
  for (const [index,p] of r.projects.entries()) {
    const name="Project #"+(index+1), view=record(p.outcome_change_review);
    const local=tally(view.identity_counts,Object.keys(OUTCOME_COUNTS));
    const dispositions=tally(view.disposition_counts,Object.keys(OUTCOME_DISPOSITIONS));
    if (local.scoped_identities!==p.distinct_project_test_identities ||
        sum(dispositions)!==BigInt(local.scoped_identities) ||
        dispositions.repeated_outcome_change_candidate>local.mixed_known_outcome_identities) invalid();
    const detail=list(view.mixed_identity_rows,20), omitted=count(view.omitted_mixed_identity_rows);
    if (detail.length+omitted!==local.mixed_known_outcome_identities) invalid();
    rows.push([name+" mixed known outcome identities",local.mixed_known_outcome_identities],
      [name+" mixed identities with insufficient samples",local.mixed_with_insufficient_samples],
      [name+" repeated outcome change candidates",dispositions.repeated_outcome_change_candidate],
      [name+" mixed without repeated pattern identities",dispositions.mixed_without_repeated_pattern]);
    if (detail.length) {
      // Only one representative mixed row per project. The producer orders
      // candidates first; local copy never includes its raw identity names.
      const first=record(detail[0]), known=tally(first.known_outcomes,["known","passed","adverse"]);
      const disposition=fixed(first.disposition,Object.keys(OUTCOME_DISPOSITIONS));
      if (first.mixed_known_outcomes_observed!==true || !known.passed || !known.adverse ||
          BigInt(known.known)!==BigInt(known.passed)+BigInt(known.adverse)) invalid();
      const longest=count(first.longest_known_segment_samples);
      let witness="no qualifying segment; longest known segment "+longest;
      if (disposition==="repeated_outcome_change_candidate") {
        const q=tally(first.qualifying_known_segment,["first_slot","last_slot","known","passed","adverse","adjacent_polarity_changes"]);
        if (!q.first_slot || q.last_slot<q.first_slot || q.known<4 || q.passed<2 || q.adverse<2 ||
            q.adjacent_polarity_changes<2 || q.adjacent_polarity_changes>=q.known || q.known!==q.passed+q.adverse) invalid();
        witness="qualifying segment "+q.first_slot+"–"+q.last_slot+" with "+q.adjacent_polarity_changes+" changes";
      } else if (first.qualifying_known_segment!==null) invalid();
      rows.push([name+" first recorded mixed identity example",disposition.replaceAll("_"," ")+"; "+
        known.known+" known ("+known.passed+" passed, "+known.adverse+" adverse); "+witness]);
      if (detail.length+omitted>1) rows.push([name+" additional mixed identity examples withheld",detail.length+omitted-1]);
    }
  }
  return base("Saved project-scoped test outcome review",ordinary.explanation+" Mixed or repeated outcome observations are not confirmed flaky.",
    boundedRows([...rows,...ordinary.metrics],128),
    ["The repeated-outcome-change candidate rule is descriptive, not confirmed flaky. Different code or settings can change outcomes.",
     "Missing, partial, unavailable, skipped, unknown, ambiguous and retry states break the sequence. Exact copied reports add no sample.",
     "Mixed identity totals include all project-scoped identities; only the first recorded mixed example per project is shown here. Check the originating saved JSON for other bounded examples.",
     ...ordinary.limits]);
}

const PARTIAL_REVIEW_SCHEMA="coverwhy-local-test-portfolio-partial-review-v1";
const OUTCOME_PARTIAL_SCHEMA="coverwhy-local-test-portfolio-outcome-and-partial-review-v1";
function partialRecordedCounts(value) {
  const v=record(value), records=count(v.records), counts=tally(v.outcomes,OUTCOMES);
  if (Object.values(counts).reduce((n,x)=>n+BigInt(x),0n)!==BigInt(records)) invalid();
  const examples=list(v.test_total_mismatch_examples,20).map(example=>{
    record(example);
    return fixed(example.container,["testsuite","testsuites"])+" declared "+count(example.declared_tests)+
      " / recorded "+count(example.recorded_tests);
  });
  const omitted=count(v.test_total_mismatch_examples_omitted);
  return records+" listed records ("+counts.passed+" passed, "+counts.failure+" failed, "+counts.error+
    " errors, "+counts.skipped+" skipped, "+counts.unknown+" unknown)"+
    (examples.length?"; "+examples.join("; "):"")+(omitted?"; "+omitted+" more container examples omitted":"");
}
function partialPortfolio(r) {
  const both=r.schema===OUTCOME_PARTIAL_SCHEMA;
  if (!both && r.schema!==PARTIAL_REVIEW_SCHEMA) invalid();
  const ordinary=both?outcomePortfolio(r,OUTCOME_PARTIAL_SCHEMA):testPortfolio(r,PARTIAL_REVIEW_SCHEMA);
  const title=both?"Saved project-scoped outcome and partial-record review":"Saved project-scoped partial-record review";
  if (r.status==="input_rejected") return {...ordinary,title};
  const review=record(r.partial_record_review), status=fixed(review.gate_status,["inconclusive","not_applicable_no_partial_slots"]);
  if (review.eligible_aggregate_samples_contributed!==0) invalid();
  const rows=[["Partial-record review status",status.replaceAll("_"," ")],
    ["Partial-review eligible aggregate samples contributed",0]];
  let anyPartial=false;
  for (const [index,p] of r.projects.entries()) {
    const name="Project #"+(index+1), local=record(p.partial_record_review);
    if (local.eligible_aggregate_samples_contributed!==0 || local.detail_rows_per_pair!==20) invalid();
    const runs=list(p.runs,32), slots=list(local.partial_slots,32), pairs=list(local.adjacent_pairs,31);
    const runStates=runs.map((run,i)=>{
      record(run); if (run.run!==i+1) invalid();
      return fixed(run.state,Object.keys(REPORT_SLOT_LABELS));
    });
    anyPartial ||= slots.length>0;
    for (const slot of slots) {
      record(slot); const n=count(slot.slot);
      if (runStates[n-1]!=="partial") invalid();
      rows.push([name+" partial slot "+n+" observed records",partialRecordedCounts(slot.observed_record_counts)]);
    }
    for (const entry of pairs) {
      record(entry); const a=count(entry.before_slot), b=count(entry.after_slot);
      if (b!==a+1 || entry.before_state!==runStates[a-1] || entry.after_state!==runStates[b-1] ||
          ![entry.before_state,entry.after_state].includes("partial") || entry.gate_status!=="inconclusive") invalid();
      const label=name+" adjacent partial review "+a+"–"+b;
      const st=fixed(entry.status,["not_compared","observed_only_inconclusive"]);
      if (st==="not_compared") {
        if (entry.comparison!==null) invalid();
        const reason=fixed(entry.reason,["adjacent_report_unavailable_or_duplicate","retry_marked_records_present"]);
        rows.push([label,"Not compared; "+reason.replaceAll("_"," ")+"; gate inconclusive"]);
      } else {
        const compared=record(entry.comparison), matched=count(compared.matched_unambiguous_record_identities);
        const changes=tally(compared.change_counts,["regression","newly_skipped","failure_kind_changed","recovered",
          "persistent_failure","ambiguous_identity","unknown_outcome","resumed","baseline_only","candidate_only","unchanged"]);
        const details=Object.entries(changes).filter(([,v])=>v>0).map(([key,v])=>v+" "+key.replaceAll("_"," ")).join(", ");
        rows.push([label,"Listed records only; "+matched+" matched identities; "+(details||"no recorded changes")+"; gate inconclusive"]);
        rows.push([name+" adjacent partial review "+a+"–"+b+" before/after records",
          partialRecordedCounts(compared.before_observed_record_counts)+" → "+partialRecordedCounts(compared.after_observed_record_counts)]);
      }
    }
  }
  if ((status==="inconclusive")!==anyPartial) invalid();
  return base(title,ordinary.explanation+" Partial-record comparisons remain inconclusive.",
    boundedRows([...rows,...ordinary.metrics],224),
    ["Listed parent testcase record comparisons are not individual subtest comparisons or verified complete runs.",
     "Only physically adjacent report slots are reviewed. Unavailable, copied or retry-marked evidence may block a pair.",
     "Declared and recorded counts are per-container examples, not additive totals; nested containers may overlap. One-sided identities are not proven additions or deletions.",
     "Partial-review records contribute zero eligible samples to portfolio totals, timing or repeated outcome review. No quality gate, independent user or execution count is inferred.",
     ...ordinary.limits]);
}

function endpointCompanionRows(member,companion,name) {
  record(companion);
  if (companion.evidence_origin!=="same_selected_history_observation" || companion.raw_report_binding_verified!==false ||
      companion.window_alignment!=="not_established" ||
      record(companion.delta).status!==record(record(member.deltas).tests).status) invalid();
  const rows=[];
  for (const side of ["base","head"]) {
    const saved=record(companion[side]), observation=member[side+"_observation"];
    if (saved.requested_run_id!==member[side+"_run_id"]) invalid();
    const label=name+" "+side+" endpoint JUnit records";
    if (observation===null) {
      if (saved.report_state!=="missing_endpoint" ||
          ["recorded_run_id","commit_sha","observed_at","reported_ci_state","completeness_attested","report_record_counts"].some(k=>saved[k]!==null)) invalid();
      rows.push([label,"missing endpoint; counts unavailable; completeness unavailable; recorded CI: unavailable"]);
      continue;
    }
    record(observation);
    const tests=record(observation.tests), state=fixed(saved.report_state,["observed","incomplete","not_collected"]);
    const complete=bool(saved.completeness_attested), ci=fixed(saved.reported_ci_state,["passed","failed","unknown"]);
    if (saved.recorded_run_id!==observation.run_id || saved.commit_sha!==observation.commit_sha ||
        saved.observed_at!==observation.observed_at || ci!==observation.ci_state || complete!==observation.complete ||
        state!==tests.state) invalid();
    let countsText="counts unavailable";
    if (state==="not_collected") {
      if (saved.report_record_counts!==null) invalid();
    } else {
      const fields=["records",...OUTCOMES], values=tally(saved.report_record_counts,fields);
      if (fields.some(k=>values[k]!==tests[k]) || OUTCOMES.reduce((total,k)=>total+BigInt(values[k]),0n)!==BigInt(values.records)) invalid();
      countsText=values.records+" records ("+values.passed+" passed, "+values.failure+" failed, "+values.error+
        " errors, "+values.skipped+" skipped, "+values.unknown+" unknown)";
    }
    rows.push([label,state.replaceAll("_"," ")+"; "+countsText+"; completeness "+
      (complete?"attested by caller":"not attested")+"; recorded CI: "+ci]);
  }
  return rows;
}

// Reuse the two standalone projections without merging their evidence.
// Project-label agreement is recorded selection metadata, not an endpoint
// join or repository identity assertion.
function composedPortfolio(r) {
  const partialReview=r.schema==="coverwhy-local-portfolio-review-v5";
  let endpointRecords=["coverwhy-local-portfolio-review-v2","coverwhy-local-portfolio-review-v4"].includes(r.schema);
  let outcomeReview=["coverwhy-local-portfolio-review-v3","coverwhy-local-portfolio-review-v4"].includes(r.schema);
  if ((!partialReview && !endpointRecords && !outcomeReview && r.schema!=="coverwhy-local-portfolio-review-v1") || r.advisory_only!==true) invalid();
  const status=fixed(r.status,["observations","evidence_incomplete","input_rejected"]);
  if (status==="input_rejected") {
    const reason=fixed(r.reason,["project_label_cohort_mismatch","invalid_selection"]);
    return base("Saved combined local portfolio review",
      reason==="project_label_cohort_mismatch" ? "Input rejected: the two saved selections had different declared project-label sets."
        : "Input rejected: the saved portfolio selections were invalid.",
      [["Recorded combined review status","input rejected"]],
      ["Review the original local selection and select the same distinct project labels for both independent reports. No combined result or gate is available."]);
  }
  const cohort=record(r.cohort), labels=list(cohort.project_labels,8);
  if (cohort.status!=="same_declared_project_labels" || count(cohort.project_count)!==labels.length ||
      labels.length<2 || labels.some(label=>typeof label!=="string" || !label) || new Set(labels).size!==labels.length ||
      cohort.same_repository_verified!==false || cohort.same_scope_verified!==false ||
      cohort.endpoint_alignment!=="not_established") invalid();
  const endpoints=record(r.coverage_endpoint_report), windows=record(r.junit_window_report);
  if (partialReview) {
    const options=record(r.review_options);
    endpointRecords=bool(options.endpoint_records); outcomeReview=bool(options.outcome_review);
    if (options.partial_review!==true || windows.schema!==(outcomeReview?OUTCOME_PARTIAL_SCHEMA:PARTIAL_REVIEW_SCHEMA)) invalid();
  }
  const c=coveragePortfolio(endpoints), w=partialReview?partialPortfolio(windows):outcomeReview?outcomePortfolio(windows):testPortfolio(windows);
  if (windows.status==="input_rejected") invalid();
  const completeCoverage=[...endpoints.coverage_cohorts,endpoints.test_cohort].every(row=>row.status==="observed_delta");
  if (status!==(completeCoverage && windows.status==="observations"?"observations":"evidence_incomplete")) invalid();
  function byLabel(input) {
    const rows=list(input,8), map=new Map();
    for (const row of rows) {
      record(row);
      if (!labels.includes(row.project) || map.has(row.project)) invalid();
      map.set(row.project,row);
    }
    if (map.size!==labels.length) invalid();
    return map;
  }
  const eps=byLabel(endpoints.members), win=byLabel(windows.projects), projects=byLabel(r.projects);
  const rows=[["Recorded combined review status",status.replaceAll("_"," ")],
    ["Shared caller-declared project labels",labels.length],["Repository identity verified","No"],
    ["Scope equivalence verified","No"],["Coverage endpoint / JUnit window alignment","Not established"],
    ...(endpointRecords?[["Recorded endpoint JUnit evidence origin","Same selected history observation"],["Raw report binding verified","No"]]:[]),
    ...c.metrics.map(([label,value])=>["Coverage endpoints: "+label,value]),
    ...w.metrics.filter(([label])=>!label.startsWith("Project #") ||
      (partialReview && /^Project #\d+ (?:partial slot |adjacent partial review )/u.test(label)) ||
      (outcomeReview && /^Project #\d+ (?:mixed known outcome identities|mixed identities with insufficient samples|repeated outcome change candidates|mixed without repeated pattern identities|first recorded mixed identity example|additional mixed identity examples withheld)$/u.test(label)))
      .map(([label,value])=>["JUnit windows: "+label,value])];
  const selectionStates=["selected_endpoints","missing_endpoint","ambiguous_time","reverse_time_order"];
  const evidenceStates=["observed_delta",...selectionStates.slice(1),"no_comparable_observation",
    "completeness_not_attested","incompatible_coverage_format","declared_coverage_unit_mismatch"];
  for (const [i,label] of labels.entries()) {
    const p=projects.get(label), ce=record(p.coverage_endpoints), jw=record(p.junit_window),
      ep=eps.get(label), window=win.get(label), name="Project #"+(i+1),
      epDeltas=record(ep.deltas);
    if (["branch","scope","flag","unit","base_run_id","head_run_id","selection_status"].some(k=>ce[k]!==ep[k]) ||
        ce.coverage_delta_status!==record(epDeltas.coverage).status || ce.endpoint_junit_delta_status!==record(epDeltas.tests).status ||
        jw.status!==window.status || jw.scope!=="caller_asserted_within_project_only" || jw.endpoint_alignment!=="not_established") invalid();
    const slots=tally(window.run_counts,Object.keys(REPORT_SLOT_LABELS));
    if (BigInt(count(jw.report_slots))!==Object.values(slots).reduce((n,v)=>n+BigInt(v),0n)) invalid();
    const unit=ce.unit==="lines"?"lines":PORTFOLIO_UNIT_LABELS[fixed(ce.unit,PORTFOLIO_UNITS)];
    rows.push([name+" coverage endpoint selection",unit+"; "+fixed(ce.selection_status,selectionStates).replaceAll("_"," ")],
      [name+" coverage / endpoint JUnit evidence","coverage: "+fixed(ce.coverage_delta_status,evidenceStates).replaceAll("_"," ")+"; endpoint JUnit: "+fixed(ce.endpoint_junit_delta_status,evidenceStates).replaceAll("_"," ")],
      [name+" JUnit window",fixed(jw.status,TEST_PORTFOLIO_STATUSES).replaceAll("_"," ")+"; "+jw.report_slots+" report slots; endpoint alignment not established"]);
    if (endpointRecords) rows.push(...endpointCompanionRows(ep,p.endpoint_junit_records,name));
    else if (Object.hasOwn(p,"endpoint_junit_records")) invalid();
  }
  const guidance=[];
  if (!completeCoverage) guidance.push("Recover selected coverage endpoint evidence, including missing endpoint JUnit records, before interpreting a withheld cohort.");
  if (windows.status!=="observations") guidance.push("Review each incomplete JUnit window: restore missing report slots and collect distinct comparable reports within that project.");
  return base("Saved combined local portfolio review",
    status==="evidence_incomplete" ? "The saved review records incomplete coverage endpoint or separate JUnit-window evidence."
      : "The saved review aligns caller-declared project labels only; endpoint and JUnit-window evidence remain separate.",
    boundedRows(rows,partialReview?320:outcomeReview?160:endpointRecords?128:80),
    ["The two families share declared labels only. Coverage endpoints and JUnit window slots are not joined by branch, commit, time range, scope or test population.",
     "Coverage uses summed covered and measured counts with separate native units and fixed cohorts; incomplete or overlapping cohorts retain unavailable results.",
     "Endpoint JUnit record counts and separate project-scoped identity observations are not substitutes for one another. Project-scoped identity counts are not verified independent executions.",
     "No combined score or timing-to-coverage correlation; no cross-project timing percentile, quality gate or hosted dashboard is inferred.",
     ...guidance,
     ...(endpointRecords?["Endpoint JUnit records are aggregate counts stored in the selected history observation, not raw report identity or window alignment. Incomplete or unattested counts are descriptive, not passing evidence. Missing endpoints and reports not collected have unavailable counts, distinct from a recorded zero. Review the original saved JSON for additional record metadata."]:[]),
     ...(partialReview?["JUnit-window partial-record reviews are listed parent testcase record comparisons, not individual subtest comparisons or complete runs. They contribute zero eligible aggregate samples and remain inconclusive, separate from endpoint records."]:[]),
     ...(outcomeReview?["The opt-in JUnit-window repeated-outcome-change candidate is not confirmed flaky. Its known segments belong only to those separate ordered windows, not coverage endpoints. Missing or uncertain states break the sequence; copied reports add no sample."]:[]),
     "Check the original explicit selections and full reports locally. Project names and revision labels are withheld from this copied projection; review counts before sharing."]);
}

// The timing portfolio is an import-only review of saved project-local
// comparisons, not a new timing engine. Counts survive omitted details;
// selected representative examples retain their actual sample sizes.
const TIMING_PORTFOLIO_SCHEMA = "coverwhy-local-test-portfolio-timing-v1";
const TIMING_PROJECT_STATUSES = {window_comparison_blocked:"Blocked window comparisons",
  timing_evidence_unavailable:"Projects with unavailable timing evidence",
  observed_comparison_with_exclusions:"Observed comparisons with exclusions",
  observed_window_comparison:"Observed window comparisons"};
const TIMING_IDENTITY_METRICS = {matched_unambiguous_observed_identities:"Matched unambiguous observed identities",
  before_only_unambiguous_observed_identities:"Earlier-only unambiguous observed identities",
  after_only_unambiguous_observed_identities:"Later-only unambiguous observed identities",
  eligible_matched_timing_identities:"Eligible matched timing identities",
  not_compared_due_to_project_blockers:"Matched identities not compared due to project blockers"};
const TIMING_DISPOSITIONS = {slower_candidate:"Slower candidates",faster_candidate:"Faster candidates",
  no_separated_shift:"No separated shift identities",inconclusive_evidence_gap:"Inconclusive timing evidence gaps",
  insufficient_samples:"Insufficient timing samples"};
function timingPortfolio(r) {
  if (r.schema!==TIMING_PORTFOLIO_SCHEMA || r.advisory_only!==true) invalid();
  const projects=list(r.projects,8);
  if (r.status==="input_rejected") {
    if (projects.length!==0) invalid();
    return base("Saved project-scoped timing portfolio","Input rejected by the saved report producer. No timing observations are available.",
      [["Recorded timing portfolio status","input rejected"]],
      ["Review the originating selection of earlier/later report slots locally; no comparison or quality gate is inferred."]);
  }
  const status=fixed(r.status,["observations","observations_with_exclusions","evidence_incomplete"]);
  if (!projects.length || count(r.project_count)!==projects.length ||
      r.caller_comparable_within_each_project_asserted!==true || r.caller_disjoint_ordered_windows_asserted!==true ||
      r.cross_project_comparability_verified!==false || r.independent_executions_verified!==false ||
      r.whole_run_completeness!=="unverified" || r.minimum_positive_samples_per_window!==3) invalid();
  const detailLimit=count(r.details_per_project);
  if (detailLimit<1 || detailLimit>100) invalid();
  const totals=record(r.totals), statuses=tally(totals.project_status_counts,Object.keys(TIMING_PROJECT_STATUSES)),
    identities=tally(totals.project_scoped_identity_counts,Object.keys(TIMING_IDENTITY_METRICS)),
    timing=tally(totals.project_scoped_timing_disposition_counts,Object.keys(TIMING_DISPOSITIONS));
  const inferredStatus=statuses.window_comparison_blocked || statuses.timing_evidence_unavailable ? "evidence_incomplete" :
    statuses.observed_comparison_with_exclusions ? "observations_with_exclusions" : "observations";
  const sum=x=>Object.values(x).reduce((n,v)=>n+BigInt(v),0n);
  if (status!==inferredStatus || sum(statuses)!==BigInt(projects.length)) invalid();
  const rows=[["Recorded timing portfolio status",status.replaceAll("_"," ")],["Selected project series",projects.length],
    ["Comparable settings within each project","Caller asserted"],["Ordered disjoint windows","Caller asserted"],
    ["Cross-project timing comparability verified","No"],["Independent executions verified","No"],
    ["Whole-run completeness","Unverified"],["Minimum positive passing samples per window",3],
    ...Object.entries(statuses).map(([k,v])=>[TIMING_PROJECT_STATUSES[k],v]),
    ...Object.entries(identities).map(([k,v])=>[TIMING_IDENTITY_METRICS[k],v]),
    ...Object.entries(timing).map(([k,v])=>[TIMING_DISPOSITIONS[k],v])];
  const accumulated={statuses:Object.fromEntries(Object.keys(statuses).map(k=>[k,0n])),
    identities:Object.fromEntries(Object.keys(identities).map(k=>[k,0n])),
    timing:Object.fromEntries(Object.keys(timing).map(k=>[k,0n]))};
  const slotText=v=>v.observed+" observed, "+v.partial+" partial, "+v.unavailable+" unavailable, "+v.duplicate+" duplicate";
  for (const [index,p] of projects.entries()) {
    record(p);
    const name="Project #"+(index+1), localStatus=fixed(p.status,Object.keys(TIMING_PROJECT_STATUSES)), summary=record(p.summary),
      counts=tally(summary,Object.keys(TIMING_IDENTITY_METRICS)), dispositions=tally(summary.timing_disposition_counts,Object.keys(TIMING_DISPOSITIONS)),
      before=record(p.before), after=record(p.after),
      a=tally(before.run_counts,Object.keys(REPORT_SLOT_LABELS)), b=tally(after.run_counts,Object.keys(REPORT_SLOT_LABELS)),
      blockers=list(p.blockers,4).map(v=>fixed(v,["same_report_bytes_across_windows","partial_or_unavailable_report_slots",
        "insufficient_distinct_observed_reports","no_unambiguous_matched_identities"]));
    const matched=counts.matched_unambiguous_observed_identities, earlier=counts.before_only_unambiguous_observed_identities,
      later=counts.after_only_unambiguous_observed_identities, eligible=counts.eligible_matched_timing_identities,
      blocked=counts.not_compared_due_to_project_blockers;
    const expectedStatus=blockers.length?"window_comparison_blocked":!eligible?"timing_evidence_unavailable":
      eligible!==matched || earlier || later || a.duplicate || b.duplicate?"observed_comparison_with_exclusions":"observed_window_comparison";
    if (count(before.unambiguous_observed_identities)!==matched+earlier || count(after.unambiguous_observed_identities)!==matched+later ||
        BigInt(eligible)!==BigInt(dispositions.slower_candidate)+BigInt(dispositions.faster_candidate)+BigInt(dispositions.no_separated_shift) ||
        blocked!==(blockers.length?matched:0) || sum(dispositions)+BigInt(blocked)!==BigInt(matched) || localStatus!==expectedStatus) invalid();
    accumulated.statuses[localStatus]++;
    for (const key of Object.keys(counts)) accumulated.identities[key]+=BigInt(counts[key]);
    for (const key of Object.keys(dispositions)) accumulated.timing[key]+=BigInt(dispositions[key]);
    rows.push([name+" status",localStatus.replaceAll("_"," ")],
      [name+" matched and one-sided identities",matched+" matched, "+earlier+" earlier-only, "+later+" later-only"],
      [name+" eligible / not compared due to blockers",eligible+" eligible, "+blocked+" blocked"],
      [name+" earlier report slots",slotText(a)],[name+" later report slots",slotText(b)],
      [name+" timing dispositions",dispositions.slower_candidate+" slower, "+dispositions.faster_candidate+" faster, "+
        dispositions.no_separated_shift+" no separated shift, "+dispositions.inconclusive_evidence_gap+" inconclusive, "+
        dispositions.insufficient_samples+" insufficient samples"]);
    if (blockers.length) rows.push([name+" comparison blockers",blockers.map(v=>v.replaceAll("_"," ")).join("; ")]);
    const detail=list(p.matched_tests,detailLimit), omitted=count(p.omitted_matched_rows);
    if (detail.length+omitted!==matched-blocked) invalid();
    const shown=new Set();
    for (const item of detail) {
      const view=record(record(item).timing), outcome=fixed(view.status,Object.keys(TIMING_DISPOSITIONS));
      if (shown.has(outcome)) continue;
      shown.add(outcome);
      const beforeSamples=count(view.baseline_positive_samples), afterSamples=count(view.candidate_positive_samples);
      if (beforeSamples>a.observed || afterSamples>b.observed) invalid();
      const change=view.p50_delta_seconds;
      const eligibleExample=["slower_candidate","faster_candidate","no_separated_shift"].includes(outcome);
      if (eligibleExample && (beforeSamples!==a.observed || afterSamples!==b.observed || Math.min(beforeSamples,afterSamples)<3 ||
          typeof change!=="string" || !/^-?(?:0|[1-9][0-9]{0,15})(?:\.[0-9]{1,6})?$/u.test(change))) invalid();
      if (!eligibleExample && change!==null) invalid();
      rows.push([name+" "+outcome.replaceAll("_"," ")+" example",beforeSamples+" → "+afterSamples+
        " positive passing samples; recorded p50 delta "+(change===null?"Unavailable":change+" s")]);
    }
    if (detail.length+omitted>shown.size) rows.push([name+" additional matched examples not displayed",detail.length+omitted-shown.size]);
  }
  for (const [key,values] of [["statuses",statuses],["identities",identities],["timing",timing]]) {
    if (Object.keys(values).some(k=>BigInt(values[k])!==accumulated[key][k])) invalid();
  }
  return base("Saved project-scoped timing portfolio",
    status==="evidence_incomplete"?"The saved timing portfolio records blocked or unavailable project timing comparisons.":
      status==="observations_with_exclusions"?"The saved timing portfolio records comparisons with excluded evidence.":
        "The saved timing portfolio records project-local window observations, not verified performance regressions.",
    boundedRows(rows,128),
    ["Only exact unambiguous identities within a caller-declared project can match. One-sided observations are not proven additions or deletions.",
     "Partial or unavailable report slots and copied bytes crossing windows can block a project comparison. Copied reports within a window add no samples. Other projects stay separate.",
     "A candidate needs a positive passing record in every distinct observed slot and at least three per window. Slower/faster candidates use a recorded separated range and minimum 0.1 s / 50% p50 difference. No separated shift is not evidence of timing equivalence; candidates do not prove causal regression.",
     "These are recorded testcase durations, not wall-clock timings, proven independent runs or statistical significance. Totals sum identity counts only; no pooled cross-project percentile or timing equivalence is inferred.",
     "Examples show at most one recorded matched identity per timing disposition within each project. Other details and private project/test names remain in the originating report. Not a hosted dashboard, CI gate or confirmed flakiness."]);
}

// The checkpoint report already computes exact fixed-cohort aggregates.
// Display saved adjacent deltas only; never bridge an omitted checkpoint or
// manufacture a new time ordering from per-project observations.
const PORTFOLIO_TREND_SCHEMA="coverwhy-portfolio-checkpoints-v1";
function trendWindow(value) {
  if (value===null) return null;
  const w=record(value), utc=/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/u;
  if (typeof w.earliest!=="string" || typeof w.latest!=="string" || !utc.test(w.earliest) ||
      !utc.test(w.latest) || w.earliest>w.latest) invalid();
  return w;
}
function trendPortfolio(r) {
  if (r.schema!==PORTFOLIO_TREND_SCHEMA || r.advisory_only!==true) invalid();
  const status=fixed(r.status,["observations","evidence_incomplete"]), members=list(r.members,16),
    points=list(r.checkpoints,16), memberByLabel=new Map(), units=emptyPortfolioUnits(), labels=new Set();
  if (members.length<2 || points.length<2) invalid();
  for (const m of members) {
    record(m);
    if (typeof m.project!=="string" || !m.project || memberByLabel.has(m.project)) invalid();
    memberByLabel.set(m.project,m);
    units[fixed(m.unit,PORTFOLIO_UNITS)]++;
  }
  const rows=[["Recorded trend status",status.replaceAll("_"," ")],["Selected project members",members.length],
    ["Selected checkpoints",points.length],["Checkpoint order","Caller declared; adjacent comparisons only"]];
  let previousLabel=null, previous=new Map(), complete=true;
  const unavailableReasons=["not_selected","run_not_in_export","conflicting_run_identity","inventory_identity_mismatch",
    "conflicting_aggregate_observations","expected_run_not_recorded","unlisted_run_without_observation","not_collected",
    "incomplete","completeness_not_attested","declared_coverage_format_mismatch"];
  const testFields=["records",...OUTCOMES];
  const testValues=value=>{
    const counts=tally(value,testFields);
    if (OUTCOMES.reduce((sum,k)=>sum+BigInt(counts[k]),0n)!==BigInt(counts.records)) invalid();
    return counts;
  };
  function sample(c,unit,expected,name,ordinal) {
    record(c);
    const key="Checkpoint #"+ordinal+" "+name, prior=previous.get(unit),
      observed=count(c.observed_members), state=fixed(c.status,["observed_checkpoint","incomplete_cohort"]);
    if (count(c.expected_members)!==expected || c.unit!==unit || observed>expected ||
        state!==(observed===expected?"observed_checkpoint":"incomplete_cohort")) invalid();
    const unavailable=list(c.unavailable_members,16), seen=new Set(), reasons=new Map();
    if (unavailable.length!==expected-observed) invalid();
    for (const entry of unavailable) {
      record(entry);
      const member=memberByLabel.get(entry.project);
      if (!member || seen.has(entry.project) || (unit!=="reported_test_records" && member.unit!==unit)) invalid();
      seen.add(entry.project);
      const reason=fixed(entry.status,unavailableReasons);
      reasons.set(reason,(reasons.get(reason)||0)+1);
    }
    const window=trendWindow(c.observation_window);
    if (state==="observed_checkpoint" && window===null) invalid();
    rows.push([key+" cohort",observed+"/"+expected+" observed; "+state.replaceAll("_"," ")],
      [key+" observation window",window?window.earliest+" → "+window.latest:"Unavailable"]);
    if (reasons.size) rows.push([key+" unavailable members",[...reasons].map(([reason,n])=>n+" "+reason.replaceAll("_"," ")).join("; ")]);
    const tests=unit==="reported_test_records", totalLabel=tests?key+" records":key+" weighted coverage";
    let totals=null;
    if (state==="observed_checkpoint") {
      totals=tests?testValues(c.totals):coverageEndpoint(c.totals);
      rows.push([totalLabel,tests?totals.records+" records ("+totals.passed+" passed, "+totals.failure+" failed, "+
        totals.error+" errors, "+totals.skipped+" skipped, "+totals.unknown+" unknown)":
        totals.covered+"/"+totals.measured+" ("+totals.display+"%)"]);
    } else {
      if (c.totals!==null) invalid();
      rows.push([totalLabel,PORTFOLIO_WITHHELD]);
    }
    const delta=record(c.delta_from_previous);
    const expectedDelta=!prior?"no_prior_checkpoint":!prior.totals || !totals?"adjacent_checkpoint_incomplete":
      prior.window.latest>=window.earliest?"overlapping_endpoint_windows":"observed_delta";
    if (delta.status!==expectedDelta) invalid();
    let display="No prior checkpoint";
    if (expectedDelta==="observed_delta") {
      if (tests) {
        for (const field of testFields) if (signedCount(delta[field])!==totals[field]-prior.totals[field]) invalid();
        display=delta.records+" records, "+delta.passed+" passed, "+delta.failure+" failed, "+delta.error+
          " errors, "+delta.skipped+" skipped, "+delta.unknown+" unknown";
      } else {
        const covered=signedCount(delta.covered), measured=signedCount(delta.measured);
        if (covered!==totals.covered-prior.totals.covered || measured!==totals.measured-prior.totals.measured ||
            bool(delta.denominator_shrank)!==(measured<0)) invalid();
        display=fixedPercentDisplay(delta.percentage_points_display,true)+" pp; "+covered+" covered, "+measured+" measured";
      }
    } else if (expectedDelta!=="no_prior_checkpoint") {
      display="Unavailable ("+expectedDelta.replaceAll("_"," ")+")";
    }
    if (!totals || !["observed_delta","no_prior_checkpoint"].includes(expectedDelta)) complete=false;
    rows.push([key+" adjacent delta",display]);
    return {totals,window};
  }
  for (const [index,p] of points.entries()) {
    record(p);
    if (p.ordinal!==index+1 || typeof p.label!=="string" || !p.label || labels.has(p.label) ||
        p.previous_checkpoint!==previousLabel) invalid();
    labels.add(p.label);
    previousLabel=p.label;
    const seenMembers=new Set();
    for (const member of list(p.members,16)) {
      record(member);
      const original=memberByLabel.get(member.project);
      if (!original || seenMembers.has(member.project) ||
          ["branch","scope","flag","unit","format"].some(k=>member[k]!==original[k])) invalid();
      seenMembers.add(member.project);
    }
    if (seenMembers.size!==members.length) invalid();
    const current=new Map();
    for (const c of list(p.coverage_cohorts,PORTFOLIO_UNITS.length)) {
      const unit=fixed(record(c).unit,PORTFOLIO_UNITS);
      if (!units[unit] || current.has(unit)) invalid();
      current.set(unit,sample(c,unit,units[unit],PORTFOLIO_UNIT_LABELS[unit],index+1));
    }
    if (PORTFOLIO_UNITS.some(unit=>Boolean(units[unit])!==current.has(unit))) invalid();
    current.set("reported_test_records",sample(p.test_cohort,"reported_test_records",members.length,"Endpoint JUnit",index+1));
    previous=current;
  }
  if (status!==(complete?"observations":"evidence_incomplete")) invalid();
  return base("Saved fixed-cohort portfolio checkpoints",
    complete?"Every recorded cohort and adjacent comparison has observations; continuous history remains unverified.":
      "The saved checkpoints record complete or incomplete cohorts and explicitly withheld adjacent deltas.",
    rows,
    ["Every checkpoint retains the same declared member selection. Line, Go weighted statement, GCOV reported physical source-line and grouped JaCoCo source-line totals are separate sums of covered/measured counts, never an incomplete subset score or a mean of percentages.",
     "Only adjacent complete selected checkpoints with strictly forward, disjoint time ranges yield recorded deltas. No interpolation, carried observation or gap-bridging delta is inferred.",
     "The saved time ranges are selected observation metadata, not synchronized CI or continuous history. Test-record counts are not unique tests or independent executions.",
     "Checkpoint and project labels, branch and revision identities are withheld; review the original saved JSON locally for full selection details. Even timestamp ranges and counts can be private. This is an advisory local report, not a hosted dashboard or quality gate."]);
}

// Import only the already saved service query document. Do not connect to
// a service, open a store, infer a predecessor, or disclose labels/cursors.
const SERVICE_QUERY_KINDS=["coverwhy-service-run","coverwhy-service-history","coverwhy-service-tests"];
const SERVICE_GATES=["native_failed","native_unverified","skipped","tests_contradict_native","policy_unavailable",
  "advisory_only","policy_failed","policy_inconclusive","no_applicable_gate","tests_incomplete","passed"];
function serviceScopeText(value) {
  const r=record(value), state=fixed(r.state,["observed","carried","missing","incomplete"]),
    unit=r.unit===null?null:fixed(r.unit,["lines","statements"])==="lines"?"lines":"Go statements";
  if (state==="observed") {
    if (unit===null) invalid();
    const [covered,measured]=pair([r.covered,r.measured]);
    return "observed; "+covered+"/"+measured+" "+unit;
  }
  if (r.covered!==null || r.measured!==null || (state==="missing" && unit!==null)) invalid();
  return state+"; current counts unavailable"+(unit?" ("+unit+")":"")+(r.recorded===false?"; scope not recorded":"");
}
function serviceTestsText(value) {
  if (value===null) return "not collected; record counts unavailable";
  const r=record(value), keys=["records","passed","failed","error","skipped","unknown"],
    state=fixed(r.state,["observed","incomplete","missing"]);
  if (state==="missing") {
    if (keys.some(k=>r[k]!==null)) invalid();
    return "missing; record counts unavailable";
  }
  const v=tally(r,keys);
  if (keys.slice(1).reduce((n,k)=>n+BigInt(v[k]),0n)!==BigInt(v.records)) invalid();
  return state+"; "+v.records+" listed records ("+v.passed+" passed, "+v.failed+" failed, "+v.error+
    " errors, "+v.skipped+" skipped, "+v.unknown+" unknown)";
}
function serviceDeltaText(value) {
  const r=record(value), status=fixed(r.status,["withheld","compared"]);
  if (status==="withheld") {
    const reason=fixed(r.reason,["current_not_observed","no_previous_run_in_window","timestamp_not_unique",
      "previous_not_observed","unit_changed","current_has_conflicts","previous_has_conflicts"]);
    return "Withheld: "+reason.replaceAll("_"," ");
  }
  const covered=signedCount(r.covered), measured=signedCount(r.measured);
  let points="percentage-point delta unavailable";
  if (r.percent_points!==null) {
    if (typeof r.percent_points!=="string" || !/^-?(?:0|[1-9][0-9]{0,2})\.[0-9]{2}$/u.test(r.percent_points) ||
        Math.abs(Number(r.percent_points))>100) invalid();
    points=r.percent_points+" pp; "+fixed(r.direction,["up","down","unchanged"]);
  } else if (r.direction!==null) invalid();
  return "Compared: "+covered+" covered, "+measured+" measured; "+points;
}
function serviceQuery(r) {
  const kind=fixed(r.kind,SERVICE_QUERY_KINDS), isRun=kind==="coverwhy-service-run",
    isHistory=kind==="coverwhy-service-history", items=list(r.items,isRun?1:200);
  if (r.schema_version!==1 || (r.next_cursor!==null && (isRun || typeof r.next_cursor!=="string" || !r.next_cursor))) invalid();
  const rows=[["Runs on saved page",items.length],["Next page indicated",r.next_cursor===null?"No":"Yes (select next page locally)"]];
  for (const [i,run] of items.entries()) {
    record(run);
    const name="Run #"+(i+1), gate=fixed(run.gate,SERVICE_GATES);
    rows.push([name+" recorded gate",gate.replaceAll("_"," ")]);
    if (count(run.conflicts)) rows.push([name+" recorded conflicting observations",run.conflicts]);
    if (bool(run.shared_sources)) rows.push([name+" shared source bytes noted","Yes; distinct execution not established"]);
    if (isHistory) {
      rows.push([name+" coverage",serviceScopeText(run)],[name+" coverage delta",serviceDeltaText(run.delta)]);
    } else {
      const native=record(run.native);
      rows.push([name+" native status",fixed(native.status,["passed","failed","skipped","unknown"])],
        [name+" JUnit records",serviceTestsText(isRun?run.tests:run)]);
    }
    if (isRun) {
      const scopeCounters={flag:0,component:0};
      for (const scope of list(run.scopes,512)) {
        record(scope);
        let label="total";
        if (scope.name!=="total") {
          if (typeof scope.name!=="string") invalid();
          const prefix=fixed(scope.name.split(":")[0],["flag","component"]);
          label=prefix+" #"+(++scopeCounters[prefix]);
        }
        rows.push([name+" "+label+" coverage",serviceScopeText(scope)]);
      }
      const shards=record(run.shards), received=count(shards.received),
        expected=shards.expected===null?"unknown":count(shards.expected);
      rows.push([name+" recorded shards",fixed(shards.state,["complete","partial","unknown"])+"; "+received+" received / "+expected+" expected"]);
      if (run.policy===null) rows.push([name+" policy","Unavailable"]);
      else {
        const policy=record(run.policy);
        rows.push([name+" policy",fixed(policy.mode,["strict","advisory"])+"; "+fixed(policy.verdict,["pass","fail","inconclusive"])]);
      }
    }
  }
  const title=isRun?"Saved local service run":isHistory?"Saved local service coverage history":"Saved local service test history";
  return base(title,items.length?(isRun?"One explicit saved run query; stored evidence and advisory gate.":"Newest-first saved page of local observations, not continuous history."):
    "No run observations were returned for the saved selection. No passing or zero-coverage result is inferred.",
    rows,
    ["This is a saved local service query document, not a hosted result or authenticated live store read. Run, repository, source and cursor labels are withheld.",
     "Recorded gates are the originating service evidence verdicts, not an editor evaluation or assertion of merge safety; successful query execution is not a gate pass.",
     "Missing, incomplete or carried coverage is unavailable as a current count, not zero. No gap-bridging delta is computed by the editor; only saved adjacent comparison results are shown.",
     "JUnit values are listed record counts, not unique tests or independent executions. Native status, identity, time and shard completeness remain caller assertions; copied source bytes can represent repeated evidence.",
     "A next-page indication does not imply full history completeness. Retrieve any next page explicitly using the original local query and its cursor. Review the original local JSON privately."]);
}

const GCOV_V1_ADVISORY="coverwhy-gcov-json-v1-advisory-v1";
function gcovV1Advisory(r) {
  if (r.schema!==GCOV_V1_ADVISORY || r.status!=="observed_only" ||
      r.format!=="gcov-json-v1" || r.format_version!=="1" ||
      r.unit!=="reported source line instances" || r.branch_identity_evidence!=="unavailable" ||
      r.function_entry_evidence!=="unavailable" || r.policy_gate_supported!==false ||
      r.report_completeness_verified!==false || r.report_provenance_verified!==false) invalid();
  const rows=[["Strict policy gate supported","No"],["Native branch identity evidence","Unavailable"],
    ["Function-entry evidence","Unavailable"],["Report completeness verified","No"],["Report provenance verified","No"]];
  for (const [side,label] of [["before","Baseline"],["after","Candidate"]]) {
    const o=record(r["observation_"+side]), [executed,measured]=pair([o.executed_line_instances,o.measured_line_instances]),
      physical=count(o.distinct_measured_line_numbers);
    const total=pair(r[side]);
    if (total[0]!==executed || total[1]!==measured || physical>measured) invalid();
    let arcs="Unavailable (no reported arcs)";
    if (o.taken_branch_records!==null || o.branch_records!==null) {
      const values=pair([o.taken_branch_records,o.branch_records]);
      if (!values[1]) invalid();
      arcs=values.join("/");
    }
    rows.push([label+" reported source line instances",executed+"/"+measured],
      [label+" distinct measured line numbers",physical],[label+" reported taken arc records",arcs]);
  }
  rows.push(["Listed source records",list(r.source_observations,256).length],
    ["Source scope changed",bool(r.scope_changed)?"Yes":"No"]);
  return base("Saved GCOV JSON v1 advisory comparison","Observed counts from explicitly selected version 1 GCOV reports.",
    rows,["Reported source line instances are not distinct physical line counts, statements or fully executed blocks. Distinct measured line numbers are context, not the instance-rate denominator.",
     "Taken arc counts describe reported arcs with positive counts; not gcov's separate branches-executed metric. No reported arcs means unavailable, not zero coverage.",
     "Version 1 lacks native source/destination block identities. No branch pairing, function entry matching, condition coverage, revision alignment or strict gate is established.",
     "Compiler flags, source scope, report completeness and provenance remain unverified. Raw source labels and names are withheld."]);
}
const HISTORY_TREND_SCHEMA="coverwhy-local-history-v1";
const HISTORY_ENDPOINT_SCHEMA="coverwhy-history-endpoint-comparison-v1";
const HISTORY_FORMAT_UNITS={"gcov-json":"reported physical source lines (GCOV JSON)",go:"Go statements",
  "coverage-py":"executable lines (coverage.py)",lcov:"lines (LCOV)",cobertura:"lines (Cobertura)",
  "jacoco":"reported ungrouped source lines (JaCoCo)",
  "jacoco-grouped":"reported group-qualified source lines (JaCoCo)"};
function historyCoverage(value) {
  const c=record(value),state=fixed(c.state,["observed","incomplete","not_collected"]);
  if(state==="not_collected") return "Not collected";
  const [covered,measured]=pair([c.covered,c.measured]),format=fixed(c.format,Object.keys(HISTORY_FORMAT_UNITS));
  if(state==="observed" && !measured) invalid();
  return state+"; "+covered+"/"+measured+" "+HISTORY_FORMAT_UNITS[format]+(state==="incomplete"?"; incomplete evidence":"");
}
function historyTestText(value) {
  const t=record(value),state=fixed(t.state,["observed","incomplete","not_collected"]);
  if(state==="not_collected") return "Not collected";
  const keys=["records","passed","failure","error","skipped","unknown"],v=tally(t,keys);
  if(keys.slice(1).reduce((n,k)=>n+BigInt(v[k]),0n)!==BigInt(v.records)) invalid();
  return state+"; "+v.records+" listed records ("+v.passed+" passed, "+v.failure+" failed, "+v.error+
    " errors, "+v.skipped+" skipped, "+v.unknown+" unknown)";
}
function historyDeltaText(value,isCoverage) {
  const d=record(value),status=fixed(d.status,["observed_delta","no_prior_in_window","ambiguous_time",
    "missing_endpoint","reverse_time_order","no_comparable_observation","completeness_not_attested","incompatible_coverage_format"]);
  if(status!=="observed_delta") return "Withheld: "+status.replaceAll("_"," ");
  if(isCoverage) return "Observed delta: "+fixedPercentDisplay(d.percentage_points_display,true)+" pp; "+
    signedCount(d.covered)+" covered, "+signedCount(d.measured)+" measured";
  return "Observed delta: "+signedCount(d.records)+" listed records; "+signedCount(d.failure)+
    " failed, "+signedCount(d.error)+" errors, "+signedCount(d.skipped)+" skipped";
}
function historyObservationRows(label,value) {
  if(value===null) return [[label+" coverage","Missing endpoint"],[label+" JUnit records","Missing endpoint"]];
  const r=record(value);
  return [[label+" coverage",historyCoverage(r.coverage)],[label+" JUnit records",historyTestText(r.tests)],
    [label+" completeness",bool(r.complete)?"Attested by caller":"Not attested"],
    [label+" recorded CI state",fixed(r.ci_state,["passed","failed","unknown"])]];
}
function localHistory(r) {
  const endpoint=r.schema===HISTORY_ENDPOINT_SCHEMA,rows=[];
  if(endpoint) {
    const status=fixed(r.status,["selected_endpoints","missing_endpoint","ambiguous_time","reverse_time_order"]);
    rows.push(["Endpoint selection status",status.replaceAll("_"," ")],
      ["Intervening records",r.intervening_record_count===null?"Unavailable":count(r.intervening_record_count)],
      ...historyObservationRows("Baseline observation",r.base_observation),
      ...historyObservationRows("Candidate observation",r.head_observation),
      ["Selected endpoint coverage delta",historyDeltaText(record(r.deltas).coverage,true)],
      ["Selected endpoint test delta",historyDeltaText(r.deltas.tests,false)]);
  } else {
    if(r.schema!==HISTORY_TREND_SCHEMA || r.status!=="observations") invalid();
    const observations=list(r.rows,1000);
    rows.push(["Saved observation rows",observations.length],["Window truncated",bool(r.truncated)?"Yes":"No"]);
    for(const [i,value] of observations.entries()) {
      const label="Observation #"+(i+1),o=record(value),d=record(o.deltas);
      rows.push(...historyObservationRows(label,o),
        [label+" coverage delta",historyDeltaText(d.coverage,true)],
        [label+" test delta",historyDeltaText(d.tests,false)]);
    }
  }
  return base(endpoint?"Saved local history endpoint comparison":"Saved local history observations",
    endpoint?"Explicit saved endpoints, not continuous history.":"Saved selected history rows in producer order; no inferred intermediate observations.",
    boundedRows(rows,256),["GCOV JSON history uses reported physical source lines, not line-instance counts from the advisory comparison. Grouped JaCoCo history uses reported group-qualified source-line members; ungrouped JaCoCo history is a distinct native format, not pooled with it or other producer units.",
     "No strict gate, branch or function identity pairing is inferred from aggregate history. Changes to format or incomplete evidence can withhold a saved delta.",
     "Only the saved deltas are displayed; the editor does not bridge gaps, infer execution or authenticate repository, time, completeness or CI status.",
     "JUnit counts concern listed records, not unique identities or independent executions. Keep native CI gates and inspect original local reports."]);
}

function reportKind(r) {
  if (r.schema===GCOV_V1_ADVISORY) return "gcovV1Advisory";
  if ([HISTORY_TREND_SCHEMA,HISTORY_ENDPOINT_SCHEMA].includes(r.schema)) return "localHistory";
  if (SERVICE_QUERY_KINDS.includes(r.kind)) return "serviceQuery";
  if (r.schema === PORTFOLIO_TREND_SCHEMA) return "trendPortfolio";
  if (r.schema === TIMING_PORTFOLIO_SCHEMA) return "timingPortfolio";
  if (r.schema === OUTCOME_REVIEW_SCHEMA) return "outcomePortfolio";
  if ([PARTIAL_REVIEW_SCHEMA,OUTCOME_PARTIAL_SCHEMA].includes(r.schema)) return "partialPortfolio";
  if (["coverwhy-local-portfolio-review-v1","coverwhy-local-portfolio-review-v2","coverwhy-local-portfolio-review-v3","coverwhy-local-portfolio-review-v4","coverwhy-local-portfolio-review-v5"].includes(r.schema)) return "composedPortfolio";
  if (r.schema === "coverwhy-portfolio-endpoints-v1") return "coveragePortfolio";
  if (r.schema === "coverwhy-local-test-portfolio-v1") return "testPortfolio";
  if (r.kind === "coverwhy-pr-check-preview") return "prCheckPreview";
  if (r.tool === "coverwhy-check") return "policyEvidence";
  if (r.schema === "coverwhy-scope-evidence-preview-v1") return "scopeEvidence";
  if (r.schema === "coverwhy-pr-health-v1") return "prHealth";
  if (r.schema === "coverwhy.tests.diagnose") return "testsDiagnose";
  if (r.format === "junit-xml") return "tests";
  if (r.mode === "single" && Array.isArray(r.total) && Array.isArray(r.files)) return "coverageSingle";
  if (Array.isArray(r.before) && Array.isArray(r.after) && Array.isArray(r.files) && typeof r.scope_changed === "boolean") return "coverage";
  if (r.schema_version === 1 && obj(r.base) && obj(r.candidate) && "finding_count" in r.base &&
      "identity_comparison_performed" in r) return "quality";
  if (Array.isArray(r.sources) && Array.isArray(r.diagnostics) && Array.isArray(r.tracebacks) && "paths_included" in r) return "locations";
  if (r.schema_version === 1 && r.mode === "diagnose" && obj(r.signals)) return "log";
  if (r.schema_version === 1 && r.mode === "compare" && obj(r.comparison) && "base_line_count" in r) return "logCompare";
  if (r.schema_version === 1 && r.mode === "compare" && obj(r.base) && "file_members" in r.base && obj(r.candidate)) return "package";
  throw new PreviewError("unsupported_report");
}
function projectReport(buffer, expectedKind = null, imported = false) {
  const r = decodeReport(buffer), kind = reportKind(r);
  if (expectedKind !== null && kind !== expectedKind) invalid();
  const model = ({
    coverageSingle: r => coverageSingle(r, !imported && expectedKind === "coverageSingle"),
    coverage: r => coverage(r, !imported && expectedKind === "coverage"), testsDiagnose, tests: junit, quality,
    log: r => log(r, "log"), logCompare: r => log(r, "logCompare"),
    locations: sourceLocations, package: packageReview, prHealth, prCheckPreview, policyEvidence, scopeEvidence,
    coveragePortfolio, testPortfolio, outcomePortfolio, partialPortfolio, composedPortfolio, timingPortfolio, trendPortfolio, serviceQuery, gcovV1Advisory, localHistory
  })[kind](r);
  model.origin = imported ? "Imported saved JSON (shape subset only; origin not verified)" : "Local backend output (saved-input scope not verified)";
  return model;
}

function escapeHtml(text) {
  return String(text).replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;").replaceAll("'", "&#39;");
}
function renderHtml(model) {
  const e = escapeHtml;
  const rows = model.metrics.map(([label, value]) => "<tr><th scope=\"row\">" + e(label) + "</th><td>" + e(value) + "</td></tr>").join("");
  return '<!doctype html><html lang="en"><head><meta charset="UTF-8"><meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; base-uri \'none\'; form-action \'none\';"><meta name="viewport" content="width=device-width, initial-scale=1"><title>CoverWhy local review</title><style>body{color:var(--vscode-editor-foreground);background:var(--vscode-editor-background);font-family:var(--vscode-font-family);padding:24px;max-width:850px;line-height:1.55}h1{font-size:1.6em}p.notice{border:1px solid var(--vscode-widget-border,var(--vscode-editor-foreground));padding:12px}table{border-collapse:collapse;width:100%;margin:1em 0}th,td{padding:.65em;border-bottom:1px solid var(--vscode-editorGroup-border);text-align:left;vertical-align:top}th{font-weight:600}small{display:block;margin-bottom:1em}li{padding:.3em 0}</style></head><body><h1>' + e(model.title) + '</h1><small>' + e(model.origin) + '</small><p>' + e(model.explanation) + '</p><p class="notice">' + e(model.advisory) + '</p><table><caption>Recorded evidence</caption><tbody>' + rows + '</tbody></table><h2>What to check next</h2><ul>' + model.limits.map(l => "<li>" + e(l) + "</li>").join("") + "</ul><p>" + e(model.locations.length) + " private relative location hint(s) retained. Use the CoverWhy source-location command to review one locally; the summary never prints paths.</p><p>Use the CoverWhy preview-and-copy command to inspect the shareable text before copying it.</p></body></html>";
}
function summaryText(model) {
  return [model.title, model.origin, model.explanation,
    ...model.metrics.map(([label, value]) => label + ": " + String(value)), ...model.limits, model.advisory].join("\n");
}

// The Markdown handoff formats only the already projected advisory model.
// Keep every projected metric, next check and uncertainty; the original
// reports and private location hints are not part of the copy.
function markdownLiteral(value) {
  return String(value).replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;")
    .replaceAll("\\","\\\\").replaceAll("`","\\`").replaceAll("*","\\*").replaceAll("_","\\_")
    .replaceAll("[","\\[").replaceAll("]","\\]").replaceAll("~","\\~");
}
function summaryMarkdown(model) {
  const literal=markdownLiteral;
  const groups=new Map([["Recorded evidence",[]],["Coverage endpoints",[]],["JUnit windows",[]],["Per-project evidence",[]]]);
  for (const [original,value] of model.metrics) {
    let group="Recorded evidence",label=original;
    if (original.startsWith("Coverage endpoints: ")) { group="Coverage endpoints";label=original.slice("Coverage endpoints: ".length); }
    else if (original.startsWith("JUnit windows: ")) { group="JUnit windows";label=original.slice("JUnit windows: ".length); }
    else if (/^Project #\d+ /u.test(original)) group="Per-project evidence";
    else {
      const checkpoint=/^(Checkpoint #\d+) (.+)$/u.exec(original);
      if (checkpoint) {
        group=checkpoint[1]; label=checkpoint[2];
        if (!groups.has(group)) groups.set(group,[]);
      }
    }
    groups.get(group).push("- **"+literal(label)+":** "+literal(value));
  }
  const lines=["# "+literal(model.title),"",literal(model.origin),"",literal(model.explanation)];
  for (const [heading,metrics] of groups) if (metrics.length) {
    lines.push("","## "+heading,"",...metrics);
  }
  lines.push("","## What to check next","",...model.limits.map(l=>"- "+literal(l)),
    "","## Review before sharing","",literal(model.advisory));
  return lines.join("\n");
}

module.exports = { decodeReport, projectReport, renderHtml, summaryText, summaryMarkdown, escapeHtml };
