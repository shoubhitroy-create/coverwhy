"""Compare explicitly declared configuration contracts and saved examples.

No code scanning, environment access, shell evaluation, value logging or gates.
"""
from __future__ import annotations

import argparse
import contextlib
import errno
import json
import os
import re
import stat
import sys
from collections import Counter
from dataclasses import dataclass
from typing import Any, NoReturn, Optional

MAX_FILE = 4 * 1024 * 1024
MAX_LINES = 30_000
MAX_KEYS = 10_000
MAX_LINE = 8192
MAX_KEY = 256
MAX_VALUE = 4096
MAX_ALIASES = 32
MAX_ROWS = 250
MAX_DEPTH = 30
MAX_NODES = 200_000
KEY_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
ASSIGN_RE = re.compile(r"^(?:export[ \t]+)?([A-Za-z_][A-Za-z0-9_]*)[ \t]*=[ \t]*(.*)$")
INTEGER_RE = re.compile(r"-?(?:0|[1-9][0-9]{0,127})")
DECIMAL_RE = re.compile(r"-?(?:0|[1-9][0-9]{0,127})(?:\.[0-9]{1,128})?")
TYPES = {"string", "integer", "decimal", "boolean"}
CHANGES = {
    "key_added_optional", "key_added_required", "key_removed", "required_enabled",
    "required_disabled", "deprecated_enabled", "deprecated_disabled", "replacement_changed",
    "aliases_changed", "sensitivity_changed", "type_changed", "nonempty_enabled",
    "nonempty_disabled", "allowed_values_changed", "default_added", "default_removed",
    "default_changed", "default_comparison_unknown", "allowed_values_comparison_unknown",
}


class ContractError(ValueError):
    """A fixed, content-free diagnostic."""


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.exit(2, "Invalid arguments; use --help.\n")


def _read(path: str) -> str:
    if "://" in path or (os.name == "nt" and path.replace(chr(92), "/").startswith("//")):
        raise ContractError("Only saved local files are supported.")
    if not stat.S_ISREG(os.lstat(path).st_mode):
        raise ContractError("Input must be a saved regular file, not a link.")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    with os.fdopen(fd, "rb") as f:
        meta = os.fstat(f.fileno())
        if not stat.S_ISREG(meta.st_mode):
            raise ContractError("Input must be a saved regular file.")
        if meta.st_size > MAX_FILE:
            raise ContractError("Input exceeds the file limit.")
        raw = f.read(MAX_FILE + 1)
    if len(raw) > MAX_FILE:
        raise ContractError("Input exceeds the file limit.")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ContractError("Input must be valid UTF-8.") from exc


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    doc: dict[str, Any] = {}
    for key, val in pairs:
        if key in doc:
            raise ContractError("Duplicate JSON key.")
        doc[key] = val
    return doc


def _no_number(token: str) -> NoReturn:
    # This schema intentionally represents literal values as bounded strings.
    raise ContractError("Unexpected JSON number or constant.")


def _decode(text: str) -> Any:
    if len(text) > MAX_FILE:
        raise ContractError("Input exceeds the file limit.")
    depth = nodes = 0
    in_string = escaped = False
    for c in text:
        if in_string:
            if escaped:
                escaped = False
            elif c == "\\":
                escaped = True
            elif c == '"':
                in_string = False
        elif c == '"':
            in_string = True
        elif c in "[{":
            depth += 1
            nodes += 1
            if depth > MAX_DEPTH or nodes > MAX_NODES:
                raise ContractError("JSON structure exceeds the supported limits.")
        elif c in "]}":
            depth -= 1
        elif c == ",":
            nodes += 1
            if nodes > MAX_NODES:
                raise ContractError("JSON structure exceeds the supported limits.")
    try:
        return json.loads(text, object_pairs_hook=_pairs, parse_int=_no_number,
                          parse_float=_no_number, parse_constant=_no_number)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise ContractError("Invalid JSON document.") from exc


def _object(value: Any, allowed: set[str], required: set[str]) -> dict[str, Any]:
    if not isinstance(value, dict) or not required <= value.keys() <= allowed:
        raise ContractError("Invalid or unsupported object fields.")
    return value


def _array(value: Any, bound: int = MAX_KEYS) -> list[Any]:
    if not isinstance(value, list) or len(value) > bound:
        raise ContractError("Invalid or excessive list.")
    return value


def _string(value: Any, bound: int = MAX_VALUE, *, empty: bool = False) -> str:
    if not isinstance(value, str) or len(value) > bound or (not value and not empty):
        raise ContractError("Invalid or oversized string.")
    if any(ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF for c in value):
        raise ContractError("Unsupported string control character.")
    return value


def _key(value: Any) -> str:
    val = _string(value, MAX_KEY)
    if not KEY_RE.fullmatch(val):
        raise ContractError("Invalid configuration key.")
    return val


def _bool(value: Any) -> bool:
    if type(value) is not bool:
        raise ContractError("Expected explicit boolean.")
    return value


def _type_ok(value: str, kind: str) -> bool:
    if kind == "string":
        return True
    if kind == "integer":
        return INTEGER_RE.fullmatch(value) is not None
    if kind == "decimal":
        return DECIMAL_RE.fullmatch(value) is not None
    return value in {"true", "false"}


@dataclass(frozen=True)
class KeyContract:
    required: bool
    sensitive: bool
    deprecated: bool
    replacement: Optional[str]
    aliases: tuple[str, ...]
    kind: str
    nonempty: bool
    allowed: Optional[frozenset[str]]
    default: Optional[str]


@dataclass(frozen=True)
class Contract:
    scope: str
    keys: dict[str, KeyContract]
    aliases: dict[str, str]


def parse_contract(text: str) -> Contract:
    root = _object(_decode(text), {"schema", "scope", "keys"}, {"schema", "scope", "keys"})
    if root["schema"] != "coverwhy-config-contract-v1":
        raise ContractError("Unsupported configuration contract schema.")
    scope = _string(root["scope"], MAX_KEY)
    keys: dict[str, KeyContract] = {}
    aliases: dict[str, str] = {}
    for raw in _array(root["keys"]):
        item = _object(raw, {"key", "required", "sensitive", "deprecated", "replacement",
                             "aliases", "type", "nonempty", "allowed_values", "default"},
                       {"key", "required"})
        key = _key(item["key"])
        if key in keys:
            raise ContractError("Duplicate canonical configuration key.")
        required = _bool(item["required"])
        sensitive = _bool(item.get("sensitive", True))
        deprecated = _bool(item.get("deprecated", False))
        nonempty = _bool(item.get("nonempty", False))
        kind = _string(item.get("type", "string"), 20)
        if kind not in TYPES:
            raise ContractError("Unsupported literal type.")
        replacement = _key(item["replacement"]) if "replacement" in item else None
        if replacement is not None and (not deprecated or replacement == key):
            raise ContractError("Replacement requires a distinct deprecated key.")
        names = tuple(sorted(_key(n) for n in _array(item.get("aliases", []), MAX_ALIASES)))
        if len(set(names)) != len(names):
            raise ContractError("Duplicate alias declarations.")
        for alias in names:
            if alias in aliases or alias == key:
                raise ContractError("Ambiguous alias declarations.")
            aliases[alias] = key
        # Safe values may only be explicitly declared by the contract author.
        if sensitive and ("default" in item or "allowed_values" in item):
            raise ContractError("Defaults and allowed values require an explicitly non-sensitive key.")
        default = _string(item["default"], empty=True) if "default" in item else None
        allowed: Optional[frozenset[str]] = None
        if "allowed_values" in item:
            values = [_string(v, empty=True) for v in _array(item["allowed_values"], 256)]
            if not values or len(set(values)) != len(values):
                raise ContractError("Allowed values must be a nonempty unique list.")
            if any(not _type_ok(v, kind) or (nonempty and not v) for v in values):
                raise ContractError("Declared allowed value violates its literal constraints.")
            allowed = frozenset(values)
        if default is not None and (
            not _type_ok(default, kind) or (nonempty and not default)
            or (allowed is not None and default not in allowed)
        ):
            raise ContractError("Declared default violates its literal constraints.")
        keys[key] = KeyContract(required, sensitive, deprecated, replacement, names, kind,
                                nonempty, allowed, default)
    if set(keys) & set(aliases):
        raise ContractError("Alias collides with a canonical key.")
    if len(keys) + len(aliases) > MAX_KEYS:
        raise ContractError("Too many canonical keys and aliases.")
    for spec in keys.values():
        if spec.replacement is not None and spec.replacement not in keys:
            raise ContractError("Replacement must name a declared canonical key.")
    # Reject a replacement cycle; otherwise a migration could loop.
    complete: set[str] = set()
    for key in keys:
        active: set[str] = set()
        cursor: Optional[str] = key
        while cursor is not None and cursor not in complete:
            if cursor in active:
                raise ContractError("Cyclic replacement declarations.")
            active.add(cursor)
            cursor = keys[cursor].replacement
        complete.update(active)
    return Contract(scope, keys, aliases)


@dataclass(frozen=True)
class Observed:
    # Only non-sensitive declared literal values are retained.
    literal_state: str
    value: Optional[str] = None


@dataclass(frozen=True)
class Inventory:
    entries: dict[str, Observed]
    source: str
    scope: Optional[str]


def _safe_key(contract: Contract, name: str) -> bool:
    canonical = contract.aliases.get(name, name)
    return canonical in contract.keys and not contract.keys[canonical].sensitive


def _literal(raw: str) -> tuple[str, Optional[str]]:
    value = raw.strip(" \t")
    if not value:
        return "literal", ""
    if value.startswith("#"):
        # Dotenv readers disagree about a hash immediately after '='.
        # Do not claim that an ambiguous observation is an empty value.
        return "nonliteral", None
    if value[0] in ("'", '"'):
        quote = value[0]
        end = value.find(quote, 1)
        if end < 0:
            raise ContractError("Multiline or unclosed quoted example is unsupported.")
        contents, rest = value[1:end], value[end+1:]
        if rest and not re.fullmatch(r"[ \t]+(?:#.*)?", rest):
            raise ContractError("Unsupported quoted example suffix.")
        if "\\" in contents or "`" in contents:
            raise ContractError("Escapes and command-style values are unsupported.")
        if "$" in contents:
            return "nonliteral", None
        return "literal", _string(contents, empty=True)
    # Only a whitespace-delimited inline comment follows an unquoted literal.
    value = re.split(r"[ \t]+#", value, maxsplit=1)[0].rstrip(" \t")
    if any(c in value for c in ('"', "'", "\\", "`", ";", "(", ")", "|", "&", "<", ">", "\t", " ")):
        raise ContractError("Unsupported unquoted or shell-style example value.")
    if "$" in value:
        # Admit obvious single-line substitutions as unexamined evidence, not
        # execution or interpolation. Reject dangling/complex substitutions.
        remainder = re.sub(r"\$\{[A-Za-z_][A-Za-z0-9_]*\}|\$[A-Za-z_][A-Za-z0-9_]*", "", value)
        if "$" in remainder:
            raise ContractError("Unsupported example interpolation.")
        return "nonliteral", None
    return "literal", _string(value, empty=True)


def parse_template(text: str, contract: Contract) -> Inventory:
    if len(text) > MAX_FILE or text.count("\n") >= MAX_LINES:
        raise ContractError("Input exceeds the template size or line limit.")
    entries: dict[str, Observed] = {}
    for raw in text.split("\n"):
        line = raw.removesuffix("\r")
        if len(line) > MAX_LINE or any((ord(c) < 32 and c != "\t") or ord(c) == 127 for c in line):
            raise ContractError("Unsupported template line length or character.")
        line = line.strip(" \t")
        if not line or line.startswith("#"):
            continue
        match = ASSIGN_RE.fullmatch(line)
        if not match:
            raise ContractError("Unsupported template assignment syntax.")
        key = _key(match.group(1))
        if key in entries or len(entries) >= MAX_KEYS:
            raise ContractError("Duplicate or excessive template key.")
        state, value = _literal(match.group(2))
        entries[key] = Observed(state, value) if _safe_key(contract, key) else Observed("withheld")
    return Inventory(entries, "dotenv_example", None)


def parse_inventory(text: str, contract: Contract) -> Inventory:
    root = _object(_decode(text), {"schema", "scope", "keys"}, {"schema", "scope", "keys"})
    if root["schema"] != "coverwhy-config-inventory-v1":
        raise ContractError("Unsupported configuration inventory schema.")
    scope = _string(root["scope"], MAX_KEY)
    entries: dict[str, Observed] = {}
    for raw in _array(root["keys"]):
        item = _object(raw, {"key", "literal", "value"}, {"key"})
        name = _key(item["key"])
        if name in entries:
            raise ContractError("Duplicate inventory key.")
        literal = _bool(item.get("literal", False))
        if ("value" in item) != literal:
            raise ContractError("Inventory value requires explicit literal evidence.")
        value = _string(item["value"], empty=True) if literal else None
        if _safe_key(contract, name):
            entries[name] = Observed("literal" if literal else "unknown", value)
        else:
            entries[name] = Observed("withheld")
    return Inventory(entries, "saved_inventory", scope)


def _value_checks(spec: KeyContract, entry: Observed) -> dict[str, str]:
    if spec.sensitive:
        return {"literal_evidence": "withheld_sensitive_or_unclassified",
                "default": "unknown", "type": "unknown", "allowed_values": "unknown",
                "nonempty": "unknown"}
    if entry.literal_state != "literal" or entry.value is None:
        return {"literal_evidence": "unknown_nonliteral_or_unrecorded",
                "default": "unknown", "type": "unknown", "allowed_values": "unknown",
                "nonempty": "unknown"}
    value = entry.value
    return {
        "literal_evidence": "explicit_non_sensitive_literal",
        "default": ("not_declared" if spec.default is None else
                    "matches" if value == spec.default else "differs"),
        "type": "matches" if _type_ok(value, spec.kind) else "violates",
        "allowed_values": ("not_declared" if spec.allowed is None else
                           "matches" if value in spec.allowed else "violates"),
        "nonempty": ("not_required" if not spec.nonempty else "matches" if value else "violates"),
    }


def check_template(contract: Contract, inventory: Inventory,
                   *, selected: Optional[set[str]] = None) -> dict[str, Any]:
    """Check a saved example relative to the explicit declared contract."""
    base: dict[str, Any] = {
        "schema": "coverwhy-config-contract-report-v1", "kind": "template_check",
        "source": inventory.source, "advisory_only": True,
        "limits": [
            "Compares an explicit declaration, not code defaults, runtime behavior, or a live environment.",
            "Only explicitly non-sensitive literal examples are compared. Other values are not interpreted.",
            "Alias presence does not establish runtime precedence; no default gate.",
            "Names, values and paths are withheld. Slots are local to this report.",
        ]}
    if inventory.scope is not None and inventory.scope != contract.scope:
        return {**base, "status": "scope_mismatch", "counts": {}, "rows": [], "omitted": 0}
    keys = set(contract.keys)
    unknown = set(inventory.entries) - keys - set(contract.aliases)
    if selected is not None:
        canonical_selected = {contract.aliases.get(k, k) for k in selected}
        missing_selected = len(canonical_selected - keys - unknown)
        keys &= canonical_selected
        unknown &= canonical_selected
    else:
        missing_selected = 0
    counts: Counter[str] = Counter()
    rows: list[dict[str, Any]] = []
    for slot, key in enumerate(sorted(keys | unknown), 1):
        row: dict[str, Any] = {"slot": slot}
        spec = contract.keys.get(key)
        if spec is None:
            row["presence"] = "undeclared_template_key"
            counts[row["presence"]] += 1
        else:
            present = [name for name in (key, *spec.aliases) if name in inventory.entries]
            if not present:
                row["presence"] = "required_missing" if spec.required else "optional_missing"
            elif len(present) > 1:
                row["presence"] = "alias_collision"
            elif present[0] != key:
                row["presence"] = "alias_only"
            else:
                row["presence"] = "canonical_present"
            row["required"] = spec.required
            counts[row["presence"]] += 1
            if row["presence"] == "alias_only" and spec.required:
                counts["required_alias_only"] += 1
            if present and spec.deprecated:
                row["deprecated_present"] = True
                row["replacement_declared"] = spec.replacement is not None
                counts["deprecated_present"] += 1
                if spec.replacement is not None:
                    replacement_spec = contract.keys[spec.replacement]
                    row["replacement_present"] = any(
                        n in inventory.entries for n in (spec.replacement, *replacement_spec.aliases))
                    counts["replacement_present" if row["replacement_present"] else "replacement_missing"] += 1
            if len(present) == 1:
                checks = _value_checks(spec, inventory.entries[present[0]])
                # Alias-only value observations do not prove runtime alias precedence.
                row["checks"] = checks
                for field, status in checks.items():
                    counts[field + "_" + status] += 1
            elif len(present) > 1:
                row["checks"] = {"literal_evidence": "unknown_alias_collision"}
                counts["literal_evidence_unknown_alias_collision"] += 1
        if len(rows) < MAX_ROWS:
            rows.append(row)
    return {**base, "status": "observations_only" if not rows else "checked_declared_evidence",
            "scope_basis": ("matching_explicit_scope" if inventory.scope is not None
                            else "caller_selected_example"),
            "counts": dict(sorted(counts.items())), "selected_keys_not_observed": missing_selected,
            "observed_key_slots": len(keys) + len(unknown),
            "rows": rows, "omitted": max(0, len(keys) + len(unknown) - len(rows))}


@dataclass(frozen=True)
class ReviewExceptions:
    scope: str
    entries: frozenset[tuple[str, str]]


def parse_exceptions(text: str) -> ReviewExceptions:
    """Read optional exact review annotations; reasons are required but discarded."""
    root = _object(_decode(text), {"schema", "scope", "exceptions"},
                   {"schema", "scope", "exceptions"})
    if root["schema"] != "coverwhy-config-review-exceptions-v1":
        raise ContractError("Unsupported review exceptions schema.")
    scope = _string(root["scope"], MAX_KEY)
    entries: set[tuple[str, str]] = set()
    for entry in _array(root["exceptions"]):
        item = _object(entry, {"key", "change", "reason"}, {"key", "change", "reason"})
        key = _key(item["key"])
        change = _string(item["change"], 64)
        if change not in CHANGES or not _string(item["reason"]).strip():
            raise ContractError("Review exception requires exact supported change and reason.")
        if (key, change) in entries:
            raise ContractError("Duplicate review exception.")
        entries.add((key, change))
    return ReviewExceptions(scope, frozenset(entries))


def _changes(a: Optional[KeyContract], b: Optional[KeyContract]) -> list[str]:
    if a is None:
        assert b is not None
        return ["key_added_required" if b.required else "key_added_optional"]
    if b is None:
        return ["key_removed"]
    changes = []
    if a.required != b.required:
        changes.append("required_enabled" if b.required else "required_disabled")
    if a.deprecated != b.deprecated:
        changes.append("deprecated_enabled" if b.deprecated else "deprecated_disabled")
    if a.replacement != b.replacement:
        changes.append("replacement_changed")
    if a.aliases != b.aliases:
        changes.append("aliases_changed")
    if a.sensitive != b.sensitive:
        changes.append("sensitivity_changed")
    if a.kind != b.kind:
        changes.append("type_changed")
    if a.nonempty != b.nonempty:
        changes.append("nonempty_enabled" if b.nonempty else "nonempty_disabled")
    if not a.sensitive and not b.sensitive:
        if a.allowed != b.allowed:
            changes.append("allowed_values_changed")
        if a.default != b.default:
            changes.append("default_added" if a.default is None else
                           "default_removed" if b.default is None else "default_changed")
    else:
        if a.default is not None or b.default is not None:
            changes.append("default_comparison_unknown")
        if a.allowed is not None or b.allowed is not None:
            changes.append("allowed_values_comparison_unknown")
    return changes


def compare_contracts(base: Contract, candidate: Contract, *,
                      exceptions: Optional[ReviewExceptions] = None,
                      selected: Optional[set[str]] = None) -> dict[str, Any]:
    """Exact declared-scope review; no inference of actual runtime compatibility."""
    report: dict[str, Any] = {
        "schema": "coverwhy-config-contract-report-v1", "kind": "contract_evolution",
        "advisory_only": True,
        "limits": [
            "Scope is the explicit caller-declared identifier, not an independently verified deployment.",
            "Only exact canonical identities are compared; replacement/alias changes are observations, not automatic renames.",
            "Defaults and allowed values are compared only when both declarations explicitly mark the key non-sensitive.",
            "A review exception only annotates an exact change; it never suppresses or approves it.",
            "Names, values, paths and review reasons are withheld. Slots are local to this report.",
        ]}
    if base.scope != candidate.scope:
        return {**report, "status": "scope_mismatch", "counts": {}, "rows": [], "omitted": 0,
                "exception_status": "not_applied"}
    if exceptions is not None and exceptions.scope != candidate.scope:
        return {**report, "status": "exception_scope_mismatch", "counts": {}, "rows": [],
                "omitted": 0, "exception_status": "not_applied"}
    keys = set(base.keys) | set(candidate.keys)
    if selected is not None:
        # Selections are canonical keys in this mode to avoid matching an alias
        # that changed owners across the two declarations.
        missing = len(selected - keys)
        keys &= selected
    else:
        missing = 0
    matched: set[tuple[str, str]] = set()
    counts: Counter[str] = Counter()
    rows: list[dict[str, Any]] = []
    changed_keys = 0
    for slot, key in enumerate(sorted(keys), 1):
        changes = _changes(base.keys.get(key), candidate.keys.get(key))
        if changes:
            changed_keys += 1
            row: dict[str, Any] = {"slot": slot, "changes": []}
            for change in changes:
                approved_annotation = exceptions is not None and (key, change) in exceptions.entries
                counts[change] += 1
                if approved_annotation:
                    matched.add((key, change))
                row["changes"].append({"change": change, "review_exception_present": approved_annotation})
            if len(rows) < MAX_ROWS:
                rows.append(row)
        else:
            counts["no_observed_change"] += 1
    return {**report, "status": "observations_only" if not keys else "compared_declared_contracts",
            "counts": dict(sorted(counts.items())), "selected_keys_not_observed": missing,
            "observed_key_slots": len(keys), "changed_key_slots": changed_keys,
            "rows": rows, "omitted": max(0, changed_keys - len(rows)),
            "exception_status": "review_annotations_only" if exceptions is not None else "not_provided",
            "matched_exceptions": len(matched),
            "unmatched_exceptions": len(exceptions.entries - matched) if exceptions is not None else 0}


def render_text(report: dict[str, Any]) -> str:
    """Concise fixed-vocabulary summary; no input strings."""
    lines = ["CoverWhy configuration contract review (advisory only)",
             "Mode: " + report["kind"].replace("_", " "),
             "Status: " + report["status"].replace("_", " ")]
    if "scope_basis" in report:
        lines.append("Scope: " + report["scope_basis"].replace("_", " "))
    for name, count in report["counts"].items():
        lines.append(f"{name.replace('_', ' ')}: {count}")
    for row in report["rows"][:20]:
        if "presence" in row:
            message = row["presence"].replace("_", " ")
            if row.get("deprecated_present"):
                message += "; deprecated entry present"
                if row.get("replacement_declared"):
                    message += "; declared replacement " + ("present" if row.get("replacement_present") else "absent")
            for field, status in row.get("checks", {}).items():
                message += f"; {field.replace('_', ' ')}: {status.replace('_', ' ')}"
        else:
            message = "; ".join(
                change["change"].replace("_", " ") +
                (" (review exception annotated)" if change["review_exception_present"] else "")
                for change in row["changes"])
        lines.append(f"Slot {row['slot']}: {message}")
    omitted = report["omitted"] + max(0, len(report["rows"]) - 20)
    if omitted:
        lines.append(f"{omitted} additional rows omitted from text.")
    if "selected_keys_not_observed" in report:
        lines.append(f"Selected keys not observed: {report['selected_keys_not_observed']}")
    if "matched_exceptions" in report:
        lines.append(f"Review annotations matched: {report['matched_exceptions']}; "
                     f"unmatched: {report['unmatched_exceptions']}")
    lines.extend("Limit: " + limit for limit in report["limits"])
    return "\n".join(lines)


def _stdout_is_pipe() -> bool:
    try:
        return stat.S_ISFIFO(os.fstat(sys.stdout.fileno()).st_mode)
    except (AttributeError, OSError, ValueError):
        return False


def _broken_stdout_error(error: OSError, pipe: bool) -> bool:
    # Windows CRT writes to an anonymous pipe whose reader closed can raise
    # EINVAL rather than BrokenPipeError. Restrict that mapping to pipe
    # handles so real file/device output errors are not reported as success.
    return (isinstance(error, BrokenPipeError) or error.errno == errno.EPIPE
            or os.name == "nt" and pipe and (
                error.errno == errno.EINVAL or getattr(error, "winerror", None) in (109, 232, 233)))


def _discard_failed_stdout() -> None:
    """Quarantine a failed buffered stream before interpreter shutdown.

    Merely dup2'ing fd 1 may leave a Windows TextIOWrapper/BufferedWriter
    with an unwritten buffer or an unusable handle. Drain/close the original
    if possible, and replace the interpreter's stdout reference with a live
    null stream so the shutdown flush cannot turn the intended exit into 120.
    """
    old = sys.stdout
    sink = open(os.devnull, "w", encoding="utf-8")
    with contextlib.suppress(AttributeError, OSError, ValueError):
        os.dup2(sink.fileno(), old.fileno())
    with contextlib.suppress(OSError, ValueError):
        old.flush()
    # Keep sink alive through interpreter finalization, even when close or
    # flush of the old wrapper fails. Do not let its destructor retry via
    # sys.stdout/sys.__stdout__.
    sys.stdout = sink
    if sys.__stdout__ is old:
        sys.__stdout__ = sink  # type: ignore[misc]  # intentionally replace broken original stream
    with contextlib.suppress(OSError, ValueError):
        old.close()


def main(argv: Optional[list[str]] = None) -> int:
    parser = _Parser(description="Review explicitly declared configuration contracts locally.")
    sub = parser.add_subparsers(dest="command", required=True, parser_class=_Parser)
    check = sub.add_parser("check", help="check a saved example against a contract")
    check.add_argument("contract")
    check.add_argument("example")
    check.add_argument("--format", choices=("dotenv", "inventory"), default="dotenv")
    evolve = sub.add_parser("evolve", help="review exact-scope declared contract changes")
    evolve.add_argument("base")
    evolve.add_argument("candidate")
    evolve.add_argument("--exceptions", help="optional exact review annotations, not suppression")
    for command in (check, evolve):
        command.add_argument("--key", action="append", help="select exact key locally (repeatable)")
        command.add_argument("--json", action="store_true", help="bounded private structured report")
    args = parser.parse_args(argv)
    try:
        selected = None
        if args.key:
            if len(args.key) > MAX_ALIASES:
                raise ContractError("Excessive key selection.")
            selected = {_key(n) for n in args.key}
        if args.command == "check":
            declaration = parse_contract(_read(args.contract))
            example = _read(args.example)
            inventory = (parse_template(example, declaration) if args.format == "dotenv"
                         else parse_inventory(example, declaration))
            report = check_template(declaration, inventory, selected=selected)
        else:
            exceptions = parse_exceptions(_read(args.exceptions)) if args.exceptions is not None else None
            report = compare_contracts(parse_contract(_read(args.base)), parse_contract(_read(args.candidate)),
                                       exceptions=exceptions, selected=selected)
        output = (json.dumps(report, sort_keys=True, ensure_ascii=True, allow_nan=False)
                  if args.json else render_text(report))
        pipe = _stdout_is_pipe()
        try:
            print(output, flush=True)
        except OSError as exc:
            _discard_failed_stdout()
            if not _broken_stdout_error(exc, pipe):
                print("Cannot write configuration contract report output.", file=sys.stderr)
                return 2
        return 0
    except ContractError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except (OSError, UnicodeError, ValueError, OverflowError):
        print("Unable to read or interpret the saved configuration input.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
