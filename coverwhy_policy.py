"""``coverwhy-check``: project, patch, component and flag policy over saved reports.

Reads reports, candidate source and an optional local snapshot of an earlier run.
It runs no tests, opens no network connection and executes nothing from a report.
Missing or ambiguous evidence gives ``inconclusive``, which never passes a gate.

Metrics are kept apart. Project coverage is statements for Go profiles and lines
for coverage.py, LCOV and Cobertura; the two are never added together. Patch
coverage is per changed line. For Go it is derived from statement blocks: a line
is covered only when every block with code on it ran. Branch and function gates are
opt-in and separate (see coverwhy_policy_metrics).
"""
from __future__ import annotations

import argparse
import ast
import dis
import glob
import hashlib
import json
import math
import os
import re
import sys
from fractions import Fraction
from pathlib import Path
from types import CodeType
from typing import Any, Optional

import coverwhy
import coverwhy_policy_metrics as metrics
from coverwhy import MAX_REPORT_BYTES, parse_threshold

SCHEMA_VERSION = 1
SNAPSHOT_SCHEMA_VERSION = 2  # Separate from configuration and result JSON versions.
_SHA256 = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
_COMMIT_SHA = re.compile(r"(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})\Z", re.ASCII)
MAX_CARRIED_RUNS = 2**31 - 1
FORMATS = ("go", "coverage-py", "lcov", "cobertura", "jacoco", "gcov-json", "jacoco-grouped")
_GROUP_PREFIX = re.compile(r"@group/(?:[A-Za-z0-9][A-Za-z0-9._-]{0,127}/)+@source/")
MAX_REPORTS_PER_FLAG = 64
MAX_SOURCE_BYTES = 8 * 1024 * 1024
_WINDOWS = os.sep == "\\"
DEFAULT_MAX_CARRIED_RUNS = 5
_NAME = re.compile(r"[\w.\-]{1,45}", re.ASCII)
_FAMILIES = (
    (".go",), (".py", ".pyw"), (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts", ".vue"),
    (".java", ".kt"),
    # Inline/template implementations in headers are still potential C/C++
    # source. An absent report must not turn such a patch into no code changes.
    (".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx", ".h++", ".H", ".inl", ".ipp", ".tpp", ".tcc", ".cppm"),
    (".cs",), (".rb",),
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
    for metric in metrics.METRICS:
        if metric not in owner:
            continue
        section = _keys(owner[metric], ("project", "patch"), f"{where}.{metric}")
        if not section:
            raise PolicyError(f"{where}.{metric} has no threshold")
        result[metric] = {}
        for kind, value in section.items():
            gate = _keys(value, ("min",), f"{where}.{metric}.{kind}")
            raw = gate.get("min")
            if not isinstance(raw, str):
                raise PolicyError(f'{where}.{metric}.{kind}.min must be a decimal string such as "80"')
            parse_threshold(raw, name=f"{where}.{metric}.{kind}.min", maximum=Fraction(100))
            result[metric][kind] = dict(gate)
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


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()


def _commit_sha(value: Any, where: str, *, optional: bool = False) -> Optional[str]:
    if value is None and optional:
        return None
    if not isinstance(value, str) or not _COMMIT_SHA.fullmatch(value):
        raise PolicyError(f"{where} must be a full 40/64-character hexadecimal Git commit SHA")
    return value.lower()


def _source_root_digest(root: Path, base: Path) -> str:
    # Keep checkout relocation portable while binding the effective logical root
    # (including --root); never persist raw absolute host paths in the identity.
    try:
        resolved, anchor = root.resolve(), base.resolve()
        try:
            relative = Path(os.path.relpath(resolved, anchor)).as_posix()
        except ValueError:
            # Windows can put an explicitly trusted --root on another drive or
            # UNC share. Keep that allowed path usable; a hash of the resolved
            # absolute identity is conservative (not relocatable), never raw.
            return _digest({"absolute_source_root": os.path.normcase(str(resolved))})
    except (OSError, RuntimeError) as error:
        raise PolicyError("source root relative to the config cannot be established") from error
    return _digest(relative)


def _bind_source_root(config: dict, base: Path, root: Path) -> None:
    config["identity"]["effective_source_root_sha256"] = _source_root_digest(root, base)
    config["digest"] = _digest(config["identity"])


def load_config(path: Path) -> dict:
    raw = coverwhy._decode_json(_read(path).decode("utf-8-sig"))
    config = parse_config(raw)
    base = path.resolve().parent
    _bind_source_root(config, base, base / config["source_root"])
    return config


def parse_config(raw: Any) -> dict:
    """Validate the config object without filesystem reads.

    The source-root identity and digest are bound by load_config (or the
    caller establishing the effective root), not by this pure parser.
    """
    top = _keys(raw, ("schema_version", "source_root", "flags", "components", "ignore", "path_fixes",
                      "normalize_separators", "project", "patch", "indirect",
                      "branches", "functions"), "config")
    if top.get("schema_version") != SCHEMA_VERSION or type(top.get("schema_version")) is not int:
        raise PolicyError(f"config.schema_version must be {SCHEMA_VERSION}")
    if not isinstance(top.get("flags"), dict) or not top["flags"]:
        raise PolicyError("config.flags must name at least one report set")
    flags = {}
    for name, value in top["flags"].items():
        where = f"flags.{name}"
        flag = _keys(value, ("format", "reports", "expected_reports", "expected_groups", "carryforward",
                             "max_carried_runs", "project", "patch", "branches", "functions"), where)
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
        if type(carry) is not bool or type(runs) is not int or not 1 <= runs <= MAX_CARRIED_RUNS:
            raise PolicyError(f"{where}: carryforward is true/false and max_carried_runs is 1..{MAX_CARRIED_RUNS}")
        for metric, (_, formats) in metrics.METRICS.items():
            if metric in flag and flag["format"] not in formats:
                raise PolicyError(f"{where}.{metric}: {flag['format']} reports do not identify {metric}")
        flags[name] = {"format": flag["format"], "reports": reports, "expected": expected,
                       "carry": carry, "max_runs": runs, "gates": _gates(flag, where)}
        if "expected_groups" in flag:
            groups = _strings(flag["expected_groups"], f"{where}.expected_groups")
            if (flag["format"] != "jacoco-grouped" or not groups or len(groups) > 1024
                    or len(set(groups)) != len(groups) or not all(_GROUP_PREFIX.fullmatch(g) for g in groups)):
                raise PolicyError(f"{where}.expected_groups requires distinct full grouped JaCoCo prefixes")
            flags[name]["expected_groups"] = sorted(groups)
    components = {}
    if not isinstance(top.get("components", {}), dict):
        raise PolicyError("config.components must be an object")
    for name, value in top.get("components", {}).items():
        where = f"components.{name}"
        component = _keys(value, ("paths", "flags", "project", "patch", "branches", "functions"), where)
        paths = _strings(component.get("paths"), f"{where}.paths")
        if not _NAME.fullmatch(name) or not paths:
            raise PolicyError(f"invalid component {name!r}")
        selected = None
        if "flags" in component:
            names = _strings(component["flags"], f"{where}.flags")
            if not names or len(set(names)) != len(names) or not set(names).issubset(flags):
                raise PolicyError(f"{where}.flags must name a non-empty set of distinct configured flags")
            selected = frozenset(names)
        components[name] = {"paths": [glob_regex(p) for p in paths], "flags": selected,
                            "gates": _gates(component, where)}
    fixes = []
    raw_fixes = top.get("path_fixes", [])
    if not isinstance(raw_fixes, list):
        raise PolicyError("config.path_fixes must be a list")
    for index, value in enumerate(raw_fixes):
        fix = _keys(value, ("from", "to"), f"path_fixes[{index}]")
        if not isinstance(fix.get("from"), str) or not fix["from"] or not isinstance(fix.get("to"), str):
            raise PolicyError(f"path_fixes[{index}] needs a non-empty 'from' and a 'to'")
        fixes.append((fix["from"], fix["to"]))
    if any(flag["format"] == "jacoco-grouped" for flag in flags.values()):
        # Unlike ordinary path fixes, a grouped source root is explicitly
        # identified by its full group hierarchy. Disjoint mapped roots
        # prevent two module identities from being merged across reports.
        mapped: dict[str, str] = {}
        for before, after in fixes:
            if not before.startswith("@group/"):
                continue
            if (not _GROUP_PREFIX.fullmatch(before) or not after.endswith("/")
                    or not after.isprintable() or "\\" in after or re.match(r"[A-Za-z]:", after)
                    or any(part in ("", ".", "..") for part in after[:-1].split("/"))
                    or before in mapped):
                raise PolicyError("grouped JaCoCo mapping requires a unique full group prefix and relative source directory")
            root = after.lower() if _WINDOWS else after
            if any(root.startswith(value) or value.startswith(root) for value in mapped.values()):
                raise PolicyError("grouped JaCoCo mapped source directories overlap")
            mapped[before] = root
        for name, flag in flags.items():
            if not set(flag.get("expected_groups", ())).issubset(mapped):
                raise PolicyError(f"flags.{name}.expected_groups requires explicit mappings for all declared groups")
    max_lost = None
    if "indirect" in top:
        max_lost = _keys(top["indirect"], ("max_lost_lines",), "indirect").get("max_lost_lines")
        if type(max_lost) is not int or max_lost < 0:
            raise PolicyError("indirect.max_lost_lines must be an integer of 0 or more")
    separators = top.get("normalize_separators", False)
    if type(separators) is not bool or not isinstance(top.get("source_root", "."), str):
        raise PolicyError("normalize_separators is true/false and source_root is a string")
    ignore = _strings(top.get("ignore", []), "ignore")
    # Bind all declared measurement selection and mapping, not just label/format.
    # Thresholds, components, and prospective carry bounds do not change an
    # earlier flag's selected report inventory. Hash path/pattern declarations
    # rather than duplicating potentially private host paths in snapshots.
    source_root = top.get("source_root", ".")
    identity = {
        "flags": {n: {"format": f["format"],
                      "report_spec_sha256": _digest({"reports": f["reports"], "expected_reports": f["expected"],
                                                       **({"expected_groups": f["expected_groups"]}
                                                          if "expected_groups" in f else {})}),
                      "expected_reports": len(f["reports"]) if f["expected"] is None else f["expected"]}
                  for n, f in flags.items()},
        "ignore_sha256": _digest(ignore), "path_fixes_sha256": _digest(fixes),
        "normalize_separators": separators, "source_root_sha256": _digest(source_root),
    }
    return {"flags": flags, "components": components, "gates": _gates(top, "config"),
            "max_lost": max_lost, "ignore": [glob_regex(p) for p in ignore], "fixes": fixes,
            "separators": separators, "source_root": source_root, "identity": identity}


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
        self._resolved: dict[str, Optional[Path]] = {}
        module = None
        gomod = self.read("go.mod")
        if gomod is not None:
            found = re.search(r'^module\s+"?([^\s"]+)', gomod.decode("utf-8", "replace"), re.M)
            module = found.group(1) if found else None
        self.go_module = module

    def identity(self, path: str) -> Optional[Path]:
        """Resolved local source path for detecting distinct label aliases."""
        if path not in self._resolved:
            target = None
            try:
                resolved = (self.root / path).resolve()
                resolved.relative_to(self.root)
                if resolved.is_file():
                    target = resolved
            except (OSError, ValueError, RuntimeError):
                pass
            self._resolved[path] = target
        return self._resolved[path]

    def read(self, path: str) -> Optional[bytes]:
        if path not in self._cache:
            data = None
            try:
                target = self.identity(path)
                if target is not None:
                    data = _read(target, MAX_SOURCE_BYTES)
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


def _grouped_source_identity(path: str) -> tuple:
    prefix, marker, rest = path.partition("/@source/")
    return (prefix + marker, rest) if marker else (None, "")


def normalize_path(raw: str, fmt: str, config: dict, source: Source) -> Optional[str]:
    """Repository-relative identity, or None when it cannot be established."""
    def slashes(value):
        # On Windows a backslash always separates; elsewhere only on request.
        return value.replace("\\", "/") if _WINDOWS or config["separators"] else value

    def starts(value, prefix):  # Windows paths ignore case
        return value.lower().startswith(prefix.lower()) if _WINDOWS else value.startswith(prefix)

    path = slashes(raw)
    if fmt == "jacoco-grouped":
        prefix, rest = _grouped_source_identity(path)
        if prefix is None:
            return None
        roots = [after for before, after in config["fixes"] if before == prefix]
        if len(roots) != 1:
            return None
        path = roots[0] + rest
    else:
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


def _validated_lcov(data: bytes, line_checksums: dict, source_versions: dict) -> tuple:
    from lcov import parse_lcov_lines

    text = data.decode("utf-8-sig")
    parsed, files, uncertain = parse_lcov_lines(text, line_checksums=line_checksums,
                                                check_source_versions=True, source_versions=source_versions)
    return text, parsed, files, uncertain, line_checksums


def _line_problems(parsed: coverwhy.Profile, uncertain: frozenset) -> dict:
    problems = {path: "ambiguous or incomplete line records"
                for path in set(uncertain) | {name for name, _ in parsed.incomplete}}
    if parsed.notes:
        problems[""] = "; ".join(parsed.notes)
    return problems


def _parse_report(data: bytes, fmt: str, *, line_checksums: Optional[dict] = None,
                  source_versions: Optional[dict] = None,
                  python_excluded: dict | None = None) -> tuple:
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
        if python_excluded is not None:
            python_excluded.update({path: f.excluded for path, f in profile.files.items()})
        files = {path: {**dict.fromkeys(f.missing, False), **dict.fromkeys(f.executed, True)}
                 for path, f in profile.files.items()}
        for path in profile.covered_counts or {}:
            problems[path] = "report summary disagrees with its line records"
        return files, problems
    if fmt == "gcov-json":
        from coverwhy_gcov import parse_gcov_json_lines

        return parse_gcov_json_lines(data), problems
    if fmt == "lcov":
        from lcov import parse_lcov_lines

        parsed, files, uncertain = parse_lcov_lines(data.decode("utf-8-sig"), line_checksums=line_checksums,
                                                     check_source_versions=True, source_versions=source_versions)
    elif fmt in ("jacoco", "jacoco-grouped"):
        from coverwhy_java_line_profiles import parse_java_line_profile

        java = parse_java_line_profile(data, "jacoco", grouped_paths=fmt == "jacoco-grouped")
        parsed, files, uncertain = java.profile, java.lines, java.uncertain
    else:
        from cobertura import parse_cobertura_lines

        parsed, files, uncertain = parse_cobertura_lines(data)
    return files, _line_problems(parsed, uncertain)


def _merge(target: dict, path: str, cells: dict, fmt: str,
           checksums: Optional[dict] = None, source_version: Optional[str] = None,
           python_excluded: frozenset | None = None) -> Optional[str]:
    """OR compatible evidence only over the same file's reported identity universe."""
    unit = "statements" if fmt == "go" else "lines"
    incoming = checksums or {}
    if path not in target:
        target[path] = {"unit": unit, "cells": dict(cells), "checksums": dict(incoming),
                        "source_version": source_version}
        if python_excluded is not None:
            target[path]["python_excluded"] = python_excluded
        return None
    entry = target[path]
    if entry["unit"] != unit:
        return "reported by both statement and line formats"
    prior_version = entry.get("source_version")
    if prior_version and source_version and prior_version != source_version:
        return "conflicting declared LCOV source versions for the same reported file"
    have = entry["cells"]
    if set(have) != set(cells):
        return ("shards measure different statement blocks (different source or instrumentation)" if fmt == "go"
                else "reports measure different lines (different source or instrumentation)")
    if fmt == "go":
        # Native Go blocks may overlap lexically (e.g. nested closures). Equal
        # identities and weights are sufficient for an OR, not geometric disjointness.
        if any(have[key][0] != size for key, (size, _) in cells.items()):
            return "shards disagree on statement counts (different source or toolchain)"
        for key, (size, hit) in cells.items():
            have[key] = (size, hit or have[key][1])
    else:
        prior = entry["checksums"]
        if any(line in prior and prior[line] != value for line, value in incoming.items()):
            return "conflicting LCOV line checksums for the same reported file"
        prior.update(incoming)
        if source_version:
            entry["source_version"] = source_version
        for line, hit in cells.items():
            have[line] = hit or have[line]
        # Only current, explicit coverage.py exclusions can exempt a missing
        # simple statement. Multiple native reports must agree on the exemption.
        if python_excluded is not None:
            entry["python_excluded"] = entry.get("python_excluded", python_excluded) & python_excluded
    return None


def _report_paths(flag: dict, base: Path, root: Path) -> tuple:
    found: list = []
    missing: list = []
    for pattern in flag["reports"]:
        if glob.has_magic(pattern):
            matched = sorted(glob.glob(os.path.join(glob.escape(str(base)), pattern), recursive=True))
            if not matched:
                missing.append(pattern)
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
    return found, missing


def collect_flag(name: str, flag: dict, config: dict, base: Path, source: Source) -> dict:
    """Merge one flag's shards into {"files", "problems", "reports", "absent"}."""
    paths, missing = _report_paths(flag, base, source.root)
    result: dict = {"format": flag["format"], "files": {}, "problems": [], "reports": [],
                    "absent": not paths, "carried": None, "report_identities": set()}
    wanted = metrics.requested(config, name)
    if wanted:
        result["metrics"] = {metric: {} for metric in wanted}

    def problem(reason, path=None):
        result["problems"].append({"flag": name, "path": path, "reason": reason})

    for pattern in missing:
        problem(f"expected report is missing: {pattern}")
    if not paths and not missing:
        problem("no report matched")
    if len(paths) > MAX_REPORTS_PER_FLAG:
        raise PolicyError(f"flag {name} has more than {MAX_REPORTS_PER_FLAG} reports")
    seen: dict = {}
    withheld: set = set()
    grouped_paths: dict[str, str] = {}
    for report in paths:
        info = report.stat()
        identity = ((info.st_dev, info.st_ino) if info.st_ino else os.path.normcase(str(report.resolve())))
        if identity in result["report_identities"]:
            problem("same physical report file selected more than once")
            continue
        result["report_identities"].add(identity)
        data = _read(report)
        digest = hashlib.sha256(data).hexdigest()
        if digest in seen:
            problem(f"{report.name} and {seen[digest]} are byte-identical (a shard uploaded twice?)")
            continue
        seen[digest] = report.name
        if not data:
            problem("report file is empty")
            continue
        result["reports"].append({"file": report.name, "sha256": digest, "bytes": len(data)})
        line_checksums: dict = {}
        source_versions: dict = {}
        python_excluded: dict = {}
        try:
            if flag["format"] == "lcov" and wanted:
                context = _validated_lcov(data, line_checksums, source_versions)
                _, parsed, files, uncertain, _ = context
                problems = _line_problems(parsed, uncertain)
            else:
                context = None
                files, problems = _parse_report(data, flag["format"], line_checksums=line_checksums,
                                                source_versions=source_versions, python_excluded=python_excluded)
        except (ValueError, UnicodeError) as error:
            reason: str | None = str(error)
            if reason in ("no measurable executable lines", "no measurable statements"):
                reason += "; check exporter scope and that this shard measures source units"
            problem(f"{report.name}: {reason}")
            continue
        if "" in problems:
            problem(f"{report.name}: {problems['']}")
        evidence = {metric: (metrics._parse_validated_lcov(context, metric) if context is not None
                             else metrics.parse(data, flag["format"], metric)) for metric in wanted}
        del context
        used: set = set()
        measured_shard = False
        ignored_paths = 0
        for raw, cells in files.items():
            path = normalize_path(raw, flag["format"], config, source)
            if _matches(path if path is not None else raw, config["ignore"]):
                ignored_paths += 1
                continue
            if path is None:
                problem(f"cannot map report path to the repository (add path_fixes): {raw}")
                continue
            if path in used:
                problem("two report paths map to one file", path)
                withheld.add(path)
            used.add(path)
            if not measured_shard:
                measured_shard = (any(size > 0 for size, _ in cells.values())
                                  if flag["format"] == "go" else bool(cells))
            if raw in problems:
                problem(problems[raw], path)
                withheld.add(path)
            text = source.lines(path)
            if text is None:
                problem("report names a file that is not in the source tree", path)
                withheld.add(path)
            else:
                last = max((k[2] if flag["format"] == "go" else k for k in cells), default=0)
                if last > len(text):
                    problem("report has lines past the end of the source (stale report)", path)
                    withheld.add(path)
                elif flag["format"] == "go" and any(
                    not (1 <= l1 <= l2 <= len(text) and 1 <= c1 <= len(text[l1 - 1]) + 1
                         and 1 <= c2 <= len(text[l2 - 1]) + 1)
                    or (size and (l1, c1) == (l2, c2))
                    for (l1, c1, l2, c2), (size, _) in cells.items()
                ):
                    # Go positions are byte columns and the end is exclusive.
                    # A zero-width block with zero statements is legitimate.
                    problem("Go report byte coordinates disagree with the candidate source (stale report)", path)
                    withheld.add(path)
            for metric, (found, failure) in evidence.items():
                item = found.get(raw)
                if failure:
                    item = {"status": "invalid", "reason": failure}
                elif item is not None and text is not None and metrics.last_line(metric, item) > len(text):
                    item = {"status": "invalid", "reason": "names lines past the end of the source (stale report)"}
                metrics.add(result["metrics"][metric], path, item, flag["format"], metric)
            checksums = {line: line_checksums[raw, line] for line in cells if (raw, line) in line_checksums}
            reason = _merge(result["files"], path, cells, flag["format"], checksums, source_versions.get(raw),
                            python_excluded.get(raw))
            if reason:
                problem(reason, path)
                withheld.add(path)
            if "expected_groups" in flag and cells:
                prefix, _ = _grouped_source_identity(raw)
                if prefix is not None:
                    grouped_paths[path] = prefix
        # A zero-hit shard still measures coverage; a fully ignored or
        # zero-unit shard does not establish its required contribution.
        if not measured_shard:
            reason = f"{report.name}: no measured source coverage in this shard"
            if files and ignored_paths == len(files):
                reason += (f"; all {ignored_paths} reported source path(s) matched ignore; "
                           "check shard selection or ignore configuration")
            else:
                reason += "; check exporter scope and that this shard measures source units"
            problem(reason)
    if flag["expected"] is not None and len(result["report_identities"]) != flag["expected"]:
        problem(f"expected {flag['expected']} reports, found {len(result['report_identities'])}")
    # Never report aggregate hits from an incompatible or ambiguous source.
    for path in withheld:
        result["files"].pop(path, None)
    if "expected_groups" in flag:
        observed = {grouped_paths[path] for path in result["files"] if path in grouped_paths}
        expected_groups = set(flag["expected_groups"])
        missing, extra = expected_groups - observed, observed - expected_groups
        if missing or extra:
            def sample(values):
                return f"{len(values)} ({', '.join(sorted(values)[:3])})" if values else "0"
            problem(f"grouped JaCoCo expected group inventory differs: missing {sample(missing)}; "
                    f"unexpected {sample(extra)}")
    if paths and not result["problems"] and not project_counts(result["files"], lambda path: True)[1]:
        problem("flag has no measured source coverage")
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
    # A carried flag is historical evidence only, never a complete current snapshot.
    complete = complete and not any(f["carried"] is not None for f in flags.values())
    return {"schema_version": SNAPSHOT_SCHEMA_VERSION, "kind": "coverwhy-snapshot", "commit": commit,
            "config_identity": config["identity"], "config_digest": config["digest"],
            "complete": complete, "flags": stored}


def _snapshot_object(value: Any, keys: tuple, where: str) -> dict:
    if not isinstance(value, dict) or set(value) != set(keys):
        raise PolicyError(f"invalid snapshot {where} fields")
    return value


def _snapshot_digest(value: Any) -> bool:
    return isinstance(value, str) and _SHA256.fullmatch(value) is not None


def _snapshot_path(path: Any, separators: bool) -> bool:
    return (isinstance(path, str) and path.isprintable() and not path.startswith("/")
            and not re.match(r"[A-Za-z]:", path) and not ((_WINDOWS or separators) and "\\" in path)
            and all(part not in ("", ".", "..") for part in path.split("/")))


def _snapshot_identity(raw: Any) -> dict:
    identity = _snapshot_object(raw, ("flags", "ignore_sha256", "path_fixes_sha256", "normalize_separators",
                                      "source_root_sha256", "effective_source_root_sha256"), "measurement identity")
    if (not isinstance(identity["flags"], dict) or not identity["flags"]
            or type(identity["normalize_separators"]) is not bool
            or not all(_snapshot_digest(identity[k]) for k in ("ignore_sha256", "path_fixes_sha256",
                                "source_root_sha256", "effective_source_root_sha256"))):
        raise PolicyError("invalid snapshot measurement identity")
    for name, value in identity["flags"].items():
        flag = _snapshot_object(value, ("format", "report_spec_sha256", "expected_reports"), "flag identity")
        if (not _NAME.fullmatch(name) or flag["format"] not in FORMATS or not _snapshot_digest(flag["report_spec_sha256"])
                or type(flag["expected_reports"]) is not int or flag["expected_reports"] < 1):
            raise PolicyError("invalid snapshot flag identity")
    return identity


def _snapshot_report_basename(name: Any) -> bool:
    # Report names are display-only basenames, not source path identities.
    return (isinstance(name, str) and bool(name) and name.isprintable()
            and "/" not in name and not (_WINDOWS and "\\" in name)
            and name not in (".", ".."))


def _snapshot_reports(raw: Any, expected: int, complete: bool) -> None:
    if not isinstance(raw, list) or len(raw) > MAX_REPORTS_PER_FLAG:
        raise PolicyError("invalid snapshot report inventory")
    digests = set()
    for item in raw:
        report = _snapshot_object(item, ("file", "sha256", "bytes"), "report metadata")
        if (not _snapshot_report_basename(report["file"]) or not _snapshot_digest(report["sha256"])
                or type(report["bytes"]) is not int or not 0 <= report["bytes"] <= MAX_REPORT_BYTES):
            raise PolicyError("invalid snapshot report metadata")
        if complete and (report["sha256"] in digests or report["bytes"] == 0):
            raise PolicyError("duplicate or empty report in complete snapshot")
        digests.add(report["sha256"])
    if complete and len(raw) != expected:
        raise PolicyError("complete snapshot report inventory differs from expected count")


def _snapshot_cells(raw: Any, fmt: str) -> dict:
    if not isinstance(raw, list):
        raise PolicyError("invalid snapshot cell list")
    go = fmt == "go"
    limit = coverwhy.MAX_POSITION if fmt in ("go", "coverage-py") else 10_000_000
    cells: dict = {}
    for row in raw:
        if (not isinstance(row, list) or len(row) != (6 if go else 2)
                or not all(type(v) is int for v in row) or row[-1] not in (0, 1)):
            raise PolicyError("invalid snapshot cell row (hit must be 0 or 1)")
        value: Any
        if go:
            key = tuple(row[:4])
            if (not all(1 <= v <= limit for v in key) or key[:2] > key[2:]
                    or not 0 <= row[4] <= 2**63-1):
                raise PolicyError("invalid snapshot Go block")
            # Native Go //line directives can legitimately collapse logical
            # coordinates. Unlike the stable aggregate parser, strict policy
            # requires physical-source mapping and withholds these same blocks
            # at current-report ingestion. Do not admit them from a snapshot.
            if row[4] and key[:2] == key[2:]:
                raise PolicyError("snapshot Go block has positive statements at zero-width coordinates; "
                                  "strict policy requires physical-source mapping")
            value = (row[4], bool(row[5]))
        else:
            key = row[0]
            if not 1 <= key <= limit:
                raise PolicyError("invalid snapshot line number")
            value = bool(row[1])
        if key in cells:
            raise PolicyError("duplicate snapshot cell identity")
        cells[key] = value
    if go:
        ordered = sorted(cells)
        if any(b[:2] < a[2:] for a, b in zip(ordered, ordered[1:])):
            raise PolicyError("overlapping snapshot Go blocks")
    return cells


def load_snapshot(path: Path, *, expected_sha256: Optional[str] = None) -> dict:
    """Optionally verify exact bytes against a separately recorded digest.

    Byte identity alone establishes neither report origin nor instrumentation.
    """
    try:
        if expected_sha256 is not None and not _snapshot_digest(expected_sha256):
            raise PolicyError("--expect-baseline-sha256 needs a lowercase SHA-256 digest")
        raw_bytes = _read(path)
        if expected_sha256 is not None and hashlib.sha256(raw_bytes).hexdigest() != expected_sha256:
            raise PolicyError("baseline snapshot SHA-256 mismatch; use the independently recorded baseline snapshot")
        data = coverwhy._decode_json(raw_bytes.decode("utf-8-sig"))
        del raw_bytes
        if (not isinstance(data, dict) or type(data.get("schema_version")) is not int
                or data["schema_version"] != SNAPSHOT_SCHEMA_VERSION or data.get("kind") != "coverwhy-snapshot"):
            raise PolicyError("unsupported snapshot version; regenerate with this candidate")
        _snapshot_object(data, ("schema_version", "kind", "commit", "config_identity", "config_digest", "complete", "flags"), "header")
        if type(data["complete"]) is not bool or not _snapshot_digest(data["config_digest"]):
            raise PolicyError("invalid snapshot header")
        data["commit"] = _commit_sha(data["commit"], "snapshot commit", optional=True)
        identity = _snapshot_identity(data["config_identity"])
        if data["config_digest"] != _digest(identity):
            raise PolicyError("snapshot configuration identity digest mismatch")
        if not isinstance(data["flags"], dict) or set(data["flags"]) != set(identity["flags"]):
            raise PolicyError("snapshot flag inventory differs from configuration identity")
        for name, raw in data["flags"].items():
            flag = _snapshot_object(raw, ("format", "files", "carried", "reports"), "flag")
            fmt = flag["format"]
            spec = identity["flags"][name]
            if fmt != spec["format"] or not isinstance(flag["files"], dict):
                raise PolicyError("snapshot flag format/files differ from configuration identity")
            carried = flag["carried"]
            if carried is not None:
                if data["complete"]:
                    raise PolicyError("complete snapshot cannot contain historical carried evidence")
                _snapshot_object(carried, ("from_commit", "runs", "changed_files"), "carry record")
                carried["from_commit"] = _commit_sha(carried["from_commit"], "carried origin commit")
                if (type(carried["runs"]) is not int or not 1 <= carried["runs"] <= MAX_CARRIED_RUNS
                        or not isinstance(carried["changed_files"], list)
                        or any(not _snapshot_path(p, identity["normalize_separators"]) for p in carried["changed_files"])
                        or len(set(carried["changed_files"])) != len(carried["changed_files"])):
                    raise PolicyError("invalid carried record (age or changed files)")
            _snapshot_reports(flag["reports"], spec["expected_reports"], data["complete"])
            changed = set()
            measured_any = False
            for file, value in flag["files"].items():
                if not _snapshot_path(file, identity["normalize_separators"]):
                    raise PolicyError("invalid snapshot source path identity")
                entry = _snapshot_object(value, ("sha", "measured", "cells"), "file entry")
                for k in ("sha", "measured"):
                    if not _snapshot_digest(entry[k]) and not (entry[k] is None and not data["complete"] and carried is None):
                        raise PolicyError("invalid snapshot source digest")
                cells = _snapshot_cells(entry["cells"], fmt)
                go = fmt == "go"
                if entry["sha"] != entry["measured"]:
                    if carried is None or any((hit if not go else hit[1]) for hit in cells.values()):
                        raise PolicyError("fresh or changed carried file has inconsistent source/hit evidence")
                    changed.add(file)
                measured_any = measured_any or (any(v[0] > 0 for v in cells.values()) if go else bool(cells))
                entry["cells"] = cells
                entry["unit"] = "statements" if go else "lines"
            if carried is not None and set(carried["changed_files"]) != changed:
                raise PolicyError("carried changed-file list does not match source evidence")
            if data["complete"] and not measured_any:
                raise PolicyError("complete snapshot flag has no measured coverage")
        return data
    except PolicyError:
        raise
    except (KeyError, TypeError, AttributeError, ValueError, RecursionError, OverflowError) as error:
        raise PolicyError(f"not a CoverWhy snapshot: {path}") from error


def carry_forward(name: str, flag: dict, previous: dict, source: Source) -> dict:
    """Reuse a flag's earlier evidence, valid only for byte-identical files.

    A changed file keeps its measured lines as uncovered, so carrying can never
    hide new code or raise coverage. A deleted file leaves the denominator.
    """
    old = previous["flags"][name]
    before = old["carried"]
    origin = _commit_sha(before["from_commit"] if before else previous["commit"], "carried origin commit")
    assert origin is not None
    carried: dict[str, Any] = {"from_commit": origin,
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
    """Union current observations only. Historical carryforward is not coverage evidence."""
    files: dict = {}
    problems = []
    withheld: set = set()
    for name, flag in flags.items():
        if flag["carried"] is not None:
            continue
        for path, entry in flag["files"].items():
            first = path not in files
            reason = _merge(files, path, entry["cells"], flag["format"], entry.get("checksums"),
                            entry.get("source_version"), entry.get("python_excluded"))
            if first:
                files[path].update(sha=entry["sha"], measured=entry["measured"], stale=False)
            if reason:
                problems.append({"flag": name, "path": path, "reason": reason})
                withheld.add(path)
    for path in withheld:
        files.pop(path, None)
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


_GO_FUNC = re.compile(rb"\bfunc\b")
_GO_NAMED_SIGNATURE = re.compile(rb"func[ \t]+(?:\([^{};]*\)[ \t]*)?[A-Za-z_][A-Za-z0-9_]*\b")
_GO_TOP_DECLARATION = re.compile(rb"(?:package|import|type|const|var)\b")


def _go_ambiguous_unmeasured(data: Optional[bytes], numbers: list) -> list:
    """Keep unmeasured labels; withhold a gate on potentially executable text.

    This is a conservative lexical check, not a Go AST or instrumentation
    oracle. Comments, structural punctuation, simple named signatures with
    no body text, and identifiable top-level declarations are outside the
    block-derived statement metric. Anything not established stays unknown.
    """
    if not numbers:
        return []
    if data is None:
        return numbers
    blanked = _blank_go(data)
    wanted = set(numbers)
    trivial: set = set()
    safe: set = set()
    depths = [0, 0, 0]  # braces, parentheses, brackets outside comments/literals
    declaration: Optional[set] = None
    declaration_has_func = False
    signature: Optional[set] = None
    for number, line in enumerate(blanked.split(b"\n"), 1):
        text = line.strip()
        selected = {number} if number in wanted else set()
        if not text.strip(b"{}()[] \t;,") or re.fullmatch(rb"}[ \t]*else[ \t]*{", text):
            trivial.update(selected)
        at_top = not any(depths)
        has_func = bool(_GO_FUNC.search(text))
        is_decl = at_top and bool(_GO_TOP_DECLARATION.match(text)) and not has_func
        if is_decl:
            # Top-level declarations themselves do not carry Go statement
            # block counts. Group contents are only safe if no function
            # literal/type ambiguity occurs in the entire group.
            safe.update(selected)
            declaration, declaration_has_func = set(selected), False
        elif declaration is not None:
            declaration.update(selected)
            declaration_has_func |= has_func
        if at_top and _GO_NAMED_SIGNATURE.match(text):
            signature = set()
        if signature is not None:
            signature.update(selected)
        for i, (opening, closing) in enumerate(((b"{", b"}"), (b"(", b")"), (b"[", b"]"))):
            depths[i] += line.count(opening) - line.count(closing)
        if any(depth < 0 for depth in depths):
            return sorted(wanted - trivial)
        if declaration is not None and not any(depths):
            if not declaration_has_func:
                safe.update(declaration)
            declaration = None
        if signature is not None and (b"{" in text or b"}" in text or b";" in text):
            # Only a signature terminated by a single opening brace at the
            # end of the line (and balanced argument/type parameter lists)
            # is exempt. Inline bodies or ambiguous struct-type signatures
            # require actual report evidence, never guess an executable line.
            if (text.endswith(b"{") and text.count(b"{") == 1 and b"}" not in text
                    and b";" not in text and depths == [1, 0, 0]):
                safe.update(signature)
            signature = None
    if any(depths):
        return sorted(wanted - trivial)
    return sorted(wanted - trivial - safe)


def _not_code(path: str, numbers: list, source: Source) -> bool:
    """Whether these added lines of an unreported file clearly need no coverage."""
    text = source.lines(path)
    if path.endswith(".go"):
        return not _go_ambiguous_unmeasured(source.read(path), numbers)
    marker = b"#" if path.endswith((".py", ".rb")) else b"//"
    return text is not None and all(n <= len(text) and (not text[n - 1].strip() or text[n - 1].strip().startswith(marker))
               for n in numbers)


def _python_unreported_simple_statements(data: bytes | None, numbers: list,
                                         excluded: frozenset) -> bool:
    """Conservative positive evidence of unreported executable statement lines.

    Only selected single-line statement nodes with a compiler line start are
    considered. No execution; do not infer coverage of continuations, optimized
    dead code, custom exclusions or all possible Python syntax from the AST.
    """
    wanted = set(numbers) - excluded
    if not wanted or data is None:
        return False
    try:
        tree = ast.parse(data)
        code = compile(tree, "<coverage-source>", "exec", dont_inherit=True, optimize=0)
    except (SyntaxError, ValueError, TypeError, RecursionError, UnicodeError, OverflowError):
        return False
    starts: set[int] = set()
    pending = [code]
    while pending:
        current = pending.pop()
        starts.update(line for _, line in dis.findlinestarts(current) if line in wanted)
        pending.extend(c for c in current.co_consts if isinstance(c, CodeType))
    simple = (ast.Assign, ast.AugAssign, ast.Return, ast.Raise, ast.Delete, ast.Import,
              ast.ImportFrom, ast.Break, ast.Continue)
    source_lines = None
    for node in ast.walk(tree):
        # A synchronous or async function whose entire body is a physically
        # separate pass has an executable body line. Merely being later than
        # the def line is insufficient: a multiline signature may end with
        # "): pass", which coverage.py legitimately reports on the def line.
        # Other pass statements may be optimized away by different producers.
        if (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and len(node.body) == 1
                and isinstance(node.body[0], ast.Pass)
                and node.body[0].lineno > node.lineno and node.body[0].lineno in starts):
            if source_lines is None:
                source_lines = data.splitlines()
            body = node.body[0]
            # AST column offsets are UTF-8 bytes. Only ASCII indentation is
            # accepted before pass, so source-encoding differences in a
            # non-indentation prefix cannot make it eligible.
            if (body.lineno <= len(source_lines)
                    and not source_lines[body.lineno - 1][:body.col_offset].strip(b" \t\f")):
                return True
        if ((isinstance(node, simple) or (isinstance(node, ast.AnnAssign) and node.value is not None)
             or (isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)))
                and node.lineno == node.end_lineno and node.lineno in starts):
            return True
    return False


def measure_patch(diff: list, files: dict, flags: dict, config: dict, source: Source,
                  known: Optional[dict] = None, *, require_known_paths: bool = False) -> tuple:
    """Classify every added line. Returns ({path: {state: [lines]}}, problems)."""
    extensions = set()
    # "known" includes carried files: they still say which languages are measured.
    suffixes = {Path(p).suffix for p in (files if known is None else known)}
    for flag in flags.values():
        extensions.update({"go": [".go"], "coverage-py": [".py"]}.get(flag["format"], []))
    extensions.update(suffixes - {""})  # any suffix the reports measure is source
    for family in _FAMILIES:
        if suffixes.intersection(family):
            extensions.update(family)
    result: dict = {}
    problems = []
    for entry in diff:
        path = entry.new_path
        if path is None:
            old_path = entry.old_path
            if (old_path and (old_path in files or Path(old_path).suffix in extensions
                              or (require_known_paths and known is not None and old_path in known))
                    and not _matches(old_path, config["ignore"]) and not old_path.endswith("_test.go")
                    and source.read(old_path) is not None):
                problems.append({"flag": None, "path": old_path, "reason": "diff marks a source file deleted but it still exists"})
            continue
        if _matches(path, config["ignore"]) or path.endswith("_test.go"):
            continue
        added = [(n, c) for h in entry.hunks for n, c in h.added_lines]
        is_source = (path in files or Path(path).suffix in extensions
                     or (require_known_paths and known is not None and path in known))
        if not is_source:
            continue
        if entry.is_binary:
            problems.append({"flag": None, "path": path, "reason": "changed source appears as binary in the diff"})
            continue
        if entry.status == "copied":
            problems.append({"flag": None, "path": path, "reason":
                             "copied source omits its introduced lines from the diff; regenerate it without copy detection"})
            continue
        candidate = added + [(n, c) for h in entry.hunks for _, n, c in h.context_lines]
        if entry.hunks:
            text = source.lines(path)
            if text is None or any(not 1 <= n <= len(text)
                                   or text[n - 1] != c.rstrip("\r").encode("utf-8", "surrogateescape")
                                   for n, c in candidate):
                problems.append({"flag": None, "path": path, "reason": "diff does not match the source tree"})
                continue
        if not added:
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
        if files[path]["unit"] == "statements" and _go_ambiguous_unmeasured(source.read(path), rows["unmeasured"]):
            problems.append({"flag": None, "path": path,
                             "reason": "changed Go lines lack measured statement blocks and are not proven declarative or structural"})
        if "python_excluded" in files[path] and _python_unreported_simple_statements(
                source.read(path), rows["unmeasured"], files[path]["python_excluded"]):
            problems.append({"flag": None, "path": path,
                             "reason": "changed executable Python statement is absent from measured and explicitly excluded lines"})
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
    deleted = {e.old_path for e in diff or [] if e.new_path is None}
    require_complete = config.get("max_lost") is not None
    for old_path, old in before.items():
        path = renamed.get(old_path, old_path)
        current_sha = source.sha(path)
        if current_sha is None:
            if (diff is not None or require_complete) and (old_path not in deleted or path != old_path):
                problems.append({"flag": None, "path": path,
                                 "reason": "baseline source missing without a corresponding deletion in the diff"})
            continue  # a verified deletion has no surviving lines to compare
        if path not in files:
            if not _matches(path, config["ignore"]):
                problems.append({"flag": None, "path": path,
                                 "reason": "file was measured in the baseline and is now missing from every report"})
            continue
        same = current_sha == old["sha"]
        entry = entries.get(path)
        if not same and entry is None and (diff is not None or require_complete):
            problems.append({"flag": None, "path": path,
                             "reason": ("file differs from the baseline but not in the diff (wrong base?)"
                                        if diff is not None else
                                        "file differs from the baseline; a diff is required to compare unchanged lines")})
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


def _mapped_line_scope_problem(path: str, old: dict, new: dict, entry: Any, source: Source) -> Optional[str]:
    """Withhold a line-format comparison that lost a reported unchanged identity."""
    from pydiff import _validate_hunks_and_build_mapper

    if entry.is_binary or not entry.hunks:
        return None
    # The saved/committed diff must agree with current source before following
    # old line coordinates. Go blocks are followed by the lines they span; lines
    # that may legitimately leave the blocks are not treated as missing.
    text = source.lines(path)
    candidate = [(n, c) for h in entry.hunks for n, c in h.added_lines]
    candidate.extend((n, c) for h in entry.hunks for _, n, c in h.context_lines)
    if text is None or any(not 1 <= n <= len(text)
                           or text[n - 1] != c.rstrip("\r").encode("utf-8", "surrogateescape") for n, c in candidate):
        return "diff does not match the source tree for baseline line identities"
    mapper = _validate_hunks_and_build_mapper(entry.hunks, path)
    added = {n for h in entry.hunks for n, _ in h.added_lines}
    go = old["unit"] == "statements"
    # Zero-statement structural spans cannot prove executable lines remain measured.
    current = set(line_states(new, None, None) if go else new["cells"])
    missing = {mapper.map_old_to_new(n) for n in (line_states(old, None, None) if go else old["cells"])}
    missing -= current | added | {None}
    if go:  # comments, braces, signatures and declarations may legitimately leave the blocks
        missing = set(_go_ambiguous_unmeasured(source.read(path), sorted(missing)))
    if missing:
        return "unchanged measured line from this flag's baseline is missing from its current reports"
    return None


def _flag_scope_changes(name: str, old_files: dict, new_files: dict, source: Source,
                        diff: Optional[list] = None) -> list:
    """A different suite cannot conceal a missing file or identity in this suite."""
    # Follow only explicit, one-file Git rename identities, just as indirect
    # comparisons do. A renamed file still belongs to its previous suite.
    renamed = {e.old_path: e.new_path for e in diff or []
               if e.status == "renamed" and e.old_path is not None and e.new_path is not None}
    entries = {e.new_path: e for e in diff or [] if e.new_path is not None}
    problems = []
    for old_path, old in old_files.items():
        path = renamed.get(old_path, old_path)
        if source.sha(path) is None:
            if old_path in renamed:
                problems.append({"flag": name, "path": path,
                                 "reason": "renamed baseline source destination is missing or unreadable"})
            continue
        new = new_files.get(path)
        if new is None:
            reason = "file measured by this flag in the baseline is now missing from its reports"
        elif new["sha"] == old["sha"] and (new["unit"] != old["unit"] or set(new["cells"]) != set(old["cells"])
                or (old["unit"] == new["unit"] == "statements" and any(
                    old["cells"][key][0] != new["cells"][key][0] for key in old["cells"]))):
            reason = "unchanged file has different measured identities or statement counts in this flag"
        elif (new["sha"] != old["sha"] and old["unit"] == new["unit"]
              and path in entries):
            problem = _mapped_line_scope_problem(path, old, new, entries[path], source)
            if problem is None:
                continue
            reason = problem
        else:
            continue
        problems.append({"flag": name, "path": path, "reason": reason})
    return problems


def _check(scope: str, kind: str, rule: str, threshold: str, status: str, **extra) -> dict:
    return {"scope": scope, "kind": kind, "rule": rule, "threshold": threshold, "status": status, **extra}


def _withhold_source_aliases(flags: dict, source: Source) -> None:
    """Two distinct report labels must not count one resolved source twice.

    Keep legitimate unions over the same label and a single internal symlink.
    A canonical path conflict is not a license to guess which repository
    component owns the source, or whether two independent reports match.
    """
    selected: dict[Path, dict[str, set[str]]] = {}
    for name, flag in flags.items():
        if flag["carried"] is not None:
            continue
        for path in flag["files"]:
            identity = source.identity(path)
            if identity is not None:
                selected.setdefault(identity, {}).setdefault(path, set()).add(name)
    for labels in selected.values():
        if len(labels) < 2:
            continue
        for path, owners in labels.items():
            for name in sorted(owners):
                flag = flags[name]
                flag["problems"].append({"flag": name, "path": path,
                                         "reason": "distinct reported source labels resolve to the same source file"})
                flag["files"].pop(path, None)
                for evidence in flag.get("metrics", {}).values():
                    evidence.pop(path, None)


def evaluate(config: dict, base: Path, source: Source, *, diff: Optional[list] = None,
             baseline: Optional[dict] = None, commit: Optional[str] = None) -> tuple:
    """Return (report, snapshot). The report's exit_code is 0 only if nothing is unproven."""
    if baseline is not None and baseline["config_digest"] != config["digest"]:
        baseline_problem = "baseline was made with different flags, report inventory, source root, ignore rules or path mapping"
    elif baseline is not None and (not baseline["complete"] or any(f["carried"] for f in baseline["flags"].values())):
        baseline_problem = "baseline run was itself incomplete or contains stale historical evidence"
    elif baseline is not None and union(baseline["flags"])[1]:
        baseline_problem = "baseline contains incompatible report scopes"
    else:
        baseline_problem = None
    usable = baseline if baseline_problem is None else None

    flags = {}
    for name, flag in config["flags"].items():
        data = collect_flag(name, flag, config, base, source)
        if data["absent"] and flag["carry"]:
            # Only a flag with no report at all is carried; a partly uploaded one is broken.
            if usable is not None and name in usable["flags"]:
                try:
                    carried = carry_forward(name, flag, usable, source)
                except PolicyError:
                    data["problems"].append({"flag": name, "path": None, "reason":
                                             "historical reference origin is not a valid prior commit"})
                else:
                    if carried["carried"]["runs"] <= flag["max_runs"]:
                        old = usable["flags"][name]
                        c, n, unit = project_counts(old["files"], lambda p: True)
                        carried["historical_reference_only"] = {
                            "from_commit": carried["carried"]["from_commit"], "runs": carried["carried"]["runs"],
                            "covered": c if unit is not None else None, "measured": n if unit is not None else None,
                            "unit": unit, "percent": _percent(c, n) if unit is not None else None,
                            "reports": old["reports"],
                        }
                        carried["problems"] = [*data["problems"], {"flag": name, "path": None, "reason":
                            "no current report; carried coverage is historical reference only"}]
                        data = carried
                    else:
                        data["problems"].append({"flag": name, "path": None, "reason":
                                                 f"carried evidence is older than {flag['max_runs']} runs; rerun it"})
        flags[name] = data

    # One physically selected report cannot masquerade as two suite uploads.
    owners: dict = {}
    for name, flag in flags.items():
        for identity in sorted(flag.get("report_identities", ()), key=repr):
            owner = owners.setdefault(identity, name)
            if owner != name:
                reason = f"same physical report file selected by multiple flags ({owner}, {name})"
                for affected in (owner, name):
                    flags[affected]["problems"].append({"flag": affected, "path": None, "reason": reason})
    _withhold_source_aliases(flags, source)

    if usable is not None:
        for name, data in flags.items():
            if not data["carried"] and name in usable["flags"]:
                data["problems"].extend(_flag_scope_changes(name, usable["flags"][name]["files"], data["files"], source, diff))

    problems = [p for f in flags.values() for p in f["problems"]]
    if baseline_problem:
        problems.append({"flag": None, "path": None, "reason": baseline_problem})
    files, merge_problems = union(flags)
    problems.extend(p for p in merge_problems if p not in problems)

    patch: Optional[dict] = None
    patch_problems: list = []
    if diff is not None:
        # Historical paths may identify a language family but never supply
        # a measured line, hit, or comparison score.
        known = {path: None for flag in flags.values() for path in flag["files"]}
        patch, patch_problems = measure_patch(diff, files, config["flags"], config, source, known)
        problems.extend(patch_problems)

    before: dict = {}
    indirect = None
    indirect_problems: list = []
    if usable is not None:
        before, _ = union(usable["flags"])
        if not any(f["carried"] for f in flags.values()):
            indirect, indirect_problems = indirect_changes(diff, files, before, config, source)
            problems.extend(indirect_problems)

    checks: list = []
    scopes: dict = {}
    scoped_patch_problems: list = []
    metric_files = {metric: metrics.union(flags, metric) for metric in metrics.METRICS}

    def scope(name: str, members: dict, keep, gates: dict, flag_names: set, *, explicit_flags: bool = False):
        """Measure one of total / component / flag and apply its gates."""
        def relevant(found):
            return [p for p in found
                    if (p["flag"] is None or p["flag"] in flag_names) and (p["path"] is None or keep(p["path"]))]

        # An explicit component intersects paths with a union of only its
        # selected flags; the already-merged global cells may contain hits or
        # conflicts from excluded flags. Keep legacy path-only scopes unchanged.
        subset = {n: f for n, f in flags.items() if n in flag_names}
        if explicit_flags:
            here, mixed = union(subset)
        else:
            here, mixed = (members, []) if len(flag_names) == 1 else (files, merge_problems)
        covered, total, unit = project_counts(here, keep)
        if len(flag_names) == 1 and not here:
            unit = "statements" if config["flags"][next(iter(flag_names))]["format"] == "go" else "lines"
        row: dict = {"covered": covered if unit is not None else None, "measured": total if unit is not None else None,
                     "unit": unit, "percent": _percent(covered, total) if unit is not None else None,
                     "status": "observed" if unit is not None and total else "mixed_units" if unit is None else "inconclusive"}
        if explicit_flags:
            row["selected_flags"] = sorted(flag_names)
        scope_patch_problems = []
        scope_global_patch_problems = [] if explicit_flags else patch_problems
        selected = None
        if diff is not None and patch is not None:
            if explicit_flags:
                # All report paths may identify source, but excluded flags can
                # neither supply patch hits nor prove missing selected evidence.
                # Confine the patch classification to the component's paths.
                scoped_diff = [e for e in diff if (e.new_path or e.old_path) is not None and keep(e.new_path or e.old_path)]
                known_paths = {p: None for f in flags.values() for p in f["files"]}
                selected, local_problems = measure_patch(
                    scoped_diff, here, {n: config["flags"][n] for n in subset}, config, source,
                    known_paths, require_known_paths=True)
                scope_patch_problems = [{**p, "reason": f"{name}: {p['reason']}"} for p in local_problems]
                if "min" in gates.get("patch", {}) or any("patch" in gates.get(m, {}) for m in metrics.METRICS):
                    scoped_patch_problems.extend(relevant(scope_patch_problems))
                    problems.extend(relevant(scope_patch_problems))
            else:
                selected = patch if len(flag_names) > 1 or len(config["flags"]) == 1 else None
            if selected is None:
                only = next(iter(flag_names))
                selected, local_problems = measure_patch(diff, flags[only]["files"] if not flags[only]["carried"] else {},
                                            {only: config["flags"][only]}, config, source)
                scope_patch_problems = [{**problem, "flag": only} for problem in local_problems]
                if "min" in gates.get("patch", {}) or any("patch" in gates.get(m, {}) for m in metrics.METRICS):
                    scoped_patch_problems.extend(relevant(scope_patch_problems))
                    problems.extend(relevant(scope_patch_problems))
            counts = {state: sum(len(v[state]) for p, v in selected.items() if keep(p))
                      for state in ("covered", "uncovered", "partial", "unmeasured")}
            measured = counts["covered"] + counts["uncovered"] + counts["partial"]
            row["patch"] = {**counts, "measured": measured, "percent": _percent(counts["covered"], measured),
                            "status": "observed" if measured else "not_applicable"}
        scopes[name] = row
        blocked = relevant(f for n in flag_names for f in flags[n]["problems"]) + relevant(mixed)
        old_files: dict = {}
        scope_indirect_problems = indirect_problems
        if usable is not None:
            old_files = before if len(flag_names) > 1 and not explicit_flags else union(
                {n: usable["flags"][n] for n in flag_names if n in usable["flags"]})[0]
            if (explicit_flags and "max_drop_pp" in gates.get("project", {})
                    and not any(f["carried"] for f in subset.values())):
                # Relative gates compare the same selected flag evidence, not
                # a global union that might conceal a selected scope change.
                _, scope_indirect_problems = indirect_changes(diff, here, old_files, config, source)
        # On case-insensitive worktrees the former spelling can still resolve
        # to the renamed file. Compare an explicit case-only rename against
        # its current report identity, not the now-absent old report label.
        # Retain ordinary shrinkage checks when the destination leaves scope.
        case_renames = {e.old_path: e.new_path for e in diff or []
                        if e.status == "renamed" and e.old_path is not None and e.new_path is not None
                        and e.old_path.casefold() == e.new_path.casefold() and keep(e.new_path)}
        shrunk = any(_shrunk(case_renames.get(p, p), old, here.get(case_renames.get(p, p)), source)
                     for p, old in old_files.items() if keep(p))
        if blocked or shrunk:
            row.update(status="inconclusive", percent=None)
        if "patch" in row and (blocked or relevant(scope_global_patch_problems) or relevant(scope_patch_problems)):
            row["patch"].update(percent=None, status="inconclusive")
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
            if (usable is None or blocked or shrunk or relevant(scope_indirect_problems) or unit is None
                    or (old_total and (not total or old_unit != unit))):
                status = "inconclusive"
            elif not old_total:
                # A recorded rename into this scope has a baseline, only under its old name.
                moved = any(e.status == "renamed" and e.old_path in old_files and keep(e.new_path) for e in diff or [])
                status = "inconclusive" if moved else "not_applicable"
            else:
                drop = Fraction(old_covered * 100, old_total) - Fraction(covered * 100, total)
                limit = parse_threshold(gate["max_drop_pp"], name="max_drop_pp")
                status = "pass" if drop <= limit else "fail"
            checks.append(_check(name, "project", "max_drop_pp", gate["max_drop_pp"], status,
                                 actual=None if drop is None else _decimal(drop, 3),
                                 baseline=_percent(old_covered, old_total) if old_unit is not None else None))
        for metric in metrics.METRICS:
            if metric not in gates:
                continue
            only = next(iter(flag_names)) if len(flag_names) == 1 else None
            if explicit_flags:
                evidence = metrics.union(subset, metric)
            else:
                evidence = metric_files[metric] if only is None else flags[only].get("metrics", {}).get(metric, {})
            added = None if selected is None else {
                p: {n for lines in v.values() for n in lines} for p, v in selected.items()}
            uncovered = relevant(scope_global_patch_problems) or relevant(scope_patch_problems)
            found, results, missing = metrics.check_scope(
                metric, gates[metric], evidence, here, keep, added,
                bool(blocked or shrunk or ("patch" in gates[metric] and uncovered)), _percent, source.read)
            row.setdefault("metrics", {})[metric] = found
            for kind, threshold, status, actual in results:
                checks.append(_check(name, kind, "min", threshold, status, actual=actual))
            problems.extend({"flag": only, "path": path, "reason": reason} for path, reason in missing)
        gate = gates.get("patch", {})
        if "min" in gate:
            got = row.get("patch")
            # Carried evidence cannot verify lines written after it was measured.
            unverifiable = all(flags[n]["carried"] for n in flag_names) and any(
                e.new_path in here and any(h.added_lines for h in e.hunks) for e in diff or [])
            if got is None or blocked or unverifiable or relevant(scope_global_patch_problems) or relevant(scope_patch_problems):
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
        chosen = component.get("flags")
        scope(f"component:{name}", files, lambda p, c=component: _matches(p, c["paths"]),
              component["gates"], everything if chosen is None else set(chosen), explicit_flags=chosen is not None)
    for name, flag in config["flags"].items():
        scope(f"flag:{name}", flags[name]["files"] if not flags[name]["carried"] else {},
              lambda p: True, flag["gates"], {name})

    if config["max_lost"] is not None:
        count = None if indirect is None else sum(map(len, indirect["lost"].values()))
        if (count is None or indirect_problems or patch_problems
                or any(f["problems"] for f in flags.values()) or merge_problems):
            status = "inconclusive"
            count = None  # a partial list of losses cannot prove a total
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
        "flags": {n: {"format": f["format"], "reports": f["reports"] if not f["carried"] else [],
                      "carried": f["carried"], "historical_reference_only": f.get("historical_reference_only")}
                  for n, f in flags.items()},
        "scopes": scopes, "checks": checks, "patch_files": patch, "indirect": indirect, "problems": unique,
    }
    complete = (not any(f["problems"] for f in flags.values()) and not merge_problems
                and not patch_problems and not scoped_patch_problems)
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
    if "baseline_snapshot_sha256" in report:
        lines.append("  Baseline snapshot SHA-256 matched (byte identity only): "
                     + report["baseline_snapshot_sha256"])
    for name, row in report["scopes"].items():
        unit = row["unit"]
        if row["percent"] is not None and unit and row["measured"]:
            text = f"  {name}: {row['percent']}% ({row['covered']}/{row['measured']} {unit})"
        elif row.get("status") == "mixed_units" or (unit is None and row.get("status") is None):
            text = f"  {name}: no score (mixed units: not combined)"
        elif unit and row["measured"]:
            text = (f"  {name}: score unavailable ({row['covered']}/{row['measured']} observed {unit}; "
                    "incomplete evidence)")
        else:
            text = f"  {name}: no current score (incomplete or unmeasured evidence)"
        if "patch" in row:
            patch = row["patch"]
            if patch["percent"] is not None and patch["measured"]:
                text += f"; patch {patch['percent']}% ({patch['covered']}/{patch['measured']} changed lines)"
            elif patch["measured"]:
                text += f"; patch score unavailable ({patch['covered']}/{patch['measured']} observed changed lines)"
            elif patch.get("status") == "inconclusive":
                text += "; patch score unavailable (incomplete or unmeasured evidence)"
            else:
                text += "; patch: no measured changed lines"
        lines.append(text)
        for metric, kinds in row.get("metrics", {}).items():
            label = "branch outcomes taken" if metric == "branches" else "functions entered"
            for kind, got in kinds.items():
                value = (f"{got['percent']}% ({got['covered']}/{got['measured']})" if got["percent"] is not None
                         else got["status"].replace("_", " "))
                lines.append(f"    {label}, {kind}: {value}")
    for name, flag in report["flags"].items():
        carried = flag["carried"]
        if carried:
            lines.append(f"  STALE: {name} carried forward from {carried['from_commit'] or 'an unnamed commit'} "
                         f"({carried['runs']} recorded carry step(s), {len(carried['changed_files'])} changed file(s)); "
                         "historical reference only, excluded from current gates.")
            historical = flag.get("historical_reference_only")
            if historical is not None and historical.get("percent") is not None:
                lines.append(f"    Historical reported coverage: {historical['percent']}% "
                             f"({historical['covered']}/{historical['measured']} {historical['unit']}); not current coverage.")
    for check in report["checks"]:
        lines.append(f"  {check['status'].upper():<15}{check['scope']} {check['kind']} {check['rule']} "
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
    # Report paths and diagnostics are untrusted. Preserve readable escapes
    # and neutralize runner command tokens, as the existing coverage CLI does.
    return "\n".join(coverwhy._printable(line) for line in lines)


def _run(args: argparse.Namespace) -> int:
    from pydiff import parse_git_diff

    config_path = Path(args.config)
    lock = None
    if any(v is not None for v in (args.policy_commit, args.expect_policy_sha256, args.expect_tested_commit)):
        from coverwhy_policy_lock import open_lock

        lock = open_lock(args)
        config, base = lock.load_policy(load_config), lock.base
    else:
        # A checkout's default config may itself be a symlink supplied by a
        # change under review. Do not let that silently select an outside project.
        info = config_path.lstat()
        import stat
        if (not stat.S_ISREG(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)):
            raise PolicyError("policy configuration must be a regular non-symlink file")
        config = load_config(config_path)
        base = config_path.resolve().parent
    root = Path(args.root) if args.root else base / config["source_root"]
    try:
        root = root.resolve(strict=True)
    except (OSError, RuntimeError):
        raise PolicyError("source root is not a readable directory") from None
    if not root.is_dir():
        raise PolicyError("source root is not a directory")
    # A config can be edited by an untrusted change. Only the caller's
    # explicit CLI override may authorize a trusted outside source root.
    if not args.root:
        try:
            root.relative_to(base)
        except ValueError:
            raise PolicyError("config source_root must stay inside the config directory; "
                              "select an external trusted root explicitly with --root") from None
    source = Source(root)
    _bind_source_root(config, base, source.root)
    if lock is not None:
        inputs = [p for f in config["flags"].values() for p in _report_paths(f, base, source.root)[0]]
        lock.verify_inputs(source.root, inputs + [Path(p) for p in (args.baseline, args.diff) if p])
    if args.expect_baseline_sha256 is not None and not args.baseline:
        raise PolicyError("--expect-baseline-sha256 requires --baseline")
    baseline = (load_snapshot(Path(args.baseline), expected_sha256=args.expect_baseline_sha256)
                if args.baseline else None)
    expected_commit = _commit_sha(args.expect_baseline_commit, "--expect-baseline-commit", optional=True)
    if expected_commit is not None and (baseline is None or baseline["commit"] != expected_commit):
        raise PolicyError("baseline snapshot is not from the expected commit")
    diff = None
    commit = _commit_sha(args.commit, "--commit", optional=True)
    if lock is not None and lock.tested_commit:
        if commit is not None and commit != lock.tested_commit:
            raise PolicyError("--commit differs from --expect-tested-commit")
        commit = lock.tested_commit
    if args.git_base:
        from coverwhy_git_diff import acquire_git_diff

        patch = acquire_git_diff(root.resolve(), mode="merge-base", base=args.git_base, head="HEAD",
                                 detect_renames=False)
        if baseline is not None and baseline["commit"] != patch.base_commit:
            raise PolicyError("baseline snapshot commit differs from the actual Git merge base")
        if commit is not None and commit != patch.head_commit:
            raise PolicyError("--commit differs from the actual Git HEAD")
        diff = parse_git_diff(patch.text)
        commit = patch.head_commit
    elif args.diff:
        diff = parse_git_diff(_read(Path(args.diff)).decode("utf-8", "surrogateescape"))
    report, snapshot = evaluate(config, base, source, diff=diff, baseline=baseline, commit=commit)
    # This optional receipt attests only that load_snapshot matched the
    # independently supplied digest, not by whom the evidence was produced.
    if args.expect_baseline_sha256 is not None:
        report["baseline_snapshot_sha256"] = args.expect_baseline_sha256
    if lock is not None:
        report["trust"] = lock.record()
    if args.save_snapshot:
        # A valid local filename can still be unsupported as snapshot metadata.
        # Reject before opening the destination, with no change to an ordinary
        # evaluation that does not request a persisted snapshot.
        for flag in snapshot["flags"].values():
            for artifact in flag["reports"]:
                if not _snapshot_report_basename(artifact["file"]):
                    raise PolicyError(f"cannot save snapshot: unsupported report basename {artifact['file']!r}; "
                                      "rename the report and update its configuration")
        # The reader applies the existing report byte limit to snapshots.
        # Count the exact serialized ASCII bytes before creating anything.
        # Two bounded passes avoid assembling a large serialized buffer.
        encoder = json.JSONEncoder(sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        size = 0
        for fragment in encoder.iterencode(snapshot):
            size += len(fragment)  # ensure_ascii: one UTF-8 byte per character
            if size > MAX_REPORT_BYTES:
                raise PolicyError(f"cannot save snapshot: serialized snapshot exceeds {MAX_REPORT_BYTES} bytes "
                                  "(snapshot reader limit)")
        with open(args.save_snapshot, "x", encoding="utf-8") as handle:
            for fragment in encoder.iterencode(snapshot):
                handle.write(fragment)
    # GitHub's runner recognizes ##[ commands anywhere on a log line.
    # JSON escaping preserves the original decoded strings for local consumers.
    output = (json.dumps(report, indent=2, sort_keys=True).replace("##[", "#\\u0023[")
              if args.json else render(report))
    if sys.stdout is None:
        raise OSError("standard output is closed")
    from coverwhy_safe_output import stdout_is_pipe, broken_stdout_error, discard_failed_stdout

    pipe = stdout_is_pipe()
    try:
        print(output, flush=True)
    except OSError as error:
        if not broken_stdout_error(error, pipe):
            raise
        # A CI log consumer may stop reading before the policy is reported.
        # Preserve the already computed verdict, not Python's shutdown code.
        discard_failed_stdout()
    return 0 if args.advisory else report["exit_code"]


def _cli(argv: Optional[list] = None) -> int:
    class SafeParser(argparse.ArgumentParser):
        def error(self, message):
            super().error(coverwhy._printable(message))

    parser = SafeParser(
        prog="coverwhy-check",
        description="Check project, patch, component and flag coverage policy from saved reports, offline.",
        epilog="Exit 0: policy pass (or completed advisory evaluation). 1: failed or inconclusive. 2: unusable input/output.")
    parser.add_argument("--config", default="coverwhy.json", help="policy file (default: coverwhy.json)")
    parser.add_argument("--root", help="candidate source root (default: config source_root)")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--diff", metavar="PATCH", help="saved Git unified diff from the baseline to this source")
    group.add_argument("--git-base", metavar="REF", help="diff HEAD against its merge base with this local ref")
    parser.add_argument("--baseline", metavar="SNAPSHOT", help="snapshot saved by an earlier run")
    parser.add_argument("--expect-baseline-commit", metavar="SHA", help="refuse a snapshot of another commit")
    parser.add_argument("--expect-baseline-sha256", metavar="HEX",
                        help="require exact snapshot bytes pinned independently (lowercase SHA-256)")
    parser.add_argument("--save-snapshot", metavar="FILE", help="write this run as a new snapshot (no overwrite)")
    parser.add_argument("--commit", metavar="SHA", help="commit these reports were produced from")
    parser.add_argument("--advisory", action="store_true",
                        help="exit 0 for completed evaluations; unusable input/output still exits 2")
    parser.add_argument("--json", action="store_true", help="versioned machine-readable output")
    from coverwhy_policy_lock import add_arguments

    add_arguments(parser)
    parser.add_argument("--version", action="version", version=f"coverwhy-check {coverwhy.__version__}")
    args = parser.parse_args(argv)
    try:
        return _run(args)
    except (ValueError, OSError, UnicodeError) as error:
        print(f"coverwhy-check: error: {coverwhy._printable(error)}", file=sys.stderr)
        return 2


def main(argv: Optional[list] = None) -> int:
    coverwhy._escape_unprintable_output()
    return coverwhy._exit_code(lambda: _cli(argv), "coverwhy-check: error")


if __name__ == "__main__":
    sys.exit(main())
