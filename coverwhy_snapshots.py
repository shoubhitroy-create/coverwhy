"""Offline JSON snapshot and dotenv key-inventory comparisons.

Never reads environment variables or follows report references. JSON numbers are
compared exactly as finite decimals; dotenv values are never retained or compared.
"""
from __future__ import annotations

import argparse
import dataclasses
from decimal import Decimal, InvalidOperation
import json
import os
import re
import stat
import sys
from typing import Any, NoReturn, Optional

MAX_BYTES = 8 * 1024 * 1024
MAX_DEPTH = 64
MAX_NODES = 200_000
MAX_KEY_CHARS = 1_024
MAX_NUMBER_CHARS = 256
MAX_EXPONENT = 10_000
MAX_MASKS = 256
MAX_POINTER_CHARS = 4_096
MAX_ROWS = 1_000
MAX_ENV_KEYS = 50_000
MAX_ENV_LINES = 100_000

STRUCTURAL = ("key_added", "key_removed", "array_item_added", "array_item_removed", "type_changed")
CATEGORIES = (*STRUCTURAL, "value_changed")
PRIVACY = (
    "No snapshot values or dotenv values are included. Path/key IDs are local to this "
    "comparison. Explicitly included path or key text is untrusted and can be sensitive; "
    "review before sharing. No source paths or referenced files are opened."
)
JSON_NOTE = (
    "Object key order is ignored. Arrays are compared by position, not identity; "
    "an insertion may shift subsequent positions. Added/removed containers and type "
    "replacements count once at their boundary, not once per descendant. A structural "
    "change is an observed shape change, not a contractual schema violation."
)
ENV_NOTE = (
    "Compares assigned key names only, with exact case. Values, variable expansion, "
    "deployment state and shell semantics are deliberately not evaluated. New or "
    "missing keys are observations about these files, not deployment failure."
)


class SnapshotError(ValueError):
    """Curated safe error without untrusted text."""


@dataclasses.dataclass(frozen=True)
class Snapshot:
    value: Any
    nodes: int


@dataclasses.dataclass(frozen=True)
class EnvInventory:
    keys: tuple[tuple[str, int], ...]
    line_count: int


def _error_at(line: int, description: str) -> SnapshotError:
    return SnapshotError(f"dotenv line {line}: {description}")


def _decode(data: bytes) -> str:
    if len(data) > MAX_BYTES:
        raise SnapshotError("input exceeds 8 MiB; select a smaller saved file")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise SnapshotError("input must be valid UTF-8 text") from None


def _read(path: str) -> bytes:
    try:
        if path == "-":
            if sys.stdin.isatty():
                raise SnapshotError("'-' requires piped or redirected input")
            data = getattr(sys.stdin, "buffer", sys.stdin).read(MAX_BYTES + 1)
            return data.encode("utf-8") if isinstance(data, str) else data
        if not path or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", path) or path.replace("\\", "/").startswith(("//", "/??/")):
            raise SnapshotError("select a local regular file or '-'")
        before = os.lstat(path)
        if not stat.S_ISREG(before.st_mode) or getattr(before, "st_file_attributes", 0) & getattr(
            stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0
        ):
            raise SnapshotError("input must be a local regular file, not a link or device")
        if before.st_size > MAX_BYTES:
            raise SnapshotError("input exceeds 8 MiB; select a smaller saved file")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(before, opened):
                raise SnapshotError("input changed while opening")
            data = stream.read(MAX_BYTES + 1)
            final = os.fstat(stream.fileno())
            if (before.st_size != opened.st_size or before.st_mtime_ns != opened.st_mtime_ns
                    or final.st_size != opened.st_size or final.st_mtime_ns != opened.st_mtime_ns
                    or len(data) != opened.st_size):
                raise SnapshotError("input changed while reading; select a stable saved file")
            return data
    except SnapshotError:
        raise
    except (OSError, ValueError, UnicodeError):
        raise SnapshotError("cannot read the selected local file") from None


def _depth_guard(text: str) -> None:
    depth = 0
    lexical_records = 0
    quoted = escaped = False
    for ch in text:
        if quoted:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                quoted = False
        elif ch == '"':
            quoted = True
        elif ch in "[{":
            lexical_records += 1
            depth += 1
            if depth > MAX_DEPTH:
                raise SnapshotError("JSON nesting exceeds 64 levels")
        elif ch == ",":
            lexical_records += 1
        elif ch in "]}":
            depth -= 1
            if depth < 0:
                raise SnapshotError("invalid JSON structure")
        if lexical_records > MAX_NODES * 2:
            raise SnapshotError("JSON exceeds the supported structural record limit")


def _validate_unicode(value: str) -> None:
    if any("\ud800" <= ch <= "\udfff" for ch in value):
        raise SnapshotError("JSON contains an unpaired Unicode surrogate")


def _object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if len(key) > MAX_KEY_CHARS:
            raise SnapshotError("JSON object key exceeds the supported length")
        _validate_unicode(key)
        if key in result:
            raise SnapshotError("JSON contains a duplicate object key")
        result[key] = value
    return result


def _decimal(text: str) -> Decimal:
    if len(text) > MAX_NUMBER_CHARS:
        raise SnapshotError("JSON number exceeds the supported literal length")
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise SnapshotError("JSON number is invalid") from None
    if not value.is_finite() or abs(int(value.as_tuple().exponent)) > MAX_EXPONENT:
        raise SnapshotError("JSON number exceeds the supported finite decimal range")
    return value


def _constant(text: str) -> NoReturn:
    raise SnapshotError("JSON numbers must be finite")


def _kind(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, Decimal):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, dict):
        return "object"
    if isinstance(value, list):
        return "array"
    raise SnapshotError("compare only snapshots parsed with parse_json")


def parse_json(data: bytes) -> Snapshot:
    """Strictly parse bounded JSON, retaining exact finite decimal values."""
    text = _decode(data)
    _depth_guard(text)
    try:
        value = json.loads(text, parse_int=_decimal, parse_float=_decimal,
                           parse_constant=_constant, object_pairs_hook=_object)
    except (json.JSONDecodeError, RecursionError):
        raise SnapshotError("not valid bounded JSON") from None
    pending = [value]
    count = 0
    while pending:
        item = pending.pop()
        count += 1
        if count > MAX_NODES:
            raise SnapshotError("JSON exceeds the supported node limit")
        if isinstance(item, dict):
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
        elif isinstance(item, str):
            _validate_unicode(item)
    return Snapshot(value, count)


def _pointer(tokens: tuple[str, ...]) -> str:
    return "".join("/" + term.replace("~", "~0").replace("/", "~1") for term in tokens)


def _parse_pointer(text: str) -> tuple[str, ...]:
    # Empty root pointer would hide a whole snapshot. This feature only masks
    # explicitly selected volatile scalar fields, not arbitrary subtrees.
    if not text.startswith("/") or len(text) > MAX_POINTER_CHARS:
        raise SnapshotError("mask must be a non-root literal JSON pointer")
    tokens = text[1:].split("/")
    if len(tokens) > MAX_DEPTH:
        raise SnapshotError("mask pointer exceeds the supported depth")
    out = []
    for token in tokens:
        if re.search(r"~(?![01])", token):
            raise SnapshotError("mask pointer contains an invalid escape")
        _validate_unicode(token)
        out.append(token.replace("~1", "/").replace("~0", "~"))
    return tuple(out)


_MISSING = object()


def _resolve(value: Any, tokens: tuple[str, ...]) -> Any:
    for token in tokens:
        if isinstance(value, dict):
            if token not in value:
                return _MISSING
            value = value[token]
        elif isinstance(value, list):
            if not re.fullmatch(r"0|[1-9][0-9]{0,8}", token):
                return _MISSING
            index = int(token)
            if index >= len(value):
                return _MISSING
            value = value[index]
        else:
            return _MISSING
    return value


def _same_container_ancestry(base: Any, head: Any, tokens: tuple[str, ...]) -> bool:
    # A pointer may resolve through an object in one document and an array
    # in the other. Don't apply masks across an ancestor type change.
    for token in tokens:
        if _kind(base) != _kind(head) or _kind(base) not in ("object", "array"):
            return False
        base, head = _resolve(base, (token,)), _resolve(head, (token,))
        if base is _MISSING or head is _MISSING:
            return False
    return True


def _mask_targets(left: Snapshot, right: Snapshot, masks: list[str]) -> tuple[
    dict[tuple[str, ...], str], set[tuple[str, ...]]
]:
    if len(masks) > MAX_MASKS:
        raise SnapshotError("too many mask pointers")
    tokens = [_parse_pointer(text) for text in masks]
    if len(set(tokens)) != len(tokens):
        raise SnapshotError("duplicate mask pointer")
    ordered = sorted(tokens)
    for a, b in zip(ordered, ordered[1:]):
        if b[:len(a)] == a:
            raise SnapshotError("overlapping mask pointers are unsupported")
    statuses = {}
    applied = set()
    for path in ordered:
        a, b = _resolve(left.value, path), _resolve(right.value, path)
        if a is _MISSING and b is _MISSING:
            status = "missing_in_both"
        elif a is _MISSING:
            status = "missing_in_base"
        elif b is _MISSING:
            status = "missing_in_candidate"
        elif not _same_container_ancestry(left.value, right.value, path):
            status = "ancestor_type_changed"
        elif _kind(a) != _kind(b):
            status = "type_changed"
        elif _kind(a) in ("array", "object"):
            status = "non_scalar_target"
        else:
            status = "masked_equal" if a == b else "masked_changed"
            applied.add(path)
        statuses[path] = status
    return statuses, applied


def _budget(limit: Optional[int], structural: int, scope_ok: bool = True) -> dict[str, Any]:
    if limit is None:
        return {"status": "not_requested", "limit": None, "observed_structural_changes": None}
    if isinstance(limit, bool) or not isinstance(limit, int) or not 0 <= limit <= MAX_NODES * 2:
        raise SnapshotError("structural budget must be a bounded nonnegative integer")
    if not scope_ok:
        return {"status": "inconclusive", "limit": limit, "observed_structural_changes": structural}
    return {
        "status": "within_budget" if structural <= limit else "exceeds_budget",
        "limit": limit, "observed_structural_changes": structural,
    }


class _JsonDiff:
    def __init__(self, show_paths: bool, applied: set[tuple[str, ...]]) -> None:
        self.show_paths = show_paths
        self.applied = applied
        self.ids: dict[tuple[str, ...], str] = {}
        self.counts = {name: 0 for name in CATEGORIES}
        self.changes: list[dict[str, Any]] = []
        self.compared = 0
        self.omitted = 0
        self.hidden_long_paths = 0

    def slot(self, path: tuple[str, ...]) -> dict[str, Any]:
        if path not in self.ids:
            self.ids[path] = f"path-{len(self.ids) + 1}"
        result: dict[str, Any] = {"path_id": self.ids[path]}
        if self.show_paths:
            pointer = _pointer(path)
            if len(pointer) <= MAX_POINTER_CHARS:
                result["pointer"] = pointer
            else:
                self.hidden_long_paths += 1
                result["pointer_omitted"] = True
        return result

    def change(self, category: str, path: tuple[str, ...], a: Any, b: Any) -> None:
        self.counts[category] += 1
        if len(self.changes) >= MAX_ROWS:
            self.omitted += 1
            return
        self.changes.append(dict(self.slot(path), category=category,
                                 base_type=None if a is _MISSING else _kind(a),
                                 candidate_type=None if b is _MISSING else _kind(b)))

    def walk(self, a: Any, b: Any, path: tuple[str, ...]) -> None:
        self.compared += 1
        if path in self.applied:
            return
        ak, bk = _kind(a), _kind(b)
        if ak != bk:
            self.change("type_changed", path, a, b)
        elif ak == "object":
            for key in sorted(set(a) | set(b)):
                child = path + (key,)
                if key not in a:
                    self.change("key_added", child, _MISSING, b[key])
                elif key not in b:
                    self.change("key_removed", child, a[key], _MISSING)
                else:
                    self.walk(a[key], b[key], child)
        elif ak == "array":
            overlap = min(len(a), len(b))
            for index in range(overlap):
                self.walk(a[index], b[index], path + (str(index),))
            for index in range(overlap, len(a)):
                self.change("array_item_removed", path + (str(index),), a[index], _MISSING)
            for index in range(overlap, len(b)):
                self.change("array_item_added", path + (str(index),), _MISSING, b[index])
        elif a != b:
            self.change("value_changed", path, a, b)


def compare_json(
    base: Snapshot, candidate: Snapshot, *, masks: Optional[list[str]] = None,
    show_paths: bool = False, max_structural_changes: Optional[int] = None,
) -> dict[str, Any]:
    """Compare parse_json results. Counts are exact despite capped detail rows."""
    status_by_path, applied = _mask_targets(base, candidate, masks or [])
    diff = _JsonDiff(show_paths, applied)
    diff.walk(base.value, candidate.value, ())
    mask_rows = [dict(diff.slot(path), status=status) for path, status in status_by_path.items()]
    changed_masks = sum(status == "masked_changed" for status in status_by_path.values())
    scope_ok = len(applied) == len(status_by_path)
    structural = sum(diff.counts[key] for key in STRUCTURAL)
    total = sum(diff.counts.values())
    if total:
        status = "differences"
    elif not scope_ok:
        status = "equal_with_unapplied_masks"
    elif changed_masks:
        status = "equal_after_masks"
    else:
        status = "identical"
    return {
        "schema_version": 1, "mode": "json", "advisory_only": True,
        "status": status, "comparison_complete": True, "base_nodes": base.nodes,
        "candidate_nodes": candidate.nodes, "compared_positions": diff.compared,
        "structural_changes": structural, "value_changes": diff.counts["value_changed"],
        "counts": diff.counts, "changes": diff.changes, "omitted_change_rows": diff.omitted,
        "mask_scope_complete": scope_ok, "mask_requested": len(status_by_path),
        "mask_applied": len(applied), "masked_changed_values": changed_masks,
        "mask_results": mask_rows, "show_paths": show_paths,
        "omitted_long_path_views": diff.hidden_long_paths,
        "budget": _budget(max_structural_changes, structural, scope_ok),
        "interpretation": JSON_NOTE, "privacy": PRIVACY,
    }


_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\Z")
_ENV_ASSIGN = re.compile(r"^[ \t]*(?:export[ \t]+)?(?P<key>[A-Za-z_][A-Za-z0-9_]*)[ \t]*=[ \t]*")


def _dotenv_lines(data: bytes) -> list[str]:
    text = _decode(data).replace("\r\n", "\n")
    if "\r" in text or any(ord(ch) < 32 and ch not in "\t\n" for ch in text):
        raise SnapshotError("dotenv contains unsupported control characters or bare CR")
    if text.count("\n") > MAX_ENV_LINES:
        raise SnapshotError("dotenv exceeds the supported line limit")
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if len(lines) > MAX_ENV_LINES:
        raise SnapshotError("dotenv exceeds the supported line limit")
    return lines


def _quoted_end(text: str, quote: str, start: int) -> Optional[int]:
    pos = start
    while pos < len(text):
        ch = text[pos]
        if ch == "\\" and pos + 1 < len(text) and text[pos + 1] in ("\\", quote):
            pos += 2
            continue
        if ch == quote:
            return pos
        pos += 1
    return None


def _quoted_value(lines: list[str], i: int, start: int) -> int:
    quote = lines[i][start]
    first = i
    column = start + 1
    while i < len(lines):
        end = _quoted_end(lines[i], quote, column)
        if end is not None:
            tail = lines[i][end + 1:].strip(" \t")
            if tail and not tail.startswith("#"):
                raise _error_at(i + 1, "unsupported text after closing quote")
            return i
        # A trailing backslash can mean continuation under another grammar.
        # Reject this ambiguous form; ordinary literal multiline values work.
        if lines[i].endswith("\\"):
            raise _error_at(i + 1, "backslash continuation in quoted values is unsupported")
        i += 1
        column = 0
    raise _error_at(first + 1, "unterminated quoted value")


def parse_dotenv(data: bytes) -> EnvInventory:
    """Read only literal assigned key names and physical line numbers.

    Does not decode values, interpolate variables, execute shell syntax, or read
    a process environment. Multiline quoted values do not create extra keys.
    """
    lines = _dotenv_lines(data)
    keys: dict[str, int] = {}
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.lstrip(" \t")
        if not stripped or stripped.startswith("#"):
            i += 1
            continue
        match = _ENV_ASSIGN.match(line)
        if match is None:
            raise _error_at(i + 1, "expected a literal KEY=VALUE assignment")
        key = match["key"]
        if len(key) > MAX_KEY_CHARS or _ENV_NAME.fullmatch(key) is None:
            raise _error_at(i + 1, "unsupported key identifier")
        if key in keys:
            raise _error_at(i + 1, "duplicate key assignment")
        if len(keys) >= MAX_ENV_KEYS:
            raise SnapshotError("dotenv exceeds the supported key limit")
        keys[key] = i + 1
        column = match.end()
        if column < len(line) and line[column] in ('"', "'"):
            i = _quoted_value(lines, i, column)
        else:
            # Unquoted comments start at the beginning of the value or after
            # horizontal whitespace. No shell concatenation/escape parsing.
            value = line[column:]
            marker = re.search(r"(?:^|[ \t])#", value)
            if marker:
                value = value[:marker.start()]
            if "'" in value or '"' in value:
                raise _error_at(i + 1, "embedded unquoted quotes are unsupported")
            if value.rstrip(" \t").endswith("\\"):
                raise _error_at(i + 1, "backslash continuation is unsupported")
        i += 1
    return EnvInventory(tuple(sorted(keys.items())), len(lines))


def compare_dotenv(
    base: EnvInventory, candidate: EnvInventory, *, show_keys: bool = False,
    max_structural_changes: Optional[int] = None,
) -> dict[str, Any]:
    """Compare literal case-sensitive key inventories, not values."""
    a, b = dict(base.keys), dict(candidate.keys)
    counts = {"key_added": 0, "key_removed": 0, "key_present_in_both": 0}
    changes: list[dict[str, Any]] = []
    omitted = 0
    for key in sorted(set(a) | set(b)):
        if key in a and key in b:
            counts["key_present_in_both"] += 1
            continue
        status = "key_added" if key in b else "key_removed"
        counts[status] += 1
        if len(changes) >= MAX_ROWS:
            omitted += 1
            continue
        row = {
            "key_id": f"key-{len(changes) + 1}", "category": status,
            "base_line": a.get(key), "candidate_line": b.get(key),
        }
        if show_keys:
            row["key"] = key
        changes.append(row)
    structural = counts["key_added"] + counts["key_removed"]
    return {
        "schema_version": 1, "mode": "dotenv", "advisory_only": True,
        "status": "key_drift" if structural else "same_key_inventory",
        "comparison_complete": True, "base_keys": len(a), "candidate_keys": len(b),
        "base_lines": base.line_count, "candidate_lines": candidate.line_count,
        "structural_changes": structural, "counts": counts, "changes": changes,
        "omitted_change_rows": omitted, "show_keys": show_keys,
        "budget": _budget(max_structural_changes, structural),
        "interpretation": ENV_NOTE, "privacy": PRIVACY,
    }


def _render(result: dict[str, Any]) -> str:
    lines = []
    if result["mode"] == "json":
        lines.append(
            f"JSON snapshot: {result['status']}; {result['structural_changes']} structural change(s), "
            f"{result['value_changes']} value change(s)."
        )
        lines.append(
            f"Volatile masks: {result['mask_applied']}/{result['mask_requested']} applied; "
            f"{result['masked_changed_values']} changed value(s) intentionally ignored."
        )
        if not result["mask_scope_complete"]:
            lines.append("Some requested masks were not applied; their targets were compared where present.")
        for row in result["mask_results"][:5]:
            label = json.dumps(row["pointer"], ensure_ascii=True) if "pointer" in row else row["path_id"]
            lines.append(f"- mask {label}: {row['status']}.")
        if len(result["mask_results"]) > 5:
            lines.append("Showing 5 mask results; use --json for the remaining masks.")
        for row in result["changes"][:10]:
            label = json.dumps(row["pointer"], ensure_ascii=True) if "pointer" in row else row["path_id"]
            lines.append(
                f"- {row['category']}: {label} ({row['base_type'] or 'missing'} -> "
                f"{row['candidate_type'] or 'missing'})."
            )
    else:
        lines.append(f"Dotenv: {result['base_keys']} -> {result['candidate_keys']} assigned keys; {result['status']}.")
        lines.append(
            f"Added: {result['counts']['key_added']}; removed: {result['counts']['key_removed']}. "
            "Values were not compared."
        )
        for row in result["changes"][:10]:
            label = json.dumps(row["key"], ensure_ascii=True) if "key" in row else row["key_id"]
            where = (
                f"base line {row['base_line']}" if row["base_line"] is not None
                else f"candidate line {row['candidate_line']}"
            )
            lines.append(f"- {row['category']}: {label}, {where}.")
    if len(result["changes"]) > 10:
        lines.append("Showing 10 retained changes; use --json for further retained details.")
    if result["omitted_change_rows"]:
        lines.append(f"Additional omitted detail rows: {result['omitted_change_rows']}. Counts include them.")
    for name, number in result["counts"].items():
        if number:
            lines.append(f"{name}: {number}.")
    budget = result["budget"]
    if budget["status"] != "not_requested":
        lines.append(f"Advisory structural budget: {budget['status']} (limit {budget['limit']}).")
    lines.extend([result["interpretation"], result["privacy"]])
    return "\n".join(lines)


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(2, "coverwhy-snapshots: invalid arguments; see --help\n")


def main(argv: Optional[list[str]] = None) -> int:
    parser = _Parser(prog="coverwhy-snapshots", description="Compare saved JSON snapshots or dotenv key inventories.")
    sub = parser.add_subparsers(dest="mode", required=True)
    for mode in ("json", "dotenv"):
        option = sub.add_parser(mode)
        option.add_argument("base")
        option.add_argument("candidate")
        option.add_argument("--json", action="store_true", dest="json_output")
        option.add_argument("--max-structural-changes", type=int)
        if mode == "json":
            option.add_argument("--mask", action="append", default=[], help="literal JSON pointer to a volatile scalar")
            option.add_argument("--show-paths", action="store_true", help="include untrusted JSON pointers (private)")
        else:
            option.add_argument("--show-keys", action="store_true", help="include untrusted dotenv keys (private)")
    args = parser.parse_args(argv)
    try:
        if args.base == args.candidate == "-":
            raise SnapshotError("only one input can come from stdin")
        if args.mode == "json":
            a = parse_json(_read(args.base))
            b = parse_json(_read(args.candidate))
            result = compare_json(a, b, masks=args.mask, show_paths=args.show_paths,
                                  max_structural_changes=args.max_structural_changes)
        else:
            ea = parse_dotenv(_read(args.base))
            eb = parse_dotenv(_read(args.candidate))
            result = compare_dotenv(ea, eb, show_keys=args.show_keys,
                                    max_structural_changes=args.max_structural_changes)
    except SnapshotError as exc:
        print("coverwhy-snapshots: " + str(exc), file=sys.stderr)
        return 2
    output = json.dumps(result, ensure_ascii=True, indent=2) if args.json_output else _render(result)
    try:
        print(output, flush=True)
    except BrokenPipeError:
        with open(os.devnull, "w", encoding="utf-8") as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
