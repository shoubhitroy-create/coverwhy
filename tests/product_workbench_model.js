/* Test the exact browser model in the existing local Node runtime.
   The test data arrives from Python's real offline CLIs over stdin. */
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const root = path.resolve(__dirname, "..");
for (const file of ["catalog.js", "samples.js", "pr-catalog.js", "model.js"])
  require(path.join(root, "docs", "product-workbench", file));
const model = globalThis.CW_WORKBENCH;
const payload = JSON.parse(fs.readFileSync(0, "utf8"));
const clone = d => JSON.parse(JSON.stringify(d));
const decoded = d => model.decode(JSON.stringify(d));
const json = d => JSON.stringify(d);
const checks = [];
function check(name, fn) { fn(); checks.push(name); }
function assertNoCanary(v) { assert(!json(v).includes("PRIVATE_CANARY")); assert(!model.summarize(v).includes("PRIVATE_CANARY")); }

check("actual CLI single diagnosis preserves fixed marker counts and references", () => {
  const v = decoded(payload.diagnose);
  assert.equal(v.type, "ci");
  assert.equal(v.ci.slots[0].matching, payload.diagnose.signals.matched_lines);
  for (const x of payload.diagnose.signals.clusters) {
    const m = v.ci.markers.find(r => r.signature === x.signature);
    assert.equal(m.current, x.count); assert.deepEqual(m.currentRefs, x.line_numbers);
  }
  assertNoCanary(v);
});
check("actual CLI comparison preserves before/after marker observations", () => {
  const v = decoded(payload.compare);
  assert.equal(v.ci.slots[0].lines, payload.compare.base_line_count);
  for (const x of payload.compare.comparison.changes) {
    const m = v.ci.markers.find(r => r.signature === x.signature);
    assert.equal(m.previous, x.base_count); assert.equal(m.current, x.candidate_count);
    assert.deepEqual(m.previousRefs, x.base_line_numbers); assert.deepEqual(m.currentRefs, x.candidate_line_numbers);
  }
  assertNoCanary(v);
});
check("two single summaries compare only with caller assertion and same catalog", () => {
  const a = decoded(payload.diagnose), b = decoded(payload.head);
  assert.equal(model.compareCI(a, b, false), null);
  const v = model.compareCI(a, b, true);
  assert(v.ci.attested);
  const other = decoded(payload.compare);
  assert.equal(model.compareCI(a, other, true), null);
  assert.equal(model.compareCI(a, model.decode(payload.raw, true), true), null);
  for (const x of payload.compare.comparison.changes) {
    const m = v.ci.markers.find(r => r.signature === x.signature);
    assert.equal(m.previous, x.base_count); assert.equal(m.current, x.candidate_count);
  }
});
check("uninspected lines withhold pair comparison", () => {
  const a = decoded(payload.partial), b = decoded(payload.head);
  assert(a.ci.slots[0].missing);
  assert.match(a.status, /Incomplete/);
  assert.equal(model.compareCI(a, b, true), null);
});
check("actual support schema is safe minimized CI evidence", () => {
  const v = decoded(payload.support);
  assert.equal(v.ci.slots[0].matching, payload.support.slots.log.matching);
  assert(v.ci.markers.every(x => !x.currentRefs.length));
  assertNoCanary(v);
});
check("quick-scan exact subset marker counts and line numbers agree with CLI", () => {
  const v = model.decode(payload.raw, true);
  assert.equal(v.type, "raw");
  const subset = new Set(globalThis.CW_WORKBENCH_CATALOG.rawRules.map(r => r.signature));
  const want = payload.diagnose.signals.clusters.filter(r => subset.has(r.signature));
  assert.equal(v.ci.markers.length, want.length);
  for (const x of want) {
    const m = v.ci.markers.find(r => r.signature === x.signature);
    assert.equal(m.current, x.count); assert.deepEqual(m.currentRefs, x.line_numbers);
  }
  assertNoCanary(v);
});
check("quick-scan no marker remains outcome unknown, and requires explicit option", () => {
  assert.throws(() => model.decode("all passed", false));
  const v = model.decode("all passed", true);
  assert.equal(v.ci.slots[0].matching, 0); assert.match(v.status, /unknown/i);
});
check("raw quick scan rejects terminal, Unicode, oversized lines, incomplete and decorated records", () => {
  for (const x of ["\u001b[31merror", "é", "x".repeat(4097),
    "2026-12-25T10:00:00Z npm ERR! code EAI_AGAIN", "##[error]npm ERR! code ETIMEDOUT",
    "x\ry", "-----BEGIN PRIVATE KEY-----", " ".repeat(4097) + "x"])
    assert.throws(() => model.decode(x, true));
});
check("raw coverage/XML hands off without analysis", () => {
  for (const x of ["mode: count\nx 1", "<testsuite></testsuite>", "SF:file.js\nDA:1,1"])
    assert.throws(() => model.decode(x, true), /coverage\/XML/);
});
check("configuration default and required evidence matches actual CLI counts", () => {
  const v = decoded(payload.config);
  assert.equal(v.type, "config");
  for (const [key, value] of Object.entries(payload.config.counts)) {
    const fact = v.facts.find(r => r.name === key.replaceAll("_", " "));
    assert(fact); assert.equal(fact.value, String(value));
  }
  assertNoCanary(v);
});
check("configuration evolution and scope mismatch have explicit advisory output", () => {
  const v = decoded(payload.evolution);
  assert(v.facts.some(f => f.name === "default changed" && f.value === "1"));
  const mismatch = decoded(payload.configScopeMismatch);
  assert.match(mismatch.status, /scope mismatch/i); assert.equal(mismatch.details.length, 0);
  assert.equal(model.compareCI(v, decoded(payload.config), true), null);
});
check("PR summary metrics use canonical labels and review/uncertainty remain parallel", () => {
  const p = globalThis.CW_WORKBENCH_PR_CATALOG.sample;
  const v = decoded(p);
  assert.match(v.status, /not an approval/i);
  assert(v.facts.some(f => f.name === "missing" && f.value === "1"));
  assert(v.details.some(r => r.lines.includes("Uncertainty observations: 1")));
  for (const r of p.rows) {
    const detail = v.details.find(d => d.title.endsWith("slot " + r.slot));
    for (const m of r.metrics) assert(detail.lines.includes(m.label + ": " + m.value));
  }
  assertNoCanary(v);
});
if (payload.prComplete) {
  check("full producer PR summary preserves all canonical metric and reason observations", () => {
    const v = decoded(payload.prComplete);
    assert.equal(v.details.length, payload.prComplete.rows.length);
    for (const r of payload.prComplete.rows) {
      const detail = v.details.find(d => d.title.endsWith("slot " + r.slot));
      for (const m of r.metrics) assert(detail.lines.includes(m.label + ": " + m.value));
      for (const codes of [r.review_reasons, r.change_reasons, r.uncertainty_reasons])
        for (const code of codes) assert(detail.lines.some(line => line.includes(code.replaceAll("_"," "))));
    }
  });
}
check("PR repeated family slots and non-slot row ordering are supported without identity aliasing", () => {
  const p = clone(globalThis.CW_WORKBENCH_PR_CATALOG.sample);
  const missing = clone(p.rows.find(r => r.status === "missing"));
  missing.family = p.rows[0].family; missing.slot = p.rows.length + 1;
  p.rows.unshift(missing); p.counts.missing++;
  const v = decoded(p);
  assert.equal(v.details.length, p.rows.length);
  assert.equal(new Set(v.details.map(r => r.title)).size, p.rows.length);
});
check("unknown PR field/code, count mismatch, fake status and label injection rejected", () => {
  for (const mutate of [
    d => {d.extra = "PRIVATE_CANARY";},
    d => {d.rows[0].metrics[0].code = "PRIVATE_CANARY";},
    d => {d.rows[0].metrics[0].label = "<img src=x onerror=PRIVATE_CANARY>";},
    d => {d.counts.missing++;},
    d => {d.overall_status = "observations_only";},
    d => {d.rows[0].review_reasons = [];},
    d => {d.rows[0].metrics[0].value = "9007199254740993 -> 1";},
    d => {d.rows[0].metrics[0].value = "<script>PRIVATE_CANARY</script>";}
  ]) {
    const p = clone(globalThis.CW_WORKBENCH_PR_CATALOG.sample); mutate(p); assert.throws(() => decoded(p));
  }
});
check("PR unknown reason identifiers rejected even when syntactically safe", () => {
  const p = clone(globalThis.CW_WORKBENCH_PR_CATALOG.sample);
  p.rows[0].review_reasons[0] = "private_canary";
  assert.throws(() => decoded(p));
});
check("malicious CI description, count or duplicate marker and extra field rejected", () => {
  for (const mutate of [
    d => {d.signals.clusters[0].description = "<svg onload=PRIVATE_CANARY>";},
    d => {d.signals.matched_lines++;},
    d => {d.signals.clusters.push(d.signals.clusters[0]);},
    d => {d.extra = "PRIVATE_CANARY";},
    d => {d.timing.observations.push({source:"PRIVATE_CANARY",elapsed_us:1,start_line:1,end_line:1});}
  ]) { const p = clone(payload.diagnose); mutate(p); assert.throws(() => decoded(p)); }
});
check("config fixed count/row IDs and states cannot be replaced by private input", () => {
  for (const mutate of [
    d => {d.counts.PRIVATE_CANARY = 1;},
    d => {d.rows[0].presence = "PRIVATE_CANARY";},
    d => {d.rows[0].slot = 99999;},
    d => {d.rows[0].extra = "<svg onload=PRIVATE_CANARY>";}
  ]) { const p = clone(payload.config); mutate(p); assert.throws(() => decoded(p)); }
  const p = clone(payload.config);
  p.limits.push("<script>PRIVATE_CANARY</script>");
  assertNoCanary(decoded(p));
});
check("strict JSON rejects duplicate including escaped keys, deep nesting and oversized numeric text", () => {
  for (const input of ['{"a":1,"a":2}', '{"a":1,"\\u0061":2}', '{"x":'+"[".repeat(35)+"0"+"]".repeat(35)+'}',
    '{"x":1e999}', '{"x":1.0}', '{"x":1.0000000000000001}', '{"x":9007199254740993}', '{"x":'+"9".repeat(101)+'}', '{"x":true,}', '{"x":"bad\n"}', '{"x":01}', '{"x":1} trailing'])
    assert.throws(() => model.parseStrict(input));
  const o = model.parseStrict('{"__proto__":{"x":1}}');
  assert.equal(Object.getPrototypeOf(o), null); assert.equal(Object.prototype.x, undefined);
});
check("summary preview omits line references, raw text and timing details", () => {
  const v = decoded(payload.timed);
  const summary = model.summarize(v);
  assert.match(summary, /advisory only/i);
  assert(!summary.includes("Log line reference:"));
  assert(!summary.includes("Observed seconds:"));
  assert(!summary.includes("PRIVATE_CANARY"));
  assert(summary.length < 65000);
});
check("oversized and unknown JSON rejected", () => {
  assert.throws(() => model.decode(" ".repeat(model.MAX_BYTES + 1)));
  assert.throws(() => model.decode('{"schema":"PRIVATE_CANARY"}'));
});
check("all deterministic synthetic presets load as supported reports", () => {
  for (const sample of Object.values(globalThis.CW_WORKBENCH_SAMPLES)) assert(decoded(sample).title);
  assert(decoded(globalThis.CW_WORKBENCH_PR_CATALOG.sample).title);
});
console.log(JSON.stringify({count: checks.length, checks}));
