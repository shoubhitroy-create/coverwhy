"""Opt-in isolated static checking of explicitly selected local Python files."""
from __future__ import annotations

from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import sysconfig
import tempfile
import threading
import time
from typing import Any, Optional, Sequence

from coverwhy_changed_quality import MAX_PATCH_BYTES, compare_changed_quality, render_quality_output
from coverwhy_evidence_io import EvidenceArgumentParser, emit_stdout, read_selected_bytes
from coverwhy_quality import MAX_BYTES, MAX_FINDINGS, Finding, QualityError, Report
from coverwhy_quality_adapters import parse_saved_quality
from coverwhy_workspace.safeio import allowed

TOOLS = ("ruff", "pyflakes", "flake8", "pycodestyle")
_RULES = {"ruff": "Ruff F rules only; ignore-noqa fixed", "pyflakes": "Pyflakes default checks",
          "flake8": "Flake8 7.3.0 stock E/F/W/C90 rules with stock ignore list; max line length 79, complexity 10; ignore-noqa fixed",
          "pycodestyle": "Pycodestyle 2.14.0 stock E/W rules with stock ignore list; max line length 79; ignore-noqa fixed"}
# Exact stock plugin descriptors for the audited 7.3.0 release and its sole
# extension entry point from the official mccabe dependency. Flake8 loads
# installed plugins even with --isolated/--select, so refuse any other plugin
# metadata before importing Flake8. This is a trusted local environment, not a
# sandbox against a malicious installed package or concurrent env mutation.
_FLAKE8_LAUNCHER = r"""
import importlib.metadata as metadata
import sys

expected = {
    ("flake8", "flake8.extension", "E", "flake8.plugins.pycodestyle:pycodestyle_logical"),
    ("flake8", "flake8.extension", "F", "flake8.plugins.pyflakes:FlakesChecker"),
    ("flake8", "flake8.extension", "W", "flake8.plugins.pycodestyle:pycodestyle_physical"),
    ("flake8", "flake8.report", "default", "flake8.formatting.default:Default"),
    ("flake8", "flake8.report", "pylint", "flake8.formatting.default:Pylint"),
    ("flake8", "flake8.report", "quiet-filename", "flake8.formatting.default:FilenameOnly"),
    ("flake8", "flake8.report", "quiet-nothing", "flake8.formatting.default:Nothing"),
    ("mccabe", "flake8.extension", "C90", "mccabe:McCabeChecker"),
}
seen = set()
for dist in metadata.distributions():
    for entry in dist.entry_points:
        if not entry.group.startswith("flake8."):
            continue
        identity = (dist.metadata["Name"], entry.group, entry.name, entry.value)
        if identity not in expected or identity in seen:
            raise SystemExit(2)
        seen.add(identity)
if seen != expected or len(sys.argv) != 2:
    raise SystemExit(2)
for package, version in (("flake8", "7.3.0"), ("mccabe", "0.7.0"),
                         ("pycodestyle", "2.14.0"), ("pyflakes", "3.4.0")):
    if metadata.version(package) != version:
        raise SystemExit(2)
from flake8.main.cli import main
raise SystemExit(main(["--isolated", "--jobs=1", "--disable-noqa",
    "--select=E,F,W,C90", "--ignore=E121,E123,E126,E226,E24,E704,W503,W504", "--max-line-length=79",
    "--max-complexity=10", "--exclude=", "--format=default", sys.argv[1]]))
"""
# Pycodestyle has no isolated CLI flag; even --config merges other configs.
# Pin the native StyleGuide API and avoid all config reads by replacing the
# config-reader hook before creating any guide. Never accept arbitrary flags.
_PYCODESTYLE_LAUNCHER = r"""
import importlib.metadata as metadata
import sys

expected = ("pycodestyle", "console_scripts", "pycodestyle", "pycodestyle:_main")
seen = set()
for dist in metadata.distributions():
    for entry in dist.entry_points:
        if not (entry.group.startswith("pycodestyle.") or
                (entry.group == "console_scripts" and entry.name == "pycodestyle")):
            continue
        identity = (dist.metadata["Name"], entry.group, entry.name, entry.value)
        if identity != expected or identity in seen:
            raise SystemExit(2)
        seen.add(identity)
if seen != {expected} or len(sys.argv) != 2 or metadata.version("pycodestyle") != "2.14.0":
    raise SystemExit(2)
import pycodestyle
if pycodestyle.__version__ != "2.14.0":
    raise SystemExit(2)
if {kind: len(checks) for kind, checks in pycodestyle._checks.items()} != {
        "physical_line": 5, "logical_line": 25, "tree": 0}:
    raise SystemExit(2)
# A tokenizable but invalid program is not complete style evidence. Compile
# only for syntax validity; never evaluate, import or execute the code object.
try:
    with open(sys.argv[1], "rb") as source:
        compile(source.read(), sys.argv[1], "exec", dont_inherit=True)
except (OSError, ValueError, SyntaxError, OverflowError):
    raise SystemExit(2)
# Ignore both project/user config and inline noqa without mutating the source.
# This exact-version hook avoids reading other config files at all.
pycodestyle.read_config = lambda options, args, arglist, parser: options
pycodestyle.noqa = lambda text: None
style = pycodestyle.StyleGuide(paths=[sys.argv[1]], exclude=[], filename=["*.py"],
    ignore=["E121", "E123", "E126", "E226", "E24", "E704", "W503", "W504"],
    max_line_length=79, max_doc_length=None, indent_size=4, hang_closing=False,
    format="default", repeat=True, show_source=False, show_pep8=False, quiet=0, verbose=0)
# Exactly one explicit file (never directory walking or exclusion).
raise SystemExit(int(bool(style.input_file(sys.argv[1]))))
"""
MAX_FILES = 128
MAX_FILE_BYTES = 1024 * 1024
MAX_SOURCE_BYTES = 16 * 1024 * 1024
MAX_TOOL_BYTES = 2 * 1024 * 1024
MAX_SECONDS = 60
ERROR = "Unable to complete bounded, isolated checking with a trusted local tool."


def _need(condition: bool) -> None:
    if not condition:
        raise QualityError(ERROR)


def _paths(files: Sequence[str]) -> list[str]:
    _need(isinstance(files, (tuple, list)) and 0 < len(files) <= MAX_FILES)
    assert isinstance(files, (tuple, list))
    result = []
    for raw in files:
        _need(type(raw) is str and 0 < len(raw) <= 1024 and raw.endswith(".py"))
        parts = raw.split("/")
        _need(len(parts) <= 32 and all(allowed(p) and re.fullmatch(r"[A-Za-z0-9_.][A-Za-z0-9_. -]*", p) is not None for p in parts))
        result.append(raw)
    _need(len({path.casefold() for path in result}) == len(result))
    return result


def _command(tool: str, filename: str) -> list[str]:
    # Trust the existing Python installation and its installed checker binary,
    # never PATH, a repository executable, user command text or a plugin name.
    if tool == "pyflakes":
        return [sys.executable, "-I", "-B", "-m", "pyflakes", filename]
    if tool == "flake8":
        return [sys.executable, "-I", "-B", "-c", _FLAKE8_LAUNCHER, filename]
    if tool == "pycodestyle":
        return [sys.executable, "-I", "-B", "-c", _PYCODESTYLE_LAUNCHER, filename]
    _need(tool == "ruff")
    exe = Path(sysconfig.get_path("scripts")) / ("ruff.exe" if os.name == "nt" else "ruff")
    _need(exe.is_absolute())
    info = exe.lstat()
    _need(stat.S_ISREG(info.st_mode) and not getattr(info, "st_file_attributes", 0) & 0x400)
    return [str(exe), "check", "--isolated", "--no-cache", "--ignore-noqa", "--select", "F",
            "--output-format", "json", filename]


def _environment(root: Path) -> dict[str, str]:
    # No application credentials, PYTHONPATH, PATH search, proxy or repo config.
    env = {"HOME": str(root), "USERPROFILE": str(root), "XDG_CONFIG_HOME": str(root),
           "XDG_CACHE_HOME": str(root), "TMPDIR": str(root), "TEMP": str(root), "TMP": str(root),
           "LC_ALL": "C.UTF-8"}
    if os.name == "nt":
        for key in ("SystemRoot", "WINDIR", "SystemDrive"):
            if key in os.environ:
                env[key] = os.environ[key]
    return env


def _capture(command: list[str], root: Path, timeout: float) -> tuple[int, bytes]:
    _need(timeout > 0)
    # Pipe readers retain at most MAX_TOOL_BYTES each. Kill on overflow; no
    # unbounded communicate(), disk spool, raw stdout/stderr or inherited stdin.
    process = subprocess.Popen(command, cwd=root, env=_environment(root), stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=False)
    assert process.stdout is not None and process.stderr is not None
    output = [bytearray(), bytearray()]
    failed = threading.Event()

    def consume(stream: Any, index: int) -> None:
        try:
            while True:
                block = stream.read(8192)
                if not block:
                    return
                if len(output[index]) + len(block) > MAX_TOOL_BYTES:
                    failed.set()
                    try:
                        process.kill()
                    except OSError:
                        pass
                    return
                output[index].extend(block)
        except OSError:
            failed.set()

    readers = [threading.Thread(target=consume, args=(pipe, n), daemon=True)
               for n, pipe in enumerate((process.stdout, process.stderr))]
    for reader in readers:
        reader.start()
    try:
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        failed.set()
        process.kill()
        process.wait(timeout=5)
    finally:
        for reader in readers:
            reader.join(timeout=5)
        process.stdout.close()
        process.stderr.close()
    _need(not failed.is_set() and not any(reader.is_alive() for reader in readers)
          and not output[1] and process.returncode in (0, 1))
    return process.returncode, bytes(output[0])


def run_changed_quality(source_root: Path, files: Sequence[str], patch: bytes, tool: str,
                        *, trusted_source_and_tools: bool = False,
                        max_changed_findings: Optional[int] = None,
                        min_clean_changed_percent: Optional[str] = None,
                        show_identifiers: bool = False,
                        timeout_seconds: int = 30) -> dict[str, Any]:
    """Run one fixed static checker on a bounded copy, then compare that copy.

    Caller explicitly owns/trusts the source scope and installed environment.
    This is not a sandbox for hostile executables or an automatic repo scan.
    """
    try:
        _need(trusted_source_and_tools is True and tool in TOOLS and type(timeout_seconds) is int
              and 1 <= timeout_seconds <= MAX_SECONDS)
        _need(isinstance(source_root, Path))
        selected = _paths(files)
        start = time.monotonic()
        receipt = []
        findings: list[Finding] = []
        total_source = total_reports = 0
        complete = True
        with tempfile.TemporaryDirectory(prefix="coverwhy-check-") as temporary:
            root = Path(temporary)
            for path in selected:
                data = read_selected_bytes(source_root / path, MAX_FILE_BYTES)
                total_source += len(data)
                _need(total_source <= MAX_SOURCE_BYTES)
                target = root / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
                receipt.append([path, hashlib.sha256(data).hexdigest()])
            for path in selected:
                rc, data = _capture(_command(tool, path), root, timeout_seconds - (time.monotonic() - start))
                total_reports += len(data)
                _need(total_reports <= MAX_BYTES)
                report = parse_saved_quality(data, tool)
                _need((rc == 0) == (not report.findings))
                complete &= report.complete
                expected = {(root/path).as_posix(), path}
                # Only exact emitted identity for the sole selected input may
                # be added; no suffix or external-path guessing.
                for finding in report.findings:
                    normalized = finding.source[1].replace("\\", "/") if os.name == "nt" else finding.source[1]
                    _need(finding.source[0] == "" and normalized in expected and len(findings) < MAX_FINDINGS)
                    findings.append(replace(finding, source=("", path), ref=len(findings) + 1))
            # A trusted checker is not expected to modify scanned source. Verify
            # the snapshot bytes before mapping the captured findings to patch.
            for path, digest in receipt:
                _need(hashlib.sha256(read_selected_bytes(root/path, MAX_FILE_BYTES)).hexdigest() == digest)
            report = Report(tool, tool, None, tuple(findings), inventory=frozenset(("", path) for path in selected),
                            complete=complete, scope_notes=("fixed_rules_on_explicit_copied_files",))
            result = compare_changed_quality(report, patch, source_root=root, attest_complete_scope=True,
                max_changed_findings=max_changed_findings, min_clean_changed_percent=min_clean_changed_percent,
                show_identifiers=show_identifiers)
            result["limits"] = ["Classifies findings from explicitly selected, copied Python files against a textual patch.",
                "The fixed checker completed each selected file; scope is limited to those files and its configured fixed rule set.",
                "Source code was not imported or executed, checker message text is withheld, and no project configuration or arbitrary commands were supplied."]
            result["checker_receipt"] = {"tool": tool, "source_files": len(selected),
                "snapshot_sha256": hashlib.sha256(json.dumps(sorted(receipt), ensure_ascii=True, separators=(",", ":")).encode()).hexdigest(),
                "rules": _RULES[tool],
                "scope": "Explicit local Python file copies; no user configuration or network operations requested; not a sandbox or complete project analysis."}
            return result
    except (ValueError, TypeError, OSError, subprocess.SubprocessError, RecursionError, OverflowError):
        raise QualityError(ERROR) from None

def main(argv: Optional[list[str]] = None) -> int:
    parser = EvidenceArgumentParser(description=__doc__)
    parser.add_argument("source_root", type=Path, help="explicit trusted local source root")
    parser.add_argument("patch", help="saved Git patch")
    parser.add_argument("files", nargs="+", help="explicit relative Python files; never discovered automatically")
    parser.add_argument("--tool", required=True, choices=TOOLS)
    parser.add_argument("--trust-source-and-tools", action="store_true", help="explicitly trust selected files and installed checker environment")
    parser.add_argument("--timeout-seconds", type=int, default=30)
    parser.add_argument("--max-changed-findings", type=int)
    parser.add_argument("--min-clean-changed-percent")
    parser.add_argument("--show-identifiers", action="store_true")
    parser.add_argument("--output-format", choices=("json", "markdown", "html"), default="json")
    args = parser.parse_args(argv)
    try:
        _need(args.trust_source_and_tools)
        result = run_changed_quality(args.source_root, args.files, read_selected_bytes(args.patch, MAX_PATCH_BYTES), args.tool,
            trusted_source_and_tools=True, max_changed_findings=args.max_changed_findings,
            min_clean_changed_percent=args.min_clean_changed_percent, show_identifiers=args.show_identifiers,
            timeout_seconds=args.timeout_seconds)
        output = render_quality_output(result, args.output_format)
    except (ValueError, TypeError, OSError, RecursionError, OverflowError):
        print(ERROR, file=sys.stderr)
        return 2
    rc = emit_stdout(output)
    return rc if rc else int(result.get("changed_quality_gate", {}).get("status") == "fail")


if __name__ == "__main__":
    raise SystemExit(main())
