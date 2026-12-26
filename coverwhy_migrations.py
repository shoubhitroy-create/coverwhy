"""Advisory offline database migration inventory and lint comparisons.

Only explicitly supplied JSON snapshots and optional saved Squawk JSON are read.
Migration files, repositories and databases are neither inspected nor executed.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
import unicodedata
from collections import Counter
from dataclasses import dataclass
from typing import Any, NoReturn, Optional, Sequence

MAX_BYTES = 4 * 1024 * 1024
MAX_MIGRATIONS = 15_000
MAX_LINT_ROWS = 20_000
MAX_FINDINGS = 2_000
MAX_SEQUENCE = (1 << 53) - 1  # Exact integer across common JSON consumers.
MAX_POSITION = 10**9
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z", re.ASCII)
_DIGEST = re.compile(r"[a-fA-F0-9]{64}\Z", re.ASCII)
_URL = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")
_STATUSES = ("risk", "review", "inconclusive", "observation")

# Curated categories for rule IDs verified in Squawk's official rules docs.
# Every other rule is retained as an unclassified observation. These categories
# describe reported rule families, not independently parsed SQL or severity.
_RULES = {
    "destructive_change": frozenset({
        "ban-drop-column", "ban-drop-table", "ban-drop-database", "ban-drop-schema",
        "ban-drop-type", "ban-drop-view", "ban-drop-function", "ban-drop-trigger",
        "ban-drop-sequence", "ban-drop-domain", "ban-drop-extension", "ban-truncate-cascade",
    }),
    "locking_or_rewrite": frozenset({
        "adding-field-with-default", "adding-foreign-key-constraint", "adding-not-nullable-field",
        "adding-required-field", "changing-column-type", "constraint-missing-not-valid",
        "disallowed-unique-constraint", "require-concurrent-index-creation",
        "require-concurrent-index-deletion", "require-concurrent-partition-detach",
        "require-concurrent-reindex", "prefer-repack",
    }),
    "client_contract": frozenset({
        "renaming-column", "renaming-table", "renaming-object", "ban-drop-default",
        "ban-drop-not-null", "ban-drop-constraint", "ban-set-schema", "ban-new-write-restriction",
        "ban-add-enum-value", "ban-drop-generated-expression", "ban-drop-policy",
    }),
    "transaction_or_timeout": frozenset({
        "require-timeout-settings", "require-lock-timeout", "require-statement-timeout",
        "ban-uncommitted-transaction", "transaction-nesting", "ban-concurrent-index-creation-in-transaction",
    }),
    "analysis_error": frozenset({"syntax-error", "semantic-error"}),
}
_RULE_CATEGORY = {rule: category for category, rules in _RULES.items() for rule in rules}
_LIMITS = [
    "This report describes supplied inventory facts and saved lint observations, not a database or executed migrations.",
    "Applied status, checksums and completeness are caller-declared, not independently verified.",
    "Historical edits, removals, path changes and declared order changes are review candidates; exact migration-tool semantics vary.",
    "Equal digests show equal claimed bytes, not necessarily identity, database equality or successful application.",
    "Ordering analysis uses only the explicit sequence policy; filenames and array positions do not imply execution order.",
    "No finding establishes migration safety. Review rollout, compatibility, locks, transaction behavior and rollback plans independently.",
    "Review before sharing: even anonymous findings, locations and counts may be sensitive.",
]


class MigrationError(ValueError):
    """Curated errors without filenames, identifiers, SQL, or checksums."""


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise MigrationError("duplicate JSON object key")
        result[key] = value
    return result


def _integer(token: str) -> int:
    if len(token) > 20:
        raise MigrationError("JSON integer exceeds supported size")
    return int(token)


def _bad_number(_: str) -> NoReturn:
    raise MigrationError("only finite JSON integers are supported")


def _json(data: bytes) -> Any:
    if not isinstance(data, bytes) or len(data) > MAX_BYTES:
        raise MigrationError("expected bounded UTF-8 JSON")
    try:
        return json.loads(data.decode("utf-8-sig"), object_pairs_hook=_pairs,
                          parse_int=_integer, parse_float=_bad_number, parse_constant=_bad_number)
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise MigrationError("malformed UTF-8 JSON or excessive nesting") from None


def _safe_file(path: str) -> bytes:
    if (not isinstance(path, str) or not path or path == "-" or _URL.match(path)
            or path.replace("\\", "/").startswith(("//", "/??/"))):
        raise MigrationError("select an explicit regular local JSON file")
    try:
        before = os.lstat(path)
        if not stat.S_ISREG(before.st_mode) or getattr(before, "st_file_attributes", 0) & getattr(
            stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0
        ):
            raise MigrationError("select a regular file, not a directory, device or link")
        if before.st_size > MAX_BYTES:
            raise MigrationError("JSON input exceeds byte limit")
        flags = (os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONFOLLOW", 0)
                 | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(os.open(path, flags), "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(before, opened):
                raise MigrationError("input changed while opening")
            data = stream.read(MAX_BYTES + 1)
            after = os.fstat(stream.fileno())
            if (opened.st_size != after.st_size or opened.st_mtime_ns != after.st_mtime_ns
                    or opened.st_ctime_ns != after.st_ctime_ns):
                raise MigrationError("input changed while reading")
        if len(data) > MAX_BYTES:
            raise MigrationError("JSON input exceeds byte limit")
        return data
    except (OSError, ValueError) as exc:
        if isinstance(exc, MigrationError):
            raise
        raise MigrationError("cannot read selected JSON file") from None


def _exact(value: Any, required: set[str], optional: set[str], label: str) -> dict[str, Any]:
    if not isinstance(value, dict) or not required <= value.keys() or value.keys() - required - optional:
        raise MigrationError("invalid " + label + " fields")
    return value


def _bounded_int(value: Any, max_value: int, label: str) -> int:
    if type(value) is not int or not 0 <= value <= max_value:
        raise MigrationError("invalid " + label)
    return value


def _digest(value: Any) -> str:
    if not isinstance(value, str) or not _DIGEST.fullmatch(value):
        raise MigrationError("expected SHA-256 hexadecimal digest")
    return value.lower()


def _portable_path(value: Any) -> bool:
    if (not isinstance(value, str) or not value or len(value) > 512
            or not value.isprintable() or unicodedata.normalize("NFC", value) != value
            or "\\" in value or ":" in value):
        return False
    return all(part not in ("", ".", "..") and part[-1] not in " ." and part[0] != " "
               for part in value.split("/"))


@dataclass(frozen=True)
class Order:
    kind: str
    contiguous: bool = False
    first: Optional[int] = None
    append_only: bool = False


@dataclass(frozen=True)
class Migration:
    id: str
    path: str
    digest: str
    sequence: Optional[int]
    applied: Optional[bool]
    applied_digest: Optional[str]


@dataclass
class Inventory:
    entries: dict[str, Migration]
    order: Order
    complete: bool


def _order(raw: Any) -> Order:
    item = _exact(raw, {"kind"}, {"contiguous", "first", "append_only"}, "ordering policy")
    kind = item["kind"]
    if kind == "none":
        if set(item) != {"kind"}:
            raise MigrationError("unordered inventory must not declare integer ordering options")
        return Order("none")
    if kind != "integer":
        raise MigrationError("ordering kind must be none or integer")
    contiguous, append_only = item.get("contiguous", False), item.get("append_only", False)
    if type(contiguous) is not bool or type(append_only) is not bool:
        raise MigrationError("ordering flags must be booleans")
    first = _bounded_int(item["first"], MAX_SEQUENCE, "first sequence") if "first" in item else None
    if first is not None and not contiguous:
        raise MigrationError("first sequence is only meaningful with contiguous ordering")
    return Order(kind, contiguous, first, append_only)


def parse_inventory(data: bytes) -> Inventory:
    root = _exact(_json(data), {"schema_version", "complete", "order", "migrations"}, set(), "inventory")
    if type(root["schema_version"]) is not int or root["schema_version"] != 1:
        raise MigrationError("unsupported inventory schema version")
    if type(root["complete"]) is not bool:
        raise MigrationError("inventory completeness must be declared as a boolean")
    order = _order(root["order"])
    values = root["migrations"]
    if not isinstance(values, list) or len(values) > MAX_MIGRATIONS:
        raise MigrationError("migration list missing or exceeds limit")
    entries = {}
    ids: set[str] = set()
    paths: set[str] = set()
    digests: set[str] = set()
    ranks: set[int] = set()
    for raw in values:
        row = _exact(raw, {"id", "path", "sha256"}, {"sequence", "applied", "applied_sha256"}, "migration")
        name, path = row["id"], row["path"]
        if not isinstance(name, str) or not _ID.fullmatch(name):
            raise MigrationError("invalid migration ID")
        if not _portable_path(path):
            raise MigrationError("invalid canonical repository-relative path")
        digest = _digest(row["sha256"])
        if name.casefold() in ids or path.casefold() in paths or digest in digests:
            raise MigrationError("duplicate or ambiguous migration ID, path or digest")
        ids.add(name.casefold())
        paths.add(path.casefold())
        digests.add(digest)
        rank = None
        if order.kind == "integer":
            rank = _bounded_int(row.get("sequence"), MAX_SEQUENCE, "declared sequence")
            if rank in ranks or order.first is not None and rank < order.first:
                raise MigrationError("duplicate or inconsistent declared sequence")
            ranks.add(rank)
        elif "sequence" in row:
            raise MigrationError("sequence supplied without explicit integer ordering")
        applied = row.get("applied")
        if "applied" in row and type(applied) is not bool:
            raise MigrationError("optional applied fact must be a boolean")
        applied_digest = _digest(row["applied_sha256"]) if "applied_sha256" in row else None
        if applied_digest is not None and applied is not True:
            raise MigrationError("applied digest requires explicit applied=true")
        entries[name] = Migration(name, path, digest, rank, applied, applied_digest)
    return Inventory(entries, order, root["complete"])


@dataclass(frozen=True)
class LintFinding:
    path: str
    rule: str
    category: str
    level: str
    line0: int
    column: int
    line_end0: int
    column_end: int


def parse_squawk(data: bytes) -> list[LintFinding]:
    """Read the JSON array shape verified against Squawk v2.77.0 reporter.rs."""
    values = _json(data)
    if not isinstance(values, list) or len(values) > MAX_LINT_ROWS:
        raise MigrationError("expected a bounded Squawk JSON array")
    result = []
    required = {"file", "line", "column", "line_end", "column_end", "level",
                "message", "note", "help", "rule_name"}
    for raw in values:
        item = _exact(raw, required, set(), "Squawk violation")
        path, rule, level = item["file"], item["rule_name"], item["level"]
        if (not isinstance(path, str) or not path or len(path) > 1024 or not path.isprintable()
                or not isinstance(rule, str) or not rule or len(rule) > 128
                or level not in ("Warning", "Error")
                or not isinstance(item["message"], str)
                or any(item[k] is not None and not isinstance(item[k], str) for k in ("note", "help"))):
            raise MigrationError("invalid Squawk violation metadata")
        line = _bounded_int(item["line"], MAX_POSITION, "Squawk line")
        col = _bounded_int(item["column"], MAX_POSITION, "Squawk column")
        end_line = _bounded_int(item["line_end"], MAX_POSITION, "Squawk end line")
        end_col = _bounded_int(item["column_end"], MAX_POSITION, "Squawk end column")
        if (end_line, end_col) < (line, col):
            raise MigrationError("invalid Squawk source range")
        # Normalize ordinary relative prefixes (Squawk may use ./ or Windows
        # separators). Absolute or other unknown paths remain unbound; never
        # resolve them or open a SQL file.
        normalized = path.replace("\\", "/")
        if normalized.startswith("./"):
            normalized = normalized[2:]
        category = _RULE_CATEGORY.get(rule, "other")
        result.append(LintFinding(normalized, rule if category != "other" else "unclassified",
                                  category, level, line, col, end_line, end_col))
    return result


class _Report:
    def __init__(self, base: Inventory, candidate: Inventory, show: bool) -> None:
        self.base = base
        self.candidate = candidate
        self.show = show
        self.slots = {name: f"migration-{i}" for i, name in enumerate(
            sorted(base.entries.keys() | candidate.entries.keys()), 1)}
        self.by_status: dict[str, list[dict[str, Any]]] = {s: [] for s in _STATUSES}
        self.counts = dict.fromkeys(_STATUSES, 0)

    def emit(self, status: str, code: str, explanation: str, name: Optional[str] = None,
             related: Optional[str] = None, **details: Any) -> None:
        self.counts[status] += 1
        if len(self.by_status[status]) >= MAX_FINDINGS:
            return
        row = dict(status=status, code=code, explanation=explanation, **details)
        if name is not None:
            row["migration"] = self.slots[name]
            if self.show:
                row["identifiers"] = self._id(name)
        if related is not None:
            row["related_migration"] = self.slots[related]
            if self.show:
                row["related_identifiers"] = self._id(related)
        self.by_status[status].append(row)

    def _id(self, name: str) -> dict[str, Any]:
        a, b = self.base.entries.get(name), self.candidate.entries.get(name)
        return dict(id=name, base_path=a.path if a else None, candidate_path=b.path if b else None)

    def finish(self, delta: dict[str, int], lint: dict[str, Any]) -> dict[str, Any]:
        findings = [r for status in _STATUSES for r in self.by_status[status]][:MAX_FINDINGS]
        omitted = sum(self.counts.values()) - len(findings)
        return dict(schema_version=1, advisory_only=True, identifiers_included=self.show,
                    scope_verified=False, base_declared_complete=self.base.complete,
                    candidate_declared_complete=self.candidate.complete, inventory_delta=delta,
                    finding_counts=self.counts, findings=findings, omitted_findings=omitted,
                    partial=bool(omitted or not self.base.complete or not self.candidate.complete
                                 or lint.get("analysis_error_occurrences") or lint.get("reported_error_occurrences")
                                 or lint.get("unmatched_path_occurrences")),
                    lint=lint, evidence_limits=_LIMITS + (
                        ["Explicit migration IDs, paths and sequence identifiers were included by request."]
                        if self.show else []))


def _risk(old: Migration) -> str:
    return "risk" if old.applied is True else "review"


def _applied(old: Migration) -> str:
    return "caller_reported_applied" if old.applied is True else (
        "caller_reported_not_applied" if old.applied is False else "not_provided")


def _gap_findings(report: _Report, inventory: Inventory, side: str) -> None:
    order = inventory.order
    if order.kind != "integer" or not order.contiguous:
        return
    if not inventory.complete:
        report.emit("inconclusive", "gap_scope_incomplete",
                    "Sequence gaps cannot be inferred from a declared incomplete inventory.", snapshot=side)
        return
    ordered = sorted(((m.sequence, m.id) for m in inventory.entries.values() if m.sequence is not None))
    prev = order.first - 1 if order.first is not None else None
    prev_id = None
    for sequence, name in ordered:
        if prev is not None and sequence > prev + 1:
            details: dict[str, Any] = {"snapshot": side, "missing_integer_count": sequence - prev - 1}
            if report.show:
                details["missing_sequence_range"] = [prev + 1, sequence - 1]
            report.emit("review", "declared_sequence_gap",
                        "Gap in caller-declared contiguous integer sequence, not proof of skipped application.",
                        name, prev_id, **details)
        prev, prev_id = sequence, name


def _compare_inventory(report: _Report) -> dict[str, int]:
    base, candidate = report.base, report.candidate
    left, right = base.entries, candidate.entries
    common, missing, added = left.keys() & right.keys(), left.keys() - right.keys(), right.keys() - left.keys()
    delta = dict(base_entries=len(left), candidate_entries=len(right), shared_ids=len(common),
                 base_only_ids=len(missing), candidate_only_ids=len(added), changed_digests=0,
                 changed_paths=0, possible_id_renames=0, changed_sequences=0)
    if not (base.complete and candidate.complete):
        report.emit("inconclusive", "inventory_scope_incomplete",
                    "At least one inventory is declared incomplete. Missing IDs cannot establish absence.")
    if base.order != candidate.order:
        report.emit("inconclusive", "order_policy_changed",
                    "Ordering policy changed; cross-snapshot sequence comparison is unverified.")
    comparable_order = base.order == candidate.order and base.order.kind == "integer"
    base_digest = {m.digest: name for name, m in left.items()}
    candidate_digest = {m.digest: name for name, m in right.items()}
    paired: dict[str, str] = {}
    # Exact IDs take precedence. Equal claimed digest is only possible
    # correspondence for an ID absent from the other snapshot.
    if base.complete and candidate.complete:
        for name in sorted(missing):
            match = candidate_digest.get(left[name].digest)
            if match in added and match is not None:
                paired[name] = match
                delta["possible_id_renames"] += 1
                report.emit(_risk(left[name]), "possible_id_rename",
                            "Baseline ID removed and candidate-only ID has identical claimed bytes. Review migration identity; a rename is not proven.",
                            name, match, baseline_applied=_applied(left[name]))
    matched_candidates = set(paired.values())
    detail: dict[str, Any]
    for name in sorted(common):
        old, new = left[name], right[name]
        if old.digest != new.digest:
            delta["changed_digests"] += 1
            report.emit(_risk(old), "historical_digest_changed",
                        "Previously present migration ID now declares different SHA-256 bytes. Review immutability.",
                        name, baseline_applied=_applied(old))
        if old.path != new.path:
            delta["changed_paths"] += 1
            report.emit(_risk(old), "historical_path_changed",
                        "Previously present migration ID now has a different path. Migration-tool identity may depend on filenames.",
                        name, baseline_applied=_applied(old))
        if comparable_order and old.sequence != new.sequence:
            delta["changed_sequences"] += 1
            detail = {"old_sequence": old.sequence, "candidate_sequence": new.sequence} if report.show else {}
            report.emit(_risk(old), "historical_sequence_changed",
                        "Same ID has a different declared integer sequence; execution order is not verified.",
                        name, baseline_applied=_applied(old), **detail)
        if old.applied_digest is not None and new.digest != old.applied_digest:
            report.emit("risk", "candidate_differs_from_applied_digest",
                        "Candidate checksum differs from the explicitly reported baseline applied checksum.", name)
    for name in sorted(missing - paired.keys()):
        old = left[name]
        report.emit(_risk(old) if candidate.complete else "inconclusive",
                    "historical_id_removed" if candidate.complete else "historical_id_unobserved",
                    "Previously present ID is absent from the declared complete candidate inventory." if candidate.complete else
                    "Previously present ID was not supplied in the incomplete candidate inventory.",
                    name, baseline_applied=_applied(old))
    ranks = [m.sequence for m in left.values() if m.sequence is not None]
    max_rank = max(ranks) if ranks else None
    for name in sorted(added - matched_candidates):
        report.emit("observation" if base.complete else "inconclusive",
                    "candidate_id_added" if base.complete else "candidate_id_unobserved_in_base",
                    "Candidate contains an ID absent from the declared complete baseline." if base.complete else
                    "Candidate contains an ID not supplied in the incomplete baseline; novelty is unverified.", name)
    if comparable_order and max_rank is not None:
        for name in sorted(added):
            rank = right[name].sequence
            if rank is not None and rank <= max_rank:
                detail = {"candidate_sequence": rank, "baseline_max_sequence": max_rank} if report.show else {}
                report.emit("review" if base.complete and candidate.order.append_only else "inconclusive",
                            "candidate_sequence_not_appended",
                            "Candidate-only ID has a rank at or before the greatest supplied baseline rank. "
                            "Review declared append-only policy; actual apply order is unknown." if candidate.order.append_only else
                            "Candidate-only ID is ordered among earlier supplied ranks; append-only policy is not declared.",
                            name, **detail)
    for digest in sorted(base_digest.keys() & candidate_digest.keys()):
        old_id, new_id = base_digest[digest], candidate_digest[digest]
        if old_id != new_id and paired.get(old_id) != new_id:
            report.emit(_risk(left[old_id]), "digest_identity_changed",
                        "Identical claimed bytes appear under different IDs; exact-ID matching was retained.",
                        old_id, new_id, baseline_applied=_applied(left[old_id]))
    for inv, side in ((base, "base"), (candidate, "candidate")):
        for name in sorted(inv.entries):
            m = inv.entries[name]
            if m.applied_digest is not None and m.digest != m.applied_digest:
                report.emit("risk", "inventory_differs_from_applied_digest",
                            "Inventory checksum disagrees with a caller-provided applied checksum in this snapshot.",
                            name, snapshot=side)
        _gap_findings(report, inv, side)
    return delta


def _lint_report(report: _Report, lint: Optional[list[LintFinding]]) -> dict[str, Any]:
    if lint is None:
        return dict(supplied=False, scope_verified=False,
                    note="No lint report supplied; SQL hazard evidence unavailable.")
    paths = {m.path: name for name, m in report.candidate.entries.items()}
    category_counts: Counter[str] = Counter()
    level_counts: Counter[str] = Counter()
    unmatched = 0
    unbound_paths: dict[str, str] = {}
    for item in sorted(lint, key=lambda f: (f.path, f.line0, f.column, f.rule, f.level, f.line_end0, f.column_end)):
        category_counts[item.category] += 1
        level_counts[item.level] += 1
        name = paths.get(item.path) if _portable_path(item.path) else None
        attributes: dict[str, Any] = dict(rule=item.rule, reported_level=item.level, hazard_category=item.category,
                                          line0=item.line0, column_as_reported=item.column,
                                          line_end0=item.line_end0, column_end_as_reported=item.column_end,
                                          path_matched=name is not None)
        if name is None:
            unmatched += 1
            attributes["lint_file"] = unbound_paths.setdefault(item.path, f"lint-file-{len(unbound_paths) + 1}")
            if report.show:
                attributes["reported_path"] = item.path
        status = ("risk" if item.category == "destructive_change" else
                  "inconclusive" if item.category == "analysis_error" else "review")
        report.emit(status, "reported_lint_finding",
                    "Saved Squawk report contains a diagnostic in this category. SQL, source digest and database effects are unverified.",
                    name, **attributes)
    return dict(supplied=True, scope_verified=False, finding_occurrences=len(lint),
                matched_path_occurrences=len(lint) - unmatched, unmatched_path_occurrences=unmatched,
                analysis_error_occurrences=category_counts["analysis_error"], reported_error_occurrences=level_counts["Error"],
                category_counts=dict(sorted(category_counts.items())), level_counts=dict(sorted(level_counts.items())),
                note="Saved Squawk findings are path-associated observations, not proof of lint coverage, matching file bytes or database safety.")


def compare_inventories(base: Inventory, candidate: Inventory, *, lint: Optional[list[LintFinding]] = None,
                        show_identifiers: bool = False) -> dict[str, Any]:
    if type(show_identifiers) is not bool:
        raise MigrationError("show_identifiers must be boolean")
    report = _Report(base, candidate, show_identifiers)
    delta = _compare_inventory(report)
    return report.finish(delta, _lint_report(report, lint))


def compare_files(base: str, candidate: str, *, squawk_json: Optional[str] = None,
                  show_identifiers: bool = False) -> dict[str, Any]:
    return compare_inventories(parse_inventory(_safe_file(base)), parse_inventory(_safe_file(candidate)),
                               lint=parse_squawk(_safe_file(squawk_json)) if squawk_json is not None else None,
                               show_identifiers=show_identifiers)


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        super().error("invalid arguments; see --help (input names withheld)")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _Parser(prog="coverwhy-migrations", description=__doc__, allow_abbrev=False)
    parser.add_argument("base", help="earlier migration inventory JSON")
    parser.add_argument("candidate", help="candidate migration inventory JSON")
    parser.add_argument("--squawk-json", help="optional saved Squawk JSON diagnostics for the candidate")
    parser.add_argument("--show-identifiers", action="store_true", help="explicitly include private IDs and paths")
    parser.add_argument("--json", action="store_true", help="versioned JSON output")
    args = parser.parse_args(argv)
    try:
        result = compare_files(args.base, args.candidate, squawk_json=args.squawk_json,
                               show_identifiers=args.show_identifiers)
    except MigrationError as exc:
        print(f"coverwhy-migrations: {exc}", file=sys.stderr)
        return 2
    if args.json:
        output = json.dumps(result, ensure_ascii=True, indent=2, allow_nan=False)
    else:
        delta, counts = result["inventory_delta"], result["finding_counts"]
        lines = [
            "Advisory migration inventory comparison.",
            f"{delta['base_entries']} -> {delta['candidate_entries']} supplied IDs; "
            f"{delta['changed_digests']} shared IDs with changed checksums; "
            f"{delta['possible_id_renames']} possible ID renames.",
            "; ".join(f"{counts[s]} {s}" for s in _STATUSES) + ".",
        ]
        for row in result["findings"][:20]:
            label = row.get("migration", row.get("lint_file", "inventory"))
            line = f"- {row['status']} / {label}: {row['explanation']}"
            if "rule" in row:
                line += f" [{row['rule']}, reported line {row['line0'] + 1}]"
            if "related_migration" in row:
                line += f" Related: {row['related_migration']}."
            if "missing_integer_count" in row:
                line += f" Missing integer ranks: {row['missing_integer_count']}."
            if args.show_identifiers:
                visible = {k: v for k, v in row.items() if k in {
                    "identifiers", "related_identifiers", "reported_path", "old_sequence",
                    "candidate_sequence", "baseline_max_sequence", "missing_sequence_range"
                }}
                if visible:
                    line += " " + json.dumps(visible, ensure_ascii=True, separators=(",", ":"))
            lines.append(line)
        if len(result["findings"]) > 20 or result["omitted_findings"]:
            lines.append("Output limited; use --json for retained findings.")
        lines.append(result["lint"]["note"])
        lines.extend(result["evidence_limits"])
        output = "\n".join(lines)
    try:
        print(output)
        sys.stdout.flush()
    except BrokenPipeError:
        with open(os.devnull, "w") as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())
    return 0


if __name__ == "__main__":
    sys.exit(main())
