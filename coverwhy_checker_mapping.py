"""Inert declarative adapter for explicitly selected JSON checker reports.

The mapping contains only exact field/index paths and coordinate/severity
conversions. It neither resolves source paths, executes code nor attests
analysis completeness. The result uses the custom diagnostics interchange.
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional

from coverwhy_quality import (
    LEVELS, MAX_BYTES, MAX_COORD, MAX_FINDINGS, MAX_INVENTORY, QualityError,
    _document, _integer, _message_text, _str,
)

MAPPING_SCHEMA = "coverwhy-checker-map-v1"
MAX_MAPPING_BYTES = 65536
MAX_SELECTOR_STEPS = 16
MAX_SELECTOR_KEY = 256
MAX_SELECTOR_INDEX = MAX_INVENTORY - 1
MAX_SEVERITIES = 32
ERROR = "Invalid, unsupported or unbounded declarative checker mapping."
_FIELDS = ("path", "line", "column", "end_line", "end_column", "code", "severity", "message")
_KEYS = {"schema", "tool", "rows", "fields", "coordinate_system", "report_root",
         "normalize_separators", "severity_map", "analyzed_files"}
_REQUIRED = {"path", "message"}
_MISSING = object()


def _need(value: bool) -> None:
    if not value:
        raise QualityError(ERROR)


def _exact(value: Any, fields: set[str]) -> dict[str, Any]:
    _need(type(value) is dict and set(value) == fields)
    return value


def _selector(raw: Any) -> tuple[Any, ...]:
    _need(type(raw) is list and len(raw) <= MAX_SELECTOR_STEPS)
    for item in raw:
        if type(item) is str:
            _str(item, "selector key", limit=MAX_SELECTOR_KEY)
        else:
            _integer(item, "selector index", maximum=MAX_SELECTOR_INDEX)
    return tuple(raw)


def _lookup(value: Any, selector: tuple[Any, ...]) -> Any:
    """Traverse literal JSON members only; a type mismatch is never missing."""
    for part in selector:
        if type(part) is str:
            _need(type(value) is dict)
            if part not in value:
                return _MISSING
        else:
            _need(type(value) is list)
            if part >= len(value):
                return _MISSING
        value = value[part]
    return value


def _field_spec(value: Any, name: str) -> Optional[tuple[tuple[Any, ...], bool]]:
    if value is None:
        _need(name not in _REQUIRED)
        return None
    node = _exact(value, {"path", "allow_missing"})
    _need(type(node["allow_missing"]) is bool and
          (name not in _REQUIRED or node["allow_missing"] is False))
    steps = _selector(node["path"])
    _need(bool(steps))
    return steps, node["allow_missing"]


def _field_value(row: Any, spec: Optional[tuple[tuple[Any, ...], bool]]) -> Any:
    if spec is None:
        return None
    steps, optional = spec
    value = _lookup(row, steps)
    if value is _MISSING:
        _need(optional)
        return None
    return value


def _root(raw: Any) -> Optional[str]:
    from coverwhy_custom_quality import canonical_custom_path
    if raw is None:
        return None
    path = _str(raw, "report root")
    _need("\\" not in path and not path.startswith("//") and
          bool(path.startswith("/") or re.match(r"^[A-Za-z]:/", path)))
    prefix = path[:3] if re.match(r"^[A-Za-z]:/", path) else "/"
    suffix = path[len(prefix):]
    if suffix:
        _need(canonical_custom_path(suffix) == suffix)
    else:
        _need(path == prefix)
    return path


def _path(raw: Any, root: Optional[str], normalize: bool,
          spellings: dict[str, str]) -> str:
    from coverwhy_custom_quality import canonical_custom_path
    original = _str(raw, "checker path")
    path = original.replace("\\", "/") if normalize else original
    _need("\\" not in path and not path.startswith("//"))
    if path.startswith("/") or re.match(r"^[A-Za-z]:/", path):
        _need(root is not None)
        assert root is not None
        prefix = root if root.endswith("/") else root + "/"
        _need(path.startswith(prefix))
        path = path[len(prefix):]
    path = canonical_custom_path(path)
    # Distinct reported path spellings that collapse via root stripping or
    # explicit separator mapping are ambiguous, even when both are findings.
    prior = spellings.get(path)
    _need(prior is None or prior == original)
    spellings[path] = original
    return path


def _coordinate(raw: Any, base: int) -> Optional[int]:
    if raw is None:
        return None
    return _integer(raw, "checker coordinate", minimum=base,
                    maximum=MAX_COORD - (1 - base)) + (1 - base)


def _encoded(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=True, separators=(",", ":")).encode("ascii")


def _mapping(mapping: bytes) -> dict[str, Any]:
    """Parse and validate only the inert map; independent of report bytes."""
    from coverwhy_custom_quality import parse_custom_quality
    _need(type(mapping) is bytes and 0 < len(mapping) <= MAX_MAPPING_BYTES)
    cfg = _exact(_document(mapping), _KEYS)
    _need(cfg["schema"] == MAPPING_SCHEMA)
    tool = _exact(cfg["tool"], {"id", "version"})
    # The neutral validator performs final tool slug/version validation.
    _str(tool["id"], "checker id", limit=128)
    _str(tool["version"], "checker version", limit=256)
    fields = _exact(cfg["fields"], set(_FIELDS))
    specs = {name: _field_spec(value, name) for name, value in fields.items()}
    paths = [item[0] for item in specs.values() if item is not None]
    _need(len(paths) == len(set(paths)))
    coords = _exact(cfg["coordinate_system"], {"line_base", "column_base", "end"})
    line_base = _integer(coords["line_base"], "line base", maximum=1)
    col_base = _integer(coords["column_base"], "column base", maximum=1)
    _need(coords["end"] == "exclusive" and type(cfg["normalize_separators"]) is bool)
    root = _root(cfg["report_root"])
    normalize = cfg["normalize_separators"]
    severity = cfg["severity_map"]
    _need(type(severity) is dict and len(severity) <= MAX_SEVERITIES)
    for native, target in severity.items():
        _str(native, "native severity", limit=128)
        _need(type(target) is str and target in LEVELS)
    _need(bool(severity) == (specs["severity"] is not None))
    rows_selector = _selector(cfg["rows"])
    inventory_selector = None if cfg["analyzed_files"] is None else _selector(cfg["analyzed_files"])
    # Validate tool identity/version with the same neutral parser even before
    # an explicitly authorized checker is run; no artificial scope assertion.
    parse_custom_quality(_encoded(dict(
        schema="coverwhy-custom-diagnostics-v1", tool=tool,
        coordinate_system="one-based-end-exclusive", source_revision=None,
        configuration_sha256=None, scope={"complete": False, "analyzed_files": None},
        findings=[],
    )))
    return dict(tool=tool, specs=specs, line_base=line_base, col_base=col_base,
                root=root, normalize=normalize, severity=severity, rows_selector=rows_selector,
                inventory_selector=inventory_selector)


def validate_checker_mapping(mapping: bytes) -> None:
    """Preflight an explicit map before checker execution; performs no I/O."""
    try:
        _mapping(mapping)
    except (QualityError, ValueError, TypeError, KeyError, UnicodeError, RecursionError, OverflowError):
        raise QualityError(ERROR) from None


def _convert(data: bytes, mapping: bytes) -> bytes:
    from coverwhy_custom_quality import parse_custom_quality
    _need(type(data) is bytes and 0 < len(data) <= MAX_BYTES)
    parsed = _mapping(mapping)
    tool, specs = parsed["tool"], parsed["specs"]
    line_base, col_base = parsed["line_base"], parsed["col_base"]
    root, normalize, severity = parsed["root"], parsed["normalize"], parsed["severity"]
    rows_selector, inventory_selector = parsed["rows_selector"], parsed["inventory_selector"]
    doc = _document(data)
    rows = _lookup(doc, rows_selector)
    _need(type(rows) is list and len(rows) <= MAX_FINDINGS)
    spellings: dict[str, str] = {}
    inventory: Optional[list[str]] = None
    if inventory_selector is not None:
        names = _lookup(doc, inventory_selector)
        _need(type(names) is list and len(names) <= MAX_INVENTORY)
        inventory = [_path(name, root, normalize, spellings) for name in names]
        _need(len(inventory) == len(set(inventory)))
    # Bound serialized size incrementally rather than building a potentially
    # much larger result in memory. No output or partial receipt on error.
    prefix = _encoded(dict(
        schema="coverwhy-custom-diagnostics-v1", tool=tool,
        coordinate_system="one-based-end-exclusive", source_revision=None,
        configuration_sha256=None, scope={"complete": False, "analyzed_files": inventory}
    ))
    out = bytearray(prefix[:-1] + b',"findings":[')
    _need(len(out) + 2 <= MAX_BYTES)
    for i, row in enumerate(rows):
        _need(type(row) is dict)
        values = {name: _field_value(row, specs[name]) for name in _FIELDS}
        path = _path(values["path"], root, normalize, spellings)
        message = _message_text(values["message"], "checker message")
        code = None if values["code"] is None else _str(values["code"], "checker code")
        raw_level = values["severity"]
        if raw_level is None:
            level = "unspecified"
        else:
            _need(type(raw_level) is str and raw_level in severity)
            level = severity[raw_level]
        item = dict(path=path, message=message, code=code, severity=level,
                    line=_coordinate(values["line"], line_base),
                    column=_coordinate(values["column"], col_base),
                    end_line=_coordinate(values["end_line"], line_base),
                    end_column=_coordinate(values["end_column"], col_base))
        payload = _encoded(item)
        _need(len(out) + len(payload) + int(i > 0) + 2 <= MAX_BYTES)
        if i:
            out.extend(b",")
        out.extend(payload)
    out.extend(b"]}")
    result = bytes(out)
    parse_custom_quality(result)  # validate final locations, aliases and inventory
    return result


def map_checker_report(data: bytes, mapping: bytes) -> bytes:
    """Map one bounded saved JSON report; always advisory, never executes a tool."""
    try:
        return _convert(data, mapping)
    except (QualityError, ValueError, TypeError, KeyError, UnicodeError, RecursionError, OverflowError):
        # Neither arbitrary input values nor a selected path may enter errors.
        raise QualityError(ERROR) from None
