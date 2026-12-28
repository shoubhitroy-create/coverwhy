"""Conservative OR of explicit line identities from compatible saved report shards.

No tests are run and no source paths are opened. A caller attestation is an
assertion, not verified provenance. Branch/method aggregates are never merged.
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Any, NoReturn, Optional
from xml.parsers import expat
import re

from coverwhy import MAX_REPORT_BYTES
from coverwhy_line_diff import _absolute, _path
from cobertura import parse_cobertura_lines
from lcov import parse_lcov_lines
from pydiff import parse_coverage_py_lines

MAX_REPORTS = 32
MAX_MERGED_IDENTITIES = 1_000_000
_FORMATS = frozenset({"coverage-py", "lcov", "cobertura"})
Identity = tuple[str, int]


def _canonical(raw: str, root: Optional[str], separators: bool) -> tuple[str, bool]:
    """Return a lexical identity and whether its requested root mapping succeeded."""
    key = _path(raw, separators)
    if root is not None:
        prefix = root if root == "/" else root + "/"
        if not key.startswith(prefix):
            return key, False  # Keep observed literal ID, never silently drop.
        key = key[len(prefix):]
        if not key:
            raise ValueError("report root refers to a file rather than a prefix")
    return key, not _absolute(key) and "\\" not in key


class _RootSeen(Exception):
    pass


def _cobertura_declares_branches(data: bytes) -> bool:
    """Recognise root branch aggregates on an already validated report.

    The main parser does not count branch-only header declarations. Read
    exactly the first element without fetching DTDs, resolving external
    references or processing the rest of the document.
    """
    present = False
    parser = expat.ParserCreate(namespace_separator=" ")
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    parser.ExternalEntityRefHandler = lambda *_args: 0

    def root(_name: str, attrs: dict[str, str]) -> None:
        nonlocal present
        for name in ("branches-valid", "branches-covered", "branch-rate"):
            if name in attrs:
                value = attrs[name]
                # A nonzero or unrecognised declaration is evidence that
                # branch metadata exists, not permission to compute totals.
                if not re.fullmatch(r"0+(?:\.0*)?(?:[eE][+-]?[0-9]+)?", value):
                    present = True
        raise _RootSeen

    parser.StartElementHandler = root
    try:
        parser.Parse(data, True)
    except _RootSeen:
        return present
    return False


def _parse(data: bytes, fmt: str) -> tuple[dict[str, dict[int, bool]], dict[str, set[int]], set[str], bool, bool]:
    """Known line maps, exclusions, uncertain paths, parser caution, branch presence."""
    if fmt == "coverage-py":
        p = parse_coverage_py_lines(data.decode("utf-8-sig"))
        lines = {path: {**dict.fromkeys(file.missing, False), **dict.fromkeys(file.executed, True)}
                 for path, file in p.files.items()}
        excluded = {path: set(file.excluded) for path, file in p.files.items()}
        legacy_uncertain = set(p.covered_counts or {})
        return lines, excluded, legacy_uncertain, bool(legacy_uncertain), p.branch_data_present
    if fmt == "lcov":
        profile, lines, uncertain = parse_lcov_lines(data.decode("utf-8-sig"))
    else:
        profile, lines, uncertain = parse_cobertura_lines(data)
    ambiguous = set(uncertain) | {path for path, _ in profile.incomplete}
    branch_present = profile.branch_data_present or (fmt == "cobertura" and _cobertura_declares_branches(data))
    return lines, {}, ambiguous, bool(profile.notes or profile.incomplete or ambiguous), branch_present


def merge_line_reports(
    reports: Sequence[bytes | str], fmt: str, *,
    report_roots: Optional[Sequence[Optional[str]]] = None,
    same_revision_and_config: bool = False,
    normalize_separators: bool = False,
) -> dict[str, Any]:
    """Return a line-only union or explicitly incomplete diagnostic.

    Every shard must have the same format/metric and explicitly compatible
    lexical file/line universe. Each report root, when supplied, is stripped
    only as an exact component prefix. The caller must assert common revision
    and coverage configuration; equal measured IDs alone are not provenance.
    The exact covered/measured counters are null whenever evidence is partial.
    """
    if not isinstance(fmt, str) or fmt not in _FORMATS:
        raise ValueError("OR merge requires one common line-report format: coverage-py, lcov, or cobertura")
    if type(same_revision_and_config) is not bool or type(normalize_separators) is not bool:
        raise ValueError("merge attestation and separator policy must be boolean")
    if not isinstance(reports, Sequence) or isinstance(reports, (str, bytes)) or not 2 <= len(reports) <= MAX_REPORTS:
        raise ValueError(f"provide 2 to {MAX_REPORTS} report shards")
    if report_roots is None:
        roots: list[Optional[str]] = [None] * len(reports)
    elif isinstance(report_roots, Sequence) and not isinstance(report_roots, (str, bytes)) and len(report_roots) == len(reports):
        roots = [_path(root, normalize_separators, allow_root=True) if root is not None else None for root in report_roots]
    else:
        raise ValueError("provide exactly one optional root mapping for each shard")

    total_bytes = 0
    union: dict[Identity, bool] = {}
    common: Optional[set[Identity]] = None
    baseline_files: Optional[set[str]] = None
    baseline_exclusions: Optional[set[Identity]] = None
    reasons: set[str] = set()
    branch_present = False
    withheld_files = set()
    if not same_revision_and_config:
        reasons.add("same revision and coverage configuration were not attested")
    for report, root in zip(reports, roots):
        if not isinstance(report, (str, bytes)):
            raise ValueError("each report must be bytes or text")
        # Bound input before encoding, then bound the actual encoded size.
        if len(report) > MAX_REPORT_BYTES:
            raise ValueError("report shard exceeds the byte limit")
        data = report.encode("utf-8") if isinstance(report, str) else report
        total_bytes += len(data)
        if total_bytes > MAX_REPORT_BYTES:
            raise ValueError("combined report shards exceed the aggregate byte limit")
        lines, exclusions, uncertain, cautioned, has_branches = _parse(data, fmt)
        branch_present = branch_present or has_branches
        if cautioned:
            reasons.add("report parser flagged ambiguous, incomplete or inconsistent coverage evidence")
        current: dict[Identity, bool] = {}
        current_files = set()
        current_exclusions: set[Identity] = set()
        for raw, items in lines.items():
            key, mapped = _canonical(raw, root, normalize_separators)
            if key in current_files:
                raise ValueError("duplicate normalized report path")
            current_files.add(key)
            if not mapped:
                reasons.add("one or more report paths lack an exact canonical root mapping")
            if raw in uncertain:
                # Do not OR a possibly invented hit with another shard.
                withheld_files.add(key)
                continue
            current_exclusions.update((key, n) for n in exclusions.get(raw, ()))
            for n, hit in items.items():
                identity = (key, n)
                current[identity] = hit
                if len(current) > MAX_MERGED_IDENTITIES:
                    raise ValueError("shard exceeds the line identity limit")
        if baseline_files is None:
            baseline_files = current_files
            baseline_exclusions = current_exclusions
        elif current_files != baseline_files:
            reasons.add("shards have different file universes")
        if current_exclusions != baseline_exclusions:
            reasons.add("shards have different explicitly excluded source-line identities")
        identities = set(current)
        if common is None:
            common = identities
        else:
            common.intersection_update(identities)
        for identity, hit in current.items():
            union[identity] = union.get(identity, False) or hit
            if len(union) > MAX_MERGED_IDENTITIES:
                raise ValueError("merged reports exceed the line identity limit")
    assert common is not None
    disagreement = set(union).difference(common)
    if disagreement:
        reasons.add("shards have different measured line universes")
    if not union:
        reasons.add("no observed measured line identities")
    if withheld_files:
        reasons.add("uncertain report file identities were withheld from the observed union")
    covered = sorted(identity for identity, hit in union.items() if hit)
    hits: dict[str, dict[int, bool]] = {}
    for (path, line), hit in sorted(union.items()):
        hits.setdefault(path, {})[line] = hit
    complete = not reasons
    return {
        "format": fmt,
        "metric": "line",
        "status": "complete" if complete else "inconclusive",
        "complete": complete,
        "same_revision_and_config_attested": same_revision_and_config,
        "observed_distinct_lines": len(union),
        "observed_covered_lower_bound": len(covered),
        "common_measured_lines": len(common),
        "scope_disagreement_lines": len(disagreement),
        "exact_covered": len(covered) if complete else None,
        "exact_measured": len(union) if complete else None,
        "covered_ids": [[path, line] for path, line in covered],
        "scope_disagreement_ids": [[path, line] for path, line in sorted(disagreement)],
        "withheld_files": sorted(withheld_files),
        "line_hits": hits,
        "reasons": sorted(reasons),
        "branch_data_present": branch_present,
        "branch_counts": None,
        "branch_merge_status": "not_merged" if branch_present else "not_present",
        "limits": [
            "Observed counts describe literal reported identities, not proven distinct source files when mapping is incomplete.",
            "Caller attestation is not independent revision or configuration verification.",
            "Aggregate branch, function, method and statement counters are not OR-merged.",
            "Inconclusive evidence cannot certify an exact coverage gate.",
        ],
    }



# Distinct modules are not same-scope shards: do not weaken existing OR.
MAX_DISJOINT_MODULES = 16
_MODULE_SHA = re.compile(r"[0-9a-f]{64}")
_MODULE_REV = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
_MODULE_FIELDS = {"report_sha256", "module_prefix", "report_root",
                  "source_revision", "configuration_sha256", "producer"}


def read_disjoint_module_reports(paths: Sequence[Any], receipt_path: Any, *,
                                 attested: bool, native_head: Optional[str] = None
                                 ) -> tuple[list[bytes], list[dict[str, str]]]:
    from coverwhy import _decode_json
    from coverwhy_evidence_io import read_selected_bytes
    if attested is not True or not 2 <= len(paths) <= MAX_DISJOINT_MODULES:
        raise ValueError("disjoint module receipts require 2–16 reports and explicit attestation")
    entries = _decode_json(read_selected_bytes(receipt_path, 65536).decode("utf-8-sig"))
    if not isinstance(entries, list) or len(entries) != len(paths):
        raise ValueError("provide exactly one ordered receipt per disjoint module report")
    reports = []
    remaining = MAX_REPORT_BYTES
    for path, entry in zip(paths, entries):
        if (not isinstance(entry, dict) or set(entry) != _MODULE_FIELDS
                or not all(type(v) is str for v in entry.values())
                or native_head is not None and native_head != entry["source_revision"]
                or remaining <= 0):
            raise ValueError("invalid disjoint module receipt or immutable source revision mismatch")
        data = read_selected_bytes(path, remaining)
        remaining -= len(data)
        reports.append(data)
    return reports, entries


def _module_path(path: str) -> str:
    from coverwhy_line_diff import _relative
    from coverwhy_workspace.safeio import allowed
    normalized = _relative(_path(path, False))
    if normalized != path or not all(allowed(part) for part in path.split("/")):
        raise ValueError("disjoint module paths must be exact safe repository-relative identities")
    return normalized


def _module_alias(path: str) -> str:
    import unicodedata
    return unicodedata.normalize("NFC", path).casefold()


def compare_disjoint_module_lines(
    reports: Sequence[bytes], receipts: Sequence[dict[str, str]], fmt: str, diff_text: str, *,
    source_root: Any, diff_include: Optional[tuple[str, ...]] = None,
    diff_exclude: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Aggregate disjoint explicit module line scopes, never OR shards.

    Receipts attest revision, configuration, producer and report bytes.
    Different producers/configurations across physically disjoint modules do
    not imply native instruction or branch coverage equivalence.
    """
    from hashlib import sha256
    from coverwhy import Profile
    from coverwhy_line_diff import _compare_profile
    if fmt not in ("lcov", "cobertura") or not 2 <= len(reports) <= MAX_DISJOINT_MODULES:
        raise ValueError("disjoint module scope supports 2–16 LCOV or Cobertura reports")
    if len(receipts) != len(reports) or source_root is None:
        raise ValueError("disjoint module scope requires ordered receipts and candidate source")
    mapped: dict[str, dict[int, bool]] = {}
    aliases: set[str] = set()
    prefixes: set[str] = set()
    seen_reports: set[str] = set()
    modules = []
    revision = None
    total_bytes = total_lines = 0
    branch_present = False
    for report, entry in zip(reports, receipts):
        if (not isinstance(entry, dict) or set(entry) != _MODULE_FIELDS
                or not all(type(v) is str for v in entry.values())
                or type(report) is not bytes or not 0 < len(report) <= MAX_REPORT_BYTES
                or not _MODULE_SHA.fullmatch(entry["report_sha256"])
                or sha256(report).hexdigest() != entry["report_sha256"]
                or not _MODULE_SHA.fullmatch(entry["configuration_sha256"])
                or not _MODULE_REV.fullmatch(entry["source_revision"])
                or not entry["producer"].strip() or not entry["producer"].isprintable()
                or len(entry["producer"]) > 256):
            raise ValueError("invalid or mismatched disjoint module receipt")
        if entry["report_sha256"] in seen_reports:
            raise ValueError("duplicate module report bytes")
        seen_reports.add(entry["report_sha256"])
        total_bytes += len(report)
        if total_bytes > MAX_REPORT_BYTES:
            raise ValueError("disjoint module reports exceed aggregate byte limit")
        if revision is None:
            revision = entry["source_revision"]
        elif revision != entry["source_revision"]:
            raise ValueError("disjoint module source revisions disagree")
        prefix = _module_path(entry["module_prefix"])
        alias = _module_alias(prefix)
        if any(alias == existing or alias.startswith(existing + "/")
               or existing.startswith(alias + "/") for existing in prefixes):
            raise ValueError("overlapping or aliased module prefixes")
        prefixes.add(alias)
        root = entry["report_root"] or None
        if root is not None and (_path(root, False, allow_root=True) != root or "\\" in root):
            raise ValueError("module report root must be an exact canonical prefix")
        lines, _, uncertain, cautioned, has_branches = _parse(report, fmt)
        if cautioned or uncertain or not lines or not any(lines.values()):
            raise ValueError("module report contains incomplete or ambiguous line evidence")
        branch_present = branch_present or has_branches
        module_count = 0
        for raw, hits in lines.items():
            if _path(raw, False) != raw:
                raise ValueError("module report path is not canonical")
            local, aligned = _canonical(raw, root, False)
            if not aligned:
                raise ValueError("module report path lacks exact root mapping")
            target = _module_path(prefix + "/" + _module_path(local))
            target_alias = _module_alias(target)
            if target_alias in aliases:
                raise ValueError("module reports contain aliased source identities")
            aliases.add(target_alias)
            mapped[target] = hits
            module_count += len(hits)
            total_lines += len(hits)
            if total_lines > MAX_MERGED_IDENTITIES:
                raise ValueError("disjoint module line identity limit exceeded")
        modules.append(dict(module_prefix=prefix, report_sha256=entry["report_sha256"],
                            report_root=entry["report_root"], configuration_sha256=entry["configuration_sha256"],
                            producer=entry["producer"], files=len(lines), measured_lines=module_count))
    profile = Profile({path: (sum(hits.values()), len(hits)) for path, hits in mapped.items()},
                      fmt, "lines", {}, branch_data_present=branch_present)
    result = _compare_profile(profile, mapped, frozenset(), fmt, diff_text,
                              source_root=source_root, report_root=None, normalize_separators=False,
                              diff_include=diff_include, diff_exclude=diff_exclude)
    result["disjoint_modules"] = sorted(modules, key=lambda module: module["module_prefix"])
    result["module_attestation"] = dict(source_revision=revision, caller_attested=True,
                                        independently_verified=False)
    result["branch_counts"] = None
    result["branch_merge_supported"] = False
    result["limits"].append("Exact disjoint module line aggregation; each physical measured line is counted once, no cross-module shard OR or branch equivalence.")
    result["limits"].append("Caller-attested module receipts bind report bytes and declared ownership; no independent provenance or inferred module root.")
    return result


def main(argv: Optional[list[str]] = None) -> int:
    """Command line for same-scope line-only report OR; never modifies inputs."""
    from coverwhy import _escape_unprintable_output, _exit_code
    _escape_unprintable_output()
    return _exit_code(lambda: _run_cli(argv), "coverwhy-merge-lines: error")


def _run_cli(argv: Optional[list[str]]) -> int:
    import argparse
    from fractions import Fraction
    import json
    from pathlib import Path
    import sys

    from coverwhy import _check_single_thresholds, _percent_text, _printable, parse_threshold

    class SafeParser(argparse.ArgumentParser):
        def error(self, message: str) -> NoReturn:
            super().error(_printable(message))

    parser = SafeParser(description=__doc__)
    parser.add_argument("reports", nargs="+", type=Path, help="2 to 32 compatible saved report shards")
    parser.add_argument("--format", required=True, choices=sorted(_FORMATS))
    parser.add_argument("--report-root", action="append", metavar="PREFIX",
                        help="explicit root mapping per input, in input order (empty string means none)")
    parser.add_argument("--same-revision-and-config", action="store_true",
                        help="attest all shards represent the same revision and coverage configuration; not proof")
    parser.add_argument("--normalize-separators", action="store_true",
                        help="explicitly treat Windows and POSIX separators as equivalent")
    parser.add_argument("--min-coverage", metavar="PCT",
                        help="exact merged line coverage threshold (0..100); incomplete always exits 1")
    parser.add_argument("--json", action="store_true", help="emit JSON including observed literal line identities")
    args = parser.parse_args(argv)
    try:
        if not 2 <= len(args.reports) <= MAX_REPORTS:
            raise ValueError(f"provide 2 to {MAX_REPORTS} report shards")
        if args.report_root is not None and len(args.report_root) != len(args.reports):
            raise ValueError("provide exactly one --report-root (or empty string) per report")
        threshold = (parse_threshold(args.min_coverage, name="--min-coverage", maximum=Fraction(100))
                     if args.min_coverage is not None else None)
        reports = []
        remaining = MAX_REPORT_BYTES
        for path in args.reports:
            if not path.is_file():
                raise ValueError(f"{path}: expected a regular report file")
            with path.open("rb") as stream:
                data = stream.read(remaining + 1)
            remaining -= len(data)
            if remaining < 0:
                raise ValueError("combined report shards exceed the aggregate byte limit")
            reports.append(data)
        result = merge_line_reports(
            reports, args.format, report_roots=[root or None for root in args.report_root]
            if args.report_root is not None else None,
            same_revision_and_config=args.same_revision_and_config,
            normalize_separators=args.normalize_separators,
        )
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
        return 2
    failures = list(result["reasons"])
    covered, measured = result["exact_covered"], result["exact_measured"]
    result["coverage_percent"] = None
    if result["complete"]:
        result["coverage_percent"] = _percent_text(100 * covered / measured, covered in (0, measured))
        failures.extend(_check_single_thresholds((covered, measured), threshold, "merged-line"))
    if threshold is not None:
        result["gate"] = {"complete": result["complete"], "status": "fail" if failures else "pass",
                          "threshold": args.min_coverage, "failures": failures}
    if args.json:
        print(json.dumps(result, indent=2).replace("##[", "#\\u0023["))
    else:
        print(f"Merged line evidence: {result['status']}")
        if result["complete"]:
            print(f"{covered}/{measured} lines covered ({result['coverage_percent']}%)")
        else:
            print(f"N/A exact coverage; {result['observed_distinct_lines']} observed literal line identities, "
                  f"{result['observed_covered_lower_bound']} with observed hits")
        print(f"Branch data: {result['branch_merge_status']}; no branch or method totals merged.")
        print("Same revision/configuration is caller-attested, not independently verified.")
        for reason in failures:
            print(_printable(reason), file=sys.stderr)
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
