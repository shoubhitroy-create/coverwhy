"""Bounded neutral saved diagnostics; no linter, plugin or source execution.

The versioned JSON is a deliberately small interoperability contract. The
producer and scope fields are external assertions, never authenticated here.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
import unicodedata
from typing import Any, Optional

from coverwhy_quality import (
    Finding, LEVELS, MAX_FINDINGS, MAX_INVENTORY, QualityError, Report,
    _array, _boolean, _document, _integer, _location, _message_text, _obj, _str,
)

FORMAT = "custom-json"
SCHEMA = "coverwhy-custom-diagnostics-v1"
COORDINATES = "one-based-end-exclusive"
ERROR = "Malformed, ambiguous or unsupported custom checker diagnostics."
_TOP = frozenset({"schema", "tool", "coordinate_system", "source_revision",
                  "configuration_sha256", "scope", "findings"})
_TOOL = frozenset({"id", "version"})
_SCOPE = frozenset({"complete", "analyzed_files"})
_FINDING = frozenset({"path", "line", "column", "end_line", "end_column",
                     "code", "severity", "message"})
_TOOL_ID = re.compile(r"[a-z0-9][a-z0-9._-]{0,127}", re.ASCII)
_REVISION = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", re.ASCII)
_DIGEST = re.compile(r"[0-9a-f]{64}", re.ASCII)
# Portable evidence, not a reason to resolve device names or Windows
# aliases. Literal '%' is allowed and never URI decoded.
_RESERVED = re.compile(r"(?i)(?:con|conin\$|conout\$|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³])")
_MAX_PATH_PARTS = 64
_MAX_PATH_NODES = 200_000


@dataclass(frozen=True)
class CustomQuality:
    report: Report
    source_revision: Optional[str]
    configuration_sha256: Optional[str]


def _need(condition: bool) -> None:
    if not condition:
        raise QualityError(ERROR)


def _exact(value: Any, fields: frozenset[str]) -> dict[str, Any]:
    result = _obj(value, "custom checker object")
    _need(set(result) == fields)
    return result


def canonical_custom_path(value: Any) -> str:
    """Return the original canonical portable relative path, never normalize."""
    path = _str(value, "custom checker path")
    _need(not any(c in path for c in "\\:<>\"|?*"))
    parts = path.split("/")
    _need(len(parts) <= _MAX_PATH_PARTS and all(
        part not in ("", ".", "..") and not part.endswith((" ", "."))
        and _RESERVED.fullmatch(part.split(".", 1)[0].rstrip(" ")) is None for part in parts))
    return path


def _alias_key(path: str) -> str:
    # Do not silently merge differing spellings across case-sensitive and
    # case-insensitive filesystems.
    return unicodedata.normalize("NFC", path).casefold()


class _PathLedger:
    """Bounded component interning rejects parent aliases and file/dir clashes."""

    def __init__(self) -> None:
        self.spellings: set[str] = set()
        self.nodes: dict[tuple[int, str], tuple[int, str]] = {}
        self.files: set[int] = set()
        self.directories: set[int] = {0}

    def keep(self, path: str) -> None:
        if path in self.spellings:
            return
        parent = 0
        for part in path.split("/"):
            _need(parent not in self.files)
            self.directories.add(parent)
            key = (parent, _alias_key(part))
            entry = self.nodes.get(key)
            if entry is None:
                _need(len(self.nodes) < _MAX_PATH_NODES)
                entry = (len(self.nodes) + 1, part)
                self.nodes[key] = entry
            _need(entry[1] == part)
            parent = entry[0]
        _need(parent not in self.directories)
        self.files.add(parent)
        self.spellings.add(path)


def _hex_or_none(value: Any, pattern: re.Pattern[str]) -> Optional[str]:
    if value is None:
        return None
    text = _str(value, "custom checker digest", limit=64)
    _need(pattern.fullmatch(text) is not None)
    return text


def _coordinate(value: Any) -> Optional[int]:
    return None if value is None else _integer(value, "custom checker coordinate", minimum=1)


def decode_custom_quality(data: bytes) -> CustomQuality:
    """Decode the exact v1 dialect and preserve declared receipt metadata.

    A positive scope assertion needs an explicit inventory and revision/config
    digests. Missing line evidence or repeated logical identities downgrades
    completeness without hiding observations. Invalid provenance or malformed
    structure fails closed. The caller must still attest report execution and
    independently verify source/patch evidence before a gate can pass.
    """
    try:
        _need(type(data) is bytes)
        doc = _exact(_document(data), _TOP)
        _need(doc["schema"] == SCHEMA and doc["coordinate_system"] == COORDINATES)
        tool = _exact(doc["tool"], _TOOL)
        tool_id = _str(tool["id"], "custom checker id", limit=128)
        _need(_TOOL_ID.fullmatch(tool_id) is not None)
        version = _str(tool["version"], "custom checker version", limit=256)
        revision = _hex_or_none(doc["source_revision"], _REVISION)
        configuration = _hex_or_none(doc["configuration_sha256"], _DIGEST)
        scope = _exact(doc["scope"], _SCOPE)
        complete = _boolean(scope["complete"], "custom checker scope completeness")
        spelling = _PathLedger()
        inventory: Optional[set[tuple[str, str]]] = None
        if scope["analyzed_files"] is not None:
            inventory = set()
            for raw in _array(scope["analyzed_files"], "custom checker inventory", MAX_INVENTORY):
                path = canonical_custom_path(raw)
                spelling.keep(path)
                identity = ("", path)
                _need(identity not in inventory)
                inventory.add(identity)
        if complete:
            _need(inventory is not None and revision is not None and configuration is not None)
        findings: list[Finding] = []
        positions: set[tuple[Any, ...]] = set()
        missing_line = duplicate = False
        for index, raw in enumerate(_array(doc["findings"], "custom checker findings", MAX_FINDINGS), 1):
            item = _exact(raw, _FINDING)
            path = canonical_custom_path(item["path"])
            spelling.keep(path)
            source = ("", path)
            _need(inventory is None or source in inventory)
            line, col, end_line, end_col = _location(*(
                _coordinate(item[key]) for key in ("line", "column", "end_line", "end_column")))
            code = None if item["code"] is None else _str(item["code"], "custom checker code")
            severity = _str(item["severity"], "custom checker severity", limit=32)
            _need(severity in LEVELS)
            message = _message_text(item["message"], "custom checker message")
            position = (source, code, line, col, end_line, end_col)
            duplicate |= position in positions
            positions.add(position)
            missing_line |= line is None
            findings.append(Finding(source, code, severity, line, col, end_line, end_col,
                                    (message,), index))
        notes = ["external_custom_checker_assertion_not_authenticated"]
        if not complete:
            notes.append("custom_checker_declared_incomplete_scope")
        if missing_line:
            notes.append("custom_checker_missing_line_identity")
        if duplicate:
            notes.append("custom_checker_duplicate_location_identity")
        report = Report(FORMAT, "custom:" + tool_id, version, tuple(findings),
                        inventory=None if inventory is None else frozenset(inventory),
                        complete=complete and not missing_line and not duplicate,
                        scope_notes=tuple(notes))
        return CustomQuality(report, revision, configuration)
    except (ValueError, TypeError, KeyError, RecursionError, OverflowError):
        # Untrusted checker text, paths, arbitrary schema keys and invalid
        # JSON must never be propagated to console errors.
        raise QualityError(ERROR) from None


def parse_custom_quality(data: bytes) -> Report:
    """Return the existing changed-quality model without losing scope state."""
    return decode_custom_quality(data).report
