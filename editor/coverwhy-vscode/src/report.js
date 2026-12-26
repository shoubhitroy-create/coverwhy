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
  try { text = new TextDecoder("utf-8", {fatal: true}).decode(buffer); } catch (_) { invalid(); }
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
      // Projected fields are exact lexical integer counts only. Preserve the
      // distinction for decimal/exponent tokens without rendering raw numbers.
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
function coverage(r) {
  if (Object.hasOwn(r, "schema_version") || Object.hasOwn(r, "schema")) invalid();
  if (["directory","diff"].includes(r.mode)) invalid();
  const a = pair(r.before), b = pair(r.after), scope = bool(r.scope_changed), files = list(r.files);
  const trend = compareRatio(a, b);
  const findings = [];
  const listedBefore = [0n, 0n], listedAfter = [0n, 0n];
  for (const file of files) {
    record(file);
    const old = pair(file.before), current = pair(file.after);
    // Changed-file rows need not cover every measured file. Their reported
    // nonnegative units must nevertheless fit within whole-report totals.
    // BigInt keeps even hostile sums exact beyond Number.MAX_SAFE_INTEGER.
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
  return base("Coverage comparison", explanation,
    [["Covered units", a[0] + " → " + b[0]], ["Measured units", a[1] + " → " + b[1]],
      ["Recorded file scope changed", scope ? "Yes" : "Not reported"], ["Listed file rows", files.length]],
    ["Counts refer to the reports' native measurement units. File-list equality is not proof every CI shard ran.",
     "Compare the same coverage tool, test selection and instrumentation. This is not a coverage gate."], findings);
}

const TEST_COUNTS = ["ambiguous_identity","baseline_only","candidate_only","failure_kind_changed","newly_skipped",
  "persistent_failure","recovered","regression","resumed","unchanged","unknown_outcome"];
const OUTCOMES = ["error","failure","passed","skipped","unknown"];
function junit(r) {
  if (r.schema_version !== 1 || r.format !== "junit-xml") invalid();
  function snapshot(s) {
    record(s); const records = count(s.records), outcomes = tally(s.outcomes, OUTCOMES);
    if (OUTCOMES.reduce((n, k) => n + BigInt(outcomes[k]), 0n) !== BigInt(records)) invalid();
    const mismatches = Object.hasOwn(s, "summary_mismatches") ? count(s.summary_mismatches) : 0;
    return {records, outcomes, mismatches};
  }
  const a = snapshot(r.baseline), b = snapshot(r.candidate), c = tally(r.change_counts, TEST_COUNTS);
  record(r.scope); const scope = bool(r.scope.comparable_asserted);
  const uncertainty = list(r.scope.gate_uncertainty, 10_000).length;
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
      ["Reported regressions", c.regression], ["Newly skipped", c.newly_skipped], ["Baseline-only identities", c.baseline_only],
      ["Candidate-only identities", c.candidate_only], ["Ambiguous identities", c.ambiguous_identity],
      ["Unknown outcomes", c.unknown_outcome], ["Recorded scope uncertainty items", uncertainty],
      ...(mismatched ? [["Suites with inconsistent declared totals", a.mismatches + " → " + b.mismatches]] : []),
      ["Comparable completion asserted by report author", scope ? "Yes, not independently verified" : "No"]],
    ["An absent identity may have been renamed, omitted or not collected; it is not proven removed.",
      "Compare producer/test collection and completed scope before interpreting outcome changes."], locations);
}

function quality(r) {
  if (r.schema_version !== 1 || r.advisory_only !== true) invalid();
  const left = record(r.base), right = record(r.candidate);
  const a = count(left.finding_count), b = count(right.finding_count);
  const c = tally(r.counts, ["only_in_base","only_in_candidate","changed_at_location","same_at_location","ambiguous_groups","omitted_rows"]);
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
    ["A finding absent from one report is not proof a defect was fixed. Location shifts can change report identity." ]);
}

const LOG_CATEGORIES = Object.freeze({dependency:"Dependency markers",network:"Network markers",timeout:"Timeout markers",compile:"Compiler markers",test:"Test markers",build:"Build markers",resource:"Resource markers",permission:"Permission markers",annotation:"Runner annotations",runtime:"Runtime markers",exit:"Exit markers"});
function markerCategories(rows, compare = false) {
  const totals = new Map();
  for (const row of list(rows,10000)) {
    record(row);
    if (typeof row.category !== "string") invalid();
    const label = Object.hasOwn(LOG_CATEGORIES,row.category) ? LOG_CATEGORIES[row.category] : "Other reported markers";
    const entry = totals.get(label) || [0n,0n];
    if (compare){entry[0] += BigInt(count(row.base_count)); entry[1] += BigInt(count(row.candidate_count));}
    else entry[1] += BigInt(count(row.count));
    totals.set(label,entry);
  }
  return [...totals].sort((a,b)=>a[0].localeCompare(b[0])).map(([label,[a,b]])=>
    [label,compare?a.toString()+" → "+b.toString():b.toString()]);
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
  const c = record(r.comparison), totals = tally(c.counts, ["only_in_candidate","only_in_base","count_increased","count_decreased","same_count"]),
    limited = bool(c.partial), a = count(r.base_line_count), b = count(r.candidate_line_count);
  return base("Saved CI log signal comparison",
    totals.only_in_candidate || totals.count_increased ? "Newly observed or more frequent marker types warrant review." :
      "No selected increase marker was observed; log contents do not establish job success or completeness.",
    [["Recorded lines", a + " → " + b], ["Candidate-only marker types", totals.only_in_candidate],
      ["Base-only marker types", totals.only_in_base], ["Increased marker types", totals.count_increased],
      ["Decreased marker types", totals.count_decreased], ["Base uninspected lines", count(r.base_uninspected_lines)],
      ["Candidate uninspected lines", count(r.candidate_uninspected_lines)], ["Partial comparison", limited ? "Yes" : "Not reported"],
      ...markerCategories(c.changes,true)],
    ["An absent marker is not evidence of fixed bugs. Compare the same job, options, steps and logging level."]);
}

function sourceLocations(r) {
  const c = tally(r.counts, ["diagnostic_occurrences","retained_diagnostic_occurrences","omitted_diagnostic_occurrences",
    "withheld_locations","tracebacks_seen","omitted_tracebacks","traceback_frames_seen","omitted_frames","uninspected_lines"]);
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
  const a = record(r.base), b = record(r.candidate), c = tally(r.counts, ["added","removed","content_changed","same_bytes","content_withheld"]);
  const leftComplete = bool(a.content_hashing_complete), rightComplete = bool(b.content_hashing_complete);
  const status = fixed(r.status,["observed","incomplete_content_observation"]);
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

// Immutable allowlist supplied by the PR-summary producer; never use a report's
// own metric labels or arbitrary reason text. Unknown future codes are withheld.
const PR_VOCAB = require("./pr-health-vocabulary.json");
const PR_STATUS = PR_VOCAB.statuses;
const PR_STATUS_TEXT = ["Review observations","Needs evidence","Observed changes","No selected change observed","Missing","Invalid"];
const PR_FAMILIES = new Set(PR_VOCAB.families), PR_REASONS = new Set(PR_VOCAB.reason_codes);
const PR_OVERALL = PR_VOCAB.overall_statuses;
const PR_PROVENANCE = {recorded_match:"Recorded revision match", recorded_mismatch:"Recorded revision mismatch", unavailable:"Revision evidence unavailable",not_requested:"Revision check not requested"};
function metricValue(value) {
  if (typeof value === "number") return count(value);
  if (typeof value !== "string" || !/^(?:0|[1-9][0-9]{0,15}) -> (?:0|[1-9][0-9]{0,15})$/u.test(value)) invalid();
  const [a,b] = value.split(" -> ").map(BigInt);
  if (a > BigInt(Number.MAX_SAFE_INTEGER) || b > BigInt(Number.MAX_SAFE_INTEGER)) invalid();
  return a.toString() + " → " + b.toString();
}
function reasonPreview(items) {
  return items.filter(item=>PR_REASONS.has(item)).slice(0,1).map(item=>item.replaceAll("_"," ")).join("");
}
function prHealth(r) {
  if (r.schema !== PR_VOCAB.schema || r.advisory_only !== true) invalid();
  const overall = fixed(r.overall_status, PR_OVERALL);
  const attested = bool(r.scope_attested_by_user), rows = list(r.rows, PR_VOCAB.maximum_rows), totals = tally(r.counts, PR_STATUS);
  const calculated = Object.fromEntries(PR_STATUS.map(s=>[s, 0])), used = new Set();
  const metrics = PR_STATUS.map((s,i)=>[PR_STATUS_TEXT[i], totals[s]]);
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
    if (!["invalid","missing"].includes(status) && status !== inferred) invalid();
    const hints = [reasonPreview(reviews),reasonPreview(uncertainties)].filter(Boolean);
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
  if (PR_STATUS.some(s=>calculated[s] !== totals[s])) invalid();
  const inferredOverall = calculated.review_observed ? PR_OVERALL[0] : unsure ? PR_OVERALL[1] : PR_OVERALL[2];
  if (overall !== inferredOverall) invalid();
  metrics.push(["Metric details withheld or omitted",omitted]);
  return base("Unified PR evidence review",
    overall === PR_OVERALL[0] ? "The saved summary records review observations; evidence gaps can still coexist." :
      overall === PR_OVERALL[1] ? "The saved summary records incomplete evidence." :
        "The saved summary lists observations only, not a clean, approved or merge-ready verdict.",
    [...metrics, ...extra],
    ["The saved summary is not an independently verified PR or CI result. Missing, invalid and uncertain rows remain visible.",
      "Only fixed known reason hints and exact count metrics are shown. Producer text, labels and revisions are not copied; inspect the original report privately for complete detail."]);
}

function reportKind(r) {
  if (r.schema === "coverwhy-pr-health-v1") return "prHealth";
  if (r.format === "junit-xml") return "tests";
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
    coverage, tests: junit, quality, log: r=>log(r,"log"), logCompare: r=>log(r,"logCompare"), locations: sourceLocations,
    package: packageReview, prHealth
  })[kind](r);
  model.origin = imported ? "Imported saved JSON (shape subset only; origin not verified)" : "Local backend output (saved-input scope not verified)";
  return model;
}

function escapeHtml(text) {
  return String(text).replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;")
    .replaceAll('"',"&quot;").replaceAll("'","&#39;");
}
function renderHtml(model) {
  // No scripts, forms, command links, external resources or user-controlled CSS.
  // All text fields escaped even though the projection only emits fixed text and counts.
  const e = escapeHtml;
  const rows = model.metrics.map(([label, value])=>"<tr><th scope=\"row\">"+e(label)+"</th><td>"+e(value)+"</td></tr>").join("");
  return '<!doctype html><html lang="en"><head><meta charset="UTF-8"><meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; base-uri \'none\'; form-action \'none\';"><meta name="viewport" content="width=device-width, initial-scale=1"><title>CoverWhy local review</title><style>body{color:var(--vscode-editor-foreground);background:var(--vscode-editor-background);font-family:var(--vscode-font-family);padding:24px;max-width:850px;line-height:1.55}h1{font-size:1.6em}p.notice{border:1px solid var(--vscode-widget-border,var(--vscode-editor-foreground));padding:12px}table{border-collapse:collapse;width:100%;margin:1em 0}th,td{padding:.65em;border-bottom:1px solid var(--vscode-editorGroup-border);text-align:left;vertical-align:top}th{font-weight:600}small{display:block;margin-bottom:1em}li{padding:.3em 0}</style></head><body><h1>'+e(model.title)+'</h1><small>'+e(model.origin)+'</small><p>'+e(model.explanation)+'</p><p class="notice">'+e(model.advisory)+'</p><table><caption>Recorded evidence</caption><tbody>'+rows+'</tbody></table><h2>What to check next</h2><ul>'+model.limits.map(l=>"<li>"+e(l)+"</li>").join("")+"</ul><p>"+e(model.locations.length)+" private relative location hint(s) retained. Use the CoverWhy source-location command to review one locally; the summary never prints paths.</p><p>Use the CoverWhy preview-and-copy command to inspect the shareable text before copying it.</p></body></html>";
}
function summaryText(model) {
  return [model.title, model.origin, model.explanation,
    ...model.metrics.map(([label,value])=>label+": "+String(value)), ...model.limits, model.advisory].join("\n");
}

module.exports = { decodeReport, projectReport, renderHtml, summaryText, escapeHtml };
