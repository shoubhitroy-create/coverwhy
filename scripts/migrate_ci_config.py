#!/usr/bin/env python3
"""Offline CI configuration migration adapter and portability preview tool.

Supports:
  - codecov.yml / .codecov.yml / codecov.json  (delegates to coverwhy_codecov_migrate)
  - .gitlab-ci.yml / .gitlab-ci.yaml           (coverage regex, artifacts, rules, anchors)
  - Jest configs                               (jest.config.json, package.json, jest.config.js/ts)
  - Vitest configs                             (vitest.config.*, vite.config.* with test block)
  - Python coverage.py configs                 (pyproject.toml, .coveragerc, setup.cfg)
  - Monorepo discovery (--root DIR)            (bounded, deterministic, detects duplicates)
  - Already-migrated detection                 (coverwhy.json, coverwhy-check, coverwhy-ci)

Safety invariants:
  - Python 3.9+ stdlib-only (+ optional import of coverwhy_codecov_migrate).
  - Dry-run preview by default; NEVER modifies or overwrites existing CI configs.
  - Opt-in --write-dir writes ONLY new preview files with O_EXCL | O_NOFOLLOW.
  - Zero network calls, zero os.environ reads, zero eval/exec of JS/TS/Python.
  - Deterministic JSON output with secret redaction and terminal-injection escaping.
"""
from __future__ import annotations

import argparse
import configparser
import copy
import errno
import json
import math
import os
import re
import shlex
import stat
import sys
from fractions import Fraction
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Set, Tuple

# Ensure repository root is importable for optional delegation to existing modules.
_SCRIPT_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _SCRIPT_DIR.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

try:
    import coverwhy as _coverwhy
except ImportError:  # pragma: no cover - standalone fallback
    _coverwhy = None  # type: ignore[assignment]

try:
    import coverwhy_codecov_migrate as _codecov_migrate
except ImportError:  # pragma: no cover - standalone fallback
    _codecov_migrate = None  # type: ignore[assignment]

try:
    import coverwhy_policy as _coverwhy_policy
except ImportError:  # pragma: no cover - standalone fallback
    _coverwhy_policy = None  # type: ignore[assignment]

try:
    import tomllib as _tomllib  # Python 3.11+
except ImportError:  # pragma: no cover - Python 3.9/3.10 fallback
    _tomllib = None  # type: ignore[assignment]

SCHEMA_VERSION = 1
TOOL_NAME = "w16-config-migrate"
COVERWHY_SCHEMA_VERSION = (
    int(getattr(_coverwhy_policy, "SCHEMA_VERSION", 1))
    if _coverwhy_policy is not None
    else 1
)

MAX_CONFIG_BYTES = 1024 * 1024
MAX_DEPTH = 32
MAX_FILES_SCANNED = 2000
MAX_SCAN_DEPTH = 12
MAX_ALIAS_EXPANSIONS = 64
MAX_ALIAS_NODES = 1024
MAX_CLI_CMD_LEN = 240

SKIP_DIRS = frozenset({
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    "dist",
    "build",
    "target",
    ".tox",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".next",
    ".nuxt",
    ".cache",
})

_SECRET_KEY_RE = re.compile(
    r"(?:^|[_\-\.])(token|secret|password|passwd|api_?key|private_?key|"
    r"authorization|auth_?token|credential|webhook|codecov_token)(?:$|[_\-\.])",
    re.IGNORECASE | re.ASCII,
)
_ENV_VAR_RE = re.compile(
    r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)|"
    r"%([A-Za-z_][A-Za-z0-9_]*)%|\$env:([A-Za-z_][A-Za-z0-9_]*)",
    re.ASCII,
)
_NAME_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,45}$", re.ASCII)
_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_COVERWHY_CMD_RE = re.compile(
    r"\b(coverwhy-check|coverwhy-ci|coverwhy-migrate|coverwhy)\b",
    re.ASCII,
)

CODECOV_FILENAMES = frozenset({
    "codecov.yml",
    ".codecov.yml",
    "codecov.yaml",
    ".codecov.yaml",
    "codecov.json",
    ".codecov.json",
})
GITLAB_FILENAMES = frozenset({
    ".gitlab-ci.yml",
    ".gitlab-ci.yaml",
})
JEST_JSON_FILENAMES = frozenset({"jest.config.json"})
JEST_JS_FILENAMES = frozenset({
    "jest.config.js",
    "jest.config.cjs",
    "jest.config.mjs",
    "jest.config.ts",
    "jest.config.cts",
    "jest.config.mts",
})
VITEST_JS_FILENAMES = frozenset({
    "vitest.config.js",
    "vitest.config.cjs",
    "vitest.config.mjs",
    "vitest.config.ts",
    "vitest.config.cts",
    "vitest.config.mts",
    "vite.config.js",
    "vite.config.cjs",
    "vite.config.mjs",
    "vite.config.ts",
    "vite.config.cts",
    "vite.config.mts",
})
COVERAGE_PY_INI_FILENAMES = frozenset({".coveragerc", "setup.cfg"})


class ConfigParseError(ValueError):
    """Raised when a configuration file cannot be safely parsed."""


class AdapterUsageError(ValueError):
    """Raised for invalid CLI usage or unsafe filesystem operations (exit 2)."""


class _DynamicExpr:
    """Sentinel representing an unevaluated dynamic JS/TS expression."""

    def __init__(self, snippet: str, reason: str = "dynamic JS/TS expression") -> None:
        self.snippet = _redact_snippet(snippet.strip()[:120])
        self.reason = reason

    def __repr__(self) -> str:
        return f"_DynamicExpr({self.snippet!r})"


# ------------------------------------------------------------------ safety helpers

def _escape_text(value: Any) -> str:
    text = str(value)
    if _coverwhy is not None and hasattr(_coverwhy, "_printable"):
        text = _coverwhy._printable(text)
    else:
        text = _ANSI_RE.sub("", text)
        text = _CTRL_RE.sub(lambda m: f"\\x{ord(m.group(0)):02x}", text)
        text = text.replace("##[", "#\\u0023[")
    return text


def _safe_json_dumps(obj: Any) -> str:
    return json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=True).replace("##[", "#\\u0023[")


def _redact_snippet(text: str) -> str:
    """Best-effort redaction of literal tokens/secrets in JS/YAML snippets."""
    return re.sub(
        r"(?i)(token|secret|password|api_?key|authorization)\s*[:=]\s*(['\"])[^'\"]*\2",
        r"\1: <redacted>",
        text,
    )


def _is_secret_key(key: str) -> bool:
    return bool(_SECRET_KEY_RE.search(key))


def _find_env_vars(text: str) -> List[str]:
    """Return sorted unique env var names referenced in text (never reads os.environ)."""
    found: Set[str] = set()
    for match in _ENV_VAR_RE.finditer(text):
        for group in match.groups():
            if group:
                found.add(group)
    return sorted(found)


def _normalize_rel_path(raw: str, base_rel_dir: str = ".") -> Tuple[str, Optional[str]]:
    """Lexically normalize a path relative to base_rel_dir. Returns (posix_path, issue)."""
    cleaned = raw.replace("\\", "/").strip()
    if not cleaned:
        return cleaned, "empty path"
    if _find_env_vars(cleaned):
        return cleaned, "contains unresolved environment variable"
    if cleaned.startswith("/") or re.match(r"^[A-Za-z]:/", cleaned):
        return cleaned, "absolute path is not portable across runners"
    joined = cleaned if base_rel_dir in ("", ".") else f"{base_rel_dir.rstrip('/')}/{cleaned}"
    parts: List[str] = []
    for part in PurePosixPath(joined).parts:
        if part in ("", "."):
            continue
        if part == "..":
            if not parts:
                return cleaned, "relative path escapes repository root"
            parts.pop()
            continue
        parts.append(part)
    if not parts:
        return ".", None
    return "/".join(parts), None


def _slugify(value: str, fallback: str = "item") -> str:
    slug = re.sub(r"[^A-Za-z0-9_.\-]+", "-", value.strip()).strip("-.")
    if not slug:
        slug = fallback
    if len(slug) > 45:
        slug = slug[:45].rstrip("-.")
    if not _NAME_RE.fullmatch(slug):
        return fallback
    return slug


def _format_pct(value: Any) -> Optional[str]:
    """Convert a numeric literal into a normalized CoverWhy decimal string (0..100)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value):
        return None
    frac = Fraction(str(value))
    if frac < 0 or frac > 100:
        return None
    if frac == int(frac):
        return str(int(frac))
    text = f"{value:f}".rstrip("0").rstrip(".")
    return text


def _read_bounded_text(path: Path, root: Optional[Path] = None) -> str:
    """Safely read a regular UTF-8 file with symlink-escape and size checks."""
    try:
        linfo = os.lstat(path)
    except OSError as error:
        raise AdapterUsageError(f"cannot access {path}: {error}") from error
    if stat.S_ISLNK(linfo.st_mode):
        resolved = path.resolve()
        if root is not None:
            root_resolved = root.resolve()
            try:
                resolved.relative_to(root_resolved)
            except ValueError as error:
                raise AdapterUsageError(f"refusing symlink escaping root: {path}") from error
        try:
            rinfo = os.stat(resolved)
        except OSError as error:
            raise AdapterUsageError(f"unreadable symlink target for {path}: {error}") from error
        if not stat.S_ISREG(rinfo.st_mode):
            raise AdapterUsageError(f"not a regular file: {path}")
        if rinfo.st_size > MAX_CONFIG_BYTES:
            raise AdapterUsageError(f"file exceeds {MAX_CONFIG_BYTES} bytes: {path}")
        target = resolved
    else:
        if not stat.S_ISREG(linfo.st_mode):
            raise AdapterUsageError(f"not a regular file: {path}")
        if linfo.st_size > MAX_CONFIG_BYTES:
            raise AdapterUsageError(f"file exceeds {MAX_CONFIG_BYTES} bytes: {path}")
        target = path
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(target), flags)
    except OSError as error:
        raise AdapterUsageError(f"cannot open {path}: {error}") from error
    try:
        with os.fdopen(fd, "rb") as handle:
            data = handle.read(MAX_CONFIG_BYTES + 1)
    except OSError as error:
        raise AdapterUsageError(f"cannot read {path}: {error}") from error
    if len(data) > MAX_CONFIG_BYTES:
        raise AdapterUsageError(f"file exceeds {MAX_CONFIG_BYTES} bytes: {path}")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ConfigParseError(f"invalid UTF-8 encoding: {error}") from error


def _decode_json_strict(text: str) -> Any:
    """Decode JSON rejecting duplicate keys and NaN/Infinity constants."""
    if _coverwhy is not None and hasattr(_coverwhy, "_decode_json"):
        try:
            return _coverwhy._decode_json(text)
        except (ValueError, RecursionError) as error:
            raise ConfigParseError(f"malformed JSON: {error}") from error

    def _no_dups(pairs: List[Tuple[str, Any]]) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        for key, value in pairs:
            if key in out:
                raise ConfigParseError(f"duplicate JSON key {key!r}")
            out[key] = value
        return out

    def _no_const(token: str) -> Any:
        raise ConfigParseError(f"non-standard JSON constant {token!r}")

    try:
        return json.loads(text, object_pairs_hook=_no_dups, parse_constant=_no_const)
    except (ValueError, RecursionError) as error:
        raise ConfigParseError(f"malformed JSON: {error}") from error


def _rel_display(path: Path, root: Optional[Path]) -> str:
    if root is not None:
        try:
            return path.resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            pass
    return path.name


# ------------------------------------------------------------ strict YAML parser (GitLab CI)

_YAML_BOOLS = {
    "true": True,
    "yes": True,
    "on": True,
    "false": False,
    "no": False,
    "off": False,
}
_YAML_ESCAPES = {
    "\\": "\\",
    '"': '"',
    "/": "/",
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "0": "\0",
}
_ANCHOR_NAME_RE = re.compile(r"^[A-Za-z0-9_\-]+$", re.ASCII)
_YAML_INT_RE = re.compile(r"^-?(?:0|[1-9][0-9]*)$", re.ASCII)
_YAML_FLOAT_RE = re.compile(r"^-?(?:0|[1-9][0-9]*)\.[0-9]+(?:[eE][+-]?[0-9]+)?$", re.ASCII)


def _count_nodes(obj: Any, budget: int = MAX_ALIAS_NODES) -> int:
    count = 1
    if isinstance(obj, dict):
        for k, v in obj.items():
            count += _count_nodes(k, budget - count)
            count += _count_nodes(v, budget - count)
            if count > budget:
                raise ConfigParseError("YAML alias expansion node limit exceeded")
    elif isinstance(obj, list):
        for item in obj:
            count += _count_nodes(item, budget - count)
            if count > budget:
                raise ConfigParseError("YAML alias expansion node limit exceeded")
    return count


class _GitLabYAMLParser:
    """Strict, bounded YAML subset parser supporting quoting, block scalars, anchors & aliases."""

    def __init__(self, text: str) -> None:
        self.raw_lines = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").split("\n")
        self.anchors: Dict[str, Any] = {}
        self.active_anchors: Set[str] = set()
        self.alias_expansions = 0
        self.alias_nodes = 0
        self.expanded_aliases: List[str] = []
        self.anchor_warnings: List[str] = []

    def _err(self, lineno: int, msg: str) -> ConfigParseError:
        return ConfigParseError(f"line {lineno}: {msg}")

    def _parse_quoted(self, text: str, start: int, lineno: int) -> Tuple[str, int]:
        quote = text[start]
        i = start + 1
        out: List[str] = []
        while i < len(text):
            ch = text[i]
            if ch == quote:
                if quote == "'" and text[i + 1:i + 2] == "'":
                    out.append("'")
                    i += 2
                    continue
                return "".join(out), i + 1
            if ch == "\\" and quote == '"':
                if i + 1 >= len(text):
                    raise self._err(lineno, "unterminated escape in double-quoted string")
                code = text[i + 1]
                if code == "u" and re.fullmatch(r"[0-9a-fA-F]{4}", text[i + 2:i + 6]):
                    out.append(chr(int(text[i + 2:i + 6], 16)))
                    i += 6
                    continue
                if code not in _YAML_ESCAPES:
                    raise self._err(lineno, f"unsupported escape '\\{code}' in double-quoted string")
                out.append(_YAML_ESCAPES[code])
                i += 2
                continue
            out.append(ch)
            i += 1
        raise self._err(lineno, "unterminated or multiline quoted string")

    def _strip_comment(self, text: str, lineno: int) -> str:
        i = 0
        fresh = True
        flow = 0
        while i < len(text):
            ch = text[i]
            if ch == "#" and (i == 0 or text[i - 1] == " "):
                return text[:i].rstrip()
            if fresh and ch in "\"'":
                _, i = self._parse_quoted(text, i, lineno)
                fresh = False
                continue
            if ch in "[{" and fresh:
                flow += 1
            elif ch in "]}" and flow:
                flow -= 1
                fresh = False
            elif ch == "," and flow:
                fresh = True
            elif ch != " ":
                fresh = (
                    text[i + 1:i + 2] == " "
                    and (ch == ":" or (ch == "-" and not text[:i].strip(" -")))
                )
            i += 1
        return text.rstrip()

    def _extract_anchor(self, text: str, lineno: int) -> Tuple[Optional[str], str]:
        if not text.startswith("&"):
            return None, text
        parts = text[1:].split(None, 1)
        if not parts or not _ANCHOR_NAME_RE.fullmatch(parts[0]):
            raise self._err(lineno, "invalid YAML anchor name")
        rest = parts[1].strip() if len(parts) > 1 else ""
        return parts[0], rest

    def _resolve_alias(self, name: str, lineno: int) -> Any:
        if name in self.active_anchors:
            raise self._err(lineno, f"recursive YAML alias '*{name}' is not supported")
        if name not in self.anchors:
            raise self._err(lineno, f"undefined YAML alias '*{name}'")
        self.alias_expansions += 1
        if self.alias_expansions > MAX_ALIAS_EXPANSIONS:
            raise self._err(lineno, f"YAML alias expansion limit ({MAX_ALIAS_EXPANSIONS}) exceeded")
        target = self.anchors[name]
        nodes = _count_nodes(target, MAX_ALIAS_NODES - self.alias_nodes)
        self.alias_nodes += nodes
        if self.alias_nodes > MAX_ALIAS_NODES:
            raise self._err(lineno, f"YAML alias expansion node limit ({MAX_ALIAS_NODES}) exceeded")
        if name not in self.expanded_aliases:
            self.expanded_aliases.append(name)
        return copy.deepcopy(target)

    def _parse_plain(self, text: str, lineno: int, flow: bool = False) -> Any:
        if text == "":
            return None
        if text[0] == "*":
            name = text[1:]
            if not _ANCHOR_NAME_RE.fullmatch(name):
                raise self._err(lineno, f"invalid YAML alias syntax {text!r}")
            return self._resolve_alias(name, lineno)
        if text[0] == "&":
            raise self._err(lineno, "inline anchor inside flow collection is not supported")
        if text[0] == "!":
            raise self._err(lineno, f"YAML tag {text.split()[0]!r} is not supported")
        if text[0] in "%@`":
            raise self._err(lineno, "unsupported YAML syntax")
        if text in ("-", "?", ":") or text.startswith(("- ", "? ", ": ")):
            raise self._err(lineno, "unsupported YAML syntax (complex keys are not accepted)")
        if ": " in text or text.endswith(":"):
            raise self._err(lineno, "ambiguous ':' in unquoted YAML value; quote it")
        if flow and any(c in text for c in "[]{}:?"):
            raise self._err(lineno, "ambiguous bracket or ':' in unquoted flow value")
        if text in ("~", "null", "Null", "NULL"):
            return None
        lowered = text.lower()
        if lowered in _YAML_BOOLS and text in (lowered, lowered.title(), lowered.upper()):
            return _YAML_BOOLS[lowered]
        if _YAML_INT_RE.fullmatch(text):
            return int(text)
        if _YAML_FLOAT_RE.fullmatch(text):
            return float(text)
        return text

    def _parse_flow_list(self, text: str, start: int, lineno: int, depth: int) -> Tuple[List[Any], int]:
        if depth > MAX_DEPTH:
            raise self._err(lineno, "nesting is too deep")
        i = start + 1
        out: List[Any] = []
        while i < len(text):
            while i < len(text) and text[i] == " ":
                i += 1
            if i >= len(text):
                raise self._err(lineno, "unterminated flow sequence '['")
            if text[i] == "]":
                return out, i + 1
            val, i = self._parse_flow_value(text, i, lineno, depth + 1)
            out.append(val)
            while i < len(text) and text[i] == " ":
                i += 1
            if i >= len(text):
                raise self._err(lineno, "unterminated flow sequence '['")
            if text[i] == ",":
                i += 1
                continue
            if text[i] == "]":
                return out, i + 1
            raise self._err(lineno, "expected ',' or ']' in flow sequence")
        raise self._err(lineno, "unterminated flow sequence '['")

    def _parse_flow_map(self, text: str, start: int, lineno: int, depth: int) -> Tuple[Dict[str, Any], int]:
        if depth > MAX_DEPTH:
            raise self._err(lineno, "nesting is too deep")
        i = start + 1
        out: Dict[str, Any] = {}
        while i < len(text):
            while i < len(text) and text[i] == " ":
                i += 1
            if i >= len(text):
                raise self._err(lineno, "unterminated flow mapping '{'")
            if text[i] == "}":
                return out, i + 1
            if text[i] in "\"'":
                key, i = self._parse_quoted(text, i, lineno)
            else:
                end = i
                while end < len(text) and text[end] not in ":,}":
                    end += 1
                raw_key = text[i:end].strip()
                if not raw_key:
                    raise self._err(lineno, "missing key in flow mapping")
                if raw_key[0] in "!*&?":
                    raise self._err(lineno, "unsupported key syntax in flow mapping")
                key = raw_key
                i = end
            while i < len(text) and text[i] == " ":
                i += 1
            if i >= len(text) or text[i] != ":":
                raise self._err(lineno, "expected ':' in flow mapping")
            i += 1
            while i < len(text) and text[i] == " ":
                i += 1
            if key in out:
                raise self._err(lineno, f"duplicate key {key!r} in flow mapping")
            if key == "<<":
                raise self._err(lineno, "merge keys inside flow mappings are not supported")
            val, i = self._parse_flow_value(text, i, lineno, depth + 1)
            out[key] = val
            while i < len(text) and text[i] == " ":
                i += 1
            if i >= len(text):
                raise self._err(lineno, "unterminated flow mapping '{'")
            if text[i] == ",":
                i += 1
                continue
            if text[i] == "}":
                return out, i + 1
            raise self._err(lineno, "expected ',' or '}' in flow mapping")
        raise self._err(lineno, "unterminated flow mapping '{'")

    def _parse_flow_value(self, text: str, start: int, lineno: int, depth: int) -> Tuple[Any, int]:
        if start >= len(text):
            raise self._err(lineno, "missing value in flow collection")
        ch = text[start]
        if ch in "\"'":
            return self._parse_quoted(text, start, lineno)
        if ch == "[":
            return self._parse_flow_list(text, start, lineno, depth)
        if ch == "{":
            return self._parse_flow_map(text, start, lineno, depth)
        end = start
        while end < len(text) and text[end] not in ",]}":
            end += 1
        piece = text[start:end].strip()
        if not piece:
            raise self._err(lineno, "empty item in flow collection")
        return self._parse_plain(piece, lineno, flow=True), end

    def _parse_scalar(self, text: str, lineno: int, depth: int) -> Any:
        value: Any
        if text[0] in "\"'":
            value, end = self._parse_quoted(text, 0, lineno)
            if text[end:].strip():
                raise self._err(lineno, "unexpected text after quoted string")
            return value
        if text[0] == "[":
            value, end = self._parse_flow_list(text, 0, lineno, depth)
            if text[end:].strip():
                raise self._err(lineno, "unexpected text after flow sequence")
            return value
        if text[0] == "{":
            value, end = self._parse_flow_map(text, 0, lineno, depth)
            if text[end:].strip():
                raise self._err(lineno, "unexpected text after flow mapping")
            return value
        return self._parse_plain(text, lineno)

    def _split_key(self, text: str, lineno: int) -> Optional[Tuple[str, str]]:
        if text[0] in "\"'":
            key, end = self._parse_quoted(text, 0, lineno)
            rest = text[end:].lstrip()
            if rest == ":" or rest.startswith(": "):
                return key, rest[1:].strip()
            return None
        if text[0] in "[{":
            return None
        if text.startswith("? "):
            raise self._err(lineno, "complex YAML keys ('?') are not supported")
        if text.startswith("!"):
            raise self._err(lineno, f"YAML tag {text.split()[0]!r} is not supported")
        if text.startswith("&"):
            return None
        found = re.search(r":(?= |$)", text)
        if not found:
            return None
        key = text[:found.start()].rstrip()
        if not key:
            raise self._err(lineno, "missing key before ':'")
        if key == "<<":
            return "<<", text[found.end():].strip()
        if key[0] in "*&!":
            raise self._err(lineno, "anchors, aliases, and tags as mapping keys are not supported")
        if key.lower() in _YAML_BOOLS and key in (key.lower(), key.title(), key.upper()):
            raise self._err(lineno, f"unquoted boolean key {key!r} is ambiguous; quote it")
        return key, text[found.end():].strip()

    def _is_block_scalar_header(self, text: str) -> Optional[Tuple[str, str, Optional[int]]]:
        m = re.fullmatch(r"([|>])([+-]?)([1-9]?)|([|>])([1-9])([+-])", text)
        if not m:
            return None
        if m.group(1):
            return m.group(1), m.group(2), int(m.group(3)) if m.group(3) else None
        return m.group(4), m.group(6), int(m.group(5))

    def _collect_block_scalar(
        self, raw_idx: int, parent_indent: int, style: str, chomp: str, explicit_ind: Optional[int]
    ) -> Tuple[str, int]:
        collected: List[Tuple[int, str]] = []
        block_indent: Optional[int] = (parent_indent + explicit_ind) if explicit_ind is not None else None
        idx = raw_idx
        while idx < len(self.raw_lines):
            raw = self.raw_lines[idx]
            if "\t" in raw and (block_indent is None or len(raw) - len(raw.lstrip(" ")) <= block_indent):
                raise self._err(idx + 1, "tab characters in indentation are not supported")
            stripped = raw.lstrip(" ")
            if not stripped:
                collected.append((idx + 1, ""))
                idx += 1
                continue
            ind = len(raw) - len(stripped)
            if block_indent is None:
                if ind <= parent_indent:
                    break
                block_indent = ind
            if ind < block_indent:
                break
            collected.append((idx + 1, raw[block_indent:]))
            idx += 1

        # Trim trailing empty lines according to chomping indicator.
        trailing_empty = 0
        while collected and collected[-1][1] == "":
            collected.pop()
            trailing_empty += 1

        lines_text = [line for _, line in collected]
        if style == "|":
            body = "\n".join(lines_text)
        else:
            # Fold single newlines between non-empty lines into spaces.
            folded: List[str] = []
            for i, line in enumerate(lines_text):
                if i == 0:
                    folded.append(line)
                elif line == "" or lines_text[i - 1] == "":
                    folded.append("\n" + line)
                else:
                    folded.append(" " + line)
            body = "".join(folded)

        if not collected:
            result = "\n" * trailing_empty if chomp == "+" else ""
        elif chomp == "-":
            result = body
        elif chomp == "+":
            result = body + "\n" * (trailing_empty + 1)
        else:
            result = body + "\n"
        return result, idx

    def _tokenize(self) -> List[Tuple[int, int, str, int]]:
        """Return list of (lineno, indent, content, raw_line_index_after)."""
        entries: List[Tuple[int, int, str, int]] = []
        started = False
        idx = 0
        while idx < len(self.raw_lines):
            raw = self.raw_lines[idx]
            lineno = idx + 1
            if "\t" in raw:
                raise self._err(lineno, "tab characters are not supported")
            if any(ord(c) < 32 or ord(c) == 127 for c in raw):
                raise self._err(lineno, "unprintable control character in YAML")
            stripped_leading = raw.lstrip(" ")
            if not stripped_leading:
                idx += 1
                continue
            indent = len(raw) - len(stripped_leading)
            content = self._strip_comment(stripped_leading, lineno)
            if not content:
                idx += 1
                continue
            if indent == 0 and content == "---" and not started:
                started = True
                idx += 1
                continue
            if indent == 0 and (content in ("---", "...") or content.startswith(("--- ", "%"))):
                raise self._err(lineno, "multiple YAML documents and directives are not supported")
            started = True
            entries.append((lineno, indent, content, idx + 1))
            idx += 1
        return entries

    def _apply_merge(self, mapping: Dict[str, Any], value: Any, lineno: int) -> None:
        sources: List[Any] = value if isinstance(value, list) else [value]
        if not sources:
            raise self._err(lineno, "empty merge key '<<'")
        for src in sources:
            if not isinstance(src, dict):
                raise self._err(lineno, "merge key '<<' expects a mapping or sequence of mappings")
            for k, v in src.items():
                if k not in mapping:
                    mapping[k] = copy.deepcopy(v)
        self.anchor_warnings.append(f"line {lineno}: expanded YAML merge key '<<'")

    def _parse_block(
        self, entries: List[Tuple[int, int, str, int]], pos: int, indent: int, depth: int
    ) -> Tuple[Any, int]:
        if depth > MAX_DEPTH:
            raise self._err(entries[pos][0], "nesting is too deep")
        lineno, _, text, next_raw = entries[pos]

        # Sequence
        if text == "-" or text.startswith("- "):
            items: List[Any] = []
            while pos < len(entries) and entries[pos][1] == indent and (
                entries[pos][2] == "-" or entries[pos][2].startswith("- ")
            ):
                lineno, _, text, next_raw = entries[pos]
                rest = text[1:].strip()
                pos += 1
                anchor_name, rest = self._extract_anchor(rest, lineno)
                header = self._is_block_scalar_header(rest) if rest else None
                if header is not None:
                    style, chomp, ind = header
                    value, resume_raw = self._collect_block_scalar(next_raw, indent, style, chomp, ind)
                    while pos < len(entries) and entries[pos][3] <= resume_raw:
                        pos += 1
                elif not rest:
                    if pos < len(entries) and entries[pos][1] > indent:
                        if anchor_name:
                            self.active_anchors.add(anchor_name)
                        try:
                            value, pos = self._parse_block(entries, pos, entries[pos][1], depth + 1)
                        finally:
                            if anchor_name:
                                self.active_anchors.discard(anchor_name)
                    else:
                        value = None
                elif rest == "-" or rest.startswith("- "):
                    raise self._err(lineno, "nested inline sequences are not supported")
                elif self._split_key(rest, lineno) is not None:
                    col = indent + len(text) - len(rest)
                    entries[pos - 1] = (lineno, col, rest, next_raw)
                    if anchor_name:
                        self.active_anchors.add(anchor_name)
                    try:
                        value, pos = self._parse_block(entries, pos - 1, col, depth + 1)
                    finally:
                        if anchor_name:
                            self.active_anchors.discard(anchor_name)
                else:
                    value = self._parse_scalar(rest, lineno, depth + 1)
                if anchor_name:
                    self.anchors[anchor_name] = value
                if pos < len(entries) and entries[pos][1] > indent:
                    raise self._err(entries[pos][0], "unexpected indentation")
                items.append(value)
            return items, pos

        # Check standalone anchor/scalar at block level
        if self._split_key(text, lineno) is None:
            anchor_name, rest = self._extract_anchor(text, lineno)
            header = self._is_block_scalar_header(rest) if rest else None
            if header is not None:
                style, chomp, ind = header
                value, resume_raw = self._collect_block_scalar(next_raw, indent, style, chomp, ind)
                pos += 1
                while pos < len(entries) and entries[pos][3] <= resume_raw:
                    pos += 1
            elif not rest and anchor_name:
                pos += 1
                if pos < len(entries) and entries[pos][1] > indent:
                    self.active_anchors.add(anchor_name)
                    try:
                        value, pos = self._parse_block(entries, pos, entries[pos][1], depth + 1)
                    finally:
                        self.active_anchors.discard(anchor_name)
                else:
                    value = None
            else:
                value = self._parse_scalar(rest, lineno, depth + 1)
                pos += 1
            if anchor_name:
                self.anchors[anchor_name] = value
            return value, pos

        # Mapping
        mapping: Dict[str, Any] = {}
        explicit_keys: Set[str] = set()
        while pos < len(entries) and entries[pos][1] == indent and not (
            entries[pos][2] == "-" or entries[pos][2].startswith("- ")
        ):
            lineno, _, text, next_raw = entries[pos]
            entry = self._split_key(text, lineno)
            if entry is None:
                raise self._err(lineno, "expected 'key: value'")
            key, rest = entry
            if key != "<<" and key in explicit_keys:
                raise self._err(lineno, f"duplicate key {key!r}")
            pos += 1
            anchor_name, rest = self._extract_anchor(rest, lineno)
            header = self._is_block_scalar_header(rest) if rest else None
            if header is not None:
                style, chomp, ind = header
                value, resume_raw = self._collect_block_scalar(next_raw, indent, style, chomp, ind)
                while pos < len(entries) and entries[pos][3] <= resume_raw:
                    pos += 1
            elif rest:
                value = self._parse_scalar(rest, lineno, depth + 1)
                if pos < len(entries) and entries[pos][1] > indent:
                    raise self._err(entries[pos][0], "unexpected indentation")
            elif pos < len(entries) and (
                entries[pos][1] > indent
                or (entries[pos][1] == indent and (entries[pos][2] == "-" or entries[pos][2].startswith("- ")))
            ):
                if anchor_name:
                    self.active_anchors.add(anchor_name)
                try:
                    value, pos = self._parse_block(entries, pos, entries[pos][1], depth + 1)
                finally:
                    if anchor_name:
                        self.active_anchors.discard(anchor_name)
            else:
                value = None

            if anchor_name:
                self.anchors[anchor_name] = value
            if key == "<<":
                self._apply_merge(mapping, value, lineno)
            else:
                mapping[key] = value
                explicit_keys.add(key)
        return mapping, pos

    def parse(self) -> Tuple[Any, Dict[str, Any]]:
        entries = self._tokenize()
        if not entries:
            return {}, {"expanded_aliases": [], "warnings": []}
        value, pos = self._parse_block(entries, 0, entries[0][1], 0)
        if pos < len(entries):
            raise self._err(entries[pos][0], "inconsistent indentation or unsupported YAML syntax")
        return value, {
            "expanded_aliases": list(self.expanded_aliases),
            "warnings": list(self.anchor_warnings),
        }


def parse_gitlab_yaml(text: str) -> Tuple[Any, Dict[str, Any]]:
    return _GitLabYAMLParser(text).parse()


# ------------------------------------------------------------ strict TOML parser (Py 3.9+)

def _parse_toml_string(text: str, start: int, lineno: int) -> Tuple[str, int]:
    if text[start:start + 3] in ('"""', "'''"):
        delim = text[start:start + 3]
        i = start + 3
        if text[i:i + 1] == "\n":
            i += 1
        out: List[str] = []
        while i < len(text):
            if text[i:i + 3] == delim:
                return "".join(out), i + 3
            ch = text[i]
            if delim == '"""' and ch == "\\":
                if i + 1 >= len(text):
                    raise ConfigParseError(f"line {lineno}: unterminated TOML escape")
                nxt = text[i + 1]
                if nxt == "\n":
                    i += 2
                    while i < len(text) and text[i] in " \t\n":
                        i += 1
                    continue
                esc = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", '"': '"', "b": "\b", "f": "\f"}
                if nxt == "u" and re.fullmatch(r"[0-9a-fA-F]{4}", text[i + 2:i + 6]):
                    out.append(chr(int(text[i + 2:i + 6], 16)))
                    i += 6
                    continue
                if nxt not in esc:
                    raise ConfigParseError(f"line {lineno}: unsupported TOML escape '\\{nxt}'")
                out.append(esc[nxt])
                i += 2
                continue
            out.append(ch)
            i += 1
        raise ConfigParseError(f"line {lineno}: unterminated multiline TOML string")

    quote = text[start]
    i = start + 1
    out = []
    while i < len(text):
        ch = text[i]
        if ch == "\n":
            raise ConfigParseError(f"line {lineno}: unterminated TOML string")
        if ch == quote:
            return "".join(out), i + 1
        if quote == '"' and ch == "\\":
            if i + 1 >= len(text):
                raise ConfigParseError(f"line {lineno}: unterminated TOML escape")
            nxt = text[i + 1]
            esc = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", '"': '"', "b": "\b", "f": "\f"}
            if nxt == "u" and re.fullmatch(r"[0-9a-fA-F]{4}", text[i + 2:i + 6]):
                out.append(chr(int(text[i + 2:i + 6], 16)))
                i += 6
                continue
            if nxt not in esc:
                raise ConfigParseError(f"line {lineno}: unsupported TOML escape '\\{nxt}'")
            out.append(esc[nxt])
            i += 2
            continue
        out.append(ch)
        i += 1
    raise ConfigParseError(f"line {lineno}: unterminated TOML string")


def _parse_toml_fallback(text: str) -> Dict[str, Any]:
    """Strict Python 3.9/3.10 fallback TOML subset parser."""
    src = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    root: Dict[str, Any] = {}
    defined_tables: Set[Tuple[str, ...]] = set()
    current_table: Dict[str, Any] = root
    pos = 0
    lineno = 1

    def skip_ws_comments(i: int, allow_nl: bool = False) -> Tuple[int, int]:
        ln = lineno
        while i < len(src):
            ch = src[i]
            if ch in " \t":
                i += 1
            elif ch == "#":
                while i < len(src) and src[i] != "\n":
                    i += 1
            elif allow_nl and ch == "\n":
                i += 1
                ln += 1
            else:
                break
        return i, ln

    def parse_key_path(i: int, ln: int) -> Tuple[List[str], int]:
        keys: List[str] = []
        while True:
            while i < len(src) and src[i] in " \t":
                i += 1
            if i >= len(src):
                raise ConfigParseError(f"line {ln}: unexpected end of TOML key")
            if src[i] in "\"'":
                key, i = _parse_toml_string(src, i, ln)
            else:
                m = re.match(r"[A-Za-z0-9_\-]+", src[i:])
                if not m:
                    raise ConfigParseError(f"line {ln}: invalid TOML bare key")
                key = m.group(0)
                i += len(key)
            keys.append(key)
            while i < len(src) and src[i] in " \t":
                i += 1
            if i < len(src) and src[i] == ".":
                i += 1
                continue
            break
        return keys, i

    def parse_value(i: int, ln: int, depth: int) -> Tuple[Any, int, int]:
        if depth > MAX_DEPTH:
            raise ConfigParseError(f"line {ln}: TOML nesting is too deep")
        while i < len(src) and src[i] in " \t":
            i += 1
        if i >= len(src):
            raise ConfigParseError(f"line {ln}: missing TOML value")
        ch = src[i]
        if ch in "\"'":
            val, end = _parse_toml_string(src, i, ln)
            return val, end, ln + src[i:end].count("\n")
        if ch == "[":
            i += 1
            arr: List[Any] = []
            while True:
                while i < len(src):
                    if src[i] in " \t":
                        i += 1
                    elif src[i] == "\n":
                        i += 1
                        ln += 1
                    elif src[i] == "#":
                        while i < len(src) and src[i] != "\n":
                            i += 1
                    else:
                        break
                if i >= len(src):
                    raise ConfigParseError(f"line {ln}: unterminated TOML array")
                if src[i] == "]":
                    return arr, i + 1, ln
                item, i, ln = parse_value(i, ln, depth + 1)
                arr.append(item)
                while i < len(src):
                    if src[i] in " \t":
                        i += 1
                    elif src[i] == "\n":
                        i += 1
                        ln += 1
                    elif src[i] == "#":
                        while i < len(src) and src[i] != "\n":
                            i += 1
                    else:
                        break
                if i < len(src) and src[i] == ",":
                    i += 1
                    continue
                if i < len(src) and src[i] == "]":
                    return arr, i + 1, ln
                raise ConfigParseError(f"line {ln}: expected ',' or ']' in TOML array")
        if ch == "{":
            i += 1
            tbl: Dict[str, Any] = {}
            while True:
                while i < len(src) and src[i] in " \t":
                    i += 1
                if i >= len(src):
                    raise ConfigParseError(f"line {ln}: unterminated TOML inline table")
                if src[i] == "}":
                    return tbl, i + 1, ln
                kpath, i = parse_key_path(i, ln)
                while i < len(src) and src[i] in " \t":
                    i += 1
                if i >= len(src) or src[i] != "=":
                    raise ConfigParseError(f"line {ln}: expected '=' in TOML inline table")
                val, i, ln = parse_value(i + 1, ln, depth + 1)
                dest = tbl
                for part in kpath[:-1]:
                    existing = dest.get(part)
                    if existing is None:
                        existing = {}
                        dest[part] = existing
                    elif not isinstance(existing, dict):
                        raise ConfigParseError(f"line {ln}: TOML key conflict on {part!r}")
                    dest = existing
                if kpath[-1] in dest:
                    raise ConfigParseError(f"line {ln}: duplicate TOML key {kpath[-1]!r}")
                dest[kpath[-1]] = val
                while i < len(src) and src[i] in " \t":
                    i += 1
                if i < len(src) and src[i] == ",":
                    i += 1
                    continue
                if i < len(src) and src[i] == "}":
                    return tbl, i + 1, ln
                raise ConfigParseError(f"line {ln}: expected ',' or '}}' in TOML inline table")

        m = re.match(r"[^\s,#\]\}]+", src[i:])
        if not m:
            raise ConfigParseError(f"line {ln}: invalid TOML value")
        tok = m.group(0)
        end = i + len(tok)
        if tok == "true":
            return True, end, ln
        if tok == "false":
            return False, end, ln
        num = tok.replace("_", "")
        if re.fullmatch(r"[+-]?(?:0|[1-9][0-9]*)", num):
            return int(num), end, ln
        if re.fullmatch(r"[+-]?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", num):
            return float(num), end, ln
        raise ConfigParseError(f"line {ln}: unsupported or malformed TOML literal {tok!r}")

    while pos < len(src):
        pos, lineno = skip_ws_comments(pos, allow_nl=True)
        if pos >= len(src):
            break
        if src[pos] == "[":
            is_array_table = src[pos:pos + 2] == "[["
            pos += 2 if is_array_table else 1
            kpath, pos = parse_key_path(pos, lineno)
            close = "]]" if is_array_table else "]"
            if not src[pos:].startswith(close):
                raise ConfigParseError(f"line {lineno}: expected {close!r} in TOML header")
            pos += len(close)
            pos, lineno = skip_ws_comments(pos, allow_nl=False)
            if pos < len(src) and src[pos] != "\n":
                raise ConfigParseError(f"line {lineno}: unexpected text after TOML table header")
            dest = root
            for part in kpath[:-1]:
                node = dest.get(part)
                if node is None:
                    node = {}
                    dest[part] = node
                elif isinstance(node, list) and node and isinstance(node[-1], dict):
                    node = node[-1]
                elif not isinstance(node, dict):
                    raise ConfigParseError(f"line {lineno}: TOML table conflict at {part!r}")
                dest = node
            leaf = kpath[-1]
            full_path = tuple(kpath)
            if is_array_table:
                lst = dest.setdefault(leaf, [])
                if not isinstance(lst, list):
                    raise ConfigParseError(f"line {lineno}: TOML array-of-tables conflict at {leaf!r}")
                new_tbl: Dict[str, Any] = {}
                lst.append(new_tbl)
                current_table = new_tbl
            else:
                if full_path in defined_tables:
                    raise ConfigParseError(f"line {lineno}: duplicate TOML table [{'.'.join(kpath)}]")
                defined_tables.add(full_path)
                existing = dest.get(leaf)
                if existing is None:
                    existing = {}
                    dest[leaf] = existing
                elif not isinstance(existing, dict):
                    raise ConfigParseError(f"line {lineno}: TOML table conflict at {leaf!r}")
                current_table = existing
            continue

        kpath, pos = parse_key_path(pos, lineno)
        while pos < len(src) and src[pos] in " \t":
            pos += 1
        if pos >= len(src) or src[pos] != "=":
            raise ConfigParseError(f"line {lineno}: expected '=' after TOML key")
        value, pos, lineno = parse_value(pos + 1, lineno, 0)
        dest = current_table
        for part in kpath[:-1]:
            existing = dest.get(part)
            if existing is None:
                existing = {}
                dest[part] = existing
            elif not isinstance(existing, dict):
                raise ConfigParseError(f"line {lineno}: TOML key conflict on {part!r}")
            dest = existing
        if kpath[-1] in dest:
            raise ConfigParseError(f"line {lineno}: duplicate TOML key {'.'.join(kpath)!r}")
        dest[kpath[-1]] = value
        pos, lineno = skip_ws_comments(pos, allow_nl=False)
        if pos < len(src) and src[pos] != "\n":
            raise ConfigParseError(f"line {lineno}: unexpected trailing text in TOML")
    return root


def parse_toml(text: str) -> Dict[str, Any]:
    if _tomllib is not None:
        try:
            data = _tomllib.loads(text)
        except Exception as error:
            raise ConfigParseError(f"malformed TOML: {error}") from error
        if not isinstance(data, dict):
            raise ConfigParseError("TOML root must be a table")
        return data
    return _parse_toml_fallback(text)


# ------------------------------------------- conservative static JS/TS parser

def _strip_js_comments(text: str) -> str:
    """Remove // and /* */ comments while keeping string/template literals intact."""
    out: List[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in "\"'`":
            quote = ch
            out.append(ch)
            i += 1
            while i < n:
                c = text[i]
                out.append(c)
                if c == "\\" and i + 1 < n:
                    out.append(text[i + 1])
                    i += 2
                    continue
                i += 1
                if c == quote:
                    break
            continue
        if ch == "/" and text[i + 1:i + 2] == "/":
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch == "/" and text[i + 1:i + 2] == "*":
            end = text.find("*/", i + 2)
            if end < 0:
                raise ConfigParseError("unterminated JS/TS block comment")
            # Preserve newlines for accurate reporting
            out.append("\n" * text[i:end + 2].count("\n"))
            i = end + 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _find_matching_brace(text: str, open_pos: int, open_ch: str = "{", close_ch: str = "}") -> int:
    depth = 0
    i = open_pos
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in "\"'`":
            quote = ch
            i += 1
            while i < n:
                if text[i] == "\\":
                    i += 2
                    continue
                if text[i] == quote:
                    i += 1
                    break
                i += 1
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    raise ConfigParseError(f"unterminated '{open_ch}' in JS/TS config")


def _parse_js_string(text: str, start: int) -> Tuple[Any, int]:
    quote = text[start]
    i = start + 1
    out: List[str] = []
    has_interp = False
    while i < len(text):
        ch = text[i]
        if quote == "`" and ch == "$" and text[i + 1:i + 2] == "{":
            has_interp = True
        if ch == "\\":
            if i + 1 >= len(text):
                raise ConfigParseError("unterminated JS string escape")
            nxt = text[i + 1]
            esc = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", "'": "'", '"': '"', "`": "`"}
            if nxt == "u" and re.fullmatch(r"[0-9a-fA-F]{4}", text[i + 2:i + 6]):
                out.append(chr(int(text[i + 2:i + 6], 16)))
                i += 6
                continue
            out.append(esc.get(nxt, nxt))
            i += 2
            continue
        if ch == quote:
            if has_interp:
                return _DynamicExpr(text[start:i + 1], "template literal interpolation"), i + 1
            return "".join(out), i + 1
        out.append(ch)
        i += 1
    raise ConfigParseError("unterminated JS/TS string literal")


def _skip_js_ws(text: str, i: int) -> int:
    while i < len(text) and text[i] in " \t\r\n":
        i += 1
    return i


def _parse_js_object(text: str, start: int, depth: int = 0) -> Tuple[Dict[str, Any], int]:
    if depth > MAX_DEPTH:
        raise ConfigParseError("JS/TS object nesting is too deep")
    i = start + 1
    result: Dict[str, Any] = {}
    dynamic_counter = 0
    while True:
        i = _skip_js_ws(text, i)
        if i >= len(text):
            raise ConfigParseError("unterminated JS/TS object literal")
        if text[i] == "}":
            return result, i + 1
        if text[i:i + 3] == "...":
            expr_end = _scan_js_expr_end(text, i, (",", "}"))
            dynamic_counter += 1
            result[f"__dynamic_spread_{dynamic_counter}__"] = _DynamicExpr(
                text[i:expr_end], "object spread expression"
            )
            i = expr_end
            if i < len(text) and text[i] == ",":
                i += 1
            continue
        if text[i] == "[":
            close_b = _find_matching_brace(text, i, "[", "]")
            raw_key = text[i:close_b + 1]
            i = _skip_js_ws(text, close_b + 1)
            if i < len(text) and text[i] == ":":
                _, i = _parse_js_value(text, i + 1, depth + 1)
            dynamic_counter += 1
            key_reason = (
                "computed property key with template literal interpolation"
                if ("`" in raw_key and "${" in raw_key)
                else "computed property key"
            )
            result[f"__dynamic_key_{dynamic_counter}__"] = _DynamicExpr(
                f"{raw_key}: ...", key_reason
            )
            i = _skip_js_ws(text, i)
            if i < len(text) and text[i] == ",":
                i += 1
            continue
        if text[i] in "\"'`":
            key_val, i = _parse_js_string(text, i)
            if isinstance(key_val, _DynamicExpr):
                key = f"__dynamic_key_{dynamic_counter}__"
                dynamic_counter += 1
            else:
                key = str(key_val)
        else:
            m = re.match(r"(?:[A-Za-z_$][A-Za-z0-9_$]*|[0-9]+)", text[i:])
            if not m:
                raise ConfigParseError(f"unexpected token in JS/TS object near {text[i:i + 20]!r}")
            key = m.group(0)
            i += len(key)
        i = _skip_js_ws(text, i)
        if i < len(text) and text[i] in (",", "}"):
            # ES shorthand property `{ foo }` -> dynamic reference
            result[key] = _DynamicExpr(key, "shorthand identifier reference")
            if text[i] == ",":
                i += 1
            continue
        if i < len(text) and text[i] == "(":
            # Object method syntax `foo() { ... }`
            close_p = _find_matching_brace(text, i, "(", ")")
            j = _skip_js_ws(text, close_p + 1)
            if j < len(text) and text[j] == "{":
                close_body = _find_matching_brace(text, j, "{", "}")
                result[key] = _DynamicExpr(text[i:min(close_body + 1, i + 60)], "object method")
                i = _skip_js_ws(text, close_body + 1)
                if i < len(text) and text[i] == ",":
                    i += 1
                continue
        if i >= len(text) or text[i] != ":":
            raise ConfigParseError(f"expected ':' after JS/TS property {key!r}")
        value, i = _parse_js_value(text, i + 1, depth + 1)
        result[key] = value
        i = _skip_js_ws(text, i)
        if i < len(text) and text[i] == ",":
            i += 1
            continue
        if i < len(text) and text[i] == "}":
            return result, i + 1
        raise ConfigParseError(f"expected ',' or '}}' after JS/TS property {key!r}")


def _parse_js_array(text: str, start: int, depth: int = 0) -> Tuple[List[Any], int]:
    if depth > MAX_DEPTH:
        raise ConfigParseError("JS/TS array nesting is too deep")
    i = start + 1
    out: List[Any] = []
    while True:
        i = _skip_js_ws(text, i)
        if i >= len(text):
            raise ConfigParseError("unterminated JS/TS array literal")
        if text[i] == "]":
            return out, i + 1
        if text[i:i + 3] == "...":
            end = _scan_js_expr_end(text, i, (",", "]"))
            out.append(_DynamicExpr(text[i:end], "array spread expression"))
            i = end
        else:
            val, i = _parse_js_value(text, i, depth + 1)
            out.append(val)
        i = _skip_js_ws(text, i)
        if i < len(text) and text[i] == ",":
            i += 1
            continue
        if i < len(text) and text[i] == "]":
            return out, i + 1
        raise ConfigParseError("expected ',' or ']' in JS/TS array literal")


def _scan_js_expr_end(text: str, start: int, terminators: Sequence[str]) -> int:
    i = start
    paren = 0
    brace = 0
    bracket = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in "\"'`":
            quote = ch
            i += 1
            while i < n:
                if text[i] == "\\":
                    i += 2
                    continue
                if text[i] == quote:
                    i += 1
                    break
                i += 1
            continue
        if ch == "(":
            paren += 1
        elif ch == ")" and paren:
            paren -= 1
        elif ch == "{":
            brace += 1
        elif ch == "}" and brace:
            brace -= 1
        elif ch == "[":
            bracket += 1
        elif ch == "]" and bracket:
            bracket -= 1
        elif paren == 0 and brace == 0 and bracket == 0 and ch in terminators:
            return i
        i += 1
    return n


def _parse_js_value(text: str, start: int, depth: int = 0) -> Tuple[Any, int]:
    i = _skip_js_ws(text, start)
    if i >= len(text):
        raise ConfigParseError("unexpected end of JS/TS expression")
    ch = text[i]
    if ch == "{":
        val: Any
        val, end = _parse_js_object(text, i, depth)
        end = _consume_ts_assertion(text, end)
        return val, end
    if ch == "[":
        val, end = _parse_js_array(text, i, depth)
        end = _consume_ts_assertion(text, end)
        return val, end
    if ch in "\"'`":
        val, end = _parse_js_string(text, i)
        tail_idx = _skip_js_ws(text, end)
        # If followed by an operator (e.g. string concatenation or ternary), mark dynamic.
        if tail_idx < len(text) and text[tail_idx] not in ",}]":
            end_expr = _scan_js_expr_end(text, i, (",", "}", "]"))
            if not _is_ts_assertion_only(text[end:end_expr]):
                return _DynamicExpr(text[i:end_expr], "dynamic JS/TS expression"), end_expr
            return val, _consume_ts_assertion(text, end)
        return val, end

    end_expr = _scan_js_expr_end(text, i, (",", "}", "]"))
    raw_expr = text[i:end_expr].strip()
    stripped_expr = re.sub(r"\s+(?:as\s+const|as\s+[A-Za-z0-9_.\[\]<>|&\s]+|satisfies\s+[A-Za-z0-9_.\[\]<>|&\s]+)$", "", raw_expr).strip()
    if stripped_expr == "true":
        return True, end_expr
    if stripped_expr == "false":
        return False, end_expr
    if stripped_expr in ("null", "undefined"):
        return None, end_expr
    if re.fullmatch(r"-?(?:0|[1-9][0-9]*)", stripped_expr):
        return int(stripped_expr), end_expr
    if re.fullmatch(r"-?(?:0|[1-9][0-9]*)\.[0-9]+", stripped_expr):
        return float(stripped_expr), end_expr
    if "process.env" in stripped_expr:
        return _DynamicExpr(stripped_expr, "process.env reference"), end_expr
    if "require(" in stripped_expr:
        return _DynamicExpr(stripped_expr, "require() call"), end_expr
    if "=>" in stripped_expr or stripped_expr.startswith("function"):
        return _DynamicExpr(stripped_expr, "function expression"), end_expr
    if "?" in stripped_expr and ":" in stripped_expr:
        return _DynamicExpr(stripped_expr, "conditional expression"), end_expr
    return _DynamicExpr(stripped_expr, "dynamic JS/TS expression"), end_expr


def _is_ts_assertion_only(fragment: str) -> bool:
    s = fragment.strip()
    if not s:
        return True
    return bool(re.fullmatch(r"(?:as\s+const|as\s+[A-Za-z0-9_.\[\]<>]+|satisfies\s+[A-Za-z0-9_.\[\]<>]+)", s))


def _consume_ts_assertion(text: str, pos: int) -> int:
    j = _skip_js_ws(text, pos)
    m = re.match(r"(?:as\s+const|as\s+[A-Za-z0-9_.\[\]<>]+|satisfies\s+[A-Za-z0-9_.\[\]<>]+)", text[j:])
    if m:
        return j + m.end()
    return pos


def parse_js_config(text: str) -> Tuple[Optional[Dict[str, Any]], List[str]]:
    """Conservatively parse a static JS/TS config export without eval/exec."""
    notes: List[str] = []
    cleaned = _strip_js_comments(text)

    if re.search(r"\bmergeConfig\s*\(", cleaned):
        return None, ["mergeConfig(...) is dynamic and cannot be statically evaluated"]

    # Direct export patterns: module.exports = { ... }, export default { ... }, defineConfig({ ... })
    patterns = [
        r"(?:module\.exports|exports\.default)\s*=\s*(?:defineConfig|defineProject)?\s*\(?\s*(?=\{)",
        r"export\s+default\s+(?:defineConfig|defineProject)?\s*\(?\s*(?=\{)",
    ]
    for pat in patterns:
        match = re.search(pat, cleaned)
        if match:
            brace_pos = cleaned.find("{", match.end())
            if brace_pos >= 0:
                obj, _ = _parse_js_object(cleaned, brace_pos, 0)
                return obj, notes

    # Function export e.g. `export default defineConfig(({ mode }) => ...)` or `module.exports = async () => ...`
    if re.search(r"(?:module\.exports|export\s+default)\s*=\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][A-Za-z0-9_$]*)\s*=>", cleaned) or re.search(
        r"export\s+default\s+(?:defineConfig|defineProject)\s*\(\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][A-Za-z0-9_$]*)\s*=>",
        cleaned,
    ):
        return None, ["functional config export cannot be statically evaluated"]

    # Named const binding: `const config[: Type] = { ... }; ... export default config;`
    exp_match = re.search(r"(?:export\s+default|module\.exports\s*=)\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*;?", cleaned)
    if exp_match:
        ident = exp_match.group(1)
        decl = re.search(
            rf"\b(?:const|let|var)\s+{re.escape(ident)}\b(?:\s*:\s*[^=]+)?\s*=\s*(?:defineConfig|defineProject)?\s*\(?\s*(?=\{{)",
            cleaned,
        )
        if decl:
            brace_pos = cleaned.find("{", decl.end())
            if brace_pos >= 0:
                obj, _ = _parse_js_object(cleaned, brace_pos, 0)
                notes.append(f"resolved static top-level binding '{ident}'")
                return obj, notes

    if re.search(r"\bmodule\.exports\s*=", cleaned) or re.search(r"\bexport\s+default\b", cleaned):
        return None, ["exported config is not a static object literal"]
    return None, ["no recognized default/module.exports configuration object found"]


# ------------------------------------------------------------ finding helpers

def _issue(
    category: str,
    level: str,
    path: str,
    message: str,
    *,
    raw_value: Optional[str] = None,
) -> Dict[str, Any]:
    entry: Dict[str, Any] = {
        "category": category,
        "level": level,
        "path": _escape_text(path),
        "message": _escape_text(_redact_snippet(message)),
    }
    if raw_value is not None:
        entry["value_preview"] = _escape_text(_redact_snippet(raw_value[:100]))
    return entry


def _classify_codecov_diagnostic(diag: Mapping[str, Any]) -> str:
    path = str(diag.get("path", "")).lower()
    msg = str(diag.get("message", "")).lower()
    if "token" in path or "secret" in msg or "notify" in path or "max_report_age" in path:
        return "hosted_only"
    if "comment" in path or "slack_app" in path or "github_checks" in path:
        return "team_policy"
    if "flag" in path:
        return "flags"
    if "branch" in path or "only_pulls" in path or "if_ci_failed" in path or "base" in path:
        return "ci_filter"
    if "ignore" in path or "fixes" in path or "path" in path:
        return "path_pattern"
    if "partial" in msg or "go:" in msg or "removed_code_behavior" in path or "target" in path or "threshold" in path or "changes" in path:
        return "metric_semantics"
    return "team_policy"


def _make_source_result(
    adapter: str,
    source_path: str,
    project_dir: str,
    status: str,
) -> Dict[str, Any]:
    return {
        "adapter": adapter,
        "source_path": source_path,
        "project_dir": project_dir,
        "status": status,  # migrated | partial | unsupported | error | already_migrated
        "delegated_to": None,
        "extracted": {},
        "proposed_config": None,
        "proposed_cli": [],
        "warnings": [],
        "unsupported_features": [],
        "notes": [],
        "rollback_steps": [],
    }


def _build_js_threshold_mapping(
    thresholds: Any,
    *,
    prefix: str,
    reporters: List[str],
    cov_dir: str,
    project_dir: str,
    result: Dict[str, Any],
) -> None:
    """Shared threshold translator for Jest and Vitest (strict, no false equivalence)."""
    if isinstance(thresholds, _DynamicExpr):
        result["unsupported_features"].append(
            _issue("dynamic_js", "unsupported", prefix, f"{thresholds.reason}: {thresholds.snippet}")
        )
        for env_name in _find_env_vars(thresholds.snippet):
            result["warnings"].append(
                _issue("env_var", "warning", prefix, f"unresolved env var {env_name!r} (never read from host env)")
            )
        return
    if not isinstance(thresholds, dict):
        result["unsupported_features"].append(
            _issue("metric_semantics", "unsupported", prefix, "expected an object mapping for thresholds")
        )
        return

    norm_dir, dir_issue = _normalize_rel_path(cov_dir, project_dir)
    if dir_issue:
        result["warnings"].append(_issue("path_pattern", "warning", "coverageDirectory", f"{cov_dir!r}: {dir_issue}"))

    # Detect report format from reporters list.
    report_format: Optional[str] = None
    report_path: Optional[str] = None
    has_lcov = any(r in ("lcov", "lcovonly") for r in reporters)
    has_cobertura = "cobertura" in reporters
    if has_lcov:
        report_format = "lcov"
        report_path = f"{cov_dir.rstrip('/')}/lcov.info"
    elif has_cobertura:
        report_format = "cobertura"
        report_path = f"{cov_dir.rstrip('/')}/cobertura-coverage.xml"
    else:
        for r in reporters:
            if r in ("json", "json-summary", "text", "text-summary", "html", "clover"):
                result["unsupported_features"].append(
                    _issue(
                        "measurement_config",
                        "unsupported",
                        "reporters",
                        f"reporter {r!r} is not a primary coverwhy-check format (use 'lcov' or 'cobertura')",
                    )
                )

    for rep in reporters:
        if rep not in ("lcov", "lcovonly", "cobertura", "json", "json-summary", "text", "text-summary", "html", "clover"):
            result["warnings"].append(
                _issue("measurement_config", "warning", "reporters", f"unrecognized reporter {rep!r}; verify output format")
            )

    global_project_min: Optional[str] = None
    global_branch_min: Optional[str] = None
    components: Dict[str, Dict[str, Any]] = {}
    legacy_flat: Dict[str, Any] = {}
    used_slugs: Set[str] = set()

    def handle_bucket(bucket_key: str, bucket: Any, path_label: str) -> None:
        nonlocal global_project_min, global_branch_min
        if isinstance(bucket, _DynamicExpr):
            result["unsupported_features"].append(
                _issue("dynamic_js", "unsupported", path_label, f"{bucket.reason}: {bucket.snippet}")
            )
            return
        if not isinstance(bucket, dict):
            result["unsupported_features"].append(
                _issue("metric_semantics", "unsupported", path_label, "expected metric threshold object")
            )
            return

        comp_project_min: Optional[str] = None
        comp_branch_min: Optional[str] = None

        for metric, raw_val in sorted(bucket.items()):
            mpath = f"{path_label}.{metric}"
            if isinstance(raw_val, _DynamicExpr):
                result["unsupported_features"].append(
                    _issue("dynamic_js", "unsupported", mpath, f"{raw_val.reason}: {raw_val.snippet}")
                )
                for env_name in _find_env_vars(raw_val.snippet):
                    result["warnings"].append(
                        _issue("env_var", "warning", mpath, f"unresolved env var {env_name!r}")
                    )
                continue
            if metric not in ("lines", "branches", "functions", "statements"):
                result["unsupported_features"].append(
                    _issue("metric_semantics", "unsupported", mpath, f"unknown threshold key {metric!r}")
                )
                continue
            if isinstance(raw_val, bool) or not isinstance(raw_val, (int, float)) or not math.isfinite(raw_val):
                result["unsupported_features"].append(
                    _issue("metric_semantics", "unsupported", mpath, f"non-numeric threshold value {raw_val!r}")
                )
                continue
            if raw_val < 0:
                result["unsupported_features"].append(
                    _issue(
                        "metric_semantics",
                        "unsupported",
                        mpath,
                        f"negative threshold {raw_val} means max uncovered count, which CoverWhy does not enforce",
                    )
                )
                continue
            pct = _format_pct(raw_val)
            if pct is None:
                result["unsupported_features"].append(
                    _issue("metric_semantics", "unsupported", mpath, f"threshold {raw_val} is outside 0..100")
                )
                continue
            if metric == "lines":
                if bucket_key == "global":
                    global_project_min = pct
                else:
                    comp_project_min = pct
            elif metric == "branches":
                if bucket_key == "global":
                    global_branch_min = pct
                else:
                    comp_branch_min = pct
                result["notes"].append(
                    _escape_text(
                        f"{mpath}={pct}% maps to opt-in CoverWhy 'branches' gate (requires branch-capable lcov/cobertura report)"
                    )
                )
            elif metric == "statements":
                result["unsupported_features"].append(
                    _issue(
                        "metric_semantics",
                        "unsupported",
                        mpath,
                        f"statements threshold ({pct}%) is NOT translated: CoverWhy scores statements only for Go, not JS/TS reports",
                    )
                )
            elif metric == "functions":
                result["unsupported_features"].append(
                    _issue(
                        "metric_semantics",
                        "partial",
                        mpath,
                        f"functions threshold ({pct}%) is NOT auto-translated: Istanbul/V8 JS function counters are not guaranteed identical to CoverWhy opt-in lcov/jacoco function evidence",
                    )
                )

        if bucket_key != "global" and (comp_project_min is not None or comp_branch_min is not None):
            norm_glob, glob_issue = _normalize_rel_path(bucket_key, ".")
            if glob_issue:
                result["unsupported_features"].append(
                    _issue("path_pattern", "unsupported", path_label, f"per-path key {bucket_key!r}: {glob_issue}")
                )
                return
            is_dir_key = bucket_key.replace("\\", "/").strip().endswith("/")
            globs = [norm_glob]
            if is_dir_key or (
                "*" not in norm_glob and not re.search(r"\.[A-Za-z0-9]+$", norm_glob)
            ):
                base_g = norm_glob.rstrip("/")
                globs = [f"{base_g}/**"] if is_dir_key else [base_g, f"{base_g}/**"]
            base_slug = _slugify(bucket_key, "path")
            slug = base_slug
            suffix = 2
            while slug in used_slugs:
                slug = _slugify(f"{base_slug}-{suffix}", f"path-{suffix}")
                suffix += 1
            used_slugs.add(slug)
            comp_entry: Dict[str, Any] = {"paths": globs}
            if comp_project_min is not None:
                comp_entry["project"] = {"min": comp_project_min}
            if comp_branch_min is not None:
                comp_entry["branches"] = {"project": {"min": comp_branch_min}}
            components[slug] = comp_entry
            result["warnings"].append(
                _issue(
                    "path_pattern",
                    "warning",
                    path_label,
                    f"mapped per-path threshold {bucket_key!r} to component {slug!r} ({globs}); verify glob parity vs micromatch",
                )
            )

    for key, val in sorted(thresholds.items()):
        if key.startswith("__dynamic_"):
            result["unsupported_features"].append(
                _issue("dynamic_js", "unsupported", f"{prefix}.{key}", f"{val.reason}: {val.snippet}")
            )
            continue
        if key in ("lines", "branches", "functions", "statements"):
            legacy_flat[key] = val
            continue
        if key in ("autoUpdate", "perFile", "100"):
            result["unsupported_features"].append(
                _issue(
                    "hosted_only" if key == "autoUpdate" else "metric_semantics",
                    "unsupported",
                    f"{prefix}.{key}",
                    f"Vitest threshold option {key!r}={val!r} has no automatic CoverWhy equivalent",
                )
            )
            continue
        handle_bucket(key, val, f"{prefix}.{key}")

    if legacy_flat:
        handle_bucket("global", legacy_flat, prefix)

    result["extracted"]["thresholds"] = {
        "global_lines_min": global_project_min,
        "global_branches_min": global_branch_min,
        "components": components,
        "reporters": reporters,
        "coverage_directory": norm_dir if not dir_issue else cov_dir,
    }

    flag_name = "unit"
    emit_format = report_format or "lcov"
    emit_report = report_path or f"{cov_dir.rstrip('/')}/lcov.info"
    if report_format is None:
        result["warnings"].append(
            _issue(
                "measurement_config",
                "warning",
                "reporters",
                "no lcov/cobertura reporter declared; preview assumes lcov at "
                f"{emit_report!r} — configure 'lcov' or 'cobertura' reporter before running coverwhy-check",
            )
        )

    has_any_gate = (
        global_project_min is not None
        or global_branch_min is not None
        or bool(components)
    )
    if has_any_gate and not dir_issue:
        proposed: Dict[str, Any] = {
            "schema_version": COVERWHY_SCHEMA_VERSION,
            "flags": {
                flag_name: {
                    "format": emit_format,
                    "reports": [emit_report],
                }
            },
        }
        if global_project_min is not None:
            proposed["project"] = {"min": global_project_min}
            result["proposed_cli"].append(
                f"coverwhy --format {emit_format} --min-coverage {global_project_min} {emit_report}"
            )
        if global_branch_min is not None:
            proposed["branches"] = {"project": {"min": global_branch_min}}
        if components:
            proposed["components"] = components
        proposed_norm_check = _validate_proposed_policy(proposed)
        if proposed_norm_check is None:
            result["proposed_config"] = proposed
            result["proposed_cli"].append("coverwhy-check --config coverwhy.migration-preview.json --json")
        else:
            result["warnings"].append(
                _issue("parse_error", "warning", "proposed_config", f"proposed policy failed validation: {proposed_norm_check}")
            )
    elif has_any_gate and dir_issue:
        result["warnings"].append(
            _issue(
                "path_pattern",
                "warning",
                "proposed_config",
                "omitted runnable coverwhy.json preview because coverageDirectory is non-portable or unresolved",
            )
        )
        if global_project_min is not None:
            result["proposed_cli"].append(
                f"coverwhy --format {emit_format} --min-coverage {global_project_min} <REPORT_PATH>"
            )


def _validate_proposed_policy(config: Dict[str, Any]) -> Optional[str]:
    if _coverwhy_policy is None or not hasattr(_coverwhy_policy, "parse_config"):
        return None
    try:
        _coverwhy_policy.parse_config(config)
    except Exception as error:
        return str(error)
    return None


# ------------------------------------------------------------------ adapters

def _parse_flag_reports_arg(
    flag_specs: Sequence[str], expected_specs: Sequence[str]
) -> Tuple[Dict[str, Tuple[str, List[str]]], Dict[str, int]]:
    if _codecov_migrate is not None and hasattr(_codecov_migrate, "_reports"):
        return _codecov_migrate._reports(list(flag_specs), list(expected_specs))
    reports: Dict[str, Tuple[str, List[str]]] = {}
    for spec in flag_specs:
        name, eq, rest = spec.partition("=")
        fmt, colon, rpath = rest.partition(":")
        if not (eq and colon and rpath and _NAME_RE.fullmatch(name)):
            raise AdapterUsageError(f"--flag-report must be NAME=FORMAT:PATH: {spec!r}")
        existing = reports.setdefault(name, (fmt, []))
        if existing[0] != fmt:
            raise AdapterUsageError(f"flag {name!r} given two report formats")
        existing[1].append(rpath)
    expected: Dict[str, int] = {}
    for spec in expected_specs:
        name, _, count = spec.partition("=")
        if name not in reports or name in expected or not re.fullmatch(r"[1-9][0-9]{0,3}", count):
            raise AdapterUsageError(f"--expected-reports must be NAME=COUNT: {spec!r}")
        expected[name] = int(count)
    return reports, expected


def migrate_codecov(
    path: Path,
    root: Optional[Path],
    *,
    flag_reports: Sequence[str] = (),
    expected_reports: Sequence[str] = (),
    assert_no_partials: bool = False,
) -> Dict[str, Any]:
    rel = _rel_display(path, root)
    proj = str(PurePosixPath(rel).parent)
    result = _make_source_result("codecov", rel, proj, "error")
    result["delegated_to"] = "coverwhy_codecov_migrate"
    result["rollback_steps"] = [
        f"Keep existing {rel} untouched; migration is preview-only.",
        "If adopting CoverWhy later, remove the generated coverwhy.json and restore the Codecov CI step.",
    ]

    if _codecov_migrate is None:
        result["unsupported_features"].append(
            _issue("parse_error", "error", rel, "coverwhy_codecov_migrate module is not importable; refusing to duplicate Codecov logic")
        )
        return result

    try:
        # Validate regular file / symlink boundary before delegating.
        _ = _read_bounded_text(path, root)
        reports, expected = _parse_flag_reports_arg(flag_reports, expected_reports)
        source = _codecov_migrate.load_source(path)
        delegated = _codecov_migrate.migrate(
            source,
            reports,
            expected=expected,
            assert_no_partials=assert_no_partials,
        )
    except Exception as error:
        msg = _escape_text(error)
        category = "yaml_feature" if any(k in msg.lower() for k in ("anchor", "alias", "merge", "tag", "multiline", "tab", "directive")) else "parse_error"
        result["status"] = "error"
        result["extracted"] = {"delegation_error": msg, "delegation_exit_code": 2}
        result["unsupported_features"].append(_issue(category, "error", rel, msg))
        return result

    diagnostics = list(delegated.get("diagnostics", []))
    result["extracted"] = {
        "delegation_exit_code": delegated.get("exit_code"),
        "diagnostics": [
            {
                "level": d.get("level"),
                "path": _escape_text(d.get("path", "")),
                "message": _escape_text(d.get("message", "")),
            }
            for d in diagnostics
        ],
    }
    for diag in diagnostics:
        lvl = str(diag.get("level", "note"))
        if lvl == "note":
            result["notes"].append(_escape_text(f"{diag.get('path', '')}: {diag.get('message', '')}"))
        else:
            cat = _classify_codecov_diagnostic(diag)
            result["unsupported_features"].append(
                _issue(cat, lvl, str(diag.get("path", "")), str(diag.get("message", "")))
            )

    config = delegated.get("config")
    result["proposed_config"] = config
    if config is not None:
        result["proposed_cli"].append("coverwhy-check --config coverwhy.migration-preview.json --json")
    if delegated.get("exit_code") == 0 and config is not None:
        result["status"] = "migrated"
    elif config is not None:
        result["status"] = "partial"
    else:
        result["status"] = "unsupported"
    return result


_GITLAB_RESERVED_KEYS = frozenset({
    "default",
    "image",
    "services",
    "before_script",
    "after_script",
    "cache",
    "variables",
    "stages",
    "types",
    "include",
    "workflow",
    "spec",
})


def _script_lines(val: Any) -> List[str]:
    if isinstance(val, str):
        return [val]
    if isinstance(val, list):
        lines: List[str] = []
        for item in val:
            if isinstance(item, str):
                lines.append(item)
            elif isinstance(item, list):
                lines.extend(str(sub) for sub in item if isinstance(sub, str))
        return lines
    return []


def migrate_gitlab_ci(path: Path, root: Optional[Path]) -> Dict[str, Any]:
    rel = _rel_display(path, root)
    proj = str(PurePosixPath(rel).parent)
    result = _make_source_result("gitlab-ci", rel, proj, "unsupported")
    result["rollback_steps"] = [
        f"Keep existing {rel} untouched; migration is preview-only.",
        "If adopting CoverWhy in GitLab CI, add it as a parallel advisory job first and remove it to roll back.",
    ]

    try:
        text = _read_bounded_text(path, root)
        data, yaml_meta = parse_gitlab_yaml(text)
    except ConfigParseError as error:
        result["status"] = "error"
        result["unsupported_features"].append(_issue("yaml_feature", "error", rel, str(error)))
        return result

    if not isinstance(data, dict):
        result["status"] = "error"
        result["unsupported_features"].append(_issue("yaml_feature", "error", rel, "GitLab CI file must be a YAML mapping"))
        return result

    if yaml_meta["expanded_aliases"]:
        result["warnings"].append(
            _issue(
                "yaml_feature",
                "warning",
                rel,
                f"safely expanded YAML anchor/alias references: {', '.join(yaml_meta['expanded_aliases'])} (verify merged job behavior)",
            )
        )
    for w in yaml_meta["warnings"]:
        result["warnings"].append(_issue("yaml_feature", "warning", rel, w))

    # Redact variables values when checking env vars
    variables = data.get("variables")
    if isinstance(variables, dict):
        for var_name in sorted(variables):
            if _is_secret_key(str(var_name)):
                result["warnings"].append(
                    _issue("hosted_only", "warning", f"variables.{var_name}", "secret-like variable redacted and not copied")
                )

    if "include" in data:
        result["unsupported_features"].append(
            _issue(
                "yaml_feature",
                "unsupported",
                "include",
                "GitLab 'include' files are not fetched or expanded offline",
            )
        )

    jobs_out: List[Dict[str, Any]] = []
    detected_coverwhy_cmds: List[str] = []
    cobertura_reports: List[str] = []
    junit_reports: List[str] = []
    has_blocking_artifact = False
    has_regex_only = False

    for key in sorted(data):
        if key in _GITLAB_RESERVED_KEYS:
            continue
        job = data[key]
        if not isinstance(job, dict):
            continue
        if key.startswith("."):
            result["notes"].append(_escape_text(f"skipped hidden GitLab template job {key!r}"))
            continue

        job_entry: Dict[str, Any] = {
            "name": _escape_text(key),
            "coverage_regex": None,
            "check_class": "none",
            "allow_failure": job.get("allow_failure", False),
            "coverage_reports": [],
            "junit_reports": [],
            "filters": [],
            "extends": None,
        }

        # Check scripts for already-migrated coverwhy commands.
        for s_key in ("before_script", "script", "after_script"):
            for line in _script_lines(job.get(s_key)):
                if _COVERWHY_CMD_RE.search(line):
                    detected_coverwhy_cmds.append(f"{key}.{s_key}: {_escape_text(line.strip()[:MAX_CLI_CMD_LEN])}")

        if "extends" in job:
            ext = job["extends"]
            job_entry["extends"] = ext
            result["warnings"].append(
                _issue(
                    "yaml_feature",
                    "warning",
                    f"{key}.extends",
                    f"GitLab 'extends' ({ext!r}) is recorded but not merged automatically",
                )
            )

        if "coverage" in job:
            cov_val = job["coverage"]
            if isinstance(cov_val, str):
                job_entry["coverage_regex"] = _escape_text(cov_val)
                for env_name in _find_env_vars(cov_val):
                    result["warnings"].append(_issue("env_var", "warning", f"{key}.coverage", f"unresolved env var {env_name!r}"))
            else:
                result["unsupported_features"].append(
                    _issue("metric_semantics", "unsupported", f"{key}.coverage", "expected a regex string")
                )

        artifacts = job.get("artifacts")
        if isinstance(artifacts, dict) and isinstance(artifacts.get("reports"), dict):
            reports = artifacts["reports"]
            cov_rep = reports.get("coverage_report")
            if isinstance(cov_rep, dict):
                fmt = cov_rep.get("coverage_format")
                raw_path = cov_rep.get("path")
                paths = [raw_path] if isinstance(raw_path, str) else (
                    [p for p in raw_path if isinstance(p, str)] if isinstance(raw_path, list) else []
                )
                for rp in paths:
                    norm_p, p_issue = _normalize_rel_path(rp, proj)
                    if p_issue:
                        result["warnings"].append(
                            _issue("env_var" if _find_env_vars(rp) else "path_pattern", "warning", f"{key}.artifacts.reports.coverage_report.path", f"{rp!r}: {p_issue}")
                        )
                    job_entry["coverage_reports"].append({"format": str(fmt or "unknown"), "path": norm_p if not p_issue else rp})
                    if fmt == "cobertura":
                        cobertura_reports.append(norm_p if not p_issue else rp)
                    else:
                        result["unsupported_features"].append(
                            _issue("metric_semantics", "unsupported", f"{key}.artifacts.reports.coverage_report.coverage_format", f"format {fmt!r} is not recognized as Cobertura")
                        )
            elif cov_rep is not None:
                result["unsupported_features"].append(
                    _issue("metric_semantics", "unsupported", f"{key}.artifacts.reports.coverage_report", "expected a mapping with coverage_format and path")
                )

            junit = reports.get("junit")
            jpaths = [junit] if isinstance(junit, str) else (
                [p for p in junit if isinstance(p, str)] if isinstance(junit, list) else []
            )
            for jp in jpaths:
                norm_j, j_issue = _normalize_rel_path(jp, proj)
                if j_issue:
                    result["warnings"].append(
                        _issue("env_var" if _find_env_vars(jp) else "path_pattern", "warning", f"{key}.artifacts.reports.junit", f"{jp!r}: {j_issue}")
                    )
                job_entry["junit_reports"].append(norm_j if not j_issue else jp)
                junit_reports.append(norm_j if not j_issue else jp)

        # Classify regex-only vs strict artifact checks.
        if job_entry["coverage_reports"] and job_entry["coverage_regex"]:
            job_entry["check_class"] = "artifact_plus_regex"
            has_blocking_artifact = True
            result["unsupported_features"].append(
                _issue(
                    "metric_semantics",
                    "unsupported",
                    f"{key}.coverage",
                    "coverage regex extracts a display percentage only; use Cobertura artifact with CoverWhy instead",
                )
            )
        elif job_entry["coverage_reports"]:
            job_entry["check_class"] = "artifact_report"
            has_blocking_artifact = True
        elif job_entry["coverage_regex"]:
            job_entry["check_class"] = "percentage_only_regex"
            has_regex_only = True
            result["unsupported_features"].append(
                _issue(
                    "metric_semantics",
                    "unsupported",
                    f"{key}.coverage",
                    "percentage-only regex cannot verify per-file, changed-line, or missing-report integrity; export lcov/cobertura/coverage.py JSON for CoverWhy",
                )
            )

        af = job.get("allow_failure")
        if af is True:
            result["warnings"].append(
                _issue(
                    "team_policy",
                    "warning",
                    f"{key}.allow_failure",
                    "allow_failure: true weakens gating; CoverWhy gates exit 1 on failure/inconclusive unless --advisory is passed",
                )
            )
        elif isinstance(af, dict) and "exit_codes" in af:
            result["unsupported_features"].append(
                _issue(
                    "team_policy",
                    "unsupported",
                    f"{key}.allow_failure.exit_codes",
                    "custom allow_failure exit_codes have no direct CoverWhy equivalent",
                )
            )

        for flt in ("rules", "only", "except"):
            if flt in job:
                job_entry["filters"].append(flt)
                result["unsupported_features"].append(
                    _issue(
                        "ci_filter",
                        "unsupported",
                        f"{key}.{flt}",
                        f"GitLab '{flt}' job trigger filter is not enforced by CoverWhy; keep it on the CI job",
                    )
                )

        if job_entry["coverage_regex"] or job_entry["coverage_reports"] or job_entry["junit_reports"] or job_entry["filters"] or af:
            jobs_out.append(job_entry)

    result["extracted"] = {
        "jobs": jobs_out,
        "detected_coverwhy_commands": detected_coverwhy_cmds,
        "has_blocking_artifact": has_blocking_artifact,
        "has_regex_only": has_regex_only,
    }

    if detected_coverwhy_cmds:
        result["notes"].append(f"detected {len(detected_coverwhy_cmds)} existing CoverWhy command(s) in GitLab CI")

    if cobertura_reports:
        unique_cob = sorted(set(cobertura_reports))
        clean_cob = [p for p in unique_cob if not _find_env_vars(p) and not p.startswith("/")]
        if clean_cob:
            # No threshold is invented from a regex; propose evidence-check policy only.
            flag_def: Dict[str, Any] = {"format": "cobertura", "reports": clean_cob}
            if any("*" in p or "?" in p for p in clean_cob):
                flag_def["expected_reports"] = len(clean_cob)
                result["warnings"].append(
                    _issue("path_pattern", "warning", "artifacts.reports.coverage_report.path", "glob report path requires explicit expected_reports count in coverwhy.json")
                )
            proposed: Dict[str, Any] = {
                "schema_version": COVERWHY_SCHEMA_VERSION,
                "flags": {"gitlab": flag_def},
            }
            if _validate_proposed_policy(proposed) is None:
                result["proposed_config"] = proposed
                result["proposed_cli"].append("coverwhy-check --config coverwhy.migration-preview.json --json")
        for rp in unique_cob:
            if not _find_env_vars(rp):
                result["proposed_cli"].append(f"coverwhy --format cobertura {shlex.quote(rp)}")
    if junit_reports:
        result["notes"].append(
            "JUnit artifact(s) found ("
            + ", ".join(sorted(set(junit_reports)))
            + "); pair with `coverwhy --tests BASE.xml HEAD.xml` for advisory outcome triage"
        )

    if detected_coverwhy_cmds and not has_regex_only and not result["proposed_config"]:
        result["status"] = "already_migrated"
    elif result["proposed_config"] is not None:
        result["status"] = "partial" if result["unsupported_features"] else "migrated"
    else:
        result["status"] = "unsupported"
    return result


def migrate_jest(path: Path, root: Optional[Path]) -> Dict[str, Any]:
    rel = _rel_display(path, root)
    proj = str(PurePosixPath(rel).parent)
    result = _make_source_result("jest", rel, proj, "unsupported")
    result["rollback_steps"] = [
        f"Keep existing {rel} untouched; migration is preview-only.",
        "To roll back after adopting CoverWhy, remove coverwhy.json and keep Jest's coverageThreshold enforcement.",
    ]

    try:
        text = _read_bounded_text(path, root)
    except ConfigParseError as error:
        result["status"] = "error"
        result["unsupported_features"].append(_issue("parse_error", "error", rel, str(error)))
        return result

    raw_cfg: Optional[Dict[str, Any]] = None
    if path.name.endswith(".json"):
        try:
            parsed = _decode_json_strict(text)
        except ConfigParseError as error:
            result["status"] = "error"
            result["unsupported_features"].append(_issue("parse_error", "error", rel, str(error)))
            return result
        if not isinstance(parsed, dict):
            result["status"] = "error"
            result["unsupported_features"].append(_issue("parse_error", "error", rel, "Jest JSON config must be an object"))
            return result
        if path.name == "package.json":
            if "jest" not in parsed:
                result["status"] = "unsupported"
                result["notes"].append("package.json has no 'jest' key")
                return result
            jest_section = parsed["jest"]
            if not isinstance(jest_section, dict):
                result["status"] = "error"
                result["unsupported_features"].append(_issue("parse_error", "error", f"{rel}#jest", "'jest' field in package.json must be an object"))
                return result
            raw_cfg = jest_section
        else:
            raw_cfg = parsed
    else:
        try:
            parsed_js, js_notes = parse_js_config(text)
        except ConfigParseError as error:
            result["status"] = "error"
            result["unsupported_features"].append(_issue("dynamic_js", "error", rel, str(error)))
            return result
        result["notes"].extend(_escape_text(n) for n in js_notes)
        if parsed_js is None:
            result["status"] = "unsupported"
            result["unsupported_features"].append(
                _issue("dynamic_js", "unsupported", rel, "; ".join(js_notes) or "cannot statically parse Jest JS/TS config")
            )
            return result
        raw_cfg = parsed_js

    for k in sorted(raw_cfg):
        if k.startswith("__dynamic_"):
            v = raw_cfg[k]
            result["unsupported_features"].append(
                _issue("dynamic_js", "unsupported", k, f"{v.reason}: {v.snippet}")
            )

    # Extract coverageReporters
    reporters: List[str] = []
    raw_rep = raw_cfg.get("coverageReporters")
    if isinstance(raw_rep, _DynamicExpr):
        result["unsupported_features"].append(
            _issue("dynamic_js", "unsupported", "coverageReporters", f"{raw_rep.reason}: {raw_rep.snippet}")
        )
    elif isinstance(raw_rep, list):
        for idx, item in enumerate(raw_rep):
            if isinstance(item, str):
                reporters.append(item)
            elif isinstance(item, list) and item and isinstance(item[0], str):
                reporters.append(item[0])
                result["warnings"].append(
                    _issue("measurement_config", "warning", f"coverageReporters[{idx}]", f"reporter options for {item[0]!r} ignored")
                )
            elif isinstance(item, _DynamicExpr):
                result["unsupported_features"].append(
                    _issue("dynamic_js", "unsupported", f"coverageReporters[{idx}]", f"{item.reason}: {item.snippet}")
                )

    cov_dir = "coverage"
    raw_dir = raw_cfg.get("coverageDirectory")
    if isinstance(raw_dir, _DynamicExpr):
        result["unsupported_features"].append(
            _issue("dynamic_js", "unsupported", "coverageDirectory", f"{raw_dir.reason}: {raw_dir.snippet}")
        )
        for env_name in _find_env_vars(raw_dir.snippet):
            result["warnings"].append(_issue("env_var", "warning", "coverageDirectory", f"unresolved env var {env_name!r}"))
    elif isinstance(raw_dir, str) and raw_dir.strip():
        cov_dir = raw_dir.strip()

    if "coverageThreshold" not in raw_cfg:
        result["extracted"] = {"reporters": reporters, "coverage_directory": cov_dir, "thresholds": None}
        result["notes"].append("no coverageThreshold declared in Jest config")
        result["status"] = "partial" if result["unsupported_features"] else "unsupported"
        return result

    _build_js_threshold_mapping(
        raw_cfg["coverageThreshold"],
        prefix="coverageThreshold",
        reporters=reporters,
        cov_dir=cov_dir,
        project_dir=proj,
        result=result,
    )

    if result["proposed_config"] is not None:
        result["status"] = "partial" if result["unsupported_features"] else "migrated"
    else:
        result["status"] = "unsupported"
    return result


def migrate_vitest(path: Path, root: Optional[Path]) -> Dict[str, Any]:
    rel = _rel_display(path, root)
    proj = str(PurePosixPath(rel).parent)
    result = _make_source_result("vitest", rel, proj, "unsupported")
    result["rollback_steps"] = [
        f"Keep existing {rel} untouched; migration is preview-only.",
        "To roll back after adopting CoverWhy, remove coverwhy.json and keep Vitest's test.coverage.thresholds.",
    ]

    try:
        text = _read_bounded_text(path, root)
        parsed_js, js_notes = parse_js_config(text)
    except ConfigParseError as error:
        result["status"] = "error"
        result["unsupported_features"].append(_issue("dynamic_js", "error", rel, str(error)))
        return result

    result["notes"].extend(_escape_text(n) for n in js_notes)
    if parsed_js is None:
        result["status"] = "unsupported"
        result["unsupported_features"].append(
            _issue("dynamic_js", "unsupported", rel, "; ".join(js_notes) or "cannot statically parse Vitest config")
        )
        return result

    test_cfg = parsed_js.get("test")
    if isinstance(test_cfg, _DynamicExpr):
        result["unsupported_features"].append(
            _issue("dynamic_js", "unsupported", "test", f"{test_cfg.reason}: {test_cfg.snippet}")
        )
        return result
    if not isinstance(test_cfg, dict):
        result["notes"].append("no static 'test' block found in Vitest/Vite config")
        return result

    cov_cfg = test_cfg.get("coverage")
    if isinstance(cov_cfg, _DynamicExpr):
        result["unsupported_features"].append(
            _issue("dynamic_js", "unsupported", "test.coverage", f"{cov_cfg.reason}: {cov_cfg.snippet}")
        )
        return result
    if not isinstance(cov_cfg, dict):
        result["notes"].append("no static 'test.coverage' block found")
        return result

    provider = cov_cfg.get("provider")
    if isinstance(provider, str) and provider == "v8":
        result["warnings"].append(
            _issue(
                "metric_semantics",
                "warning",
                "test.coverage.provider",
                "Vitest 'v8' provider maps byte ranges to lines differently from Istanbul/LCOV; verify numbers match before enforcing strict gates",
            )
        )

    reporters: List[str] = []
    raw_rep = cov_cfg.get("reporter")
    if isinstance(raw_rep, str):
        reporters.append(raw_rep)
    elif isinstance(raw_rep, list):
        for idx, item in enumerate(raw_rep):
            if isinstance(item, str):
                reporters.append(item)
            elif isinstance(item, list) and item and isinstance(item[0], str):
                reporters.append(item[0])
            elif isinstance(item, _DynamicExpr):
                result["unsupported_features"].append(
                    _issue("dynamic_js", "unsupported", f"test.coverage.reporter[{idx}]", f"{item.reason}: {item.snippet}")
                )
    elif isinstance(raw_rep, _DynamicExpr):
        result["unsupported_features"].append(
            _issue("dynamic_js", "unsupported", "test.coverage.reporter", f"{raw_rep.reason}: {raw_rep.snippet}")
        )

    cov_dir = "coverage"
    raw_dir = cov_cfg.get("reportsDirectory")
    if isinstance(raw_dir, _DynamicExpr):
        result["unsupported_features"].append(
            _issue("dynamic_js", "unsupported", "test.coverage.reportsDirectory", f"{raw_dir.reason}: {raw_dir.snippet}")
        )
    elif isinstance(raw_dir, str) and raw_dir.strip():
        cov_dir = raw_dir.strip()

    # Vitest v1+: test.coverage.thresholds; legacy v0.x: flat keys on test.coverage
    if "thresholds" in cov_cfg:
        _build_js_threshold_mapping(
            cov_cfg["thresholds"],
            prefix="test.coverage.thresholds",
            reporters=reporters,
            cov_dir=cov_dir,
            project_dir=proj,
            result=result,
        )
    else:
        legacy = {
            k: cov_cfg[k]
            for k in ("lines", "branches", "functions", "statements", "100", "autoUpdate", "perFile")
            if k in cov_cfg
        }
        if not legacy:
            result["extracted"] = {"reporters": reporters, "coverage_directory": cov_dir, "thresholds": None}
            result["notes"].append("no coverage thresholds declared in Vitest config")
            return result
        _build_js_threshold_mapping(
            legacy,
            prefix="test.coverage",
            reporters=reporters,
            cov_dir=cov_dir,
            project_dir=proj,
            result=result,
        )

    if result["proposed_config"] is not None:
        result["status"] = "partial" if result["unsupported_features"] else "migrated"
    else:
        result["status"] = "unsupported"
    return result


def _parse_ini_list(raw: str) -> List[str]:
    return [line.strip() for line in raw.splitlines() if line.strip()]


def migrate_coverage_py(path: Path, root: Optional[Path]) -> Dict[str, Any]:
    rel = _rel_display(path, root)
    proj = str(PurePosixPath(rel).parent)
    result = _make_source_result("coverage-py", rel, proj, "unsupported")
    result["rollback_steps"] = [
        f"Keep existing {rel} untouched; migration is preview-only.",
        "Keep omit/exclude_lines in coverage.py so generated coverage.json stays consistent; remove coverwhy.json to roll back.",
    ]

    try:
        text = _read_bounded_text(path, root)
    except ConfigParseError as error:
        result["status"] = "error"
        result["unsupported_features"].append(_issue("parse_error", "error", rel, str(error)))
        return result

    report_sec: Dict[str, Any] = {}
    run_sec: Dict[str, Any] = {}
    origin_prefix = ""

    if path.name == "pyproject.toml":
        try:
            data = parse_toml(text)
        except ConfigParseError as error:
            result["status"] = "error"
            result["unsupported_features"].append(_issue("parse_error", "error", rel, str(error)))
            return result
        cov_tool = data.get("tool", {}).get("coverage") if isinstance(data.get("tool"), dict) else None
        if not isinstance(cov_tool, dict):
            result["notes"].append("pyproject.toml has no [tool.coverage.*] section")
            return result
        if isinstance(cov_tool.get("report"), dict):
            report_sec = dict(cov_tool["report"])
        if isinstance(cov_tool.get("run"), dict):
            run_sec = dict(cov_tool["run"])
        origin_prefix = "tool.coverage."
    else:
        parser = configparser.ConfigParser(interpolation=None, strict=True)
        try:
            parser.read_string(text, source=rel)
        except configparser.Error as error:
            result["status"] = "error"
            result["unsupported_features"].append(_issue("parse_error", "error", rel, f"malformed INI: {error}"))
            return result
        rep_name = "coverage:report" if path.name == "setup.cfg" else "report"
        run_name = "coverage:run" if path.name == "setup.cfg" else "run"
        if not parser.has_section(rep_name) and not parser.has_section(run_name):
            result["notes"].append(f"{rel} has no [{rep_name}] or [{run_name}] section")
            return result
        origin_prefix = "coverage:" if path.name == "setup.cfg" else ""
        if parser.has_section(rep_name):
            for k, v in parser.items(rep_name):
                if k in ("exclude_lines", "exclude_also"):
                    report_sec[k] = _parse_ini_list(v)
                elif k == "fail_under":
                    try:
                        report_sec[k] = float(v.strip())
                    except ValueError:
                        report_sec[k] = v.strip()
                elif k in ("skip_covered", "show_missing", "skip_empty"):
                    low = v.strip().lower()
                    report_sec[k] = low in ("true", "yes", "1") if low in ("true", "false", "yes", "no", "1", "0") else v.strip()
                else:
                    report_sec[k] = v.strip()
        if parser.has_section(run_name):
            for k, v in parser.items(run_name):
                if k in ("omit", "source", "source_pkgs"):
                    run_sec[k] = _parse_ini_list(v)
                elif k == "branch":
                    low = v.strip().lower()
                    if low in ("true", "yes", "1"):
                        run_sec[k] = True
                    elif low in ("false", "no", "0"):
                        run_sec[k] = False
                    else:
                        run_sec[k] = v.strip()
                else:
                    run_sec[k] = v.strip()

    fail_under_pct: Optional[str] = None
    if "fail_under" in report_sec:
        raw_fu = report_sec["fail_under"]
        pct = _format_pct(raw_fu)
        if pct is None:
            result["unsupported_features"].append(
                _issue("metric_semantics", "unsupported", f"{origin_prefix}report.fail_under", f"invalid fail_under value {raw_fu!r} (expected 0..100)")
            )
        else:
            fail_under_pct = pct

    branch_enabled = run_sec.get("branch")
    if branch_enabled is True:
        result["notes"].append(
            f"{origin_prefix}run.branch=true: run `coverage json` so CoverWhy receives branch data; line-only vs branch-adjusted ratios can differ"
        )
        result["warnings"].append(
            _issue(
                "metric_semantics",
                "warning",
                f"{origin_prefix}run.branch",
                "coverage.py fail_under blends line+branch coverage when branch=true; CoverWhy keeps line project.min and opt-in branches gates separate",
            )
        )
    elif branch_enabled not in (None, False):
        result["warnings"].append(
            _issue("metric_semantics", "warning", f"{origin_prefix}run.branch", f"unexpected branch setting {branch_enabled!r}")
        )

    omit_raw = run_sec.get("omit")
    omit_list = [omit_raw] if isinstance(omit_raw, str) else (list(omit_raw) if isinstance(omit_raw, list) else [])
    if omit_list:
        for item in omit_list:
            for env_name in _find_env_vars(str(item)):
                result["warnings"].append(_issue("env_var", "warning", f"{origin_prefix}run.omit", f"unresolved env var {env_name!r}"))
        result["warnings"].append(
            _issue(
                "measurement_config",
                "warning",
                f"{origin_prefix}run.omit",
                "keep 'omit' in coverage.py when generating coverage.json; fnmatch/absolute omit patterns are not automatically copied to CoverWhy ignore globs",
            )
        )

    source_raw = run_sec.get("source")
    source_list = [source_raw] if isinstance(source_raw, str) else (list(source_raw) if isinstance(source_raw, list) else [])
    for item in source_list:
        norm_s, s_issue = _normalize_rel_path(str(item), proj)
        if s_issue:
            result["warnings"].append(
                _issue(
                    "env_var" if _find_env_vars(str(item)) else "path_pattern",
                    "warning",
                    f"{origin_prefix}run.source",
                    f"{item!r}: {s_issue}",
                )
            )
        else:
            result["notes"].append(f"source path resolved relative to root: {norm_s}")

    exclude_lines_raw = report_sec.get("exclude_lines", report_sec.get("exclude_also"))
    exclude_lines = (
        [exclude_lines_raw]
        if isinstance(exclude_lines_raw, str)
        else (list(exclude_lines_raw) if isinstance(exclude_lines_raw, list) else [])
    )
    if exclude_lines:
        result["unsupported_features"].append(
            _issue(
                "measurement_config",
                "unsupported",
                f"{origin_prefix}report.exclude_lines",
                f"{len(exclude_lines)} exclude regex pattern(s) stay in coverage.py; CoverWhy reads the saved coverage.json output",
            )
        )

    result["extracted"] = {
        "fail_under": fail_under_pct,
        "branch": branch_enabled,
        "omit": [_escape_text(x) for x in omit_list],
        "source": [_escape_text(x) for x in source_list],
        "exclude_lines_count": len(exclude_lines),
    }

    if fail_under_pct is not None:
        proposed: Dict[str, Any] = {
            "schema_version": COVERWHY_SCHEMA_VERSION,
            "flags": {"python": {"format": "coverage-py", "reports": ["coverage.json"]}},
            "project": {"min": fail_under_pct},
        }
        if _validate_proposed_policy(proposed) is None:
            result["proposed_config"] = proposed
            result["proposed_cli"].append(
                f"coverwhy --format coverage-py --min-coverage {fail_under_pct} coverage.json"
            )
            result["proposed_cli"].append("coverwhy-check --config coverwhy.migration-preview.json --json")
        result["status"] = "partial" if (result["unsupported_features"] or branch_enabled is True) else "migrated"
    else:
        result["notes"].append("no fail_under threshold found in coverage.py config")
        result["status"] = "unsupported"
    return result


# ------------------------------------------- adapter detection & already-migrated

def detect_adapter(path: Path) -> Optional[str]:
    name = path.name
    if name in CODECOV_FILENAMES:
        return "codecov"
    if name in GITLAB_FILENAMES:
        return "gitlab-ci"
    if name in JEST_JSON_FILENAMES or name in JEST_JS_FILENAMES or name == "package.json":
        return "jest"
    if name in VITEST_JS_FILENAMES:
        return "vitest"
    if name == "pyproject.toml" or name in COVERAGE_PY_INI_FILENAMES:
        return "coverage-py"
    return None


def _detect_already_migrated(root: Path) -> Dict[str, Any]:
    artifacts: List[str] = []
    valid_policy: Optional[bool] = None
    for candidate in ("coverwhy.json", ".coverwhy.json"):
        p = root / candidate
        if p.is_file() and not p.is_symlink():
            artifacts.append(candidate)
            if candidate == "coverwhy.json":
                try:
                    raw = _decode_json_strict(_read_bounded_text(p, root))
                    if _coverwhy_policy is not None:
                        _coverwhy_policy.parse_config(raw)
                    valid_policy = True
                except Exception:
                    valid_policy = False

    ci_refs: List[str] = []
    for wf_dir in (root / ".github" / "workflows",):
        if wf_dir.is_dir() and not wf_dir.is_symlink():
            for wf in sorted(wf_dir.iterdir()):
                if wf.suffix in (".yml", ".yaml") and wf.is_file() and not wf.is_symlink():
                    try:
                        content = _read_bounded_text(wf, root)
                    except (AdapterUsageError, ConfigParseError):
                        continue
                    if _COVERWHY_CMD_RE.search(content):
                        ci_refs.append(_rel_display(wf, root))

    for gl_name in GITLAB_FILENAMES:
        gl = root / gl_name
        if gl.is_file() and not gl.is_symlink():
            try:
                content = _read_bounded_text(gl, root)
            except (AdapterUsageError, ConfigParseError):
                continue
            if _COVERWHY_CMD_RE.search(content):
                ci_refs.append(gl_name)

    found = bool(artifacts or ci_refs)
    return {
        "already_migrated": found,
        "policy_files": sorted(set(artifacts)),
        "coverwhy_json_valid": valid_policy,
        "ci_references": sorted(set(ci_refs)),
    }


def _discover_configs(root: Path) -> Tuple[List[Tuple[Path, str]], List[Dict[str, Any]]]:
    """Bounded deterministic discovery strictly inside explicit --root DIR."""
    root_resolved = root.resolve()
    discovered: List[Tuple[Path, str]] = []
    scan_warnings: List[Dict[str, Any]] = []
    scanned = 0

    for dirpath, dirnames, filenames in os.walk(str(root_resolved), followlinks=False):
        rel_dir = Path(dirpath).relative_to(root_resolved)
        depth = len(rel_dir.parts)
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not (Path(dirpath) / d).is_symlink())
        if depth >= MAX_SCAN_DEPTH:
            dirnames[:] = []

        for fname in sorted(filenames):
            scanned += 1
            if scanned > MAX_FILES_SCANNED:
                scan_warnings.append(
                    _issue("path_pattern", "warning", ".", f"scan capped at {MAX_FILES_SCANNED} files under --root")
                )
                return discovered, scan_warnings
            full = Path(dirpath) / fname
            if full.is_symlink():
                # Record symlinked config candidates only if they stay within root.
                adapter = detect_adapter(full)
                if adapter is not None:
                    try:
                        full.resolve().relative_to(root_resolved)
                    except ValueError:
                        scan_warnings.append(
                            _issue("path_pattern", "warning", _rel_display(full, root_resolved), "skipped symlink escaping --root")
                        )
                continue
            adapter = detect_adapter(full)
            if adapter is None:
                continue
            if fname == "package.json":
                try:
                    pkg = _decode_json_strict(_read_bounded_text(full, root_resolved))
                    if not (isinstance(pkg, dict) and "jest" in pkg):
                        continue
                except (ConfigParseError, AdapterUsageError):
                    # Surface malformed package.json only if it wasn't valid JSON? Skip unrelated broken package.json unless jest?
                    # Actually, keep discovery focused on CI configs; do flag malformed jest.config.json!
                    continue
            elif fname == "pyproject.toml":
                try:
                    toml_text = _read_bounded_text(full, root_resolved)
                    if "[tool.coverage" not in toml_text and "tool.coverage" not in toml_text:
                        continue
                except (ConfigParseError, AdapterUsageError):
                    continue
            elif fname == "setup.cfg":
                try:
                    cfg_text = _read_bounded_text(full, root_resolved)
                    if "[coverage:" not in cfg_text:
                        continue
                except (ConfigParseError, AdapterUsageError):
                    continue
            elif fname.startswith("vite.config."):
                try:
                    v_text = _read_bounded_text(full, root_resolved)
                    if "coverage" not in v_text and "test" not in v_text:
                        continue
                except (ConfigParseError, AdapterUsageError):
                    continue
            discovered.append((full, adapter))
    return discovered, scan_warnings


def _detect_ambiguous_duplicates(results: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    by_proj_adapter: Dict[Tuple[str, str], List[str]] = {}
    for res in results:
        if res["status"] == "already_migrated":
            continue
        key = (res["project_dir"], res["adapter"])
        by_proj_adapter.setdefault(key, []).append(res["source_path"])
    warnings: List[Dict[str, Any]] = []
    for (proj, adapter), files in sorted(by_proj_adapter.items()):
        if len(files) > 1:
            warnings.append(
                _issue(
                    "ambiguous_config",
                    "warning",
                    proj,
                    f"multiple {adapter} configs found in {proj!r}: {', '.join(sorted(files))}; refusing to silently pick a winner",
                )
            )
    return warnings


# ------------------------------------------------------------ orchestration & rendering

def run_migration(
    *,
    config_path: Optional[Path] = None,
    root: Optional[Path] = None,
    adapter_override: str = "auto",
    flag_reports: Sequence[str] = (),
    expected_reports: Sequence[str] = (),
    assert_no_partials: bool = False,
) -> Dict[str, Any]:
    if config_path is None and root is None:
        raise AdapterUsageError("provide either a config file path or --root DIR")

    effective_root = root.resolve() if root is not None else None
    global_warnings: List[Dict[str, Any]] = []
    results: List[Dict[str, Any]] = []
    mode = "single" if config_path is not None else "monorepo"

    if effective_root is not None and not effective_root.is_dir():
        raise AdapterUsageError(f"--root is not a directory: {root}")

    if config_path is not None:
        if not config_path.exists() and not config_path.is_symlink():
            raise AdapterUsageError(f"config file not found: {config_path}")
        adapter = detect_adapter(config_path) if adapter_override == "auto" else adapter_override
        if adapter is None:
            raise AdapterUsageError(
                f"could not auto-detect adapter for {config_path.name!r}; pass --adapter"
            )
        results.append(
            _dispatch(
                adapter,
                config_path,
                effective_root,
                flag_reports=flag_reports,
                expected_reports=expected_reports,
                assert_no_partials=assert_no_partials,
            )
        )
        check_root = effective_root or config_path.resolve().parent
        migrated_info = _detect_already_migrated(check_root)
    else:
        assert effective_root is not None
        discovered, scan_warnings = _discover_configs(effective_root)
        global_warnings.extend(scan_warnings)
        for path, adapter in discovered:
            if adapter_override != "auto" and adapter != adapter_override:
                continue
            results.append(
                _dispatch(
                    adapter,
                    path,
                    effective_root,
                    flag_reports=flag_reports if adapter == "codecov" else (),
                    expected_reports=expected_reports if adapter == "codecov" else (),
                    assert_no_partials=assert_no_partials,
                )
            )
        migrated_info = _detect_already_migrated(effective_root)
        global_warnings.extend(_detect_ambiguous_duplicates(results))

    # Deterministic ordering
    results.sort(key=lambda r: (r["project_dir"], r["adapter"], r["source_path"]))
    projects_summary: Dict[str, List[str]] = {}
    for r in results:
        projects_summary.setdefault(r["project_dir"], []).append(r["source_path"])

    all_warnings = list(global_warnings)
    all_unsupported: List[Dict[str, Any]] = []
    for r in results:
        all_warnings.extend(r["warnings"])
        all_unsupported.extend(r["unsupported_features"])

    if migrated_info["already_migrated"]:
        global_warnings.append(
            _issue(
                "team_policy",
                "warning",
                ".",
                "CoverWhy already detected in workspace ("
                + ", ".join(migrated_info["policy_files"] + migrated_info["ci_references"])
                + "); review before creating another policy file",
            )
        )

    rollback_steps = [
        "No existing CI configuration file was modified (dry-run preview).",
        "If you used --write-dir, delete that preview directory to discard all proposed files.",
        "If you adopt a generated coverwhy.json later, revert the added file and CI step to restore prior behavior.",
    ]

    # Exit code semantics
    has_parse_error = any(r["status"] == "error" for r in results)
    has_ambiguous = any(w["category"] == "ambiguous_config" for w in global_warnings)
    has_issues = bool(all_unsupported) or any(r["status"] in ("partial", "unsupported", "error") for r in results)
    if mode == "single" and has_parse_error:
        exit_code = 2
    elif not results and not migrated_info["already_migrated"]:
        exit_code = 1
    elif has_ambiguous or has_issues:
        exit_code = 1
    else:
        exit_code = 0

    summary_text = _build_summary_text(mode, results, migrated_info, all_warnings, all_unsupported)

    return {
        "schema_version": SCHEMA_VERSION,
        "tool": TOOL_NAME,
        "mode": mode,
        "dry_run": True,
        "exit_code": exit_code,
        "already_migrated": migrated_info,
        "projects": {k: sorted(v) for k, v in sorted(projects_summary.items())},
        "results": results,
        "changed_files": [],
        "proposed_files": [],
        "warnings": all_warnings,
        "unsupported_features": all_unsupported,
        "rollback_steps": rollback_steps,
        "summary": summary_text,
    }


def _dispatch(
    adapter: str,
    path: Path,
    root: Optional[Path],
    *,
    flag_reports: Sequence[str],
    expected_reports: Sequence[str],
    assert_no_partials: bool,
) -> Dict[str, Any]:
    dispatch_map: Dict[str, Callable[[], Dict[str, Any]]] = {
        "codecov": lambda: migrate_codecov(
            path,
            root,
            flag_reports=flag_reports,
            expected_reports=expected_reports,
            assert_no_partials=assert_no_partials,
        ),
        "gitlab-ci": lambda: migrate_gitlab_ci(path, root),
        "jest": lambda: migrate_jest(path, root),
        "vitest": lambda: migrate_vitest(path, root),
        "coverage-py": lambda: migrate_coverage_py(path, root),
    }
    fn = dispatch_map.get(adapter)
    if fn is None:
        raise AdapterUsageError(f"unsupported adapter {adapter!r}")
    return fn()


def _build_summary_text(
    mode: str,
    results: Sequence[Dict[str, Any]],
    migrated_info: Mapping[str, Any],
    warnings: Sequence[Mapping[str, Any]],
    unsupported: Sequence[Mapping[str, Any]],
) -> str:
    if not results:
        if migrated_info.get("already_migrated"):
            return "Already migrated to CoverWhy; no legacy CI configs discovered."
        return "No supported CI configuration files discovered."
    counts: Dict[str, int] = {}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    parts = [f"{counts[k]} {k}" for k in sorted(counts)]
    return (
        f"Processed {len(results)} config(s) in {mode} mode ({', '.join(parts)}); "
        f"{len(warnings)} warning(s), {len(unsupported)} unsupported/partial item(s). "
        "No existing files were modified."
    )


def render_text(report: Mapping[str, Any]) -> str:
    lines: List[str] = [
        f"CoverWhy CI config migration preview ({report['mode']} mode, dry_run={report['dry_run']})",
        f"Summary: {_escape_text(report['summary'])}",
    ]
    if report["already_migrated"]["already_migrated"]:
        info = report["already_migrated"]
        lines.append(
            "Already migrated artifacts: "
            + _escape_text(", ".join(info["policy_files"] + info["ci_references"]))
        )
    for res in report["results"]:
        deleg = f" [delegated to {res['delegated_to']}]" if res.get("delegated_to") else ""
        lines.append(
            f"  - [{res['status'].upper()}] {res['adapter']} {res['source_path']}{deleg}"
        )
        for cmd in res["proposed_cli"]:
            lines.append(f"      CLI: {_escape_text(cmd)}")
        for note in res["notes"]:
            lines.append(f"      NOTE: {_escape_text(note)}")
    if report["warnings"]:
        lines.append("Warnings:")
        for w in report["warnings"]:
            lines.append(f"  - [{w['category']}] {w['path']}: {w['message']}")
    if report["unsupported_features"]:
        lines.append("Unsupported / partial features:")
        for u in report["unsupported_features"]:
            lines.append(f"  - [{u['category']}/{u['level']}] {u['path']}: {u['message']}")
    lines.append("Changed existing files: none")
    if report["proposed_files"]:
        lines.append("Proposed preview files written:")
        for pf in report["proposed_files"]:
            lines.append(f"  - {_escape_text(pf)}")
    lines.append("Rollback steps:")
    for step in report["rollback_steps"]:
        lines.append(f"  - {_escape_text(step)}")
    return "\n".join(lines)


def _write_exclusive(path: Path, content: str) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(path), flags, 0o644)
    except OSError as error:
        if error.errno == errno.EEXIST:
            raise AdapterUsageError(f"refusing to overwrite existing file: {path}") from error
        raise AdapterUsageError(f"refusing unsafe write to {path}: {error}") from error
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(content)


def write_preview_dir(report: Dict[str, Any], write_dir: Path) -> List[str]:
    """Write ONLY new preview files inside write_dir using O_EXCL | O_NOFOLLOW."""
    if write_dir.is_symlink():
        raise AdapterUsageError(f"refusing to write through symlink directory: {write_dir}")
    if write_dir.exists() and not write_dir.is_dir():
        raise AdapterUsageError(f"--write-dir is not a directory: {write_dir}")

    # Collect all planned preview files first (all-or-nothing preflight check).
    planned: List[Tuple[str, str]] = []
    runnable = [r for r in report["results"] if r.get("proposed_config") is not None]
    if len(runnable) == 1 and report["mode"] == "single":
        planned.append((
            "coverwhy.migration-preview.json",
            _safe_json_dumps(runnable[0]["proposed_config"]) + "\n",
        ))
    else:
        used_names: Set[str] = set()
        for r in runnable:
            base = _slugify(f"{r['project_dir']}-{r['adapter']}", r["adapter"])
            fname = f"coverwhy.{base}.migration-preview.json"
            idx = 2
            while fname in used_names:
                fname = f"coverwhy.{base}-{idx}.migration-preview.json"
                idx += 1
            used_names.add(fname)
            planned.append((fname, _safe_json_dumps(r["proposed_config"]) + "\n"))

    # Add summary + report (report lists proposed_files deterministically before writing).
    planned_names = sorted([name for name, _ in planned] + ["MIGRATION_SUMMARY.md", "migration-report.json"])
    if write_dir.exists():
        for name in planned_names:
            candidate = write_dir / name
            if candidate.exists() or candidate.is_symlink():
                raise AdapterUsageError(f"refusing to overwrite existing preview target: {candidate}")
    else:
        write_dir.mkdir(parents=True, exist_ok=False)

    # Double-check resolved directory contains every target.
    dir_resolved = write_dir.resolve()
    report["proposed_files"] = planned_names
    planned.append(("MIGRATION_SUMMARY.md", render_text(report) + "\n"))
    planned.append(("migration-report.json", _safe_json_dumps(report) + "\n"))

    for name, content in sorted(planned, key=lambda pair: pair[0]):
        target = write_dir / name
        if target.parent.resolve() != dir_resolved:
            raise AdapterUsageError(f"refusing path escape outside --write-dir: {target}")
        _write_exclusive(target, content)
    return planned_names


# ----------------------------------------------------------------------- CLI

def _build_parser() -> argparse.ArgumentParser:
    class _SafeParser(argparse.ArgumentParser):
        def error(self, message: str) -> None:  # type: ignore[override]
            super().error(_escape_text(message))

    parser = _SafeParser(
        prog="migrate_ci_config.py",
        description="Offline multi-CI configuration migration preview adapter for CoverWhy.",
        epilog="Exit 0: clean preview. 1: partial/unsupported/warnings. 2: unusable input or unsafe --write-dir.",
    )
    parser.add_argument("config", nargs="?", help="single CI configuration file to inspect")
    parser.add_argument("--root", metavar="DIR", help="explicit repository/monorepo root for discovery")
    parser.add_argument(
        "--adapter",
        choices=("auto", "codecov", "gitlab-ci", "jest", "vitest", "coverage-py"),
        default="auto",
        help="force a specific migration adapter (default: auto)",
    )
    parser.add_argument(
        "--flag-report",
        action="append",
        default=[],
        metavar="NAME=FORMAT:PATH",
        help="passed through to coverwhy_codecov_migrate for codecov.yml",
    )
    parser.add_argument(
        "--expected-reports",
        action="append",
        default=[],
        metavar="NAME=COUNT",
        help="passed through to coverwhy_codecov_migrate for glob reports",
    )
    parser.add_argument(
        "--assert-no-partials",
        action="store_true",
        help="passed through to coverwhy_codecov_migrate for line-format reports without branch data",
    )
    parser.add_argument(
        "--write-dir",
        metavar="DIR",
        help="opt-in directory to write NEW preview files (never overwrites or follows symlinks)",
    )
    parser.add_argument("--json", action="store_true", help="emit deterministic JSON output")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        report = run_migration(
            config_path=Path(args.config) if args.config else None,
            root=Path(args.root) if args.root else None,
            adapter_override=args.adapter,
            flag_reports=args.flag_report,
            expected_reports=args.expected_reports,
            assert_no_partials=args.assert_no_partials,
        )
        if args.write_dir:
            write_preview_dir(report, Path(args.write_dir))
    except (AdapterUsageError, ConfigParseError, ValueError, OSError, UnicodeError) as error:
        print(f"{TOOL_NAME}: error: {_escape_text(error)}", file=sys.stderr)
        return 2

    if args.json:
        print(_safe_json_dumps(report))
    else:
        print(render_text(report))
    return int(report["exit_code"])


if __name__ == "__main__":
    sys.exit(main())
