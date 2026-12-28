"use strict";
// Demonstrate the same projection and summary used by the extension, without
// launching Python, VS Code, shell, browser, or external services.
const path = require("node:path");
const fs = require("node:fs");
const { projectReport, summaryText } = require("../src/report");
const examples = { coverage: "coverage-result.json", "pr-health": "pr-health-result.json" };
const chosen = process.argv[2] || "coverage";
if (!Object.hasOwn(examples, chosen)) {
  console.error("Use coverage or pr-health."); process.exitCode = 2;
} else {
  const report = fs.readFileSync(path.join(__dirname, examples[chosen]));
  console.log(summaryText(projectReport(report,null,true)));
}
