"""Group observable CI log markers. Counts refer to lines, not failed jobs/tests.

Signatures are stable families, not identities for a test or a root cause. Lines
can be surprising (for example, a failing test retried successfully). A family
sighted in this log says nothing about the final outcome. Use the one-based
line references to inspect a locally saved log. The canonical example is a
description: NO raw log text, names, paths or URLs are copied into the result.
"""

from __future__ import annotations

import re
from types import MappingProxyType
from typing import Any, NamedTuple, TypedDict


MAX_LINES = 100_000
MAX_LINE_CHARS = 4_096
MAX_REFERENCES = 8


class _Cluster(TypedDict):
    signature: str
    category: str
    count: int
    line_numbers: list[int]
    example: str


class _Rule(NamedTuple):
    signature: str
    category: str
    label: str
    regex: re.Pattern[str]


def _rule(sig: str, category: str, label: str, pattern: str) -> _Rule:
    # These recognize the *start* of a diagnostic, not error words in prose.
    return _Rule(sig, category, label, re.compile(pattern, re.ASCII))


# Relative filenames without whitespace, or explicit absolute / ./ ../ paths
# (which may contain spaces). Don't treat prose containing a filename as a path.
_SOURCE = r"(?:(?:[a-zA-Z]:[\\/]|[/\\]|\.\.?[/\\])[^\r\n]*?|[^\s]+?)"

_RULES = (
    _rule("python.missing_module", "dependency", "Python reported a module it could not import.",
          r"(?:E\s+)?ModuleNotFoundError: No module named\s"),
    _rule("node.missing_module", "dependency", "Node reported a module or package it could not resolve.",
          r"(?:Error(?: \[ERR_MODULE_NOT_FOUND\])?: (?:Cannot find (?:module|package)|Cannot resolve module)\s)"),
    _rule("pip.no_distribution", "dependency", "pip reported no matching distribution.",
          r"ERROR: No matching distribution found for\s"),
    _rule("go.missing_module", "dependency", "Go reported a package with no required provider module.",
          r"(?:[^\s]+\.go:[0-9]+:[0-9]+: )?no required module provides package\s"),
    _rule("nuget.package_not_found", "dependency", "NuGet reported that a package could not be found.",
          rf"(?:{_SOURCE}\.(?:csproj|fsproj|vbproj|sln) : )?error NU1101: Unable to find package\b"),
    _rule("npm.dns", "network", "npm reported a name-resolution error code.",
          r"npm (?:ERR!|error) code (?:EAI_AGAIN|ENOTFOUND)\Z"),
    _rule("npm.timeout", "timeout", "npm reported a connection timeout code.",
          r"npm (?:ERR!|error) code ETIMEDOUT\Z"),
    _rule("curl.dns", "network", "curl reported that it could not resolve a host.",
          r"curl: \(6\) Could not resolve host\b"),
    _rule("curl.timeout", "timeout", "curl reported an operation timeout.",
          r"curl: \(28\)\s"),
    _rule("python.connection_refused", "network", "Python reported a refused connection.",
          r"ConnectionRefusedError: \[(?:Errno (?:61|111)|WinError 10061)\]"),
    _rule("node.connection_refused", "network", "Node reported a refused connection.",
          r"Error: connect ECONNREFUSED\b"),
    _rule("git.dns", "network", "Git reported that it could not resolve a host.",
          r"fatal: unable to access '[^']+': Could not resolve host\b"),
    _rule("runner.timeout", "timeout", "The runner reported a time limit was exceeded.",
          r"(?:The job running on runner [^\r\n]+? has exceeded the maximum execution time of [0-9]+ minutes"
          r"|Job failed: execution took longer than [0-9]+[hms](?:[0-9]+[ms])*)[.!]?\Z"),
    _rule("os.no_space", "resource", "A process reported insufficient storage.",
          r"(?:OSError: \[Errno 28\] No space left on device"
          r"|npm (?:ERR!|error) code ENOSPC\Z"
          r"|(?:write|tar|cp): [^\r\n]*No space left on device\Z)"),
    _rule("runtime.out_of_memory", "resource", "A runtime reported an out-of-memory condition.",
          r"(?:FATAL ERROR: [^\r\n]{0,160}heap out of memory\b"
          r"|(?:Exception in thread \"[^\"]+\" )?java\.lang\.OutOfMemoryError\s*:"
          r"|fatal error: runtime: out of memory\Z)"),
    _rule("os.permission_denied", "permission", "A process reported a permission denial.",
          r"(?:PermissionError: \[Errno (?:1|13)\] (?:Permission denied|Operation not permitted)\b"
          r"|npm (?:ERR!|error) code (?:EACCES|EPERM)\Z"
          r"|(?:/bin/)?(?:ba)?sh: (?:line [0-9]+: )?[^\r\n]+: Permission denied\Z)"),
    _rule("typescript.module_resolution", "compile", "TypeScript reported an unresolved module or its types.",
          rf"(?:{_SOURCE}\.tsx?\([0-9]+,[0-9]+\): )?error TS2307:\s"),
    _rule("typescript.compiler", "compile", "TypeScript emitted a compiler error.",
          rf"(?:{_SOURCE}\.(?:tsx?|jsx?)\([0-9]+,[0-9]+\): )?error TS[0-9]{{3,5}}:\s"),
    _rule("dotnet.compiler", "compile", "The .NET compiler emitted an error.",
          rf"(?:{_SOURCE}\.(?:cs|fs|vb)\([0-9]+(?:,[0-9]+){{0,3}}\): |(?:CSC|VBC|FSC) : )?"
          r"error (?:CS|FS|BC)[0-9]{3,5}:\s"),
    _rule("java.compiler", "compile", "javac or Maven reported a Java compiler diagnostic.",
          rf"(?:{_SOURCE}\.java:[0-9]+: error: |\[ERROR\] {_SOURCE}\.java:\[[0-9]+,[0-9]+\] )"),
    _rule("go.compiler", "compile", "Go emitted a compilation diagnostic at a source location.",
          rf"{_SOURCE}\.go:[0-9]+:[0-9]+: (?:undefined: |syntax error: |cannot use |"
          r"declared and not used: |not enough arguments in call to |too many arguments in call to )"),
    _rule("python.syntax", "compile", "Python reported a syntax or indentation error.",
          r"(?:SyntaxError|IndentationError|TabError):\s"),
    _rule("pytest.failed", "test", "pytest listed a failed test node.",
          r"FAILED\s+\S+\.py::\S+"),
    _rule("pytest.collection", "test", "pytest reported an error collecting a test module.",
          r"(?:_+\s+)?ERROR collecting\s+\S+\.py\b"),
    _rule("python.unittest_failure", "test", "unittest reported a nonzero failure or error count.",
          r"FAILED \((?=[^)]*\b(?:failures|errors|unexpected successes)=[1-9][0-9]*\b)"
          r"(?:failures|errors|unexpected successes|expected failures|skipped)=[0-9]+"
          r"(?:, (?:failures|errors|unexpected successes|expected failures|skipped)=[0-9]+)*\)\Z"),
    _rule("python.assertion", "test", "An assertion failure was printed.",
          r"(?:E\s+)?AssertionError(?::|\Z)"),
    _rule("go.test_failed", "test", "Go listed a failing test, benchmark, example or fuzz case.",
          r"--- FAIL:\s+(?:Test|Benchmark|Example|Fuzz)[^\s]*\s+\([0-9.]+s\)\Z"),
    _rule("go.package_failed", "test", "Go reported a package test failure.",
          r"FAIL\s+\S+\s+[0-9]+(?:\.[0-9]+)?s\Z"),
    _rule("go.package_build_failed", "build", "Go marked a package build as failed.",
          r"FAIL\s+\S+\s+\[build failed\]\Z"),
    _rule("jest.test_failed", "test", "The test reporter marked a JavaScript test file as failed.",
          r"FAIL\s+(?:\S+\s+){0,3}\S+\.(?:[cm]?[jt]sx?)(?:\s+\([0-9.]+\s*s\))?\Z"),
    _rule("java.test_failed", "test", "The Java test runner reported at least one failure or error.",
          r"(?:\[(?:ERROR|INFO)\]\s+)?Tests run: [0-9]+, Failures: "
          r"(?:[1-9][0-9]*, Errors: [0-9]+|0, Errors: [1-9][0-9]*), Skipped: [0-9]+\b"),
    _rule("dotnet.test_failed", "test", "The .NET test runner reported at least one failed test.",
          r"Failed!\s*- Failed:\s*[1-9][0-9]*,\s*Passed:\s*[0-9]+,"),
    _rule("node.unhandled_rejection", "runtime", "Node reported an unhandled promise rejection.",
          r"(?:UnhandledPromiseRejection|(?:\(node:[0-9]+\) )?UnhandledPromiseRejectionWarning):\s"),
    _rule("java.uncaught", "runtime", "Java printed an uncaught exception in a thread.",
          r'Exception in thread "[^"]+" [\w.$]+(?:Exception|Error)(?::|\Z)'),
    _rule("go.panic", "runtime", "Go printed a runtime panic marker.",
          r"panic: runtime error: "),
    _rule("java.build_failed", "build", "Maven or Gradle printed a build-failure summary.",
          r"(?:\[INFO\] BUILD FAILURE|FAILURE: Build failed with an exception\."
          r"|BUILD FAILED in [0-9a-z ]+)\Z"),
    _rule("node.lifecycle", "build", "npm reported a lifecycle script failure.",
          r"npm (?:ERR!|error) Lifecycle script .+? failed with error:\s*\Z"),
    _rule("process.nonzero_exit", "exit", "The runner reported a nonzero process exit code.",
          r"(?:Process completed with exit code |ERROR: Job failed: exit code |"
          r"script returned exit code |Error: Process completed with exit code )-?[1-9][0-9]{0,9}[.]?\Z"),
)

# Explicit metadata only: removing arbitrary text before a colon could turn a
# quoted command, successful negative test, or documentation line into a signal.
_TIMESTAMP = re.compile(
    r"^\[?[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,9})?(?:Z|[+-][0-9]{2}:[0-9]{2})\]?\s+",
    re.ASCII,
)
_GH_ERROR = re.compile(r"^::error(?: [^:\r\n]{1,2048})?::", re.ASCII)
_RUNNER_ERROR = _rule("actions.error_annotation", "annotation",
                      "The log contained an error annotation.", r"(?!)")
# Public allowlist for safe renderers. Signature, category and canonical label
# never depend on captures, including in the generic annotation fallback.
MARKERS = MappingProxyType({
    r.signature: (r.category, r.label) for r in (*_RULES, _RUNNER_ERROR)
})
_COMMAND_OR_NOTE = (
    "$ ", "+ ", "> ", "Run ", "echo ", "printf ", "warning:", "Warning:",
    "WARN ", "[WARNING]", "::warning", "##[warning]", "::notice", "::debug",
    "##[group]", "::group::", "# ",
)


def _match(line: str) -> _Rule | None:
    text = _TIMESTAMP.sub("", line.strip(), count=1).strip()
    if not text or text.startswith(_COMMAND_OR_NOTE):
        return None
    fallback = None
    if text.startswith("##[error]"):
        text = text[len("##[error]"):].lstrip()
        fallback = _RUNNER_ERROR
    elif text.startswith("::error"):
        annotation = _GH_ERROR.match(text)
        if annotation is None:
            return None
        text = text[annotation.end():].lstrip()
        fallback = _RUNNER_ERROR
    if not text.startswith(_COMMAND_OR_NOTE):
        for rule in _RULES:
            if rule.regex.match(text):
                return rule
    return fallback


def classify(lines: list[str]) -> dict[str, Any]:
    """Return bounded marker families sorted by first observation.

    Every input line is matched, unmatched, or omitted. We skip overlong lines
    whole, never making a conclusion from a partial marker. 'limited' means
    input was omitted, not that line references were capped. Counts stay exact
    for the inspected input after the reference list fills.
    """
    grouped: dict[str, _Cluster] = {}
    matched = 0
    uninspected = max(0, len(lines) - MAX_LINES)
    for n in range(min(len(lines), MAX_LINES)):
        line = lines[n]
        if len(line) > MAX_LINE_CHARS:
            uninspected += 1
            continue
        rule = _match(line)
        if rule is None:
            continue
        matched += 1
        if rule.signature not in grouped:
            grouped[rule.signature] = {
                "signature": rule.signature, "category": rule.category,
                "example": rule.label, "count": 0, "line_numbers": [],
            }
        cluster = grouped[rule.signature]
        cluster["count"] += 1
        if len(cluster["line_numbers"]) < MAX_REFERENCES:
            cluster["line_numbers"].append(n + 1)
    return {
        "clusters": list(grouped.values()), "matched_lines": matched,
        "unmatched_lines": len(lines) - matched - uninspected,
        "uninspected_lines": uninspected, "limited": bool(uninspected),
    }
