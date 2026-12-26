/* Private, bounded projection of explicitly supported saved evidence formats.
   No DOM, network, storage, file writes, or producer text rendering. */
(() => {
  "use strict";
  const catalog = globalThis.CW_WORKBENCH_CATALOG, prCatalog = globalThis.CW_WORKBENCH_PR_CATALOG;
  const MAX_BYTES = 512 * 1024, MAX_LINES = 100000, MAX_LINE = 4096;
  const BAD = "Invalid or unsupported saved report structure.";
  const require = (ok) => { if (!ok) throw new Error(BAD); };
  const own = (o, k) => Object.prototype.hasOwnProperty.call(o, k);
  const object = (x) => x !== null && typeof x === "object" && !Array.isArray(x);
  const exact = (x, required, optional = []) => {
    require(object(x) && required.every(k => own(x, k)) &&
      Object.keys(x).every(k => required.includes(k) || optional.includes(k)));
    return x;
  };
  const array = (x, max) => { require(Array.isArray(x) && x.length <= max); return x; };
  const count = (n, max = MAX_LINES, min = 0) => {
    require(Number.isSafeInteger(n) && n >= min && n <= max); return n;
  };
  const text = (x, max = 8192) => { require(typeof x === "string" && x.length <= max); return x; };
  const boolean = (x) => { require(typeof x === "boolean"); return x; };
  const oneOf = (x, list) => { require(list.includes(x)); return x; };
  const sum = (xs) => xs.reduce((a, b) => a + b, 0);
  const label = x => x.replaceAll("_", " ");
  const markerNames = Object.keys(catalog.markers);
  const rawRules = catalog.rawRules.map(r => ({signature: r.signature, re: new RegExp(r.pattern)}));

  // Duplicate keys must not silently overwrite one another. Use a bounded
  // parser with null-prototype objects; never attach user keys to a DOM object.
  function parseStrict(input) {
    require(typeof input === "string" && input.length <= MAX_BYTES);
    let pos = 0, nodes = 0;
    const ws = () => { while (pos < input.length && " \t\r\n".includes(input[pos])) pos++; };
    const str = () => {
      require(input[pos] === '"');
      const start = pos++;
      let escaped = false;
      while (pos < input.length) {
        const c = input[pos++];
        if (escaped) escaped = false;
        else if (c === "\\") escaped = true;
        else if (c === '"') {
          require(pos - start <= 65536);
          try { return JSON.parse(input.slice(start, pos)); } catch { throw new Error(BAD); }
        }
      }
      throw new Error(BAD);
    };
    // All accepted schemas use exact integer JSON values (and selected
    // canonical numeric strings); do not round fractions/exponents to ints.
    const number = /-?(?:0|[1-9][0-9]*)/y;
    function value(depth) {
      ws(); require(depth <= 32 && ++nodes <= 80000);
      const c = input[pos];
      if (c === '"') return str();
      if (c === "{") {
        const result = Object.create(null); pos++; ws();
        if (input[pos] === "}") { pos++; return result; }
        while (true) {
          ws(); const key = str(); require(!own(result, key)); ws();
          require(input[pos++] === ":"); result[key] = value(depth + 1); ws();
          if (input[pos] === "}") { pos++; return result; }
          require(input[pos++] === ",");
        }
      }
      if (c === "[") {
        const result = []; pos++; ws();
        if (input[pos] === "]") { pos++; return result; }
        while (true) {
          result.push(value(depth + 1)); ws();
          if (input[pos] === "]") { pos++; return result; }
          require(input[pos++] === ",");
        }
      }
      for (const [literal, result] of [["true", true], ["false", false], ["null", null]]) {
        if (input.startsWith(literal, pos)) { pos += literal.length; return result; }
      }
      number.lastIndex = pos;
      const match = number.exec(input); require(match && match[0].length <= 17);
      pos = number.lastIndex;
      const n = Number(match[0]); require(Number.isSafeInteger(n)); return n;
    }
    const result = value(0); ws(); require(pos === input.length); return result;
  }
  const fact = (name, value) => ({name, value: String(value)});
  const row = (title, lines, share = lines) => ({title, lines, share});
  const newView = (type, title, status, facts, details, notes, shareNotes = notes) =>
    ({type, title, status, facts, details, notes, shareNotes});
  const sig = x => oneOf(x, markerNames);
  function refs(x, n, lines) {
    const values = array(x, 8).map(v => count(v, lines, 1));
    require(values.length === Math.min(n, 8) && values.every((v, i) => i === 0 || v > values[i - 1]));
    return values;
  }
  const uniqueRefs = xs => require(new Set(xs).size === xs.length);
  const marker = (signature, current, currentRefs, previous = null, previousRefs = []) =>
    ({signature, current, currentRefs, previous, previousRefs});
  const slot = (lines, matching, missing) => {
    lines = count(lines, MAX_LINES, 1);
    missing = count(missing, lines);
    matching = count(matching, lines - missing);
    return {lines, matching, missing};
  };
  const timingKinds = {
    github_log_group: "Log-group elapsed time", ctest_reported_total: "CTest reported total",
    maven_reported_total: "Maven reported total", unittest_reported_total: "unittest reported total"
  };
  const timingIssues = ["group_depth_limit", "unmatched_group_end", "missing_or_invalid_boundary_timestamp",
    "clock_moved_back_within_group", "interval_out_of_range", "unrecognized_producer_duration",
    "unclosed_group", "no_recognized_duration_evidence"];
  function validateTiming(t, lines) {
    exact(t, ["status", "basis", "counts", "issues", "omitted_observations", "observations"]);
    const status = oneOf(t.status, ["available", "partial", "unavailable"]); require(t.basis === catalog.timingBasis);
    exact(t.counts, ["group_intervals", "producer_totals", "unclosed_groups"]);
    const total = count(t.counts.group_intervals, lines) + count(t.counts.producer_totals, lines);
    count(t.counts.unclosed_groups, lines);
    require(object(t.issues));
    for (const [key, val] of Object.entries(t.issues)) {
      oneOf(key, timingIssues); exact(val, ["count", "example_lines"]); count(val.count, lines + 1, 1);
      array(val.example_lines, 3).forEach(n => count(n, lines, 1));
    }
    const observations = array(t.observations, 32).map(o => {
      exact(o, ["source", "elapsed_us", "start_line", "end_line"]);
      const source = oneOf(o.source, Object.keys(timingKinds));
      const duration = count(o.elapsed_us, Number.MAX_SAFE_INTEGER);
      const start = count(o.start_line, lines, 1), end = count(o.end_line, lines, start);
      return {source, duration, start, end};
    });
    require(observations.length + count(t.omitted_observations, lines) === total);
    require(status === (total ? Object.keys(t.issues).length ? "partial" : "available" : "unavailable"));
    return {status, observations, total};
  }
  const ciHeader = ["schema_version", "mode", "advisory_only", "privacy", "interpretation"];
  const ciChanges = ["only_in_candidate", "only_in_base", "count_increased", "count_decreased", "same_count"];
  function ciStatus(a, b) { return !a ? "only_in_candidate" : !b ? "only_in_base" :
    b > a ? "count_increased" : b < a ? "count_decreased" : "same_count"; }
  function parseCI(d) {
    require(d.schema_version === 1 && d.advisory_only === true);
    require(d.privacy === catalog.ciPrivacy && d.interpretation === catalog.ciInterpretation);
    const seen = new Set();
    let slots, markers, timing = null;
    if (d.mode === "diagnose") {
      exact(d, ciHeader.concat(["line_count", "signals", "timing"]));
      const s = exact(d.signals, ["matched_lines", "unmatched_lines", "uninspected_lines", "limited", "clusters"]);
      const a = slot(d.line_count, s.matched_lines, s.uninspected_lines);
      require(count(s.unmatched_lines, a.lines) + a.matching + a.missing === a.lines && s.limited === Boolean(a.missing));
      const all = [];
      markers = array(s.clusters, markerNames.length).map(m => {
        exact(m, ["signature", "category", "count", "line_numbers", "description"]);
        const signature = sig(m.signature); require(!seen.has(signature)); seen.add(signature);
        require(m.category === catalog.markers[signature].category &&
          m.description === catalog.markers[signature].description);
        const n = count(m.count, a.matching, 1), r = refs(m.line_numbers, n, a.lines);
        all.push(...r); return marker(signature, n, r);
      });
      require(sum(markers.map(m => m.current)) === a.matching); uniqueRefs(all);
      slots = [a]; timing = validateTiming(d.timing, a.lines);
    } else {
      require(d.mode === "compare");
      exact(d, ciHeader.concat(["base_line_count", "candidate_line_count", "base_uninspected_lines",
        "candidate_uninspected_lines", "comparison", "comparison_note"])); require(d.comparison_note === catalog.ciComparisonNote);
      const a = slot(d.base_line_count, 0, d.base_uninspected_lines);
      const b = slot(d.candidate_line_count, 0, d.candidate_uninspected_lines);
      const c = exact(d.comparison, ["changes", "counts", "partial", "scope_verified", "evidence_limits"]);
      require(c.scope_verified === false && c.partial === Boolean(a.missing || b.missing));
      array(c.evidence_limits, 16).forEach(v => text(v));
      const ar = [], br = [], actual = Object.fromEntries(ciChanges.map(key => [key, 0]));
      markers = array(c.changes, markerNames.length).map(m => {
        exact(m, ["signature", "category", "base_count", "candidate_count", "delta", "status",
          "base_line_numbers", "candidate_line_numbers"]);
        const signature = sig(m.signature); require(!seen.has(signature)); seen.add(signature);
        require(m.category === catalog.markers[signature].category);
        const old = count(m.base_count, a.lines - a.missing), current = count(m.candidate_count, b.lines - b.missing);
        require(old + current > 0 && m.delta === current - old && m.status === ciStatus(old, current));
        actual[m.status]++;
        const x = refs(m.base_line_numbers, old, a.lines), y = refs(m.candidate_line_numbers, current, b.lines);
        ar.push(...x); br.push(...y); return marker(signature, current, y, old, x);
      });
      exact(c.counts, ciChanges); ciChanges.forEach(k => require(c.counts[k] === actual[k]));
      uniqueRefs(ar); uniqueRefs(br);
      a.matching = count(sum(markers.map(m => m.previous)), a.lines - a.missing);
      b.matching = count(sum(markers.map(m => m.current)), b.lines - b.missing);
      slots = [a, b];
    }
    return ciView("ci", slots, markers, timing);
  }
  function parseSupport(d) {
    exact(d, ["schema", "schema_version", "advisory_only", "scope_verified", "mode", "slots",
      "markers", "interpretation", "privacy"]);
    require(d.schema === "coverwhy-ci-log-support" && d.schema_version === 1 &&
      d.advisory_only === true && d.scope_verified === false);
    require(d.interpretation === catalog.supportInterpretation && d.privacy === catalog.supportPrivacy);
    const names = oneOf(d.mode, ["diagnose", "compare"]) === "compare" ? ["base", "candidate"] : ["log"];
    exact(d.slots, names);
    const slots = names.map(n => {
      const s = exact(d.slots[n], ["lines", "matching", "uninspected"]);
      return slot(s.lines, s.matching, s.uninspected);
    });
    const seen = new Set(), totals = names.map(() => 0);
    const markers = array(d.markers, markerNames.length).map(m => {
      exact(m, ["signature", "counts"]);
      const signature = sig(m.signature); require(!seen.has(signature)); seen.add(signature);
      exact(m.counts, names);
      const values = names.map((n, i) => {
        const v = count(m.counts[n], slots[i].matching); totals[i] += v; return v;
      });
      require(sum(values) > 0);
      return marker(signature, values.at(-1), [], names.length === 2 ? values[0] : null, []);
    });
    require(totals.every((n, i) => n === slots[i].matching));
    return ciView("ci", slots, markers, null);
  }
  function ciView(type, slots, markers, timing, attested = false) {
    const compare = slots.length === 2;
    const partial = slots.some(s => s.missing > 0);
    const status = partial ? "Incomplete marker evidence" :
      sum(slots.map(s => s.matching)) ? "Recognized marker observations" : "No recognized markers; outcome unknown";
    const title = type === "raw" ? "Narrow CI log scan" :
      compare ? "CI marker comparison" : "CI log diagnosis";
    const facts = [];
    for (const [i, s] of slots.entries()) {
      const name = compare ? (i ? "Candidate" : "Baseline") : "Log";
      facts.push(fact(name + " lines", s.lines), fact(name + " matching lines", s.matching),
        fact(name + " uninspected lines", s.missing));
    }
    const details = markers.slice().sort((a, b) => compare ?
      Math.abs(b.current - b.previous) - Math.abs(a.current - a.previous) || a.signature.localeCompare(b.signature) :
      b.current - a.current || a.signature.localeCompare(b.signature)).map(m => {
      const info = catalog.markers[m.signature];
      const line = compare ? "Matching lines: " + m.previous + " → " + m.current +
        " (" + label(ciStatus(m.previous, m.current)) + ")" : "Matching lines: " + m.current;
      const share = [line, "Category: " + info.category];
      const lines = share.slice();
      if (m.previousRefs.length) lines.push("Baseline line references: " + m.previousRefs.join(", "));
      if (m.currentRefs.length) lines.push((compare ? "Candidate" : "Log") + " line references: " + m.currentRefs.join(", "));
      return row(info.description, lines, share);
    });
    if (timing) {
      facts.push(fact("Timing evidence", timing.status), fact("Observed timing records", timing.total));
      for (const t of timing.observations) {
        const whole = Math.floor(t.duration / 1e6), fraction = String(t.duration % 1e6).padStart(6, "0").replace(/0+$/, "");
        details.push(row(timingKinds[t.source], [
          "Observed seconds: " + whole + (fraction ? "." + fraction : ""),
          "Log line reference: " + t.start + "–" + t.end,
          "Observed records can overlap; do not sum them."
        ], []));
      }
    }
    const notes = [
      "Marker counts are matching log lines, not unique failures. Final job outcome and cause are unknown.",
      "Absence of a marker is not evidence that a defect was fixed. Confirm the job status and scope separately.",
      "Only fixed marker categories and numeric observations are shown. Raw logs, names and paths are withheld."
    ];
    if (compare) notes.push(attested ? "Comparable scope was asserted by you, not independently verified." :
      "The saved comparison does not independently verify job, step, toolchain or verbosity scope.");
    if (type === "raw") notes.unshift("Quick scan recognizes only five exact marker families in supported plain ASCII logs. Use the full offline CLI for complete marker and timing analysis.");
    if (timing) notes.push("Timing records describe producer totals or elapsed log groups, not active work, complete job time or root cause.");
    const view = newView(type, title, status, facts, details, notes);
    view.ci = {slots, markers, comparable: !compare, attested};
    return view;
  }
  function quickScan(input) {
    // ASCII and plain standalone records only; annotated/time-stamped/control
    // logs require the full CLI. No extraction from markup or arbitrary prefix.
    require(/^[\x20-\x7e\t\r\n]*$/.test(input) && !/\r(?!\n)/.test(input));
    const lines = input.split("\n"); if (input.endsWith("\n")) lines.pop();
    require(lines.length > 0 && lines.length <= MAX_LINES && lines.some(s => s.trim()));
    const grouped = new Map(); let matched = 0;
    for (let i = 0; i < lines.length; i++) {
      const normalized = lines[i].replace(/\r$/, "").replace(/\t/g, " ");
      const line = normalized.trim();
      require(normalized.length <= MAX_LINE && !/^\[?\d{4}-\d\d-\d\dT/.test(line) &&
        !line.startsWith("::") && !line.startsWith("##[") &&
        !line.includes("-----BEGIN ") && !line.includes("-----END "));
      for (const rule of rawRules) {
        if (!rule.re.test(line)) continue;
        if (!grouped.has(rule.signature)) grouped.set(rule.signature, marker(rule.signature, 0, []));
        const m = grouped.get(rule.signature); m.current++; matched++;
        if (m.currentRefs.length < 8) m.currentRefs.push(i + 1);
        break;
      }
    }
    return ciView("raw", [slot(lines.length, matched, 0)], Array.from(grouped.values()), null);
  }
  function compareCI(a, b, attested) {
    if (!a?.ci?.comparable || !b?.ci?.comparable || a.type !== b.type || !attested) return null;
    // Two complete same-catalog single summaries; partial evidence abstains.
    if (a.ci.slots[0].missing || b.ci.slots[0].missing) return null;
    const old = new Map(a.ci.markers.map(m => [m.signature, m]));
    const now = new Map(b.ci.markers.map(m => [m.signature, m]));
    const markers = Array.from(new Set([...old.keys(), ...now.keys()])).map(signature =>
      marker(signature, now.get(signature)?.current || 0, now.get(signature)?.currentRefs || [],
        old.get(signature)?.current || 0, old.get(signature)?.currentRefs || []));
    return ciView(a.type, [a.ci.slots[0], b.ci.slots[0]], markers, null, true);
  }
  const configPresence = ["undeclared_template_key", "required_missing", "optional_missing",
    "alias_collision", "alias_only", "canonical_present"];
  const configChecks = {
    literal_evidence: ["withheld_sensitive_or_unclassified", "unknown_nonliteral_or_unrecorded",
      "explicit_non_sensitive_literal", "unknown_alias_collision"],
    default: ["unknown", "not_declared", "matches", "differs"],
    type: ["unknown", "matches", "violates"],
    allowed_values: ["unknown", "not_declared", "matches", "violates"],
    nonempty: ["unknown", "not_required", "matches", "violates"]
  };
  const configCheckCounts = configPresence.concat(["required_alias_only", "deprecated_present",
      "replacement_present", "replacement_missing"],
    Object.entries(configChecks).flatMap(([k, v]) => v.map(s => k + "_" + s)));
  const configCommon = ["schema", "kind", "advisory_only", "limits", "status", "counts", "rows", "omitted"];
  const configTitle = {"template_check": "Configuration template evidence", "contract_evolution": "Configuration contract evolution"};
  function safeCounts(countsObj, allowed, maximum) {
    require(object(countsObj));
    const counts = Object.create(null);
    for (const [key, val] of Object.entries(countsObj)) {
      oneOf(key, allowed); counts[key] = count(val, maximum, 1);
    }
    return counts;
  }
  function configView(d) {
    require(d.schema === "coverwhy-config-contract-report-v1" && d.advisory_only === true);
    const kind = oneOf(d.kind, Object.keys(configTitle));
    array(d.limits, 16).forEach(v => text(v));
    const notes = [
      "This is an explicit declared contract, not verified code defaults, runtime behavior, environment contents or application compatibility.",
      "Sensitive or nonliteral values remain unknown. A declared example difference is not automatically a defect.",
      "No key names, literal values, scope strings, reasons or paths are shown. Comparison-local slots do not persist."
    ];
    const details = [], facts = [];
    const check = kind === "template_check";
    if (check) oneOf(d.source, ["dotenv_example", "saved_inventory"]);
    if (d.status === "scope_mismatch" || d.status === "exception_scope_mismatch") {
      require(d.status === "scope_mismatch" || !check);
      exact(d, configCommon.concat(check ? ["source"] : ["exception_status"]));
      if (!check) require(d.exception_status === "not_applied");
      require(object(d.counts) && !Object.keys(d.counts).length && array(d.rows, 0).length === 0 && d.omitted === 0);
      return newView("config", configTitle[kind], "Inconclusive: declared scope mismatch", [], [], notes);
    }
    oneOf(d.status, check ? ["observations_only", "checked_declared_evidence"] :
      ["observations_only", "compared_declared_contracts"]);
    exact(d, configCommon.concat(["selected_keys_not_observed", "observed_key_slots"],
      check ? ["source", "scope_basis"] :
        ["changed_key_slots", "exception_status", "matched_exceptions", "unmatched_exceptions"]));
    const observed = count(d.observed_key_slots, 20000), selectedMissing = count(d.selected_keys_not_observed, 10000);
    const counts = safeCounts(d.counts, check ? configCheckCounts : [...catalog.configChanges, "no_observed_change"], 20000);
    const omitted = count(d.omitted, observed), rows = array(d.rows, 250);
    if (d.status === "observations_only") require(!observed);
    else require(observed > 0);
    facts.push(fact("Observed key slots", observed), fact("Selected keys not observed", selectedMissing),
      fact("Omitted row details", omitted));
    for (const key of Object.keys(counts).sort()) facts.push(fact(label(key), counts[key]));
    let last = 0;
    const derived = Object.create(null), add = k => {derived[k] = (derived[k] || 0) + 1;};
    if (check) {
      require(d.scope_basis === (d.source === "saved_inventory" ? "matching_explicit_scope" : "caller_selected_example"));
      require(sum(configPresence.map(key => counts[key] || 0)) === observed && rows.length + omitted === observed);
      for (const r of rows) {
        exact(r, ["slot", "presence"], ["required", "deprecated_present", "replacement_declared", "replacement_present", "checks"]);
        const n = count(r.slot, observed, 1); require(n === last + 1); last = n;
        const presence = oneOf(r.presence, configPresence);
        add(presence);
        const lines = [label(presence)];
        if (presence !== "undeclared_template_key") {
          require(own(r, "required")); lines.push("Declared required: " + (boolean(r.required) ? "yes" : "no"));
          require(presence !== "required_missing" || r.required);
          require(presence !== "optional_missing" || !r.required);
          if (presence === "alias_only" && r.required) add("required_alias_only");
        } else require(!own(r, "required") && !own(r, "checks") && !own(r, "deprecated_present"));
        if (own(r, "deprecated_present")) {
          require(r.deprecated_present === true && ["canonical_present","alias_only","alias_collision"].includes(presence));
          add("deprecated_present"); lines.push("Deprecated entry present");
          if (boolean(r.replacement_declared)) {
            const present = boolean(r.replacement_present);
            add(present ? "replacement_present" : "replacement_missing");
            lines.push("Declared replacement: " + (present ? "present" : "absent"));
          } else require(!own(r, "replacement_present"));
        } else require(!own(r, "replacement_declared") && !own(r, "replacement_present"));
        if (own(r, "checks")) {
          require(object(r.checks));
          if (presence === "alias_collision") {
            exact(r.checks, ["literal_evidence"]); require(r.checks.literal_evidence === "unknown_alias_collision");
          } else {
            require(["canonical_present", "alias_only"].includes(presence));
            exact(r.checks, Object.keys(configChecks));
            const state = r.checks.literal_evidence;
            if (state === "withheld_sensitive_or_unclassified" || state === "unknown_nonliteral_or_unrecorded")
              require(["default", "type", "allowed_values", "nonempty"].every(k => r.checks[k] === "unknown"));
            else {
              require(state === "explicit_non_sensitive_literal");
              require(["matches", "violates"].includes(r.checks.type) &&
                ["matches","differs","not_declared"].includes(r.checks.default) &&
                ["matches","violates","not_declared"].includes(r.checks.allowed_values) &&
                ["matches","violates","not_required"].includes(r.checks.nonempty));
            }
          }
          for (const [key, value] of Object.entries(r.checks)) {
            oneOf(value, configChecks[key]); add(key + "_" + value); lines.push(label(key) + ": " + label(value));
          }
        } else require(!["canonical_present", "alias_only", "alias_collision"].includes(presence));
        details.push(row("Key slot " + n, lines));
      }
    } else {
      const changed = count(d.changed_key_slots, observed);
      require(changed + (counts.no_observed_change || 0) === observed && rows.length + omitted === changed);
      oneOf(d.exception_status, ["review_annotations_only", "not_provided"]);
      facts.push(fact("Changed key slots", changed), fact("Review annotations matched",
        count(d.matched_exceptions, 10000)), fact("Unmatched annotations", count(d.unmatched_exceptions, 10000)));
      notes.push("Review annotations do not suppress or approve any change.");
      let annotated = 0;
      for (const r of rows) {
        exact(r, ["slot", "changes"]);
        const n = count(r.slot, observed, 1); require(n > last); last = n;
        const seen = new Set();
        const lines = array(r.changes, catalog.configChanges.length).map(c => {
          exact(c, ["change", "review_exception_present"]);
          const change = oneOf(c.change, catalog.configChanges);
          require(!seen.has(change)); seen.add(change); add(change);
          if (boolean(c.review_exception_present)) annotated++;
          return label(change) + (c.review_exception_present ? " (review annotation present)" : "");
        });
        require(lines.length > 0); details.push(row("Key slot " + n, lines));
      }
      require(annotated <= d.matched_exceptions && (omitted > 0 || annotated === d.matched_exceptions));
      // Unchanged slots are deliberately absent from the detail rows.
      if (counts.no_observed_change) derived.no_observed_change = counts.no_observed_change;
    }
    require(Object.keys(derived).every(k => derived[k] <= (counts[k] || 0)));
    if (!omitted) require(Object.keys(counts).every(k => counts[k] === derived[k]));
    return newView("config", configTitle[kind], observed ? "Declared observations; runtime outcome unknown" :
      "No selected key observations", facts, details, notes);
  }
  const prFamilies = {
    coverage: "Coverage", tests: "Tests", quality: "Code quality", dependencies: "Dependencies",
    security: "Security reports", benchmark: "Benchmark observations", api: "API contracts",
    terraform: "Terraform plans", package: "Package artifacts", http: "HTTP observations",
    "web-quality": "Web quality", "ci-doctor": "CI log diagnosis"
  };
  const prStatuses = ["review_observed", "needs_evidence", "changes_observed", "no_selected_change_observed", "missing", "invalid"];
  const prProvenance = ["recorded_match", "recorded_mismatch", "unavailable", "not_requested"];
  function prView(d) {
    require(d.schema === "coverwhy-pr-health-v1" && d.advisory_only === true);
    exact(d, prCatalog.TOP_KEYS);
    boolean(d.scope_attested_by_user);
    const state = oneOf(d.overall_status, ["review_observations_present", "evidence_incomplete", "observations_only"]);
    exact(d.counts, prStatuses);
    const totals = Object.fromEntries(prStatuses.map(s => [s, 0]));
    const facts = [], details = [], seen = new Set();
    let incomplete = !d.scope_attested_by_user;
    const rows = array(d.rows, 32); require(rows.length > 0);
    for (const r of rows) {
      exact(r, prCatalog.ROW_KEYS);
      const slotNumber = count(r.slot, rows.length, 1); require(!seen.has(slotNumber)); seen.add(slotNumber);
      const family = oneOf(r.family, prCatalog.FAMILIES);
      require(own(prFamilies, family));
      const status = oneOf(r.status, prStatuses); totals[status]++;
      const provenance = oneOf(r.provenance, prProvenance);
      const lines = ["Recorded status: " + label(status), "Provenance: " + label(provenance)];
      // Canonical metric names come from the exact producer catalog. The
      // labels and reason strings carried by the input are not reflected.
      const metrics = array(r.metrics, 100);
      const metricCodes = new Set();
      for (const m of metrics) {
        exact(m, ["code", "label", "value"]);
        const code = oneOf(m.code, Object.keys(prCatalog.METRIC_LABELS));
        require(!metricCodes.has(code) && m.label === prCatalog.METRIC_LABELS[code]); metricCodes.add(code);
        if (typeof m.value === "number") count(m.value, Number.MAX_SAFE_INTEGER);
        else {
          require(typeof m.value === "string" && m.value.length <= 40 &&
            /^(?:0|[1-9][0-9]*) -> (?:0|[1-9][0-9]*)$/.test(m.value));
          m.value.split(" -> ").forEach(v => count(Number(v), Number.MAX_SAFE_INTEGER));
        }
        lines.push(prCatalog.METRIC_LABELS[code] + ": " + m.value);
      }
      for (const [key, title] of [["review_reasons", "Review observations"], ["change_reasons", "Change observations"],
        ["uncertainty_reasons", "Uncertainty observations"]]) {
        const items = array(r[key], 100);
        require(new Set(items).size === items.length);
        const known = items.map(v => oneOf(v, prCatalog.REASON_CODES));
        lines.push(title + ": " + known.length);
        if (known.length) lines.push(title + " details: " + known.map(label).join("; "));
      }
      if (r.uncertainty_reasons.length) incomplete = true;
      if (status === "missing" || status === "invalid") {
        require(!metrics.length && !r.review_reasons.length && !r.change_reasons.length
          && r.uncertainty_reasons.length > 0 && provenance === "unavailable");
      } else {
        require(status === (r.review_reasons.length ? "review_observed" :
          r.uncertainty_reasons.length ? "needs_evidence" :
          r.change_reasons.length ? "changes_observed" : "no_selected_change_observed"));
      }
      details.push(row(prFamilies[family] + " slot " + slotNumber, lines));
    }
    for (const name of prStatuses) {
      require(d.counts[name] === totals[name]); facts.push(fact(label(name), totals[name]));
    }
    require(state === (totals.review_observed ? "review_observations_present" :
      incomplete ? "evidence_incomplete" : "observations_only"));
    facts.push(fact("Caller-attested comparable scope", d.scope_attested_by_user ? "yes" : "no"));
    const status = {
      review_observations_present: "Review observations present; not an approval",
      evidence_incomplete: "Evidence incomplete; inspect missing or uncertain families",
      observations_only: "Observations only; merge readiness unknown"
    }[state];
    return newView("pr", "Pull request health evidence", status, facts, details, [
      "A structured PR-health report is advisory evidence, not a CI gate, score or merge approval.",
      "Input report origin, scope and truth are not independently verified here.",
       "Review, change and uncertainty remain separate. Only fixed catalog metric labels and reason codes are rendered.",
      "Look at the original local report and relevant CI results before acting."
    ]);
  }
  function fromJSON(d) {
    require(object(d));
    if (d.schema === "coverwhy-ci-log-support") return parseSupport(d);
    if (d.schema === "coverwhy-config-contract-report-v1") return configView(d);
    if (d.schema === "coverwhy-pr-health-v1") return prView(d);
    if (d.schema_version === 1 && d.advisory_only === true &&
        ((d.mode === "diagnose" && own(d,"signals") && own(d,"line_count")) ||
         (d.mode === "compare" && own(d,"comparison") && own(d,"base_line_count"))))
      return parseCI(d);
    throw new Error("Unrecognized saved report. Use the linked raw coverage/test page or the relevant offline CLI.");
  }
  function decode(input, allowRaw = false) {
    require(typeof input === "string" && input.length <= MAX_BYTES);
    const start = input.trimStart();
    if (start[0] === "{" || (start[0] === "[" && !/^\[(?:INFO|ERROR|WARNING|WARN)\]/.test(start)))
      return fromJSON(parseStrict(input));
    if (start.startsWith("<") || /^mode:\s/.test(start) || /^(?:TN|SF|DA|BRDA):/.test(start))
      throw new Error("Raw coverage/XML input belongs on the linked coverage and test report page; this workbench did not analyze it.");
    if (!allowRaw) throw new Error("Not a supported saved JSON report. Enable narrow raw CI log scan only for a saved plain-text job log.");
    try { return quickScan(input); }
    catch { throw new Error("This plain-text log exceeds the quick-scan subset or bounds. Use the full offline CI log CLI."); }
  }
  function summarize(view) {
    require(view && Array.isArray(view.facts) && Array.isArray(view.details));
    const lines = ["CoverWhy local diagnostic summary (advisory only)", view.title,
      view.status, "", ...view.facts.map(f => f.name + ": " + f.value), "", ...view.shareNotes.map(s => "Limit: " + s), "",
      "Review before sharing: numeric evidence and categories can reveal internal information.", ""];
    let length = lines.join("\n").length;
    let omitted = 0;
    for (const r of view.details) {
      if (!r.share.length) continue;
      const block = [r.title, ...r.share.map(s => "- " + s), ""];
      if (length + block.join("\n").length > 64000) { omitted++; continue; }
      lines.push(...block); length += block.join("\n").length;
    }
    if (omitted) lines.push(omitted + " additional detail rows omitted from summary.");
    return lines.join("\n") + "\n";
  }
  globalThis.CW_WORKBENCH = Object.freeze({MAX_BYTES, decode, fromJSON, compareCI, summarize, parseStrict});
})();
