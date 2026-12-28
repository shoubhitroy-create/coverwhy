"""Exact mapped JaCoCo module line union with caller-attested shard identity.

Distinct modules may occupy different source roots. Only same-module line
hits may be ORed, and only over an identical explicit measured line and
instruction-total identity universe with matching producer/configuration
receipts. Branch counters are never ORed.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
import re
import json
import sys
from typing import Any, Optional, Sequence

from coverwhy import MAX_REPORT_BYTES, Profile, _decode_json, _percent_text, parse_threshold
from coverwhy_java_line_profiles import JavaLineProfile, parse_java_line_profile
from coverwhy_line_diff import _compare_profile, _path, _relative

MAX_MODULE_REPORTS = 16
MAX_TOTAL_BYTES = 64 * 1024 * 1024
MAX_LINE_IDENTITIES = 1_000_000
_SHA = re.compile(r"[0-9a-f]{64}")
_REV = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")


@dataclass(frozen=True)
class JaCoCoModuleShard:
    data: bytes
    report_sha256: str
    project_prefix: str
    source_revision: str
    configuration_sha256: str
    producer: str


def _check(shard: JaCoCoModuleShard) -> str:
    if (not isinstance(shard, JaCoCoModuleShard) or type(shard.data) is not bytes
            or not 0 < len(shard.data) <= MAX_REPORT_BYTES
            or not isinstance(shard.report_sha256, str) or not _SHA.fullmatch(shard.report_sha256)
            or sha256(shard.data).hexdigest() != shard.report_sha256):
        raise ValueError("JaCoCo module receipt does not match bounded report bytes")
    if (not isinstance(shard.source_revision, str) or not _REV.fullmatch(shard.source_revision)
            or not isinstance(shard.configuration_sha256, str) or not _SHA.fullmatch(shard.configuration_sha256)
            or not isinstance(shard.producer, str) or not shard.producer.strip()
            or not shard.producer.isprintable() or len(shard.producer) > 256
            or not isinstance(shard.project_prefix, str)):
        raise ValueError("JaCoCo module receipts require explicit source revision, producer, configuration and prefix")
    if not shard.project_prefix:
        return ""
    prefix = _relative(_path(shard.project_prefix, False))
    if prefix != shard.project_prefix:
        raise ValueError("JaCoCo module prefix must be a canonical repository-relative path")
    return prefix


def _native(data: bytes) -> JavaLineProfile:
    parsed = parse_java_line_profile(data, "jacoco")
    if (parsed.uncertain or parsed.profile.notes or parsed.profile.incomplete
            or not parsed.instruction_scope_complete):
        raise ValueError("JaCoCo module report has unresolved or incomplete source evidence")
    if set(parsed.lines) != set(parsed.detail):
        raise ValueError("JaCoCo module line and instruction source identities disagree")
    return parsed


def _scope(profile: JavaLineProfile) -> tuple[dict[str, dict[int, int]], dict[str, dict[int, int]]]:
    # Totals detect changes in instrumentation scope even where the number of
    # measured lines is unchanged. No covered instruction identity is inferred.
    instructions = {path: {nr: c + m for nr, (c, m) in rows.items()}
                    for path, rows in profile.detail.items()}
    branches = {path: {nr: c + m for nr, (c, m) in rows.items()}
                for path, rows in profile.branches.items()}
    return instructions, branches


def compare_jacoco_modules(shards: Sequence[JaCoCoModuleShard], diff_text: str, *,
                           source_root: Optional[Path] = None,
                           diff_include: Optional[tuple[str, ...]] = None,
                           diff_exclude: tuple[str, ...] = (),
                           min_changed_coverage: Optional[str] = None) -> dict[str, Any]:
    """Combine disjoint explicit roots or compatible same-root line shards.

    Different roots never share file identities. An exact same-prefix module
    may have multiple complementary reports; their reported line and
    instruction-total scopes must be identical. Receipts bind report bytes
    to caller assertions, not independently verified source provenance.
    """
    if not 2 <= len(shards) <= MAX_MODULE_REPORTS:
        raise ValueError("provide two to sixteen JaCoCo module reports")
    if min_changed_coverage is not None and not isinstance(min_changed_coverage, str):
        raise ValueError("minimum coverage must be an exact threshold string")
    threshold = parse_threshold(min_changed_coverage, name="minimum changed coverage", maximum=100) if min_changed_coverage is not None else None
    seen = set()
    common_revision = None
    common_producer = None
    groups: dict[str, tuple[JavaLineProfile, str]] = {}
    receipts: dict[str, list[str]] = {}
    total_bytes = total_lines = 0
    for shard in shards:
        prefix = _check(shard)
        if shard.report_sha256 in seen:
            raise ValueError("duplicate JaCoCo module report bytes")
        seen.add(shard.report_sha256)
        total_bytes += len(shard.data)
        if total_bytes > MAX_TOTAL_BYTES:
            raise ValueError("combined JaCoCo module input exceeds its byte limit")
        if common_revision is None:
            common_revision, common_producer = shard.source_revision, shard.producer
        elif shard.source_revision != common_revision or shard.producer != common_producer:
            raise ValueError("JaCoCo module source revision or producer identity differs")
        profile = _native(shard.data)
        total_lines += sum(len(rows) for rows in profile.lines.values())
        if total_lines > MAX_LINE_IDENTITIES:
            raise ValueError("JaCoCo module line identity limit exceeded")
        receipts.setdefault(prefix, []).append(shard.report_sha256)
        if prefix not in groups:
            groups[prefix] = profile, shard.configuration_sha256
            continue
        prior, prior_configuration = groups[prefix]
        if (prior_configuration != shard.configuration_sha256 or profile.metric != prior.metric
                or _scope(prior) != _scope(profile) or prior.lines.keys() != profile.lines.keys()
                or any(prior.lines[path].keys() != rows.keys() for path, rows in profile.lines.items())):
            raise ValueError("JaCoCo same-module shards have incompatible configuration or identity scope")
        for path, rows in profile.lines.items():
            for nr, hit in rows.items():
                prior.lines[path][nr] = prior.lines[path][nr] or hit

    mapped: dict[str, dict[int, bool]] = {}
    module_rows = []
    for prefix, (parsed, configuration) in sorted(groups.items()):
        for path, lines in parsed.lines.items():
            target = f"{prefix}/{path}" if prefix else path
            if target in mapped:
                raise ValueError("explicit JaCoCo module prefixes map to overlapping source identity")
            mapped[target] = lines
        module_rows.append(dict(project_prefix=prefix, report_sha256=sorted(receipts[prefix]),
                                configuration_sha256=configuration, files=len(parsed.lines),
                                measured_lines=sum(len(rows) for rows in parsed.lines.values()),
                                covered_lines=sum(sum(rows.values()) for rows in parsed.lines.values())))
    counts = {path: (sum(rows.values()), len(rows)) for path, rows in mapped.items()}
    merged_profile = Profile(counts, "jacoco", "lines", {}, branch_data_present=any(
        any(parsed.branches.values()) for parsed, _ in groups.values()))
    result = _compare_profile(merged_profile, mapped, frozenset(), "jacoco", diff_text,
                              source_root=source_root, report_root=None, normalize_separators=False,
                              diff_include=diff_include, diff_exclude=diff_exclude)
    result["metric"] = "jacoco_instruction_line"
    coverage = result["counts"]
    measured = coverage["covered"] + coverage["uncovered"]
    percent = _percent_text(100 * coverage["covered"] / measured, coverage["covered"] in (0, measured)) if measured else None
    result["coverage_percent"] = percent
    result["observed_subset_coverage_percent"] = percent
    complete = result["status"] == "complete" and result["source_verified"] is True
    if not complete:
        result["coverage_percent"] = None
    result["modules"] = module_rows
    result["module_attestation"] = dict(source_revision=common_revision, producer=common_producer,
                                         caller_attested=True, independently_verified=False)
    result["branch_counts"] = None
    result["branch_merge_supported"] = False
    result["limits"].append("JaCoCo line OR is conditional on exact same-module measured-line and instruction-total scopes and caller receipts; no branch or instruction identity OR is inferred.")
    result["limits"].append("Separate module prefixes are exact repository-relative identities; grouped JaCoCo reports or colliding module roots are not inferred.")
    if diff_include is not None or diff_exclude:
        from coverwhy_diff_scope import select_patch
        result["diff_scope"] = select_patch(diff_text, include=diff_include or (), exclude=diff_exclude).as_dict()
    if threshold is not None:
        passed = bool(complete and measured and Fraction(100 * coverage["covered"], measured) >= threshold)
        result["changed_line_gate"] = dict(status="pass" if passed else "fail", complete=complete,
                                           covered=coverage["covered"], measured=measured,
                                           threshold=min_changed_coverage)
    return result


def read_jacoco_module_shards(paths: Sequence[Path], receipt_path: Path, *,
                              attest_receipts: bool, native_head: Optional[str] = None) -> list[JaCoCoModuleShard]:
    """Read bounded ordered receipts and report bytes once for either CLI route."""
    from coverwhy_evidence_io import read_selected_bytes
    if not 2 <= len(paths) <= MAX_MODULE_REPORTS or attest_receipts is not True:
        raise ValueError("two to sixteen reports and explicit module receipt attestation required")
    receipts = _decode_json(read_selected_bytes(receipt_path, 65536).decode("utf-8-sig"))
    keys = {"report_sha256", "project_prefix", "source_revision", "configuration_sha256", "producer"}
    if not isinstance(receipts, list) or len(receipts) != len(paths):
        raise ValueError("ordered module receipts required")
    remaining = MAX_TOTAL_BYTES
    shards = []
    for path, receipt in zip(paths, receipts):
        if (not isinstance(receipt, dict) or set(receipt) != keys
                or not all(type(v) is str for v in receipt.values())
                or native_head is not None and receipt["source_revision"] != native_head
                or remaining <= 0):
            raise ValueError("invalid module receipt")
        data = read_selected_bytes(path, min(remaining, MAX_REPORT_BYTES))
        remaining -= len(data)
        shards.append(JaCoCoModuleShard(data, receipt["report_sha256"], receipt["project_prefix"],
                                        receipt["source_revision"], receipt["configuration_sha256"], receipt["producer"]))
    return shards


def main(argv: Optional[list[str]] = None) -> int:
    """Separate module-line route; no change to the one-report Java CLI."""
    from coverwhy_evidence_io import EvidenceArgumentParser, emit_stdout, read_selected_bytes
    from coverwhy_git_diff import acquire_git_diff

    parser = EvidenceArgumentParser(description=__doc__)
    parser.add_argument("reports", nargs="+", type=Path, help="two to sixteen saved JaCoCo XML reports")
    parser.add_argument("--receipts", type=Path, required=True, help="ordered JSON module receipt array")
    parser.add_argument("--attest-receipts", action="store_true", required=True)
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--diff", type=Path)
    scope.add_argument("--git-root", type=Path, help="trusted local Git worktree")
    parser.add_argument("--git-mode", choices=("committed", "merge-base"))
    parser.add_argument("--git-base")
    parser.add_argument("--git-head")
    parser.add_argument("--source-root", type=Path)
    parser.add_argument("--diff-include", action="append", default=[])
    parser.add_argument("--diff-exclude", action="append", default=[])
    parser.add_argument("--min-changed-coverage")
    args = parser.parse_args(argv)
    try:
        if not 2 <= len(args.reports) <= MAX_MODULE_REPORTS:
            raise ValueError("invalid report count")
        git_patch = None
        if args.git_root is not None:
            if args.git_mode is None or args.git_base is None or args.git_head is None:
                raise ValueError("immutable Git scope requires explicit refs")
            git_patch = acquire_git_diff(args.git_root, mode=args.git_mode, base=args.git_base, head=args.git_head)
            patch = git_patch.text
        else:
            if args.git_mode is not None or args.git_base is not None or args.git_head is not None:
                raise ValueError("conflicting patch scopes")
            patch = read_selected_bytes(args.diff, MAX_REPORT_BYTES).decode("utf-8-sig")
        shards = read_jacoco_module_shards(args.reports, args.receipts,
                                           attest_receipts=args.attest_receipts,
                                           native_head=git_patch.head_commit if git_patch is not None else None)
        result = compare_jacoco_modules(shards, patch, source_root=args.source_root,
                                        diff_include=tuple(args.diff_include) or None,
                                        diff_exclude=tuple(args.diff_exclude),
                                        min_changed_coverage=args.min_changed_coverage)
        if git_patch is not None:
            git_info = asdict(git_patch)
            git_info.pop("text", None)
            result["git_patch"] = git_info
        result["report_provenance_verified"] = False
        text = json.dumps(result, ensure_ascii=True, sort_keys=True).replace("##[", "#\\u0023[")
    except (ValueError, TypeError, KeyError, OSError, RecursionError, OverflowError):
        print("Invalid, incomplete or incompatible JaCoCo module inputs.", file=sys.stderr)
        return 2
    rc = emit_stdout(text)
    return rc if rc else int(result.get("changed_line_gate", {}).get("status") == "fail")


if __name__ == "__main__":
    raise SystemExit(main())
