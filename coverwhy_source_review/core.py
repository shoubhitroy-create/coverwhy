"""Bounded private evidence comparison shared by source-review workflows."""
from __future__ import annotations

import ast
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Optional
from coverwhy_evidence_io import EvidenceIOError, read_selected_bytes

MAX_BYTES = 512 * 1024
MAX_NODES = 60_000
MAX_DEPTH = 100
MAX_ROWS = 150
MAX_RECORDS = 12_000

class InputError(ValueError):
    """Fixed diagnostic; never carries raw source, names or paths."""

def read_selected(value: str, limit: int = MAX_BYTES) -> bytes:
    if value == "-":
        raise InputError("Select an explicit local regular file")
    try:
        return read_selected_bytes(value, limit)
    except EvidenceIOError:
        raise InputError("Selected file could not be read") from None


def decode(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig", errors="strict")
    except UnicodeError:
        raise InputError("Selected input must be valid UTF-8") from None

Fn = (ast.FunctionDef, ast.AsyncFunctionDef)
Decl = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)

@dataclass
class Source:
    tree: ast.Module
    text: str
    definitions: dict[tuple[str, ...], ast.AST] = field(default_factory=dict)
    duplicates: set[tuple[str, ...]] = field(default_factory=set)
    conditional_declarations: int = 0

def parse_source(data: bytes) -> Source:
    text = decode(data)
    if len(data) > MAX_BYTES or "\x00" in text:
        raise InputError("Source exceeds bounds or contains NUL")
    try:
        tree = ast.parse(text, filename="<selected-source>", mode="exec", type_comments=True)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        raise InputError("Source is invalid or unsupported on this Python interpreter") from None
    stack: list[tuple[ast.AST, int]] = [(tree, 0)]
    count = 0
    while stack:
        node, depth = stack.pop()
        count += 1
        if count > MAX_NODES or depth > MAX_DEPTH:
            raise InputError("Source AST exceeds the node/depth bound")
        stack.extend((child, depth + 1) for child in ast.iter_child_nodes(node))
    source = Source(tree, text)
    pending: list[tuple[tuple[str, ...], list[ast.stmt]]] = [((), tree.body)]
    while pending:
        prefix, body = pending.pop()
        for statement in body:
            if isinstance(statement, Decl):
                key = (*prefix, statement.name)
                if key in source.definitions:
                    source.duplicates.add(key)
                source.definitions[key] = statement
                if isinstance(statement, ast.ClassDef):
                    pending.append((key, statement.body))
            # Definitions under control flow are not exact static declarations.
            else:
                source.conditional_declarations += sum(isinstance(n, Decl) for n in ast.walk(statement))
    if len(source.definitions) > MAX_RECORDS:
        raise InputError("Source declaration count exceeds bound")
    return source

def own_nodes(function: ast.AST) -> list[ast.AST]:
    """Only a function's own body, excluding nested declaration bodies."""
    body = getattr(function, "body", [])
    pending = list(reversed(body))
    result = []
    while pending:
        node = pending.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        result.append(node)
        pending.extend(reversed(list(ast.iter_child_nodes(node))))
    return result

def nested_nodes(node: ast.AST) -> list[ast.AST]:
    """Everything below a function's body that own_nodes leaves out."""
    own = {id(n) for n in own_nodes(node)}
    return [n for statement in getattr(node, "body", []) for n in ast.walk(statement) if id(n) not in own]

def lambda_nodes(container: ast.AST) -> list[ast.AST]:
    """Lambdas written directly in a module or class body, outside any declaration."""
    pending: list[ast.AST] = [n for n in getattr(container, "body", []) if not isinstance(n, Decl)]
    result: list[ast.AST] = []
    while pending:
        node = pending.pop()
        if isinstance(node, ast.Lambda):
            result.extend(ast.walk(node))
        elif not isinstance(node, Decl):
            pending.extend(ast.iter_child_nodes(node))
    return result

def header_nodes(node: ast.AST) -> list[ast.AST]:
    """Decorators, defaults, annotations and bases: evaluated outside the declaration's body."""
    body = {id(n) for n in getattr(node, "body", [])}
    return [n for child in ast.iter_child_nodes(node) if id(child) not in body for n in ast.walk(child)]

def unlisted_scopes(source: Source, rows: list[tuple[tuple[str, ...], Any]]) -> list[list[ast.AST]]:
    """Nested scopes, class bodies, lambdas and declaration headers: no exact static identity here."""
    scopes = [nested_nodes(node) for _, node in rows]
    scopes += [own_nodes(node) for node in source.definitions.values() if isinstance(node, ast.ClassDef)]
    scopes += [lambda_nodes(node) for node in (source.tree, *source.definitions.values()) if not isinstance(node, Fn)]
    scopes += [header_nodes(node) for node in source.definitions.values()]
    return [nodes for nodes in scopes if nodes]

def shape(node: Optional[ast.AST]) -> str:
    # Internal exact structural comparison only. No source strings/hashes in output.
    return "" if node is None else ast.dump(node, annotate_fields=True, include_attributes=False)

def qualified(node: ast.AST) -> Optional[str]:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = qualified(node.value)
        return parent + "." + node.attr if parent else None
    return None

@dataclass(frozen=True)
class Record:
    private: Any
    summary: dict[str, Any]
    line: Optional[int] = None

@dataclass
class Evidence:
    records: dict[tuple[str, ...], Record] = field(default_factory=dict)
    ambiguous: set[tuple[str, ...]] = field(default_factory=set)
    unknown: int = 0

    def add(self, key: tuple[str, ...], value: Any, summary: dict[str, Any], line: Optional[int] = None) -> None:
        if key in self.records:
            self.ambiguous.add(key)
        self.records[key] = Record(value, summary, line)
        if len(self.records) > MAX_RECORDS:
            raise InputError("Selected evidence exceeds the record bound")

def definitions(src: Source, classes: bool = False) -> tuple[Evidence, list[tuple[tuple[str, ...], Any]]]:
    e = Evidence(unknown=src.conditional_declarations)
    rows = []
    for key, node in src.definitions.items():
        if not isinstance(node, ast.ClassDef if classes else Fn):
            continue
        if any(key[:n] in src.duplicates for n in range(1, len(key) + 1)):
            e.ambiguous.add(key)
        else:
            rows.append((key, node))
    return e, rows

def compare(workflow: str, title: str, caveat: str, before: Evidence, after: Evidence, same_scope: bool) -> dict:
    uncertain = before.ambiguous | after.ambiguous
    keys = sorted((set(before.records) | set(after.records)) - uncertain)
    counts = Counter({"before_only": 0, "after_only": 0, "changed": 0, "same": 0})
    rows: list[dict[str, Any]] = []
    for slot, key in enumerate(keys, 1):
        a, b = before.records.get(key), after.records.get(key)
        state = ("before_only" if b is None else "after_only" if a is None else "same" if a.private == b.private else "changed")
        counts[state] += 1
        if state != "same" and len(rows) < MAX_ROWS:
            def view(r: Optional[Record]) -> Optional[dict]:
                return None if r is None else {"line": r.line, **r.summary}
            rows.append({"slot": slot, "observation": state, "before": view(a), "after": view(b)})
    changed = counts["changed"] + counts["before_only"] + counts["after_only"]
    limited = bool(uncertain or before.unknown or after.unknown or not same_scope)
    return {
        "schema": "coverwhy-source-review-v1", "workflow": workflow, "question": title,
        "advisory_only": True, "scope_asserted_by_user": same_scope, "scope_verified": False,
        "status": "limited_evidence" if limited else "changes_observed" if changed else "no_selected_change_observed",
        "counts": dict(counts), "ambiguous_identities": len(uncertain),
        "unresolved_before": before.unknown, "unresolved_after": after.unknown,
        "rows": rows, "omitted_changed_rows": changed - len(rows),
        "limits": [caveat, "Only the selected evidence was inspected. Missing observations do not establish deletion, repair, safety, or compatibility.",
                   "Local anonymous slots and line numbers are not stable across unrelated reports. Review numeric observations before sharing."],
    }
