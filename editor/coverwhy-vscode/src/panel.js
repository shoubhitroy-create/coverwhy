"use strict";

const { escapeHtml: e } = require("./report");

// Static local presentation of the existing projected model. No commands,
// raw report paths, producer text, scripts, or new data reads in this panel.
function renderPanel(model) {
  const rows = model.metrics.map(([label, value]) =>
    '<tr><th scope="row">' + e(label) + "</th><td>" + e(value) + "</td></tr>").join("");
  const count = model.locations.length;
  const locationHelp = count
    ? '<p>' + e(count) + ' private relative location hint(s) retained. Open the Command Palette and choose <strong>CoverWhy: Inspect a Reported Source File</strong>. Select the workspace and a numbered hint. To search local relative path labels, explicitly choose <strong>Show private relative paths for this selection only</strong>. The selected current file is not verified to be the report’s source revision. Paths are not shown in this panel or copied summary.</p>'
    : '<p>No reported source-file hints are available from this review. This is not proof of coverage or of complete execution. Inspect a saved coverage report or a supported saved log with relative path hints if you need a source location.</p>';
  return '<!doctype html><html lang="en"><head><meta charset="UTF-8">' +
    '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; base-uri \'none\'; form-action \'none\';">' +
    '<meta name="viewport" content="width=device-width, initial-scale=1"><title>CoverWhy local review</title>' +
    '<style>*{box-sizing:border-box}body{color:var(--vscode-editor-foreground,#192532);background:var(--vscode-editor-background,#fff);font-family:var(--vscode-font-family,system-ui,sans-serif);padding:clamp(12px,3vw,24px);max-width:850px;line-height:1.55;margin:0 auto;overflow-wrap:anywhere}h1{font-size:1.6em}p.notice{border:1px solid var(--vscode-widget-border,var(--vscode-editor-foreground,#192532));padding:12px}.evidence-scroll{max-width:100%;overflow-x:auto}.evidence-scroll:focus-visible{outline:2px solid var(--vscode-focusBorder,#1474b8);outline-offset:2px}table{border-collapse:collapse;width:100%;margin:1em 0;table-layout:fixed}th,td{padding:.65em;border-bottom:1px solid var(--vscode-editorGroup-border,#c7d0d8);text-align:left;vertical-align:top;overflow-wrap:anywhere}th{font-weight:600}small{display:block;margin-bottom:1em}li{padding:.3em 0}</style>' +
    '</head><body><main aria-labelledby="review-title"><h1 id="review-title">' + e(model.title) + '</h1><small>' +
    e(model.origin) + '</small><p>' + e(model.explanation) + '</p><p class="notice">' + e(model.advisory) +
    '</p><h2 id="evidence-heading">Recorded evidence</h2><div class="evidence-scroll" role="region" tabindex="0" aria-labelledby="evidence-heading"><table><caption>Saved observations, not a CI verdict</caption><thead><tr><th scope="col">Observation</th><th scope="col">Saved value</th></tr></thead><tbody>' +
    rows + '</tbody></table></div><h2>What to check next</h2><ul>' + model.limits.map(l => "<li>" + e(l) + "</li>").join("") +
    '</ul><h2>Review locally</h2>' + locationHelp + '<p>To select another saved report, open the Command Palette and choose <strong>CoverWhy: Review Saved Reports</strong> or <strong>CoverWhy: Discover Saved Reports in Workspace</strong>. To review the shareable text before copying it, choose <strong>CoverWhy: Preview and Copy Summary</strong> (plain text) or <strong>CoverWhy: Preview and Copy Markdown Summary</strong> (sectioned reviewer handoff).</p></main></body></html>';
}

module.exports = { renderPanel };
