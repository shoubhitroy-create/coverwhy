"use strict";

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const args = process.argv.slice(2);
const uninstall = args.includes("--uninstall");
const dirIndex = args.indexOf("--extensions-dir");
const extDir = dirIndex >= 0 && args[dirIndex + 1]
  ? path.resolve(args[dirIndex + 1])
  : path.join(os.homedir(), ".vscode", "extensions");

const source = path.resolve(__dirname, "..");
const pkg = JSON.parse(fs.readFileSync(path.join(source, "package.json"), "utf-8"));
const target = path.join(extDir, `${pkg.publisher}.${pkg.name}-${pkg.version}`);

if (uninstall) {
  if (fs.existsSync(target)) {
    fs.rmSync(target, { recursive: true, force: true });
    console.log("Uninstalled local CoverWhy VS Code preview from:", target);
  } else {
    console.log("Not installed at:", target);
  }
  process.exit(0);
}

fs.mkdirSync(extDir, { recursive: true });
fs.rmSync(target, { recursive: true, force: true });
fs.mkdirSync(target, { recursive: true });
for (const rel of ["package.json", "LICENSE", "README.md", "src", "examples"]) {
  const from = path.join(source, rel);
  if (fs.existsSync(from)) {
    fs.cpSync(from, path.join(target, rel), { recursive: true });
  }
}
console.log("Installed local CoverWhy VS Code preview to:", target);
console.log("Reload VS Code to activate commands. Offline fallback: run coverwhy or coverwhy-tests directly in your terminal.");
