"""``coverwhy-check``: project, patch, component and flag policy over saved reports.

Reads reports, candidate source and an optional local snapshot of an earlier run.
It runs no tests, opens no network connection and executes nothing from a report.
Missing or ambiguous evidence gives ``inconclusive``, which never passes a gate.

Metrics are kept apart. Project coverage is statements for Go profiles and lines
for coverage.py, LCOV and Cobertura; the two are never added together. Patch
coverage is per changed line. For Go it is derived from statement blocks: a line
is covered only when every block with code on it ran. Branches are not gated.
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import math
import os
import re
import sys
from fractions import Fraction
from pathlib import Path
from typing import Any, Optional

import coverwhy
from coverwhy import MAX_REPORT_BYTES, parse_threshold

SCHEMA_VERSION = 1
FORMATS = ("go", "coverage-py", "lcov", "cobertura")
MAX_REPORTS_PER_FLAG = 64
MAX_SOURCE_BYTES = 8 * 1024 * 1024
_WINDOWS = os.sep == "\\"
DEFAULT_MAX_CARRIED_RUNS = 5
_NAME = re.compile(r"[\w.\-]{1,45}", re.ASCII)
_FAMILIES = (
    (".go",), (".py",), (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx"),
    (".java", ".kt"), (".c", ".cc", ".cpp", ".cxx"), (".cs",), (".rb",),
    (".php",), (".rs",), (".swift",),
)


class PolicyError(ValueError):
    """Unusable configuration or command line (exit 2)."""


# ---------------------------------------------------------------- configuration

def _keys(value: Any, allowed: tuple, where: str) -> dict:
    """An object with only known keys: a misspelled key must not disable a gate."""
    if not isinstance(value, dict):
        raise PolicyError(f"{where} must be an object")
    unknown = sorted(set(value) - set(allowed))
    if unknown:
        raise PolicyError(f"unknown key in {where}: {', '.join(map(repr, unknown))}")
    return value


def _strings(value: Any, where: str) -> list:
    if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
        raise PolicyError(f"{where} must be a list of non-empty strings")
    return value


def _gates(owner: dict, where: str) -> dict:
    result = {}
    for kind, allowed in (("project", ("min", "max_drop_pp")), ("patch", ("min",))):
        if kind not in owner:
            continue
        gate = _keys(owner[kind], allowed, f"{where}.{kind}")
        if not gate:
            raise PolicyError(f"{where}.{kind} has no threshold")
        for key, raw in gate.items():
            if not isinstance(raw, str):
                raise PolicyError(f'{where}.{kind}.{key} must be a decimal string such as "80"')
            parse_threshold(raw, name=f"{where}.{kind}.{key}",
                            maximum=Fraction(100) if key == "min" else None)
        result[kind] = dict(gate)
    return result


def glob_regex(pattern: str) -> "re.Pattern[str]":
    """``*`` and ``?`` stay inside one path segment; ``**`` crosses segments."""
    out, i = [], 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        else:
            out.append({"*": "[^/]*", "?": "[^/]"}.get(pattern[i], re.escape(pattern[i])))
            i += 1
    return re.compile("".join(out) + r"\Z")


def _matches(path: str, patterns: list) -> bool:
    return any(p.match(path) for p in patterns)


def load_config(path: Path) -> dict:
    raw = coverwhy._decode_json(_read(path).decode("utf-8-sig"))
    top = _keys(raw, ("schema_version", "source_root", "flags", "components", "ignore", "path_fixes",
                      "normalize_separators", "project", "patch", "indirect"), "config")
    if top.get("schema_version") != SCHEMA_VERSION or type(top.get("schema_version")) is not int:
        raise PolicyError(f"config.schema_version must be {SCHEMA_VERSION}")
    if not isinstance(top.get("flags"), dict) or not top["flags"]:
        raise PolicyError("config.flags must name at least one report set")
    flags = {}
    for name, value in top["flags"].items():
        where = f"flags.{name}"
        flag = _keys(value, ("format", "reports", "expected_reports", "carryforward",
                             "max_carried_runs", "project", "patch"), where)
        if not _NAME.fullmatch(name):
            raise PolicyError(f"invalid flag name {name!r}")
        if flag.get("format") not in FORMATS:
            raise PolicyError(f"{where}.format must be one of {', '.join(FORMATS)}")
        reports = _strings(flag.get("reports"), f"{where}.reports")
        expected = flag.get("expected_reports")
        if expected is not None and (type(expected) is not int or expected < 1):
            raise PolicyError(f"{where}.expected_reports must be a positive integer")
        if not reports or (expected is None and any(glob.has_magic(r) for r in reports)):
            raise PolicyError(f"{where}: list exact reports, or add expected_reports when using a glob")
        carry = flag.get("carryforward", False)
        runs = flag.get("max_carried_runs", DEFAULT_MAX_CARRIED_RUNS)
        if type(carry) is not bool or type(runs) is not int or runs < 1:
            raise PolicyError(f"{where}: carryforward is true/false and max_carried_runs is at least 1")
        flags[name] = {"format": flag["format"], "reports": reports, "expected": expected,
                       "carry": carry, "max_runs": runs, "gates": _gates(flag, where)}
    components = {}
    if not isinstance(top.get("components", {}), dict):
        raise PolicyError("config.components must be an object")
    for name, value in top.get("components", {}).items():
        where = f"components.{name}"
        component = _keys(value, ("paths", "project", "patch"), where)
        paths = _strings(component.get("paths"), f"{where}.paths")
        if not _NAME.fullmatch(name) or not paths:
            raise PolicyError(f"invalid component {name!r}")
        components[name] = {"paths": [glob_regex(p) for p in paths], "gates": _gates(component, where)}
    fixes = []
    for index, value in enumerate(top.get("path_fixes", [])):
        fix = _keys(value, ("from", "to"), f"path_fixes[{index}]")
        if not isinstance(fix.get("from"), str) or not fix["from"] or not isinstance(fix.get("to"), str):
            raise PolicyError(f"path_fixes[{index}] needs a non-empty 'from' and a 'to'")
        fixes.append((fix["from"], fix["to"]))
    max_lost = None
    if "indirect" in top:
        max_lost = _keys(top["indirect"], ("max_lost_lines",), "indirect").get("max_lost_lines")
        if type(max_lost) is not int or max_lost < 0:
            raise PolicyError("indirect.max_lost_lines must be an integer of 0 or more")
    separators = top.get("normalize_separators", False)
    if type(separators) is not bool or not isinstance(top.get("source_root", "."), str):
        raise PolicyError("normalize_separators is true/false and source_root is a string")
    ignore = _strings(top.get("ignore", []), "ignore")
    # Thresholds may change between runs; anything that changes what is measured may not.
    identity = {"flags": {n: f["format"] for n, f in flags.items()}, "ignore": ignore,
                "path_fixes": fixes, "normalize_separators": separators}
    return {"flags": flags, "components": components, "gates": _gates(top, "config"),
            "max_lost": max_lost, "ignore": [glob_regex(p) for p in ignore], "fixes": fixes,
            "separators": separators, "source_root": top.get("source_root", "."),
            "digest": hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()}


# ------------------------------------------------------------- reports, sources

def _read(path: Path, limit: int = MAX_REPORT_BYTES) -> bytes:
    if not path.is_file():
        raise PolicyError(f"not a readable regular file: {path}")
    with path.open("rb") as handle:
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise PolicyError(f"file exceeds {limit} bytes: {path}")
    return data


class Source:
    """Candidate source below one root; links that leave the root are refused."""

    def __init__(self, root: Path):
        self.root = root.resolve()
        self._cache: dict = {}
        module = None
        gomod = self.root / "go.mod"
        if gomod.is_file():
            found = re.search(r'^module\s+"?([^\s"]+)', gomod.read_text("utf-8", "replace"), re.M)
            module = found.group(1) if found else None
        self.go_module = module

    def read(self, path: str) -> Optional[bytes]:
        if path not in self._cache:
            data = None
            try:
                target = (self.root / path).resolve()
                target.relative_to(self.root)
                if target.is_file() and target.stat().st_size <= MAX_SOURCE_BYTES:
                    data = target.read_bytes()
            except (OSError, ValueError, RuntimeError):
                pass
            self._cache[path] = data
        return self._cache[path]

    def lines(self, path: str) -> Optional[list]:
        data = self.read(path)
        if data is None:
            return None
        parts = data.replace(b"\r\n", b"\n").split(b"\n")
        return parts[:-1] if parts and parts[-1] == b"" else parts

    def sha(self, path: str) -> Optional[str]:
        data = self.read(path)
        return None if data is None else hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def normalize_path(raw: str, fmt: str, config: dict, source: Source) -> Optional[str]:
    """Repository-relative identity, or None when it cannot be established."""
    def slashes(value):
        # On Windows a backslash always separates; elsewhere only on request.
        return value.replace("\\", "/") if _WINDOWS or config["separators"] else value

    def starts(value, prefix):  # Windows paths ignore case
        return value.lower().startswith(prefix.lower()) if _WINDOWS else value.startswith(prefix)

    path = slashes(raw)
    for before, after in config["fixes"]:
        before, after = slashes(before), slashes(after)
        if starts(path, before):
            path = after + path[len(before):]
            break
    else:
        module = source.go_module
        if fmt == "go" and module and path.startswith(module + "/"):
            path = path[len(module) + 1:]
    root = source.root.as_posix().rstrip("/") + "/"
    if starts(path, root):
        path = path[len(root):]
    while path.startswith("./"):
        path = path[2:]
    if not path.isprintable() or path.startswith("/") or re.match(r"[A-Za-z]:", path):
        return None
    if any(part in ("", ".", "..") for part in path.split("/")):
        return None
    return path


_GO_TOKEN = re.compile(rb'//[^\n]*|/\*.*?\*/|`[^`]*`|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'', re.S)


def _blank_go(data: bytes) -> bytes:
    """Blank comments and literal contents, keeping every line and byte column."""
    def blank(match):
        text = match.group(0)
        if text.startswith((b"//", b"/*")):
            return re.sub(rb"[^\n]", b" ", text)
        return text[:1] + re.sub(rb"[^\n]", b"x", text[1:-1]) + text[-1:]
    return _GO_TOKEN.sub(blank, data.replace(b"\r\n", b"\n"))


def _parse_report(data: bytes, fmt: str) -> tuple:
    """Return ({raw path: cells}, {raw path or '': problem}).

    Cells are {line: hit} for line formats and {(l1, c1, l2, c2): (statements, hit)}
    for Go. The existing format parsers do all validation.
    """
    problems: dict = {}
    if fmt == "go":
        text = data.decode("utf-8-sig")
        lines = text.splitlines()
        coverwhy.parse(lines)
        files: dict = {}
        for line in lines[1:]:
            match = coverwhy.BLOCK.fullmatch(line.rstrip("\r\n"))
            assert match is not None  # coverwhy.parse above validated every line
            name, a, b, c, d, size, hits = match.groups()
            blocks = files.setdefault(name, {})
            key = (int(a), int(b), int(c), int(d))
            blocks[key] = (int(size), int(hits) > 0 or blocks.get(key, (0, False))[1])
        return files, problems
    if fmt == "coverage-py":
        from pydiff import parse_coverage_py_lines

        profile = parse_coverage_py_lines(data.decode("utf-8-sig"))
        files = {path: {**dict.fromkeys(f.missing, False), **dict.fromkeys(f.executed, True)}
                 for path, f in profile.files.items()}
        for path in profile.covered_counts or {}:
            problems[path] = "report summary disagrees with its line records"
        return files, problems
    if fmt == "lcov":
        from lcov import parse_lcov_lines

        parsed, files, uncertain = parse_lcov_lines(data.decode("utf-8-sig"))
    else:
        from cobertura import parse_cobertura_lines

        parsed, files, uncertain = parse_cobertura_lines(data)
    for path in set(uncertain) | {name for name, _ in parsed.incomplete}:
        problems[path] = "ambiguous or incomplete line records"
    if parsed.notes:
        problems[""] = "; ".join(parsed.notes)
    return files, problems


def _merge(target: dict, path: str, cells: dict, fmt: str) -> Optional[str]:
    """OR one file's cells into target. Returns why the two are incompatible."""
    if path not in target:
        target[path] = {"unit": "statements" if fmt == "go" else "lines", "cells": dict(cells)}
        return None
    entry = target[path]
    if entry["unit"] != ("statements" if fmt == "go" else "lines"):
        return "reported by both statement and line formats"
    have = entry["cells"]
    reason = None
    if fmt == "go":
        for key, (size, hit) in cells.items():
            old = have.get(key)
            if old and old[0] != size:
                reason = "shards disagree on statement counts (different source or toolchain)"
            have[key] = (size, hit or bool(old and old[1]))
        ordered = sorted(have)
        if any((b[0], b[1]) < (a[2], a[3]) for a, b in zip(ordered, ordered[1:])):
            reason = "shards have overlapping, unequal blocks (different source or toolchain)"
    else:
        if set(have) != set(cells):
            reason = "reports measure different lines (different source or instrumentation)"
        for line, hit in cells.items():
            have[line] = hit or have.get(line, False)
    return reason


def _report_paths(flag: dict, base: Path, root: Path) -> tuple:
    found: list = []
    missing: list = []
    for pattern in flag["reports"]:
        if glob.has_magic(pattern):
            matched = sorted(glob.glob(str(base / pattern), recursive=True))
            found.extend(Path(m) for m in matched)
        elif (base / pattern).exists():
            found.append(base / pattern)
        else:
            missing.append(pattern)
    # A config may come from an untrusted change: keep its reads inside the project.
    for path in found:
        real = path.resolve()
        if not any(real == top or top in real.parents for top in (base, root)):
            raise PolicyError(f"report path leaves the config directory and source root: {path.name}")
    return list(dict.fromkeys(found)), missing


def collect_flag(name: str, flag: dict, config: dict, base: Path, source: Source) -> dict:
    """Merge one flag's shards into {"files", "problems", "reports", "absent"}."""
    paths, missing = _report_paths(flag, base, source.root)
    result: dict = {"format": flag["format"], "files": {}, "problems": [], "reports": [],
                    "absent": not paths, "carried": None}

    def problem(reason, path=None):
        result["problems"].append({"flag": name, "path": path, "reason": reason})

    for pattern in missing:
        problem(f"expected report is missing: {pattern}")
    if flag["expected"] is not None and len(paths) != flag["expected"]:
        problem(f"expected {flag['expected']} reports, found {len(paths)}")
    elif not paths and not missing:
        problem("no report matched")
    if len(paths) > MAX_REPORTS_PER_FLAG:
        raise PolicyError(f"flag {name} has more than {MAX_REPORTS_PER_FLAG} reports")
    seen: dict = {}
    for report in paths:
        data = _read(report)
        digest = hashlib.sha256(data).hexdigest()
        result["reports"].append({"file": report.name, "sha256": digest, "bytes": len(data)})
        if digest in seen:
            problem(f"{report.name} and {seen[digest]} are byte-identical (a shard uploaded twice?)")
        seen[digest] = report.name
        try:
            files, problems = _parse_report(data, flag["format"])
        except (ValueError, UnicodeError) as error:
            problem(f"{report.name}: {error}")
            continue
        if "" in problems:
            problem(f"{report.name}: {problems['']}")
        used: set = set()
        for raw, cells in files.items():
            path = normalize_path(raw, flag["format"], config, source)
            if _matches(path if path is not None else raw, config["ignore"]):
                continue
            if path is None:
                problem(f"cannot map report path to the repository (add path_fixes): {raw}")
                continue
            if path in used:
                problem("two report paths map to one file", path)
            used.add(path)
            if raw in problems:
                problem(problems[raw], path)
            text = source.lines(path)
            if text is None:
                problem("report names a file that is not in the source tree", path)
            else:
                last = max((k[2] if flag["format"] == "go" else k for k in cells), default=0)
                if last > len(text):
                    problem("report has lines past the end of the source (stale report)", path)
            reason = _merge(result["files"], path, cells, flag["format"])
            if reason:
                problem(reason, path)
    for path, entry in result["files"].items():
        entry["sha"] = entry["measured"] = source.sha(path)
    return result


# -------------------------------------------------------- snapshots, carryforward

def make_snapshot(config: dict, flags: dict, commit: Optional[str], complete: bool) -> dict:
    stored = {}
    for name, flag in flags.items():
        files = {}
        for path, entry in sorted(flag["files"].items()):
            cells = entry["cells"]
            rows = ([[*k, v[0], int(v[1])] for k, v in sorted(cells.items())] if entry["unit"] == "statements"
                    else [[k, int(v)] for k, v in sorted(cells.items())])
            files[path] = {"sha": entry["sha"], "measured": entry["measured"], "cells": rows}
        stored[name] = {"format": flag["format"], "files": files, "carried": flag["carried"],
                        "reports": flag["reports"]}
    return {"schema_version": SCHEMA_VERSION, "kind": "coverwhy-snapshot", "commit": commit,
            "config_digest": config["digest"], "complete": complete, "flags": stored}


def load_snapshot(path: Path) -> dict:
    try:
        data = coverwhy._decode_json(_read(path).decode("utf-8-sig"))
        if data["schema_version"] != SCHEMA_VERSION or data["kind"] != "coverwhy-snapshot":
            raise PolicyError("unsupported snapshot version")
        if type(data["complete"]) is not bool or not isinstance(data["config_digest"], str):
            raise PolicyError("invalid snapshot header")
        for flag in data["flags"].values():
            go = flag["format"] == "go"
            for entry in flag["files"].values():
                cells: dict = {}
                for row in entry["cells"]:
                    if len(row) != (6 if go else 2) or not all(type(v) is int and v >= 0 for v in row):
                        raise PolicyError("invalid snapshot row")
                    if go:
                        cells[tuple(row[:4])] = (row[4], bool(row[5]))
                    else:
                        cells[row[0]] = bool(row[1])
                entry["cells"] = cells
                entry["unit"] = "statements" if go else "lines"
                if not all(isinstance(entry[k], (str, type(None))) for k in ("sha", "measured")):
                    raise PolicyError("invalid snapshot source digest")
            carried = flag["carried"]
            if carried is not None and type(carried["runs"]) is not int:
                raise PolicyError("invalid carried record")
        data["commit"]
        return data
    except PolicyError:
        raise
    except (KeyError, TypeError, AttributeError, ValueError) as error:
        raise PolicyError(f"not a CoverWhy snapshot: {path}") from error


def carry_forward(name: str, flag: dict, previous: dict, source: Source) -> dict:
    """Reuse a flag's earlier evidence, valid only for byte-identical files.

    A changed file keeps its measured lines as uncovered, so carrying can never
    hide new code or raise coverage. A deleted file leaves the denominator.
    """
    old = previous["flags"][name]
    before = old["carried"]
    carried = {"from_commit": before["from_commit"] if before else previous["commit"],
               "runs": (before["runs"] if before else 0) + 1, "changed_files": []}
    files = {}
    for path, entry in old["files"].items():
        sha = source.sha(path)
        if sha is None:
            continue
        cells = entry["cells"]
        if sha != entry["measured"]:
            carried["changed_files"].append(path)
            cells = ({k: (v[0], False) for k, v in cells.items()} if entry["unit"] == "statements"
                     else dict.fromkeys(cells, False))
        files[path] = {"unit": entry["unit"], "cells": dict(cells), "sha": sha, "measured": entry["measured"]}
    return {"format": flag["format"], "files": files, "problems": [], "reports": old["reports"],
            "absent": True, "carried": carried}


def union(flags: dict) -> tuple:
    """Union of several flags, with per-file incompatibilities."""
    files: dict = {}
    problems = []
    fresh_first = sorted(flags.items(), key=lambda item: item[1]["carried"] is not None)
    for name, flag in fresh_first:
        for path, entry in flag["files"].items():
            # Carried lines of a changed file have stale numbers: never compare them
            # with fresh evidence for the same file.
            if flag["carried"] and path in flag["carried"]["changed_files"] and path in files:
                continue
            stale = entry["sha"] != entry["measured"]
            first = path not in files
            reason = _merge(files, path, entry["cells"], flag["format"])
            if first:
                # Line numbers of carried, changed files no longer match the source.
                files[path].update(sha=entry["sha"], measured=entry["measured"], stale=stale)
            if reason:
                problems.append({"flag": name, "path": path, "reason": reason})
    return files, problems


# ------------------------------------------------------------------- measuring

def project_counts(files: dict, keep) -> tuple:
    """(covered, measured, unit) for files passing keep; unit None if mixed."""
    covered = total = 0
    units = set()
    for path, entry in files.items():
        if not keep(path):
            continue
        units.add(entry["unit"])
        if entry["unit"] == "statements":
            for size, hit in entry["cells"].values():
                total += size
                covered += size if hit else 0
        else:
            total += len(entry["cells"])
            covered += sum(entry["cells"].values())
    unit = units.pop() if len(units) == 1 else ("lines" if not units else None)
    return covered, total, unit


def line_states(entry: dict, text: Optional[list], blanked: Optional[list]) -> dict:
    """{line: covered | uncovered | partial} for one file."""
    if entry["unit"] == "lines":
        return {line: "covered" if hit else "uncovered" for line, hit in entry["cells"].items()}
    hits: dict = {}
    for (l1, c1, l2, c2), (size, hit) in entry["cells"].items():
        if not size:
            continue
        for line in range(l1, min(l2, len(blanked) if blanked is not None else l2) + 1):
            if blanked is not None:
                piece = blanked[line - 1][c1 - 1 if line == l1 else 0: c2 - 1 if line == l2 else None]
                if not piece.strip(b"{}() \t;,"):
                    continue
            hits.setdefault(line, set()).add(hit)
    return {line: "partial" if len(found) == 2 else "covered" if True in found else "uncovered"
            for line, found in hits.items()}


def _states(path: str, entry: dict, source: Source) -> dict:
    if entry["unit"] == "lines":
        return line_states(entry, None, None)
    data = source.read(path)
    blanked = None if data is None else _blank_go(data).split(b"\n")
    return line_states(entry, source.lines(path), blanked)


def _not_code(path: str, numbers: list, source: Source) -> bool:
    """Whether these added lines of an unreported file clearly need no coverage."""
    text = source.lines(path)
    if path.endswith(".go"):
        data = source.read(path)
        if data is not None and not re.search(rb"\bfunc\b", _blank_go(data)):
            return True
    marker = b"#" if path.endswith((".py", ".rb")) else b"//"
    return text is not None and all(n <= len(text) and (not text[n - 1].strip() or text[n - 1].strip().startswith(marker))
               for n in numbers)


def measure_patch(diff: list, files: dict, flags: dict, config: dict, source: Source,
                  known: Optional[dict] = None) -> tuple:
    """Classify every added line. Returns ({path: {state: [lines]}}, problems)."""
    extensions = set()
    # "known" includes carried files: they still say which languages are measured.
    suffixes = {Path(p).suffix for p in (files if known is None else known)}
    for flag in flags.values():
        extensions.update({"go": [".go"], "coverage-py": [".py"]}.get(flag["format"], []))
    for family in _FAMILIES:
        if suffixes.intersection(family):
            extensions.update(family)
    result: dict = {}
    problems = []
    for entry in diff:
        path = entry.new_path
        if path is None or _matches(path, config["ignore"]) or path.endswith("_test.go"):
            continue
        added = [(n, c) for h in entry.hunks for n, c in h.added_lines]
        is_source = path in files or Path(path).suffix in extensions
        if not is_source:
            continue
        if entry.is_binary:
            problems.append({"flag": None, "path": path, "reason": "changed source appears as binary in the diff"})
            continue
        if not added:
            continue
        text = source.lines(path)
        if text is None or any(n > len(text) or text[n - 1] != c.rstrip("\r").encode("utf-8", "surrogateescape")
                               for n, c in added):
            problems.append({"flag": None, "path": path, "reason": "diff does not match the source tree"})
            continue
        if path not in files:
            if not _not_code(path, [n for n, _ in added], source):
                problems.append({"flag": None, "path": path,
                                 "reason": "changed source file is absent from every report"})
            continue
        states = _states(path, files[path], source)
        rows: dict = {"covered": [], "uncovered": [], "partial": [], "unmeasured": []}
        for number, _ in added:
            rows[states.get(number, "unmeasured")].append(number)
        result[path] = rows
    return result, problems


def indirect_changes(diff: Optional[list], files: dict, before: dict, config: dict, source: Source) -> tuple:
    """Coverage moved on lines that did not change. Returns (result, problems)."""
    from pydiff import _validate_hunks_and_build_mapper

    lost: dict = {}
    gained: dict = {}
    problems = []
    entries = {e.new_path: e for e in diff or [] if e.new_path is not None}
    renamed = {e.old_path: e.new_path for e in diff or [] if e.status == "renamed"}
    for old_path, old in before.items():
        path = renamed.get(old_path, old_path)
        if source.sha(path) is None:
            continue  # deleted, or renamed without a diff (reported as a new file)
        if path not in files:
            if not _matches(path, config["ignore"]):
                problems.append({"flag": None, "path": path,
                                 "reason": "file was measured in the baseline and is now missing from every report"})
            continue
        same = source.sha(path) == old["sha"]
        entry = entries.get(path)
        if not same and diff is not None and entry is None:
            problems.append({"flag": None, "path": path,
                             "reason": "file differs from the baseline but not in the diff (wrong base?)"})
            continue
        if old.get("stale") or files[path].get("stale"):
            continue
        if same:
            if old["unit"] == files[path]["unit"] and set(old["cells"]) != set(files[path]["cells"]):
                problems.append({"flag": None, "path": path,
                                 "reason": "unchanged file now measures different code (partial run or new toolchain)"})
            if entry is not None and any(h.added_lines or h.deleted_lines for h in entry.hunks):
                problems.append({"flag": None, "path": path,
                                 "reason": "diff says this file changed but it matches the baseline (wrong base?)"})
                continue
        elif entry is None:
            continue
        # Baseline source is not stored: Go lines of a changed file are derived unrefined.
        new_states = _states(path, files[path], source)
        old_states = _states(path, old, source) if same else line_states(old, None, None)
        mapper, added = None, set()
        if not same and entry is not None:
            mapper = _validate_hunks_and_build_mapper(entry.hunks, path)
            added = {n for h in entry.hunks for n, _ in h.added_lines}
        for line, state in sorted(old_states.items()):
            new = line if mapper is None else mapper.map_old_to_new(line)
            if new is None or new in added or new not in new_states:
                continue
            if state == "covered" and new_states[new] != "covered":
                lost.setdefault(path, []).append(new)
            elif state != "covered" and new_states[new] == "covered":
                gained.setdefault(path, []).append(new)
    return {"lost": lost, "gained": gained}, problems


# ------------------------------------------------------------------ evaluation

def _decimal(value: Fraction, places: int) -> str:
    """Round down, so a value just under a minimum is never shown as meeting it."""
    return coverwhy._fixed_decimal(math.floor(value * 10 ** places), places)


def _percent(covered: int, total: int) -> Optional[str]:
    return None if not total else _decimal(Fraction(covered * 100, total), 2)


def _shrunk(path: str, old: dict, new: Optional[dict], source: Source) -> bool:
    """A file or line left the denominator although its source is still there."""
    if source.sha(path) is None:
        return False
    if new is None:
        return True
    return new["sha"] == old["sha"] and not old.get("stale") and set(old["cells"]) - set(new["cells"]) != set()


def _check(scope: str, kind: str, rule: str, threshold: str, status: str, **extra) -> dict:
    return {"scope": scope, "kind": kind, "rule": rule, "threshold": threshold, "status": status, **extra}


def evaluate(config: dict, base: Path, source: Source, *, diff: Optional[list] = None,
             baseline: Optional[dict] = None, commit: Optional[str] = None) -> tuple:
    """Return (report, snapshot). The report's exit_code is 0 only if nothing is unproven."""
    if baseline is not None and baseline["config_digest"] != config["digest"]:
        baseline_problem = "baseline was made with different flags, ignore rules or path mapping"
    elif baseline is not None and not baseline["complete"]:
        baseline_problem = "baseline run was itself incomplete"
    else:
        baseline_problem = None
    usable = baseline if baseline_problem is None else None

    flags = {}
    for name, flag in config["flags"].items():
        data = collect_flag(name, flag, config, base, source)
        if data["absent"] and flag["carry"]:
            # Only a flag with no report at all is carried; a partly uploaded one is broken.
            if usable is not None and name in usable["flags"]:
                carried = carry_forward(name, flag, usable, source)
                if carried["carried"]["runs"] <= flag["max_runs"]:
                    data = carried
                else:
                    data["problems"].append({"flag": name, "path": None, "reason":
                                             f"carried evidence is older than {flag['max_runs']} runs; rerun it"})
        flags[name] = data

    problems = [p for f in flags.values() for p in f["problems"]]
    if baseline_problem:
        problems.append({"flag": None, "path": None, "reason": baseline_problem})
    files, merge_problems = union(flags)
    problems.extend(p for p in merge_problems if p not in problems)

    patch: Optional[dict] = None
    patch_problems: list = []
    if diff is not None:
        fresh = {n: f for n, f in flags.items() if not f["carried"]}
        fresh_files, _ = union(fresh)
        # Carried hits never count toward new lines.
        patch, patch_problems = measure_patch(diff, fresh_files, config["flags"], config, source, files)
        problems.extend(patch_problems)

    before: dict = {}
    indirect = None
    indirect_problems: list = []
    if usable is not None:
        before, _ = union(usable["flags"])
        indirect, indirect_problems = indirect_changes(diff, files, before, config, source)
        problems.extend(indirect_problems)

    checks: list = []
    scopes: dict = {}

    def scope(name: str, members: dict, keep, gates: dict, flag_names: set):
        """Measure one of total / component / flag and apply its gates."""
        def relevant(found):
            return [p for p in found
                    if (p["flag"] is None or p["flag"] in flag_names) and (p["path"] is None or keep(p["path"]))]

        here, mixed = (members, []) if len(flag_names) == 1 else (files, merge_problems)
        covered, total, unit = project_counts(here, keep)
        row: dict = {"covered": covered, "measured": total, "unit": unit, "percent": _percent(covered, total)}
        if diff is not None and patch is not None:
            selected = patch if len(flag_names) > 1 or len(config["flags"]) == 1 else None
            if selected is None:
                only = next(iter(flag_names))
                selected, _ = measure_patch(diff, flags[only]["files"] if not flags[only]["carried"] else {},
                                            {only: config["flags"][only]}, config, source)
            counts = {state: sum(len(v[state]) for p, v in selected.items() if keep(p))
                      for state in ("covered", "uncovered", "partial", "unmeasured")}
            measured = counts["covered"] + counts["uncovered"] + counts["partial"]
            row["patch"] = {**counts, "measured": measured, "percent": _percent(counts["covered"], measured)}
        scopes[name] = row
        blocked = relevant(f for n in flag_names for f in flags[n]["problems"]) + relevant(mixed)
        old_files: dict = {}
        if usable is not None:
            old_files = before if len(flag_names) > 1 else union(
                {n: usable["flags"][n] for n in flag_names if n in usable["flags"]})[0]
        shrunk = any(_shrunk(p, old, here.get(p), source) for p, old in old_files.items() if keep(p))
        gate = gates.get("project", {})
        if "min" in gate:
            if blocked or shrunk or unit is None or not total:
                status = "inconclusive"
            else:
                status = "pass" if Fraction(covered * 100, total) >= parse_threshold(gate["min"], name="min") else "fail"
            checks.append(_check(name, "project", "min", gate["min"], status, actual=row["percent"]))
        if "max_drop_pp" in gate:
            old_covered, old_total, old_unit = project_counts(old_files, keep)
            drop = None
            if (usable is None or blocked or shrunk or relevant(indirect_problems) or unit is None
                    or (old_total and (not total or old_unit != unit))):
                status = "inconclusive"
            elif not old_total:
                status = "not_applicable"
            else:
                drop = Fraction(old_covered * 100, old_total) - Fraction(covered * 100, total)
                limit = parse_threshold(gate["max_drop_pp"], name="max_drop_pp")
                status = "pass" if drop <= limit else "fail"
            checks.append(_check(name, "project", "max_drop_pp", gate["max_drop_pp"], status,
                                 actual=None if drop is None else _decimal(drop, 3),
                                 baseline=_percent(old_covered, old_total)))
        gate = gates.get("patch", {})
        if "min" in gate:
            got = row.get("patch")
            # Carried evidence cannot verify lines written after it was measured.
            unverifiable = all(flags[n]["carried"] for n in flag_names) and any(
                e.new_path in here and any(h.added_lines for h in e.hunks) for e in diff or [])
            if got is None or blocked or unverifiable or relevant(patch_problems):
                status = "inconclusive"
            elif not got["measured"]:
                status = "not_applicable"
            else:
                value = Fraction(got["covered"] * 100, got["measured"])
                status = "pass" if value >= parse_threshold(gate["min"], name="min") else "fail"
            checks.append(_check(name, "patch", "min", gate["min"], status,
                                 actual=None if got is None else got["percent"]))

    everything = set(flags)
    scope("total", files, lambda p: True, config["gates"], everything)
    for name, component in config["components"].items():
        scope(f"component:{name}", files, lambda p, c=component: _matches(p, c["paths"]),
              component["gates"], everything)
    for name, flag in config["flags"].items():
        scope(f"flag:{name}", flags[name]["files"], lambda p: True, flag["gates"], {name})

    if config["max_lost"] is not None:
        count = None if indirect is None else sum(map(len, indirect["lost"].values()))
        if count is None or indirect_problems or any(f["problems"] for f in flags.values()) or merge_problems:
            status = "inconclusive"
        else:
            status = "pass" if count <= config["max_lost"] else "fail"
        checks.append(_check("total", "indirect", "max_lost_lines", str(config["max_lost"]), status,
                             actual=None if count is None else str(count)))

    unique = list({(p["flag"], p["path"], p["reason"]): p for p in problems}.values())
    statuses = {c["status"] for c in checks}
    verdict = ("fail" if "fail" in statuses else
               "inconclusive" if unique or "inconclusive" in statuses else "pass")
    report = {
        "schema_version": SCHEMA_VERSION, "tool": "coverwhy-check", "version": coverwhy.__version__,
        "verdict": verdict, "exit_code": 0 if verdict == "pass" else 1,
        "gates_configured": len(checks), "commit": commit,
        "baseline_commit": None if baseline is None else baseline["commit"],
        "flags": {n: {"format": f["format"], "reports": f["reports"], "carried": f["carried"]}
                  for n, f in flags.items()},
        "scopes": scopes, "checks": checks, "patch_files": patch, "indirect": indirect, "problems": unique,
    }
    complete = not any(f["problems"] for f in flags.values()) and not merge_problems
    return report, make_snapshot(config, flags, commit, complete)


# ------------------------------------------------------------------------- CLI

def _ranges(numbers: list) -> str:
    out: list = []
    for n in sorted(numbers):
        if out and n == out[-1][1] + 1:
            out[-1][1] = n
        else:
            out.append([n, n])
    return ",".join(str(a) if a == b else f"{a}-{b}" for a, b in out)


def render(report: dict) -> str:
    lines = [f"CoverWhy check: {report['verdict'].upper()}"]
    for name, row in report["scopes"].items():
        unit = row["unit"] or "mixed units: not combined"
        text = f"  {name}: " + (f"{row['percent']}% ({row['covered']}/{row['measured']} {unit})"
                                if row["unit"] and row["measured"] else f"no score ({unit})")
        if "patch" in row:
            patch = row["patch"]
            text += (f"; patch {patch['percent']}% ({patch['covered']}/{patch['measured']} changed lines)"
                     if patch["measured"] else "; patch: no measured changed lines")
        lines.append(text)
    for name, flag in report["flags"].items():
        carried = flag["carried"]
        if carried:
            lines.append(f"  STALE: {name} carried forward from {carried['from_commit'] or 'an unnamed commit'} "
                         f"({carried['runs']} run(s) old, {len(carried['changed_files'])} changed file(s) "
                         "counted as uncovered)")
    for check in report["checks"]:
        lines.append(f"  {check['status'].upper():<14}{check['scope']} {check['kind']} {check['rule']} "
                     f"{check['threshold']} (actual {check.get('actual') or 'unknown'})")
    if not report["checks"]:
        lines.append("  No gates are configured.")
    for path, rows in (report["patch_files"] or {}).items():
        for state in ("uncovered", "partial"):
            if rows[state]:
                lines.append(f"  changed, {state}: {path}:{_ranges(rows[state])}")
    for path, numbers in (report["indirect"] or {"lost": {}})["lost"].items():
        lines.append(f"  unchanged, lost coverage: {path}:{_ranges(numbers)}")
    for problem in report["problems"]:
        where = " ".join(str(v) for v in (problem["flag"], problem["path"]) if v)
        lines.append(f"  problem: {where + ': ' if where else ''}{problem['reason']}")
    return "\n".join("".join(c if c.isprintable() else "?" for c in line) for line in lines)


def _run(args: argparse.Namespace) -> int:
    from pydiff import parse_git_diff

    config_path = Path(args.config)
    config = load_config(config_path)
    base = config_path.resolve().parent
    root = Path(args.root) if args.root else base / config["source_root"]
    if not root.is_dir():
        raise PolicyError(f"source root is not a directory: {root}")
    source = Source(root)
    baseline = load_snapshot(Path(args.baseline)) if args.baseline else None
    if args.expect_baseline_commit and (baseline is None or baseline["commit"] != args.expect_baseline_commit):
        raise PolicyError("baseline snapshot is not from the expected commit")
    diff = None
    commit = args.commit
    if args.git_base:
        from coverwhy_git_diff import acquire_git_diff

        patch = acquire_git_diff(root.resolve(), mode="merge-base", base=args.git_base, head="HEAD",
                                 detect_renames=False)
        diff = parse_git_diff(patch.text)
        commit = commit or patch.head_commit
    elif args.diff:
        diff = parse_git_diff(_read(Path(args.diff)).decode("utf-8", "surrogateescape"))
    report, snapshot = evaluate(config, base, source, diff=diff, baseline=baseline, commit=commit)
    if args.save_snapshot:
        with open(args.save_snapshot, "x", encoding="utf-8") as handle:
            json.dump(snapshot, handle, sort_keys=True, separators=(",", ":"))
    print(json.dumps(report, indent=2, sort_keys=True) if args.json else render(report))
    return 0 if args.advisory else report["exit_code"]


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="coverwhy-check",
        description="Check project, patch, component and flag coverage policy from saved reports, offline.",
        epilog="Exit 0: every gate passed with complete evidence. 1: failed or inconclusive. 2: unusable input.")
    parser.add_argument("--config", default="coverwhy.json", help="policy file (default: coverwhy.json)")
    parser.add_argument("--root", help="candidate source root (default: config source_root)")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--diff", metavar="PATCH", help="saved Git unified diff from the baseline to this source")
    group.add_argument("--git-base", metavar="REF", help="diff HEAD against its merge base with this local ref")
    parser.add_argument("--baseline", metavar="SNAPSHOT", help="snapshot saved by an earlier run")
    parser.add_argument("--expect-baseline-commit", metavar="SHA", help="refuse a snapshot of another commit")
    parser.add_argument("--save-snapshot", metavar="FILE", help="write this run as a new snapshot (no overwrite)")
    parser.add_argument("--commit", metavar="SHA", help="commit these reports were produced from")
    parser.add_argument("--advisory", action="store_true", help="report the verdict but exit 0")
    parser.add_argument("--json", action="store_true", help="versioned machine-readable output")
    parser.add_argument("--version", action="version", version=f"coverwhy-check {coverwhy.__version__}")
    args = parser.parse_args(argv)
    try:
        return _run(args)
    except (ValueError, OSError, UnicodeError) as error:
        print(f"coverwhy-check: error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
