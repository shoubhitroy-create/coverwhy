(() => {
  "use strict";
  const model = globalThis.CW_WORKBENCH, samples = globalThis.CW_WORKBENCH_SAMPLES;
  const $ = id => document.getElementById(id);
  const slots = {
    a: {view: null, token: 0, busy: false},
    b: {view: null, token: 0, busy: false}
  };
  let comparison = null, preview = "";
  const message = (element, text, error = false) => {
    element.textContent = text;
    element.classList.toggle("error", error);
  };
  function element(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  }
  function renderReport(target, view) {
    target.replaceChildren();
    if (!view) return;
    target.append(element(target.id === "compare-view" ? "h3" : "h4", "report-title", view.title),
      element("p", "verdict", view.status));
    if (view.facts.length) {
      const dl = element("dl", "facts");
      for (const f of view.facts) {
        const group = element("div", "fact");
        group.append(element("dt", "", f.name), element("dd", "", f.value));
        dl.append(group);
      }
      target.append(dl);
    }
    if (view.details.length) {
      const disclosure = element("details", "report-details");
      disclosure.append(element("summary", "", "Inspect " + view.details.length + " observed detail rows"));
      const list = element("ul", "evidence-list");
      for (const d of view.details) {
        const item = element("li");
        item.append(element(target.id === "compare-view" ? "h4" : "h5", "", d.title));
        for (const line of d.lines) item.append(element("p", "", line));
        list.append(item);
      }
      disclosure.append(list); target.append(disclosure);
    } else target.append(element("p", "muted", "No supported detail rows observed."));
    const limits = element("ul", "limits");
    for (const note of view.notes) limits.append(element("li", "", note));
    target.append(limits);
  }
  function invalidatePreview() {
    preview = "";
    $("preview").value = "";
    $("preview-panel").hidden = true;
    $("download").disabled = true;
    message($("export-status"), "Nothing will be downloaded automatically.");
  }
  function selectedView(value) {
    return value === "comparison" ? comparison : slots[value]?.view || null;
  }
  const sampleButtons = ["sample-single", "sample-pair", "sample-comparison", "sample-config", "sample-pr"];
  function setActiveSample(id = "") {
    for (const btnId of sampleButtons) $(btnId).setAttribute("aria-pressed", String(btnId === id));
  }
  function syncSlotClear(key) {
    const s = slots[key];
    $(key + "-clear").disabled = !s.view && !s.busy && $(key + "-status").textContent === "No report selected.";
  }
  function updateExports() {
    invalidatePreview();
    const select = $("export-select"), prior = select.value;
    select.replaceChildren();
    for (const [value, label] of [["a", "Primary report"], ["b", "Secondary report"], ["comparison", "Compared report"]]) {
      if (selectedView(value)) {
        const opt = element("option", "", label); opt.value = value; select.append(opt);
      }
    }
    const empty = !select.options.length;
    if (empty) {
      const opt = element("option", "", "No report available"); opt.value = ""; select.append(opt);
    } else if (selectedView(prior)) select.value = prior;
    select.disabled = empty;
    $("prepare-export").disabled = empty || !selectedView(select.value);
  }
  function refreshComparison(resetAttestation = false) {
    if (resetAttestation) $("attested").checked = false;
    const a = slots.a.view, b = slots.b.view;
    const compatible = Boolean(a && b && a.ci?.comparable && b.ci?.comparable && a.type === b.type);
    const complete = compatible && !a.ci.slots[0].missing && !b.ci.slots[0].missing;
    $("attested").disabled = !complete;
    if (!complete) $("attested").checked = false;
    const attested = $("attested").checked;
    comparison = model.compareCI(a, b, attested);
    renderReport($("compare-view"), comparison);
    let status;
    if (!a || !b) status = "Open two compatible single CI summaries to compare.";
    else if (!compatible)
      status = "These saved evidence types cannot be safely compared. Inspect them separately.";
    else if (!complete)
      status = "At least one capture has uninspected lines. Comparison withheld.";
    else if (!attested) status = "Comparison withheld until you confirm comparable capture scope.";
    else status = "Matching-line changes displayed; job outcome remains unknown.";
    message($("compare-status"), status);
    syncSlotClear("a"); syncSlotClear("b");
    updateExports();
  }
  function clearSlot(key, refresh = true) {
    const s = slots[key]; s.token++; s.view = null; s.busy = false;
    $(key + "-file").value = "";
    $(key + "-drop").removeAttribute("aria-busy");
    renderReport($(key + "-view"), null);
    message($(key + "-status"), "No report selected.");
    setActiveSample("");
    syncSlotClear(key);
    if (refresh) refreshComparison(true);
  }
  function setView(key, view, isSample) {
    const s = slots[key]; s.view = view; s.busy = false;
    $(key + "-drop").removeAttribute("aria-busy");
    renderReport($(key + "-view"), view);
    message($(key + "-status"), (isSample ? "Synthetic sample loaded. " : "Saved evidence loaded locally. ") + view.status + ".");
    syncSlotClear(key);
  }
  const fixedErrors = [
    "Invalid or unsupported saved report structure.",
    "Unrecognized saved report. Use the linked raw coverage/test page or the relevant offline CLI.",
    "Raw coverage/XML input belongs on the linked coverage and test report page; this workbench did not analyze it.",
    "Not a supported saved JSON report. Enable narrow raw CI log scan only for a saved plain-text job log.",
    "This plain-text log exceeds the quick-scan subset or bounds. Use the full offline CI log CLI.",
    "File is empty or exceeds the 512 KiB browser limit; use the offline CLI.",
    "Choose exactly one saved file for this report.",
    "This file is not valid UTF-8 text; use a supported offline export."
  ];
  async function loadFile(key, files) {
    clearSlot(key);
    const s = slots[key], token = s.token;
    if (!files || files.length !== 1) {
      message($(key + "-status"), fixedErrors[6], true); syncSlotClear(key); return;
    }
    const file = files[0], raw = $(key + "-raw").checked;
    if (!file.size || file.size > model.MAX_BYTES) {
      message($(key + "-status"), fixedErrors[5], true); syncSlotClear(key); return;
    }
    s.busy = true; $(key + "-drop").setAttribute("aria-busy", "true");
    message($(key + "-status"), "Reading the selected local file…");
    syncSlotClear(key);
    try {
      const bytes = await file.arrayBuffer();
      if (s.token !== token) return;
      if (bytes.byteLength > model.MAX_BYTES) throw new Error(fixedErrors[5]);
      let input;
      try { input = new TextDecoder("utf-8", {fatal: true}).decode(bytes); }
      catch { throw new Error(fixedErrors[7]); }
      const view = model.decode(input, raw);
      if (s.token !== token) return;
      setView(key, view, false);
    } catch (err) {
      if (s.token !== token) return;
      s.view = null; s.busy = false; $(key + "-drop").removeAttribute("aria-busy");
      renderReport($(key + "-view"), null);
      const diagnostic = fixedErrors.includes(err?.message) ? err.message : fixedErrors[0];
      message($(key + "-status"), diagnostic, true);
      syncSlotClear(key);
    }
    if (s.token === token) refreshComparison(true);
  }
  function loadSample(buttonId, first, second = null) {
    clearSlot("a", false); clearSlot("b", false);
    try {
      setView("a", model.fromJSON(model.parseStrict(JSON.stringify(first))), true);
      if (second) setView("b", model.fromJSON(model.parseStrict(JSON.stringify(second))), true);
      setActiveSample(buttonId);
    } catch {
      setActiveSample("");
      message($("a-status"), "The synthetic sample is unavailable in this preview.", true);
    }
    refreshComparison(true);
  }
  for (const key of ["a", "b"]) {
    const input = $(key + "-file"), drop = $(key + "-drop");
    input.addEventListener("change", () => {
      const selected = Array.from(input.files || []);
      input.value = "";
      loadFile(key, selected);
    });
    drop.addEventListener("dragover", event => {
      event.preventDefault(); drop.classList.add("drag");
      if (event.dataTransfer) event.dataTransfer.dropEffect = "copy";
    });
    drop.addEventListener("dragleave", event => {
      if (event.relatedTarget && drop.contains(event.relatedTarget)) return;
      drop.classList.remove("drag");
    });
    drop.addEventListener("drop", event => {
      event.preventDefault(); event.stopPropagation(); drop.classList.remove("drag");
      loadFile(key, Array.from(event.dataTransfer?.files || []));
    });
    $(key + "-clear").addEventListener("click", () => clearSlot(key));
  }
  // Dropping outside a report slot must not navigate the page to a raw file.
  document.addEventListener("dragover", event => { if (event.dataTransfer?.types.includes("Files")) event.preventDefault(); });
  document.addEventListener("drop", event => event.preventDefault());
  $("sample-single").addEventListener("click", () => loadSample("sample-single", samples.first));
  $("sample-pair").addEventListener("click", () => loadSample("sample-pair", samples.first, samples.second));
  $("sample-comparison").addEventListener("click", () => loadSample("sample-comparison", samples.compare));
  $("sample-config").addEventListener("click", () => loadSample("sample-config", samples.config));
  $("sample-pr").addEventListener("click", () => loadSample("sample-pr", globalThis.CW_WORKBENCH_PR_CATALOG.sample));
  $("attested").addEventListener("change", () => refreshComparison(false));
  $("export-select").addEventListener("change", () => {
    invalidatePreview(); $("prepare-export").disabled = !selectedView($("export-select").value);
  });
  $("prepare-export").addEventListener("click", () => {
    const view = selectedView($("export-select").value);
    if (!view) return;
    preview = model.summarize(view);
    $("preview").value = preview; $("preview-panel").hidden = false;
    $("download").disabled = false;
    message($("export-status"), "Preview ready. Review it before choosing download.");
    $("preview").focus();
  });
  $("discard-preview").addEventListener("click", () => {
    invalidatePreview(); $("prepare-export").focus();
  });
  $("download").addEventListener("click", () => {
    if (!preview || $("preview").value !== preview) { invalidatePreview(); return; }
    let url;
    try {
      url = URL.createObjectURL(new Blob([preview], {type: "text/plain;charset=utf-8"}));
      const a = element("a"); a.href = url; a.download = "coverwhy-diagnostic-summary.txt";
      document.body.append(a); a.click(); a.remove();
      message($("export-status"), "Local download requested. No external share was made.");
    } catch {
      message($("export-status"), "The browser could not start a download. You can copy the reviewed preview manually.", true);
    } finally {
      if (url) setTimeout(() => URL.revokeObjectURL(url), 2000);
    }
  });
  refreshComparison();
})();
