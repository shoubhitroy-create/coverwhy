"""Offline locale resource completeness and explicit placeholder-contract comparisons.

No translations are generated, no runtime localization behavior inferred, and
no source files or referenced paths are discovered. Translation text and
placeholder names are never printed. Optional key arrays are private.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import suppress
from dataclasses import dataclass, field
import errno
import json
import os
import re
import stat
import sys
from typing import Any, NoReturn, Optional, Sequence

MAX_BYTES = 4 * 1024 * 1024
MAX_TOTAL_BYTES = 32 * 1024 * 1024
MAX_NODES = 40_000
MAX_TOTAL_NODES = 200_000
MAX_COMPARISON_NODES = 100_000
MAX_REPORT_DETAILS = 4_000
MAX_PRIVATE_KEY_CHARS = 200_000
MAX_DEPTH = 32
MAX_STRING = 65_536
MAX_LOCALES = 16
MAX_PLURAL_MESSAGES = 2_000
MAX_TOTAL_PLURAL_CATEGORY_CHECKS = 80_000
_URL = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")
_LABEL = re.compile(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]{1,8}){0,4}\Z", re.ASCII)
_SCOPE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z", re.ASCII)
_NAMED = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]{0,127})\}", re.ASCII)
_PRINTF = re.compile(r"%(?:([1-9][0-9]{0,2})\$)?([sdifuxXoc])", re.ASCII)
_CATEGORIES = ("zero", "one", "two", "few", "many", "other")
_LIMITS = [
    "Explicit saved resource files and user-labeled scopes only. Runtime namespaces, locale rules, fallback resolution and file freshness are not verified.",
    "Missing, extra, empty and incompatible tree shapes describe recorded keys, not translation quality or user-visible behavior.",
    "Placeholder parity covers only the declared simple grammar. Unknown/ambiguous syntax is inconclusive, never a pass.",
    "Plural expectations are supplied by the caller; no CLDR/ICU grammar or locale rules are inferred.",
    "Fallback-reference equality is a review candidate, not proof of a fallback being used or a translation being wrong.",
    "Raw strings and placeholder names are withheld. Review even counts, explicit labels and optional private keys before sharing.",
]

Key = tuple[str, ...]
Contract = Counter[tuple[str, Any]]


class LocaleInputError(ValueError):
    """Curated error without resource keys, paths, placeholder names or texts."""


@dataclass(frozen=True)
class Node:
    record: int
    kind: str
    text: Optional[str] = field(repr=False)


@dataclass(frozen=True)
class Locale:
    nodes: dict[Key, Node] = field(repr=False)
    byte_count: int


@dataclass(frozen=True)
class PluralSpec:
    messages: frozenset[Key] = field(repr=False)
    expected: dict[str, tuple[str, ...]]


@dataclass(frozen=True)
class Fallback:
    reference: Locale = field(repr=False)
    approved: dict[str, frozenset[Key]] = field(repr=False)


@dataclass(frozen=True)
class Audit:
    output: dict[str, Any]
    source_states: dict[Key, str] = field(repr=False)
    placeholder_states: dict[Key, str] = field(repr=False)
    plural_states: dict[Key, str] = field(repr=False)
    unapproved_reference_equal: frozenset[Key] = field(repr=False)


@dataclass
class _DetailBudget:
    """A single shared retained-detail budget for every locale/side."""
    private: bool
    retained: int = 0
    omitted: int = 0
    private_chars: int = 0

    def take(self, cost: int = 1, keys: tuple[Key, ...] = ()) -> bool:
        if self.retained + cost > MAX_REPORT_DETAILS:
            self.omitted += cost
            return False
        chars = sum(len(json.dumps(list(key), ensure_ascii=True)) for key in keys) if self.private else 0
        if self.private_chars + chars > MAX_PRIVATE_KEY_CHARS:
            self.omitted += cost
            return False
        self.retained += cost
        self.private_chars += chars
        return True

    def summary(self) -> dict[str, int]:
        return {"retained_detail_rows": self.retained, "omitted_detail_rows": self.omitted,
                "detail_row_limit": MAX_REPORT_DETAILS, "retained_private_key_chars": self.private_chars,
                "private_key_char_limit": MAX_PRIVATE_KEY_CHARS}



def _label(value: str) -> str:
    if not isinstance(value, str) or not _LABEL.fullmatch(value):
        raise LocaleInputError("use a short explicit language label such as en or pt-BR")
    return value.lower()


def _scope(value: str) -> str:
    if not isinstance(value, str) or not _SCOPE.fullmatch(value):
        raise LocaleInputError("use an explicit non-sensitive ASCII scope label")
    return value


def _key_component(value: Any) -> str:
    if not isinstance(value, str) or not value or len(value) > 256 or any(
        ord(c) < 32 or 0xd800 <= ord(c) <= 0xdfff for c in value
    ):
        raise LocaleInputError("resource key component is empty, malformed or exceeds its length limit")
    return value


def _key_path(value: Any) -> Key:
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_DEPTH:
        raise LocaleInputError("configured resource key must be a nonempty component array")
    return tuple(_key_component(component) for component in value)


def _read(path: str) -> str:
    if not path or _URL.match(path) or path.replace("\\", "/").startswith(("//", "/??/")):
        raise LocaleInputError("select an explicit local regular JSON resource file")
    try:
        before = os.lstat(path)
        if not stat.S_ISREG(before.st_mode) or getattr(before, "st_file_attributes", 0) & getattr(
            stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0
        ):
            raise LocaleInputError("select a regular file, not a link or device")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
        if before.st_size > MAX_BYTES:
            raise LocaleInputError("resource input exceeds the size limit")
        with os.fdopen(os.open(path, flags), "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(before, opened):
                raise LocaleInputError("resource input changed while opening")
            raw = stream.read(MAX_BYTES + 1)
            end = os.fstat(stream.fileno())
            if (opened.st_size, opened.st_mtime_ns, opened.st_ctime_ns) != (end.st_size, end.st_mtime_ns, end.st_ctime_ns):
                raise LocaleInputError("resource input changed while reading")
    except LocaleInputError:
        raise
    except (OSError, ValueError):
        raise LocaleInputError("cannot read local resource file; check path and permission") from None
    if len(raw) > MAX_BYTES:
        raise LocaleInputError("resource input exceeds the size limit")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise LocaleInputError("resource input must be UTF-8 JSON") from None


def _size(text: str) -> int:
    if len(text) > MAX_BYTES:
        raise LocaleInputError("resource input exceeds the size limit")
    try:
        result = len(text.encode("utf-8"))
    except UnicodeEncodeError:
        raise LocaleInputError("resource input is not valid Unicode text") from None
    if result > MAX_BYTES:
        raise LocaleInputError("resource input exceeds the size limit")
    return result


def _preflight(text: str) -> None:
    depth = structure = 0
    quoted = escaped = False
    for char in text:
        if quoted:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
            continue
        if char == '"':
            quoted = True
        elif char in "[{":
            depth += 1
            structure += 1
        elif char in "]}":
            depth -= 1
        elif char in ",:":
            structure += 1
        if depth < 0 or depth > MAX_DEPTH + 1 or structure > MAX_NODES * 3:
            raise LocaleInputError("resource JSON is malformed or exceeds structural limits")


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise LocaleInputError("resource JSON contains duplicate object keys")
        result[key] = value
    return result


def _integer(value: str) -> int:
    if len(value) > 10:
        raise LocaleInputError("numeric configuration field exceeds its limit")
    return int(value)


def _no_number(_: str) -> NoReturn:
    raise LocaleInputError("unsupported numeric resource/configuration field")


def _json(text: str) -> dict[str, Any]:
    _size(text)
    _preflight(text)
    try:
        result = json.loads(text, object_pairs_hook=_unique, parse_constant=_no_number,
                            parse_int=_integer, parse_float=_no_number)
    except LocaleInputError:
        raise
    except (ValueError, RecursionError, OverflowError):
        raise LocaleInputError("invalid resource JSON") from None
    if not isinstance(result, dict):
        raise LocaleInputError("resource JSON must contain an object")
    return result


def parse_locale(text: str) -> Locale:
    obj = _json(text)
    nodes: dict[Key, Node] = {}
    # Iterative preorder in input object order; key references include groups.
    pending: list[tuple[Key, Any]] = [((), obj)]
    number = 0
    while pending:
        path, value = pending.pop()
        if len(path) > MAX_DEPTH:
            raise LocaleInputError("resource tree exceeds its depth limit")
        if path:
            number += 1
            if number > MAX_NODES:
                raise LocaleInputError("resource tree exceeds its node limit")
        if isinstance(value, dict):
            if path:
                nodes[path] = Node(number, "object", None)
            if len(value) + len(pending) + number > MAX_NODES:
                raise LocaleInputError("resource tree exceeds its node limit")
            pending.extend((path + (_key_component(key),), val) for key, val in reversed(list(value.items())))
        elif isinstance(value, str):
            if len(value) > MAX_STRING or any(0xd800 <= ord(c) <= 0xdfff or c == "\0" for c in value):
                raise LocaleInputError("translation string is malformed or exceeds its length limit")
            nodes[path] = Node(number, "string", value)
        else:
            raise LocaleInputError("resource values must be nested objects or strings (arrays/null/numbers are unsupported)")
    return Locale(nodes, _size(text))


def read_locale(path: str) -> Locale:
    return parse_locale(_read(path))


def _subtree(root: Key, path: Key) -> bool:
    return path[:len(root)] == root


def _under(path: Key, roots: set[Key] | frozenset[Key]) -> bool:
    return any(path[:i] in roots for i in range(1, len(path) + 1))


def parse_plural_spec(text: str) -> PluralSpec:
    obj = _json(text)
    if set(obj) != {"schema_version", "messages", "expected_categories"} or type(obj["schema_version"]) is not int or obj["schema_version"] != 1:
        raise LocaleInputError("plural specification requires schema version 1, messages and expected_categories")
    messages = obj["messages"]
    expected = obj["expected_categories"]
    if not isinstance(messages, list) or len(messages) > MAX_PLURAL_MESSAGES or not isinstance(expected, dict) or len(expected) > MAX_LOCALES + 1:
        raise LocaleInputError("plural specification exceeds its limits or is malformed")
    keys: set[Key] = set()
    for value in messages:
        path = _key_path(value)
        if len(path) >= MAX_DEPTH:
            raise LocaleInputError("plural message path must leave room for a category component")
        if path in keys:
            raise LocaleInputError("plural specification contains duplicate message paths")
        keys.add(path)
    if any(any(path[:i] in keys for i in range(1, len(path))) for path in keys):
        raise LocaleInputError("plural message paths overlap")
    labels = {}
    for raw_label, cats in expected.items():
        label = _label(raw_label)
        if label in labels or not isinstance(cats, list) or not cats or len(cats) > len(_CATEGORIES):
            raise LocaleInputError("plural category expectations are ambiguous or malformed")
        if any(not isinstance(cat, str) or cat not in _CATEGORIES for cat in cats) or len(set(cats)) != len(cats):
            raise LocaleInputError("plural category expectations must be unique explicit category names")
        labels[label] = tuple(cat for cat in _CATEGORIES if cat in cats)
    return PluralSpec(frozenset(keys), labels)


def parse_approvals(text: str) -> dict[str, frozenset[Key]]:
    obj = _json(text)
    if set(obj) != {"schema_version", "approved_fallbacks"} or type(obj["schema_version"]) is not int or obj["schema_version"] != 1:
        raise LocaleInputError("fallback approval file requires schema version 1 and approved_fallbacks")
    value = obj["approved_fallbacks"]
    if not isinstance(value, dict) or len(value) > MAX_LOCALES:
        raise LocaleInputError("fallback approval file has unsupported structure")
    result = {}
    total = 0
    for raw_label, paths in value.items():
        label = _label(raw_label)
        if label in result or not isinstance(paths, list) or len(paths) > MAX_NODES:
            raise LocaleInputError("fallback approval list is malformed or ambiguous")
        keys = frozenset(_key_path(path) for path in paths)
        if len(keys) != len(paths):
            raise LocaleInputError("fallback approval list has duplicate resource keys")
        result[label] = keys
        total += len(keys)
        if total > MAX_TOTAL_NODES:
            raise LocaleInputError("fallback approval list exceeds its total limit")
    return result


def _contract(text: str, style: str, plural: bool = False) -> tuple[Optional[Contract], str]:
    """A deliberately small non-ICU grammar; no partial parsing success."""
    if style not in ("named", "printf", "both"):
        raise LocaleInputError("choose named, printf or both placeholder grammar")
    # ICU apostrophe/elision, backslash escaping, i18next double braces and
    # shell-template syntax have ambiguous meanings for different engines.
    if re.search(r"['\\$][{}%]|[{}%]['\\]|\{\{|\}\}", text) or plural and "#" in text:
        return None, "ambiguous_escape_or_plural_syntax"
    result: Contract = Counter()
    i = 0
    printf_mode = ""
    next_position = 1
    positions: set[int] = set()
    while i < len(text):
        c = text[i]
        if c == "{":
            match = _NAMED.match(text, i)
            if style == "printf" or match is None:
                return None, "unsupported_named_or_icu_syntax"
            result[("named", match[1])] += 1
            i = match.end()
        elif c == "}":
            return None, "unsupported_named_or_icu_syntax"
        elif c == "%":
            if style == "named":
                return None, "unsupported_printf_or_percent_syntax"
            if text.startswith("%%", i):
                i += 2
                continue
            match = _PRINTF.match(text, i)
            if match is None:
                return None, "unsupported_printf_or_percent_syntax"
            mode = "positional" if match[1] else "sequential"
            if printf_mode and mode != printf_mode:
                return None, "mixed_printf_addressing"
            printf_mode = mode
            position = int(match[1]) if match[1] else next_position
            if position > 512:
                return None, "unsupported_printf_position"
            positions.add(position)
            result[("printf", (position, match[2]))] += 1
            next_position += 1
            i = match.end()
        else:
            i += 1
    if printf_mode == "positional" and positions and positions != set(range(1, max(positions) + 1)):
        return None, "noncontiguous_printf_positions"
    if len({kind for kind, _ in result}) > 1:
        return None, "mixed_placeholder_families"
    if sum(result.values()) > 4096:
        return None, "placeholder_count_limit"
    # Explicit positional reuse with incompatible types is not a safe contract.
    printf_types: dict[int, set[str]] = {}
    for family, identifier in result:
        if family == "printf":
            position, type_code = identifier
            printf_types.setdefault(position, set()).add(type_code)
    if any(len(types) > 1 for types in printf_types.values()):
        return None, "inconsistent_printf_position_types"
    return result, "parsed"


def _placeholder(source: Optional[Node], target: Optional[Node], style: str, *, plural: bool = False) -> dict[str, Any]:
    if source is None or target is None or source.text is None or target.text is None or not source.text.strip() or not target.text.strip():
        return {"status": "not_compared_missing_or_empty"}
    left, lwhy = _contract(source.text, style, plural)
    right, rwhy = _contract(target.text, style, plural)
    if left is None or right is None:
        return {"status": "inconclusive", "source_grammar": lwhy, "target_grammar": rwhy}
    return {"status": "matched" if left == right else "mismatch",
            "source_occurrences": sum(left.values()), "target_occurrences": sum(right.values()),
            "missing_occurrences": sum((left - right).values()), "unexpected_occurrences": sum((right - left).values())}


def _view(path: Key, a: Optional[Node], b: Optional[Node], private: bool) -> dict[str, Any]:
    out: dict[str, Any] = {"source_record": a.record if a else None, "target_record": b.record if b else None}
    if private:
        out["private_key_components"] = list(path)
    return out


def _tree_conflicts(a: Locale, b: Locale, excluded: frozenset[Key] = frozenset()) -> dict[Key, tuple[Node, Node]]:
    return {path: (node, b.nodes[path]) for path, node in a.nodes.items()
            if path in b.nodes and node.kind != b.nodes[path].kind and not _under(path, excluded)}


def _leafs(locale: Locale, excluded: frozenset[Key]) -> dict[Key, Node]:
    return {path: node for path, node in locale.nodes.items() if node.kind == "string" and not _under(path, excluded)}


def _locale_stats(locale: Locale) -> dict[str, int]:
    return {"recorded_string_keys": sum(n.kind == "string" for n in locale.nodes.values()),
            "recorded_group_keys": sum(n.kind == "object" for n in locale.nodes.values()),
            "empty_string_keys": sum(n.text is not None and not n.text.strip() for n in locale.nodes.values())}


def _plural_states(locale: Locale, spec: PluralSpec, label: str) -> tuple[dict[Key, str], list[dict[str, Any]]]:
    expected = spec.expected.get(label)
    if expected is None:
        raise LocaleInputError("plural specification lacks explicit category expectations for a selected locale")
    states: dict[Key, str] = {}
    rows = []
    # Group direct children once; no O(messages * all nodes) scans.
    children: dict[Key, dict[str, Node]] = {}
    for path, node in locale.nodes.items():
        if path[:-1] in spec.messages:
            children.setdefault(path[:-1], {})[path[-1]] = node
    for path in sorted(spec.messages):
        parent = locale.nodes.get(path)
        actual = children.get(path, {})
        ancestor_conflict = any(locale.nodes.get(path[:i]) is not None and locale.nodes[path[:i]].kind == "string"
                                for i in range(1, len(path)))
        parent_shape_ok = not ancestor_conflict and (parent is None or parent.kind == "object")
        missing, empty, conflict = [], [], []
        for cat in expected:
            category_path = path + (cat,)
            child = actual.get(cat)
            if not parent_shape_ok or child is not None and child.kind != "string":
                states[category_path] = "shape_conflict"
                conflict.append(cat)
            elif child is None:
                states[category_path] = "missing"
                missing.append(cat)
            elif child.text is not None and not child.text.strip():
                states[category_path] = "empty"
                empty.append(cat)
            else:
                states[category_path] = "present"
        rows.append({"path": path, "record": parent.record if parent else None,
                     "parent_status": "shape_conflict" if not parent_shape_ok else ("missing" if parent is None else "object"),
                     "expected_categories": list(expected), "missing_categories": missing, "empty_categories": empty,
                     "shape_conflict_categories": conflict,
                     "unexpected_category_count": len(actual.keys() - set(expected))})
    return states, rows


def _reference_candidates(source: Locale, target: Locale, target_label: str, paths: set[Key],
                          fallback: Optional[Fallback]) -> tuple[Optional[dict[str, Any]], frozenset[Key]]:
    if fallback is None:
        return None, frozenset()
    approval = fallback.approved.get(target_label)
    if approval is None:
        raise LocaleInputError("fallback approval file lacks a selected target locale (use an explicit empty list if none approved)")
    equal = set()
    absent = empty = inspected = 0
    for path in paths:
        node, ref = target.nodes.get(path), fallback.reference.nodes.get(path)
        if node is None or node.kind != "string" or node.text is None or not node.text.strip():
            continue
        if ref is None or ref.kind != "string":
            absent += 1
            continue
        if ref.text is None or not ref.text.strip():
            empty += 1
            continue
        inspected += 1
        if node.text == ref.text:
            equal.add(path)
    unapproved = frozenset(equal - approval)
    return {"compared_nonempty_reference_texts": inspected, "missing_or_incompatible_reference_keys": absent,
            "empty_reference_keys": empty, "approved_reference_equal_count": len(equal & approval),
            "unapproved_reference_equal_count": len(unapproved)}, unapproved


def audit_locale(source: Locale, target: Locale, source_label: str, target_label: str, scope: str,
                 *, style: str = "both", plurals: Optional[PluralSpec] = None,
                 fallback: Optional[Fallback] = None, private: bool = False,
                 _details: Optional[_DetailBudget] = None) -> Audit:
    source_label, target_label, scope = _label(source_label), _label(target_label), _scope(scope)
    if source_label == target_label:
        raise LocaleInputError("source and target locale labels must differ")
    if style not in ("named", "printf", "both"):
        raise LocaleInputError("choose named, printf or both placeholder grammar")
    detail = _details if _details is not None else _DetailBudget(private)
    omitted_findings = omitted_conflicts = omitted_plural_messages = omitted_plural_contracts = 0
    excluded = plurals.messages if plurals else frozenset()
    a, b = _leafs(source, excluded), _leafs(target, excluded)
    conflicts = _tree_conflicts(source, target, excluded)
    conflict_paths = set(conflicts)
    states: dict[Key, str] = {}
    placeholders: dict[Key, str] = {}
    counts = dict.fromkeys(("present", "missing", "empty", "tree_conflict", "extra"), 0)
    ph_counts: dict[str, int] = {}
    findings = []
    for path, node in a.items():
        other = b.get(path)
        state = ("tree_conflict" if _under(path, conflict_paths) else "missing" if other is None else
                 "empty" if other.text is not None and not other.text.strip() else "present")
        states[path] = state
        counts[state] += 1
        contract = _placeholder(node, other, style) if state != "tree_conflict" else {"status": "not_compared_tree_conflict"}
        status = contract["status"]
        placeholders[path] = status
        ph_counts[status] = ph_counts.get(status, 0) + 1
        if state != "present" or status != "matched":
            if detail.take(keys=(path,)):
                findings.append({"key_status": state, **_view(path, node, other, private), "placeholder_contract": contract})
            else:
                omitted_findings += 1
    for path in sorted(b.keys() - a.keys(), key=lambda key: b[key].record):
        if _under(path, conflict_paths):
            continue
        counts["extra"] += 1
        if detail.take(keys=(path,)):
            findings.append({"key_status": "extra", **_view(path, None, b[path], private)})
        else:
            omitted_findings += 1
    conflict_rows = []
    for path, (left_node, right_node) in conflicts.items():
        if detail.take(keys=(path,)):
            conflict_rows.append(_view(path, left_node, right_node, private) |
                                 {"source_type": left_node.kind, "target_type": right_node.kind})
        else:
            omitted_conflicts += 1
    plural_rows = []
    source_plural: dict[Key, str] = {}
    target_plural: dict[Key, str] = {}
    if plurals:
        source_plural, sp_rows = _plural_states(source, plurals, source_label)
        target_plural, tp_rows = _plural_states(target, plurals, target_label)
        for left, right in zip(sp_rows, tp_rows):
            path = left["path"]
            del left["path"]
            del right["path"]
            key_statuses = []
            cat_paths = tuple(path + (cat,) for cat in right["expected_categories"])
            retain_plural = detail.take(1 + len(cat_paths), keys=(path,) + cat_paths)
            if not retain_plural:
                omitted_plural_messages += 1
                omitted_plural_contracts += len(cat_paths)
            for cat in right["expected_categories"]:
                key = path + (cat,)
                s, t = source.nodes.get(key), target.nodes.get(key)
                contract = (_placeholder(s, t, style, plural=True) if key in source_plural and
                            source_plural[key] == target_plural[key] == "present"
                            else {"status": "not_compared_no_shared_nonempty_category_reference"})
                placeholders[key] = contract["status"]
                ph_counts[contract["status"]] = ph_counts.get(contract["status"], 0) + 1
                if retain_plural:
                    key_statuses.append({"category": cat, **_view(key, s, t, private), "placeholder_contract": contract})
            if retain_plural:
                plural_result: dict[str, Any] = {"source": left, "target": right, "category_contracts": key_statuses}
                if private:
                    plural_result["private_key_components"] = list(path)
                plural_rows.append(plural_result)
    fallback_paths = {path for path, state in states.items() if state == "present"} | {
        path for path, state in target_plural.items() if state == "present"
    }
    ref_summary, ref_equal = _reference_candidates(source, target, target_label, fallback_paths, fallback)
    if ref_summary is not None:
        ref_rows = []
        for path in sorted(ref_equal):
            if detail.take(keys=(path,)):
                ref_rows.append(_view(path, source.nodes.get(path), target.nodes.get(path), private))
        ref_summary["unapproved_reference_equal_records"] = ref_rows
        ref_summary["omitted_unapproved_reference_equal_rows"] = len(ref_equal) - len(ref_rows)
    result: dict[str, Any] = {"source_label": source_label, "target_label": target_label, "scope_label": scope, "scope_verified": False,
              "source": _locale_stats(source), "target": _locale_stats(target),
              "nonplural_key_counts": counts, "placeholder_contract_counts": ph_counts,
              "tree_type_conflicts": conflict_rows, "tree_type_conflict_count": len(conflicts),
              "omitted_tree_type_conflict_rows": omitted_conflicts,
              "finding_count": len(findings) + omitted_findings, "omitted_finding_rows": omitted_findings,
              "findings": sorted(findings, key=lambda row: (
                  row["source_record"] is None, row["source_record"] or row["target_record"])),
              "plural_requested": plurals is not None, "plural_messages": plural_rows,
              "omitted_plural_message_rows": omitted_plural_messages,
              "omitted_plural_category_contract_rows": omitted_plural_contracts,
              "source_plural_counts": dict(Counter(source_plural.values())),
              "target_plural_counts": dict(Counter(target_plural.values())),
              "fallback_reference": ref_summary}
    return Audit(result, states, placeholders, target_plural, ref_equal)


def _transition(a: dict[Key, str], b: dict[Key, str]) -> dict[str, Any]:
    counts: Counter[str] = Counter()
    for key in a.keys() & b.keys():
        if a[key] != b[key]:
            counts[a[key] + "_to_" + b[key]] += 1
    return {"comparable_existing_keys": len(a.keys() & b.keys()), "state_transitions": dict(sorted(counts.items())),
            "new_source_scope_keys": len(b.keys() - a.keys()),
            "new_source_scope_missing": sum(b[key] == "missing" for key in b.keys() - a.keys()),
            "new_source_scope_empty": sum(b[key] == "empty" for key in b.keys() - a.keys()),
            "removed_source_scope_keys": len(a.keys() - b.keys())}


def _type_changes(before: Locale, after: Locale, private: bool, detail: _DetailBudget) -> tuple[list[dict[str, Any]], int]:
    rows = []
    changes = _tree_conflicts(before, after)
    for path, (left, right) in changes.items():
        if not detail.take(keys=(path,)):
            continue
        item: dict[str, Any] = {"before_record": left.record, "after_record": right.record,
                                "before_type": left.kind, "after_type": right.kind}
        if private:
            item["private_key_components"] = list(path)
        rows.append(item)
    return rows, len(changes)


def _normalize_targets(source_label: str, targets: dict[str, Locale]) -> dict[str, Locale]:
    if not 1 <= len(targets) <= MAX_LOCALES:
        raise LocaleInputError("select one to sixteen explicit target locale files")
    normalized: dict[str, Locale] = {}
    for raw_label, locale in targets.items():
        label = _label(raw_label)
        if label == source_label or label in normalized:
            raise LocaleInputError("target locale labels must be distinct and differ from the source label")
        normalized[label] = locale
    return normalized


def _plural_budget(source_label: str, target_groups: list[dict[str, Locale]], plurals: Optional[PluralSpec]) -> None:
    if plurals is not None:
        total = sum(len(plurals.expected.get(source_label, ())) + len(plurals.expected.get(label, ()))
                    for targets in target_groups for label in targets)
        if total * len(plurals.messages) > MAX_TOTAL_PLURAL_CATEGORY_CHECKS:
            raise LocaleInputError("configured plural category checks exceed the aggregate limit")


def _validate_scope(source_label: str, targets: dict[str, Locale], plurals: Optional[PluralSpec],
                    fallback: Optional[Fallback]) -> None:
    if plurals and ({source_label} | targets.keys()) - plurals.expected.keys():
        raise LocaleInputError("plural specification lacks an explicit expectation for a selected locale")
    if fallback and targets.keys() - fallback.approved.keys():
        raise LocaleInputError("fallback approval list lacks a selected locale")


def _budget(locales: list[Locale]) -> None:
    if sum(item.byte_count for item in locales) > MAX_TOTAL_BYTES or sum(len(item.nodes) for item in locales) > MAX_TOTAL_NODES:
        raise LocaleInputError("combined selected locale files exceed the aggregate analysis limit")


def _comparison_work(pairs: list[tuple[Locale, dict[str, Locale]]]) -> None:
    work = sum(len(source.nodes) + len(target.nodes) for source, targets in pairs for target in targets.values())
    if work > MAX_COMPARISON_NODES:
        raise LocaleInputError("combined locale comparison work exceeds its limit; split by locale or namespace")


def check_locales(source: Locale, targets: dict[str, Locale], source_label: str, scope: str,
                  *, style: str = "both", plurals: Optional[PluralSpec] = None,
                  fallback: Optional[Fallback] = None, private: bool = False) -> dict[str, Any]:
    source_label, scope = _label(source_label), _scope(scope)
    targets = _normalize_targets(source_label, targets)
    _budget([source, *targets.values(), *([fallback.reference] if fallback else [])])
    _plural_budget(source_label, [targets], plurals)
    _validate_scope(source_label, targets, plurals, fallback)
    _comparison_work([(source, targets)])
    detail = _DetailBudget(private)
    audits = [audit_locale(source, target, source_label, label, scope, style=style, plurals=plurals,
                           fallback=fallback, private=private, _details=detail).output for label, target in targets.items()]
    return {"schema_version": 1, "mode": "check", "status": "observed", "advisory_only": True,
            "placeholder_grammar": style, "audits": audits, "detail_budget": detail.summary(), "limits": _LIMITS}


def compare_locales(before_source: Locale, after_source: Locale,
                    before_targets: dict[str, Locale], after_targets: dict[str, Locale],
                    source_label: str, scope: str, *, style: str = "both",
                    plurals: Optional[PluralSpec] = None, before_fallback: Optional[Fallback] = None,
                    after_fallback: Optional[Fallback] = None, private: bool = False) -> dict[str, Any]:
    source_label, scope = _label(source_label), _scope(scope)
    before_targets = _normalize_targets(source_label, before_targets)
    after_targets = _normalize_targets(source_label, after_targets)
    if (before_fallback is None) != (after_fallback is None):
        raise LocaleInputError("fallback drift requires explicit before/after references")
    if before_fallback and after_fallback and before_fallback.approved != after_fallback.approved:
        raise LocaleInputError("fallback drift requires the same explicit approval mapping before and after")
    _budget([before_source, after_source, *before_targets.values(), *after_targets.values(),
             *([before_fallback.reference, after_fallback.reference] if before_fallback and after_fallback else [])])
    _plural_budget(source_label, [before_targets, after_targets], plurals)
    _validate_scope(source_label, before_targets, plurals, before_fallback)
    _validate_scope(source_label, after_targets, plurals, after_fallback)
    _comparison_work([(before_source, before_targets), (after_source, after_targets)])
    detail = _DetailBudget(private)
    # Prioritize current observations; the budget is shared across both
    # snapshots. Exact completeness/transition counts remain independent.
    after = {label: audit_locale(after_source, locale, source_label, label, scope, style=style, plurals=plurals,
                                 fallback=after_fallback, private=private, _details=detail) for label, locale in after_targets.items()}
    before = {label: audit_locale(before_source, locale, source_label, label, scope, style=style, plurals=plurals,
                                  fallback=before_fallback, private=private, _details=detail) for label, locale in before_targets.items()}
    rows: list[dict[str, Any]] = []
    for label in sorted(before.keys() & after.keys()):
        a, b = before[label], after[label]
        ph_shared = a.placeholder_states.keys() & b.placeholder_states.keys()
        newly_mismatch = sum(a.placeholder_states[key] == "matched" and b.placeholder_states[key] == "mismatch" for key in ph_shared)
        newly_inconclusive = sum(a.placeholder_states[key] == "matched" and b.placeholder_states[key] == "inconclusive"
                                 for key in ph_shared)
        refs: Optional[dict[str, Any]] = None
        if before_fallback and after_fallback:
            # Restrict drift conclusions to both source scopes, not introduced
            # source keys or newly supplied locale files.
            shared_keys = ((a.source_states.keys() & b.source_states.keys()) |
                           (a.plural_states.keys() & b.plural_states.keys()))
            new_refs = (b.unapproved_reference_equal - a.unapproved_reference_equal) & shared_keys
            old_refs = (a.unapproved_reference_equal - b.unapproved_reference_equal) & shared_keys
            refs = {"newly_reference_equal_unapproved": len(new_refs),
                    "no_longer_observed_reference_equal_unapproved": len(old_refs),
                    "new_scope_reference_equal_unapproved": len(b.unapproved_reference_equal - shared_keys),
                    "newly_reference_equal_records": [
                        _view(key, after_source.nodes.get(key), after_targets[label].nodes.get(key), private)
                        for key in sorted(new_refs) if detail.take(keys=(key,))]}
            refs["omitted_newly_reference_equal_rows"] = len(new_refs) - len(refs["newly_reference_equal_records"])
        changed_types, type_count = _type_changes(before_targets[label], after_targets[label], private, detail)
        rows.append({"target_label": label, "before": a.output, "after": b.output,
                     "nonplural_completeness_changes": _transition(a.source_states, b.source_states),
                     "plural_category_changes": _transition(a.plural_states, b.plural_states) if plurals else None,
                     "new_placeholder_mismatches_after_previous_match": newly_mismatch,
                     "new_placeholder_inconclusive_after_previous_match": newly_inconclusive,
                     "target_tree_type_changes": changed_types, "target_tree_type_change_count": type_count,
                     "omitted_target_tree_type_change_rows": type_count - len(changed_types),
                     "fallback_reference_equality_drift": refs})
    rows.sort(key=lambda row: row["target_label"])
    exclude = plurals.messages if plurals else frozenset()
    base_keys = _leafs(before_source, exclude).keys()
    head_keys = _leafs(after_source, exclude).keys()
    source_changes, source_type_count = _type_changes(before_source, after_source, private, detail)
    return {"schema_version": 1, "mode": "changes", "status": "observed", "advisory_only": True,
            "detail_budget": detail.summary(),
            "source_scope_nonplural_counts": {"before": len(base_keys), "after": len(head_keys),
                                               "added": len(head_keys - base_keys), "removed": len(base_keys - head_keys)},
            "source_label": source_label, "scope_label": scope, "scope_verified": False, "placeholder_grammar": style,
            "source_tree_type_changes": source_changes, "source_tree_type_change_count": source_type_count,
            "omitted_source_tree_type_change_rows": source_type_count - len(source_changes),
            "locale_comparisons": rows,
            "candidate_only_locale_labels": sorted(after.keys() - before.keys()),
            "base_only_locale_labels": sorted(before.keys() - after.keys()),
            "candidate_only_locale_audits": [after[label].output for label in sorted(after.keys() - before.keys())],
            "base_only_locale_audits": [before[label].output for label in sorted(before.keys() - after.keys())],
            "limits": _LIMITS + ["Before/after completeness transitions use shared explicit source keys; new and removed source keys "
                                 "and newly supplied or omitted locale files are separate scope observations."]}


def _text(report: dict[str, Any]) -> str:
    lines = [report["mode"].capitalize() + " localization review."]
    if report["mode"] == "changes":
        lines.append("Candidate-only locale labels: " + ", ".join(report["candidate_only_locale_labels"]))
        lines.append("Base-only locale labels: " + ", ".join(report["base_only_locale_labels"]))
        for row in report["locale_comparisons"]:
            transitions = row["nonplural_completeness_changes"]
            lines.append(f"{row['target_label']}: shared keys {transitions['comparable_existing_keys']}; "
                         f"transitions {json.dumps(transitions['state_transitions'], ensure_ascii=True)}; "
                         f"new source-scope missing {transitions['new_source_scope_missing']}.")
            lines.append(f"  New placeholder mismatches after previous match: {row['new_placeholder_mismatches_after_previous_match']}; "
                         f"target tree type changes: {row['target_tree_type_change_count']}.")
            if row["plural_category_changes"] is not None:
                lines.append("  Declared plural-category transitions: " + json.dumps(
                    row["plural_category_changes"]["state_transitions"], ensure_ascii=True))
            if row["fallback_reference_equality_drift"] is not None:
                new_refs = row["fallback_reference_equality_drift"]["newly_reference_equal_unapproved"]
                lines.append(f"  Newly observed unapproved reference equality: {new_refs}.")
        audits = [row["after"] for row in report["locale_comparisons"]] + report["candidate_only_locale_audits"]
    else:
        audits = report["audits"]
    for audit in audits:
        lines.append(f"{audit['source_label']} -> {audit['target_label']} ({audit['scope_label']}): "
                     f"{json.dumps(audit['nonplural_key_counts'], ensure_ascii=True)}")
        lines.append("Placeholder contracts: " + json.dumps(audit["placeholder_contract_counts"], ensure_ascii=True))
        if audit["plural_requested"]:
            lines.append("Declared plural categories: " + json.dumps(audit["target_plural_counts"], ensure_ascii=True))
        if audit["fallback_reference"] is not None:
            lines.append(f"Exact reference-equal unapproved candidates: {audit['fallback_reference']['unapproved_reference_equal_count']}.")
        lines.extend(json.dumps(row, ensure_ascii=True) for row in audit["findings"][:20])
        if len(audit["findings"]) > 20:
            lines.append("Showing first 20 retained locale findings; --json includes retained details.")
        if audit["omitted_finding_rows"]:
            lines.append(f"  Detail budget omitted {audit['omitted_finding_rows']} finding rows; summary counts include them.")
    detail = report["detail_budget"]
    if detail["omitted_detail_rows"]:
        lines.append(f"Report detail cap omitted {detail['omitted_detail_rows']} rows. Summary and transition counts remain exact.")
    lines.extend(report["limits"])
    return "\n".join(lines)


class _PrivateParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(2, "coverwhy-i18n-changes: invalid arguments; use --help for usage\n")


def _stdout_is_pipe() -> bool:
    try:
        return stat.S_ISFIFO(os.fstat(sys.stdout.fileno()).st_mode)
    except (AttributeError, OSError, ValueError):
        return False


def _emit(output: str, status: int) -> int:
    pipe = _stdout_is_pipe()
    try:
        print(output, flush=True)
    except OSError as exc:
        old = sys.stdout
        sink = open(os.devnull, "w", encoding="utf-8")
        with suppress(AttributeError, OSError, ValueError):
            os.dup2(sink.fileno(), old.fileno())
        with suppress(OSError, ValueError):
            old.flush()
        sys.stdout = sink
        if sys.__stdout__ is old:
            sys.__stdout__ = sink  # type: ignore[misc]
        with suppress(OSError, ValueError):
            old.close()
        if not (isinstance(exc, BrokenPipeError) or exc.errno == errno.EPIPE or
                os.name == "nt" and pipe and (exc.errno == errno.EINVAL or getattr(exc, "winerror", None) in (109, 232, 233))):
            with suppress(OSError, ValueError):
                print("Locale evidence: Cannot write report output.", file=sys.stderr, flush=True)
            return 2
    return status


def _targets(values: list[list[str]], source_label: str) -> dict[str, Locale]:
    if not 1 <= len(values) <= MAX_LOCALES:
        raise LocaleInputError("select one to sixteen explicit target locale files")
    out = {}
    for raw_label, path in values:
        label = _label(raw_label)
        if label == source_label or label in out:
            raise LocaleInputError("target locale labels must be distinct and differ from the source label")
        out[label] = read_locale(path)
        _budget(list(out.values()))
    return out


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _PrivateParser(prog="coverwhy-i18n-changes", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check")
    check.add_argument("source")
    check.add_argument("--target", nargs=2, metavar=("LABEL", "FILE"), action="append", required=True)
    check.add_argument("--fallback-reference")
    changes = sub.add_parser("changes")
    changes.add_argument("before_source")
    changes.add_argument("after_source")
    changes.add_argument("--before-target", nargs=2, metavar=("LABEL", "FILE"), action="append", required=True)
    changes.add_argument("--after-target", nargs=2, metavar=("LABEL", "FILE"), action="append", required=True)
    changes.add_argument("--before-fallback-reference")
    changes.add_argument("--after-fallback-reference")
    for command in (check, changes):
        command.add_argument("--source-label", required=True)
        command.add_argument("--scope", required=True)
        command.add_argument("--placeholders", choices=("named", "printf", "both"), default="both")
        command.add_argument("--plural-spec")
        command.add_argument("--approved-fallbacks")
        command.add_argument("--show-private-keys", action="store_true")
        command.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        source_label, scope = _label(args.source_label), _scope(args.scope)
        plurals = parse_plural_spec(_read(args.plural_spec)) if args.plural_spec else None
        approvals = parse_approvals(_read(args.approved_fallbacks)) if args.approved_fallbacks else None
        if args.command == "check":
            if bool(args.fallback_reference) != (approvals is not None):
                raise LocaleInputError("fallback evidence requires both explicit reference and approval list")
            fallback = Fallback(read_locale(args.fallback_reference), approvals) if args.fallback_reference and approvals is not None else None
            result = check_locales(read_locale(args.source), _targets(args.target, source_label), source_label, scope,
                                   style=args.placeholders, plurals=plurals, fallback=fallback, private=args.show_private_keys)
        else:
            if bool(args.before_fallback_reference) != bool(args.after_fallback_reference) or bool(args.before_fallback_reference) != (approvals is not None):
                raise LocaleInputError("fallback drift requires explicit before/after references and approval list")
            bf = Fallback(read_locale(args.before_fallback_reference), approvals) if args.before_fallback_reference and approvals is not None else None
            af = Fallback(read_locale(args.after_fallback_reference), approvals) if args.after_fallback_reference and approvals is not None else None
            result = compare_locales(read_locale(args.before_source), read_locale(args.after_source),
                                     _targets(args.before_target, source_label), _targets(args.after_target, source_label),
                                     source_label, scope, style=args.placeholders, plurals=plurals,
                                     before_fallback=bf, after_fallback=af, private=args.show_private_keys)
    except LocaleInputError as exc:
        if args.json:
            return _emit(json.dumps({"schema_version": 1, "status": "inconclusive", "advisory_only": True, "error": str(exc)}), 2)
        print(f"coverwhy-i18n-changes: INCONCLUSIVE: {exc}", file=sys.stderr)
        return 2
    return _emit(json.dumps(result, indent=2, ensure_ascii=True) if args.json else _text(result), 0)


if __name__ == "__main__":
    raise SystemExit(main())
