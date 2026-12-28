"""Merge saved static checker findings without inventing shared analysis scope."""
from __future__ import annotations

import bisect
from collections import Counter, defaultdict
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
import re
from typing import Any, Optional, Sequence

from coverwhy import parse_threshold
from coverwhy_changed_quality import (
    MAX_DISPLAY_ROWS, _canonical, _patch, _source_lengths, _source_path, _union_size,
)
from coverwhy_quality import Finding, MAX_BYTES, MAX_FINDINGS, MAX_INVENTORY, QualityError, _str
from coverwhy_quality_adapters import parse_saved_quality
from coverwhy_quality_extra_adapters import EXTRA_FORMATS, parse_more_saved_quality

MAX_REPORTS = 16
MAX_TOTAL_BYTES = 64 * 1024 * 1024
_SHA = re.compile(r"[0-9a-f]{64}")
_REV = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
ERROR = "Invalid or unbounded quality union input."


@dataclass(frozen=True)
class QualityShard:
    data: bytes
    report_sha256: str
    format: str
    producer_version: str
    configuration_sha256: str
    source_revision: str
    analyzed_files: Optional[tuple[str, ...]]
    scope_complete: bool = False
    report_root: Optional[str] = None


def _need(ok: bool) -> None:
    if not ok:
        raise QualityError(ERROR)


def _receipt(shard: QualityShard, separators: bool) -> tuple[Optional[set[str]], Optional[str]]:
    _need(isinstance(shard, QualityShard) and type(shard.data) is bytes and len(shard.data) <= MAX_BYTES
          and isinstance(shard.report_sha256, str) and bool(_SHA.fullmatch(shard.report_sha256))
          and sha256(shard.data).hexdigest() == shard.report_sha256
          and isinstance(shard.configuration_sha256, str) and bool(_SHA.fullmatch(shard.configuration_sha256))
          and isinstance(shard.source_revision, str) and bool(_REV.fullmatch(shard.source_revision))
          and type(shard.scope_complete) is bool)
    _str(shard.producer_version, "producer version", limit=256)
    root = None if shard.report_root is None else _canonical(shard.report_root, separators, absolute_ok=True, root=True)
    if shard.analyzed_files is None:
        return None, root
    _need(isinstance(shard.analyzed_files, tuple) and len(shard.analyzed_files) <= MAX_INVENTORY)
    scope = {_canonical(path, separators) for path in shard.analyzed_files}
    _need(len(scope) == len(shard.analyzed_files))
    return scope, root


def _identity(finding: Finding, path: Optional[str]) -> tuple[Any, ...]:
    # Preserve distinctions in message content/severity. Only newline encoding
    # is normalized. Message text remains private and is never emitted.
    messages = tuple(value.replace("\r\n", "\n").replace("\r", "\n") for value in finding.message)
    return (path, finding.rule, finding.line, finding.column, finding.end_line, finding.end_column,
            finding.level, messages)


def merge_changed_quality(shards: Sequence[QualityShard], patch: bytes, *,
                          source_root: Optional[Path] = None, normalize_separators: bool = False,
                          max_changed_findings: Optional[int] = None,
                          min_clean_changed_percent: Optional[str] = None,
                          show_identifiers: bool = False,
                          diff_include: tuple[str, ...] = (),
                          diff_exclude: tuple[str, ...] = ()) -> dict[str, Any]:
    """Return observed distinct findings and union of affected changed line ranges.

    Shards can cover different files for the same compatible checker. Every
    selected checker must attest full scope on all changed files before a
    clean-line fraction/gate can pass. Attestation is never authentication.
    """
    _need(type(normalize_separators) is bool and type(show_identifiers) is bool
          and 1 <= len(shards) <= MAX_REPORTS and type(patch) is bytes
          and (max_changed_findings is None or (type(max_changed_findings) is int and 0 <= max_changed_findings <= MAX_FINDINGS))
          and (min_clean_changed_percent is None or type(min_clean_changed_percent) is str))
    minimum = None if min_clean_changed_percent is None else parse_threshold(
        min_clean_changed_percent, name="minimum clean changed percent", maximum=100)
    changed, opaque, removed = _patch(patch, normalize_separators)
    selection_evidence = None
    if diff_include or diff_exclude:
        from coverwhy_diff_scope import select_patch
        selection = select_patch(patch.decode("utf-8-sig"), include=diff_include, exclude=diff_exclude,
                                 normalize_separators=normalize_separators)
        # Consume validated entries, never reserialize their hunks. The original
        # full patch was validated before selecting, so narrowing cannot hide
        # malformed input. Recompute removed identities in the selected scope.
        targets = {entry.new_path for entry in selection.entries if entry.new_path is not None}
        changed = {path: item for path, item in changed.items() if path in targets}
        opaque &= {path for path in targets if path is not None}
        removed = {entry.old_path for entry in selection.entries
                   if entry.old_path is not None and
                   (entry.new_path is None or entry.status == "renamed" and entry.old_path != entry.new_path)} - targets
        selection_evidence = selection.as_dict()
        if not show_identifiers:
            selection_evidence["include_count"] = len(selection_evidence.pop("include"))
            selection_evidence["exclude_count"] = len(selection_evidence.pop("exclude"))
    source_lengths = _source_lengths(changed, source_root)
    issues: set[str] = set()
    revisions = set()
    group_scopes: dict[tuple[Any, ...], set[str]] = defaultdict(set)
    producer_groups: dict[str, set[tuple[Any, ...]]] = defaultdict(set)
    group_sources: dict[tuple[Any, ...], dict[str, set[tuple[str, str]]]] = defaultdict(lambda: defaultdict(set))
    reverse_paths: dict[tuple[Any, ...], dict[tuple[str, str], set[str]]] = defaultdict(lambda: defaultdict(set))
    observations: dict[tuple[Any, ...], tuple[Finding, Optional[str], set[int]]] = {}
    positions: dict[tuple[Any, ...], set[tuple[Any, ...]]] = defaultdict(set)
    total_bytes = total_findings = duplicate_observations = 0
    receipts: list[dict[str, Any]] = []
    for idx, shard in enumerate(shards, 1):
        scope, root = _receipt(shard, normalize_separators)
        revisions.add(shard.source_revision)
        total_bytes += len(shard.data)
        _need(total_bytes <= MAX_TOTAL_BYTES)
        custom_receipt = None
        if shard.format == "custom-json":
            from coverwhy_custom_quality import decode_custom_quality
            _need(root is None and not normalize_separators)
            decoded = decode_custom_quality(shard.data)
            report = decoded.report
            _need(report.version == shard.producer_version)
            _need(decoded.source_revision is None or decoded.source_revision == shard.source_revision)
            _need(decoded.configuration_sha256 is None or decoded.configuration_sha256 == shard.configuration_sha256)
            embedded_inventory = None if report.inventory is None else {path for _, path in report.inventory}
            _need(scope is None or scope == embedded_inventory)
            if shard.scope_complete:
                _need(decoded.source_revision is not None and decoded.configuration_sha256 is not None
                      and scope is not None and scope == embedded_inventory)
            custom_receipt = {"source_revision": decoded.source_revision,
                              "configuration_sha256": decoded.configuration_sha256,
                              "declared_inventory_files": None if embedded_inventory is None else len(embedded_inventory),
                              "decoded_report_complete": report.complete,
                              "report_provenance_verified": False}
        else:
            parse_report = parse_more_saved_quality if shard.format in EXTRA_FORMATS else parse_saved_quality
            report = parse_report(shard.data, shard.format)
        total_findings += len(report.findings)
        _need(total_findings <= MAX_FINDINGS)
        producer = report.producer.casefold()
        # Cross-dialect or version/config conflicts are deliberately not
        # equated; no col-unit or rule-severity equivalence is inferred.
        group = (producer, report.format, shard.producer_version, shard.configuration_sha256,
                 "sarif_unicode_codepoint_columns" in report.scope_notes)
        producer_groups[producer].add(group)
        valid_scope = shard.scope_complete and report.complete and scope is not None
        if report.version is not None and report.version != shard.producer_version:
            issues.add("producer_version_receipt_conflict")
            valid_scope = False
        if not report.complete:
            issues.add("incomplete_checker_report")
        if scope is None or not shard.scope_complete:
            issues.add("missing_attested_scope_inventory")
        bases = {ident: (parent, uri) for ident, parent, uri in report.uri_bases}
        sources = set(report.inventory or ()) | {f.source for f in report.findings}
        mapped = {src: _source_path(src, report, root, normalize_separators, bases) for src in sources}
        if any(path is None for path in mapped.values()):
            issues.add("unresolved_report_path")
            valid_scope = False
        for src, path in mapped.items():
            if path is not None:
                # Include explicit base-root context when an alias could
                # otherwise conceal different reported source identities.
                group_sources[group][path].add((src[0], src[1]))
                reverse_paths[group][src].add(path)
        if report.inventory is not None:
            inventory = {mapped[src] for src in report.inventory if mapped[src] is not None}
            if scope is not None and inventory != scope:
                issues.add("producer_inventory_receipt_conflict")
                valid_scope = False
        if scope is not None and any(mapped[f.source] not in scope for f in report.findings):
            issues.add("finding_outside_receipt_scope")
            valid_scope = False
        if valid_scope and scope is not None:
            group_scopes[group].update(scope)
        else:
            group_scopes[group]  # Preserve groups with no established scope.
        receipts.append(dict(report=idx, sha256=shard.report_sha256, group=group,
                             attested_scope_files=len(scope) if scope is not None else None,
                             scope_accepted=valid_scope, finding_count=len(report.findings)))
        if custom_receipt is not None:
            receipts[-1]["embedded_custom_receipt"] = custom_receipt
        for finding in report.findings:
            path = mapped[finding.source]
            identity = _identity(finding, path)
            key: tuple[Any, ...]
            if path is None:
                # Unknown paths are never assumed to be the same finding.
                key = (group, "unresolved", idx, finding.ref)
            else:
                key = (group, "known", identity)
                positions[(group, *identity[:6])].add(identity)
            if key in observations:
                duplicate_observations += 1
                observations[key][2].add(idx)
            else:
                observations[key] = (finding, path, {idx})
    if len(revisions) != 1:
        issues.add("source_revision_receipt_conflict")
    if any(len(groups) != 1 for groups in producer_groups.values()):
        issues.add("incompatible_checker_report_semantics")
    aliases = {(group, path) for group, paths in group_sources.items()
               for path, raw in paths.items() if len(raw) > 1}
    for group, raw_paths in reverse_paths.items():
        aliases.update((group, path) for paths in raw_paths.values() if len(paths) > 1 for path in paths)
    if aliases:
        issues.add("conflicting_report_path_aliases")
    if any(len(identities) > 1 for identities in positions.values()):
        issues.add("conflicting_finding_identity_details")
    absent_scope = set(changed) - set.intersection(*(set(scope) for scope in group_scopes.values()))
    if absent_scope:
        issues.add("changed_files_without_all_checker_scope")
    missing_source = set(changed) - set(source_lengths)
    if missing_source:
        issues.add("candidate_source_unverified")
    if opaque:
        issues.add("opaque_patch_files")
    group_ids = {group: "checker-" + str(index) for index, group in enumerate(sorted(group_scopes), 1)}
    paths = set(changed) | {path for _, path, _ in observations.values() if path is not None} | opaque
    path_ids = {path: "file-" + str(index) for index, path in enumerate(sorted(paths), 1)}
    groups_counts: dict[Any, Counter[str]] = defaultdict(Counter)
    totals: Counter[str] = Counter({"changed": 0, "outside_changed_lines": 0, "outside_patch": 0, "unresolved": 0})
    intervals: dict[str, list[tuple[int, int]]] = defaultdict(list)
    rows: list[dict[str, Any]] = []
    for key, (finding, path, report_refs) in observations.items():
        group = key[0]
        classification = "unresolved"
        if (path is not None and (group, path) not in aliases and path not in opaque and path not in removed
                and finding.line is not None):
            start, end = finding.line, finding.end_line or finding.line
            if finding.end_column == 1 and end > start:
                end -= 1
            if path not in changed:
                classification = "outside_patch"
            elif path in source_lengths and start <= source_lengths[path] and (finding.end_line or start) <= source_lengths[path]:
                numbers = changed[path][1]
                low, high = bisect.bisect_left(numbers, start), bisect.bisect_right(numbers, end)
                if low < high:
                    classification = "changed"
                    intervals[path].append((low, high))
                else:
                    classification = "outside_changed_lines"
        totals[classification] += 1
        groups_counts[group][classification] += 1
        if len(rows) < MAX_DISPLAY_ROWS:
            row = dict(checker=group_ids[group], path=path_ids.get(path) if path is not None else None,
                       start_line=finding.line, end_line=finding.end_line, severity=finding.level,
                       classification=classification, report_refs=sorted(report_refs))
            if show_identifiers:
                row.update(path_text=path, rule=finding.rule, tool=group[0])
            rows.append(row)
    if totals["unresolved"]:
        issues.add("unresolved_finding_evidence")
    changed_lines = sum(len(numbers) for _, numbers in changed.values())
    affected = sum(_union_size(v) for v in intervals.values())
    complete = bool(changed_lines and not issues)
    checker_rows = []
    for group in sorted(group_scopes):
        item = dict(checker=group_ids[group], format=group[1], counts=dict(groups_counts[group]),
                    attested_scope_files=len(group_scopes[group]),
                    changed_files_without_scope_evidence=len(set(changed) - group_scopes[group]))
        if show_identifiers:
            item.update(tool=group[0], version=group[2])
        checker_rows.append(item)
    for receipt in receipts:
        receipt["checker"] = group_ids[receipt.pop("group")]
    result: dict[str, Any] = dict(
        schema="coverwhy-changed-quality-union-v1", format="quality-union",
        status="complete_attested" if complete else "no_changed_lines" if not changed_lines and not opaque else "inconclusive",
        counts=dict(totals), observed_input_findings=total_findings, duplicate_observations=duplicate_observations,
        distinct_observed_findings=len(observations), changed_textual_lines=changed_lines,
        observed_affected_changed_lines=affected, attested_clean_changed_lines=changed_lines-affected if complete else None,
        attested_clean_changed_line_fraction=[changed_lines-affected, changed_lines] if complete else None,
        scope_attested_by_caller=all(s.scope_complete and s.analyzed_files is not None for s in shards),
        report_complete=not issues, source_verified_changed_files=len(source_lengths),
        changed_files_without_source_proof=len(missing_source), changed_files_without_scope_evidence=len(absent_scope),
        opaque_files=len(opaque), ambiguous_paths=len(aliases), rows=rows, omitted_rows=len(observations)-len(rows),
        checkers=checker_rows, receipts=receipts, incomplete_reasons=sorted(issues),
        limits=["Only exact compatible checker identities are deduplicated; distinct tools remain separate evidence.",
                "Clean-line scope requires each selected checker to cover every changed file and a common caller-attested revision.",
                "Receipt hashes bind saved report bytes; analysis completion and source/configuration attestations are caller assertions.",
                "No checker execution, message text, source snippets, or network requests are used."])
    if selection_evidence is not None:
        result["diff_scope"] = selection_evidence
    if max_changed_findings is not None or minimum is not None:
        failures = []
        if max_changed_findings is not None and totals["changed"] > max_changed_findings:
            failures.append("observed_changed_finding_budget_exceeded")
        if not complete:
            failures.append("insufficient_attested_changed_line_evidence")
        elif minimum is not None and 100 * Fraction(changed_lines - affected, changed_lines) < minimum:
            failures.append("attested_clean_changed_line_percent_below_minimum")
        result["changed_quality_gate"] = dict(status="fail" if failures else "pass", complete=complete,
                                               max_changed_findings=max_changed_findings,
                                               min_clean_changed_percent=min_clean_changed_percent, failures=failures)
    return result
