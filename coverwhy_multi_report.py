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
_FLAG_NAME = re.compile(r"[A-Za-z0-9_.-]{1,45}")


def _flag_inventory(report_count: int, report_flags: Optional[Sequence[str]],
                    expected_flags: Optional[Sequence[str]]) -> Optional[dict[str, Any]]:
    """Validate an explicit one-report-per-flag inventory before parsing or I/O.

    This is a caller declaration of the scheduled shard set, not independent
    attestation that a CI job ran or that the labels describe its contents.
    """
    if report_flags is None and expected_flags is None:
        if not 2 <= report_count <= MAX_REPORTS:
            raise ValueError(f"provide 2 to {MAX_REPORTS} report shards")
        return None
    if (not isinstance(report_flags, Sequence) or isinstance(report_flags, (str, bytes))
            or not isinstance(expected_flags, Sequence) or isinstance(expected_flags, (str, bytes))
            or not 1 <= report_count <= MAX_REPORTS
            or len(report_flags) != report_count
            or not 2 <= len(expected_flags) <= MAX_REPORTS):
        raise ValueError("flag inventory requires one --report-flag per input and 2 to 32 --expected-flag entries")
    if not all(type(name) is str and _FLAG_NAME.fullmatch(name)
               for name in (*report_flags, *expected_flags)):
        raise ValueError("flag names must be 1–45 ASCII alphanumeric, underscore, hyphen or dot characters")
    observed, expected = set(report_flags), set(expected_flags)
    if len(observed) != len(report_flags) or len(expected) != len(expected_flags):
        raise ValueError("duplicate report or expected flag")
    if not observed <= expected:
        raise ValueError("unexpected report flag; include it in the declared inventory or remove the input")
    missing = expected - observed
    return {
        "expected_flags": sorted(expected),
        "observed_flags": sorted(observed),
        "missing_flags": sorted(missing),
        "complete": not missing,
        "caller_declared": True,
        "independently_verified": False,
        "carryforward_policy": "disabled",
    }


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


def _parse(data: bytes, fmt: str, *, line_checksums: Optional[dict[Identity, str]] = None
           ) -> tuple[dict[str, dict[int, bool]], dict[str, set[int]], set[str], bool, bool]:
    """Known line maps, exclusions, uncertain paths, parser caution, branch presence."""
    if fmt == "coverage-py":
        p = parse_coverage_py_lines(data.decode("utf-8-sig"))
        lines = {path: {**dict.fromkeys(file.missing, False), **dict.fromkeys(file.executed, True)}
                 for path, file in p.files.items()}
        excluded = {path: set(file.excluded) for path, file in p.files.items()}
        legacy_uncertain = set(p.covered_counts or {})
        return lines, excluded, legacy_uncertain, bool(legacy_uncertain), p.branch_data_present
    if fmt == "lcov":
        profile, lines, uncertain = parse_lcov_lines(data.decode("utf-8-sig"), line_checksums=line_checksums)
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
    report_flags: Optional[Sequence[str]] = None,
    expected_flags: Optional[Sequence[str]] = None,
    include_identities: bool = True,
) -> dict[str, Any]:
    """Return a line-only union or explicitly incomplete diagnostic.

    Every shard must have the same format/metric and explicitly compatible
    lexical file/line universe. Each report root, when supplied, is stripped
    only as an exact component prefix. The caller must assert common revision
    and coverage configuration; equal measured IDs alone are not provenance.
    The exact covered/measured counters are null whenever evidence is partial.
    Optional explicit flag inventory detects entirely absent scheduled reports;
    one observed report is allowed only in that mode. Missing flags are never
    interpreted as zero coverage or populated from historic reports.
    Contradictory nonempty LCOV checksums at the same mapped line withhold
    the affected path; agreement or absence cannot establish provenance.
    Summary callers may omit covered_ids, scope_disagreement_ids and line_hits
    with include_identities=False; flag counts and all gate evidence are unchanged.
    """
    if not isinstance(fmt, str) or fmt not in _FORMATS:
        raise ValueError("OR merge requires one common line-report format: coverage-py, lcov, or cobertura")
    if type(same_revision_and_config) is not bool or type(normalize_separators) is not bool:
        raise ValueError("merge attestation and separator policy must be boolean")
    if type(include_identities) is not bool:
        raise ValueError("merge identity detail policy must be boolean")
    if not isinstance(reports, Sequence) or isinstance(reports, (str, bytes)):
        raise ValueError("provide a sequence of saved report shards")
    inventory = _flag_inventory(len(reports), report_flags, expected_flags)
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
    merged_checksums: dict[Identity, str] = {}
    conflicting_checksum_paths: set[str] = set()
    flag_rows = {}
    if inventory is not None and inventory["missing_flags"]:
        reasons.add("one or more expected report flags are missing")
    if not same_revision_and_config:
        reasons.add("same revision and coverage configuration were not attested")
    for index, (report, root) in enumerate(zip(reports, roots)):
        if not isinstance(report, (str, bytes)):
            raise ValueError("each report must be bytes or text")
        # Bound input before encoding, then bound the actual encoded size.
        if len(report) > MAX_REPORT_BYTES:
            raise ValueError("report shard exceeds the byte limit")
        data = report.encode("utf-8") if isinstance(report, str) else report
        total_bytes += len(data)
        if total_bytes > MAX_REPORT_BYTES:
            raise ValueError("combined report shards exceed the aggregate byte limit")
        line_checksums: dict[Identity, str] = {}
        lines, exclusions, uncertain, cautioned, has_branches = _parse(data, fmt, line_checksums=line_checksums)
        branch_present = branch_present or has_branches
        if cautioned:
            reasons.add("report parser flagged ambiguous, incomplete or inconsistent coverage evidence")
        current: set[Identity] = set()
        current_covered = 0
        current_files = set()
        current_exclusions: set[Identity] = set()
        flag_evidence_complete = not cautioned
        for raw, items in lines.items():
            key, mapped = _canonical(raw, root, normalize_separators)
            if key in current_files:
                raise ValueError("duplicate normalized report path")
            current_files.add(key)
            if not mapped:
                flag_evidence_complete = False
                reasons.add("one or more report paths lack an exact canonical root mapping")
            if raw in uncertain:
                # Do not OR a possibly invented hit with another shard.
                flag_evidence_complete = False
                withheld_files.add(key)
                continue
            current_exclusions.update((key, n) for n in exclusions.get(raw, ()))
            for n, hit in items.items():
                identity = (key, n)
                if mapped and (checksum := line_checksums.get((raw, n))):
                    if merged_checksums.setdefault(identity, checksum) != checksum:
                        conflicting_checksum_paths.add(key)
                # File normalization collisions are rejected above and each
                # parsed line map has unique coordinates, so each identity is
                # counted once per shard even when hit values overlap.
                current.add(identity)
                current_covered += int(hit)
                if len(current) > MAX_MERGED_IDENTITIES:
                    raise ValueError("shard exceeds the line identity limit")
                union[identity] = union.get(identity, False) or hit
                if len(union) > MAX_MERGED_IDENTITIES:
                    raise ValueError("merged reports exceed the line identity limit")
        if inventory is not None:
            assert report_flags is not None
            flag_rows[report_flags[index]] = {
                "flag": report_flags[index],
                "status": "observed",
                "line_evidence_complete": flag_evidence_complete and bool(current),
                "observed_distinct_lines": len(current),
                "observed_covered_lines": current_covered,
            }
        if baseline_files is None:
            baseline_files = current_files
            baseline_exclusions = current_exclusions
        elif current_files != baseline_files:
            reasons.add("shards have different file universes")
        if current_exclusions != baseline_exclusions:
            reasons.add("shards have different explicitly excluded source-line identities")
        if common is None:
            common = current
        else:
            common.intersection_update(current)
        del current, lines, exclusions
    assert common is not None
    # Preserve the pre-withholding scope reason even if every disagreeing
    # identity belongs to a subsequently withheld conflicting path.
    if len(union) != len(common):
        reasons.add("shards have different measured line universes")
    if conflicting_checksum_paths:
        # A caller assertion cannot override explicit contradictory line
        # checksums. Withhold the entire conflicting canonical path rather
        # than OR hits that may come from incompatible source versions.
        reasons.add("same canonical source path has conflicting LCOV line checksums across shards")
        withheld_files.update(conflicting_checksum_paths)
        for identity in tuple(union):
            if identity[0] in conflicting_checksum_paths:
                del union[identity]
                common.discard(identity)
    if not union:
        reasons.add("no observed measured line identities")
    if withheld_files:
        reasons.add("uncertain report file identities were withheld from the observed union")
    covered_count = sum(union.values())
    # Common is a subset of the retained union after contradictory paths
    # have been withheld. Compute counts in O(1) without forming a second
    # line universe; only JSON/detail callers need ordered identities.
    disagreement_count = len(union) - len(common)
    details: dict[str, Any] = {}
    if include_identities:
        hits: dict[str, dict[int, bool]] = {}
        covered_ids = []
        disagreement_ids = []
        for identity in sorted(union):
            path, line = identity
            hit = union[identity]
            hits.setdefault(path, {})[line] = hit
            if hit:
                covered_ids.append([path, line])
            if disagreement_count and identity not in common:
                disagreement_ids.append([path, line])
        details = {"covered_ids": covered_ids, "scope_disagreement_ids": disagreement_ids}
    details["withheld_files"] = sorted(withheld_files)
    if include_identities:
        details["line_hits"] = hits
    complete = not reasons
    result = {
        "format": fmt,
        "metric": "line",
        "status": "complete" if complete else "inconclusive",
        "complete": complete,
        "same_revision_and_config_attested": same_revision_and_config,
        "observed_distinct_lines": len(union),
        "observed_covered_lower_bound": covered_count,
        "common_measured_lines": len(common),
        "scope_disagreement_lines": disagreement_count,
        "exact_covered": covered_count if complete else None,
        "exact_measured": len(union) if complete else None,
        **details,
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
    if inventory is not None:
        result["flag_inventory"] = {
            **inventory,
            "per_flag": [
                flag_rows.get(name, {
                    "flag": name,
                    "status": "missing",
                    "line_evidence_complete": False,
                    "observed_distinct_lines": None,
                    "observed_covered_lines": None,
                })
                for name in inventory["expected_flags"]
            ],
        }
        result["limits"].append(
            "Flag names and expected set are caller-declared; no CI execution proof or carryforward. "
            "Per-flag observations are not additive and distinct file/line scopes are still inconclusive.")
    return result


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
    import os
    from pathlib import Path
    import sys

    from coverwhy import _check_single_thresholds, _percent_text, _printable, parse_threshold

    class SafeParser(argparse.ArgumentParser):
        def error(self, message: str) -> NoReturn:
            super().error(_printable(message))

    parser = SafeParser(description=__doc__)
    parser.add_argument("reports", nargs="+", type=Path,
                        help="2 to 32 compatible saved report shards (1 to 32 with explicit flag inventory)")
    parser.add_argument("--format", required=True, choices=sorted(_FORMATS))
    parser.add_argument("--report-root", action="append", metavar="PREFIX",
                        help="explicit root mapping per input, in input order (empty string means none)")
    parser.add_argument("--report-flag", action="append", metavar="NAME",
                        help="declare one observed shard flag per report, in input order")
    parser.add_argument("--expected-flag", action="append", metavar="NAME",
                        help="declare each scheduled shard flag; missing flags make the union inconclusive")
    parser.add_argument("--same-revision-and-config", action="store_true",
                        help="attest all shards represent the same revision and coverage configuration; not proof")
    parser.add_argument("--normalize-separators", action="store_true",
                        help="explicitly treat Windows and POSIX separators as equivalent")
    parser.add_argument("--min-coverage", metavar="PCT",
                        help="exact merged line coverage threshold (0..100); incomplete always exits 1")
    parser.add_argument("--json", action="store_true", help="emit JSON including observed literal line identities")
    args = parser.parse_args(argv)
    try:
        inventory = _flag_inventory(len(args.reports), args.report_flag, args.expected_flag)
        if args.report_root is not None and len(args.report_root) != len(args.reports):
            raise ValueError("provide exactly one --report-root (or empty string) per report")
        threshold = (parse_threshold(args.min_coverage, name="--min-coverage", maximum=Fraction(100))
                     if args.min_coverage is not None else None)
        reports = []
        remaining = MAX_REPORT_BYTES
        seen_inputs = set()
        for path in args.reports:
            if not path.is_file():
                raise ValueError(f"{path}: expected a regular report file")
            with path.open("rb") as stream:
                if inventory is not None:
                    stat = os.fstat(stream.fileno())
                    # Do not relabel a single opened file as two observed
                    # flags. Distinct files may legitimately have equal bytes.
                    identity = ((stat.st_dev, stat.st_ino) if stat.st_ino
                                else os.path.normcase(os.path.realpath(path)))
                    if identity in seen_inputs:
                        raise ValueError("a report file cannot be reused for another declared flag")
                    seen_inputs.add(identity)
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
            report_flags=args.report_flag, expected_flags=args.expected_flag,
            include_identities=args.json,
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
        if "flag_inventory" in result:
            flags = result["flag_inventory"]
            print(f"Declared flag inventory: {len(flags['observed_flags'])}/{len(flags['expected_flags'])} observed; "
                  f"{len(flags['missing_flags'])} missing; carryforward disabled")
            for row in flags["per_flag"]:
                if row["status"] == "missing":
                    print(f"  {row['flag']}: missing (coverage unknown)")
                else:
                    suffix = "" if row["line_evidence_complete"] else " (incomplete line evidence)"
                    print(f"  {row['flag']}: {row['observed_covered_lines']}/{row['observed_distinct_lines']} "
                          f"observed literal lines covered{suffix}")
        print(f"Branch data: {result['branch_merge_status']}; no branch or method totals merged.")
        print("Same revision/configuration is caller-attested, not independently verified.")
        for reason in failures:
            print(_printable(reason), file=sys.stderr)
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
