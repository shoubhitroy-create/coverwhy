"""Experimental local line-only aggregation; no gate, upload or authentication.

Consumes exact current flag reports through the strict policy parsers. Native
line coverage and a conservative reported-outcome classification are separate.
Go statement counts never contribute to a line denominator. This is a bounded
source-only primitive for locally validated ingestion, not a hosted service.
"""
from __future__ import annotations

import glob
import hashlib
import json
from pathlib import Path
import stat
import tempfile
from typing import Any, Mapping, Optional

import coverwhy_policy as policy
import coverwhy_policy_metrics as metrics
from coverwhy_evidence_io import EvidenceArgumentParser, _fixed_error, emit_stdout

SCHEMA = "coverwhy-line-aggregate-preview-v1"
LINE_FORMATS = frozenset({"coverage-py", "lcov", "cobertura", "jacoco"})
EXACT_OUTCOME_FORMATS = frozenset({"coverage-py", "lcov"})
MAX_CONFIG_BYTES = 128 * 1024
MAX_FLAGS = 16
MAX_REPORTS = 64
MAX_REPORT_BYTES = 32 * 1024 * 1024
MAX_SOURCE_BYTES = 64 * 1024 * 1024
MAX_SOURCE_FILES = 4096
MAX_CELLS = 500_000
LIMITS = (
    "Local selected current report evidence only; no report/source origin, producer version, run identity or complete test attestation.",
    "Native line counts combine disjoint normalized source paths and compatible same-format exact line identities; no mixed statement/line score.",
    "Same-path different line formats are kept separate; their line and outcome identities are not assumed equivalent.",
    "Experimental hit/partial/miss is over the emitted line and exact branch-outcome universe, not authenticated source semantics or Codecov parity.",
    "Only exact validated LCOV or coverage.py same-line outcomes prove a partial; aggregate-only or unavailable branch evidence leaves executed lines unknown.",
    "Unknown, invalid, missing or conflicting evidence never supplies an experimental score; no input gate thresholds or CI verdict.",
    "Source-relative file names and aggregates may remain private; no source text, raw reports, credentials, network or database.",
)


class PreviewError(ValueError):
    """Unusable bounded preview input."""


def _need(condition: bool) -> None:
    if not condition:
        raise PreviewError("invalid or over-limit line aggregate input")


class _BoundedSource(policy.Source):
    def __init__(self, root: Path):
        self._bytes = 0
        super().__init__(root)

    def read(self, path: str) -> Optional[bytes]:
        if path in self._cache:
            return self._cache[path]
        _need(len(self._cache) < MAX_SOURCE_FILES)
        data = super().read(path)
        if data is not None:
            self._bytes += len(data)
            _need(self._bytes <= MAX_SOURCE_BYTES)
        return data


def _load(config_path: Path) -> tuple[dict, Path, Path]:
    info = config_path.lstat()
    _need(stat.S_ISREG(info.st_mode) and not (getattr(info, "st_file_attributes", 0)
           & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)) and 0 < info.st_size <= MAX_CONFIG_BYTES)
    config = policy.load_config(config_path)
    base = config_path.resolve().parent
    root = (base / config["source_root"]).resolve(strict=True)
    _need(root.is_dir() and (root == base or base in root.parents))
    # The preview is not a partial policy evaluator. Only report inventory,
    # path normalization/root/ignore selection are accepted, no gates or carry.
    _need(not config["gates"] and not config["components"] and config["max_lost"] is None)
    _need(1 <= len(config["flags"]) <= MAX_FLAGS)
    total_reports = total_bytes = 0
    for flag in config["flags"].values():
        _need(not flag["gates"] and not flag["carry"] and not any(glob.has_magic(p) for p in flag["reports"]))
        total_reports += len(flag["reports"])
        _need(total_reports <= MAX_REPORTS)
        files, _ = policy._report_paths(flag, base, root)
        for path in files:
            info = path.stat()
            _need(stat.S_ISREG(info.st_mode))
            total_bytes += info.st_size
            _need(total_bytes <= MAX_REPORT_BYTES)
        # Request exact branch evidence only as an internal parsing option.
        if flag["format"] != "go":
            flag["gates"] = {"branches": {"project": {"min": "0"}}}
    return config, base, root


def _collect(config: dict, base: Path, source: _BoundedSource) -> dict:
    flags = {}
    total_cells = total_bytes = 0
    owners: dict[Any, str] = {}
    for name, flag in config["flags"].items():
        data = policy.collect_flag(name, flag, config, base, source)
        total_cells += sum(len(entry["cells"]) for entry in data["files"].values())
        # Include repeated outcomes in the memory/cardinality bound.
        total_cells += sum(len(ev.get("outcomes", {})) + len(ev.get("aggregates", {}))
                           for ev in data.get("metrics", {}).get("branches", {}).values())
        total_cells += sum(len(ev.get("functions", {}))
                           for ev in data.get("metrics", {}).get("functions", {}).values())
        total_bytes += sum(report["bytes"] for report in data["reports"])
        _need(total_cells <= MAX_CELLS and total_bytes <= MAX_REPORT_BYTES)
        flags[name] = data
        for identity in data["report_identities"]:
            old = owners.setdefault(identity, name)
            if old != name:
                for affected in (old, name):
                    flags[affected]["problems"].append({"flag": affected, "path": None,
                        "reason": "same physical report file selected for distinct flags"})
    policy._withhold_source_aliases(flags, source)
    return flags


def _ratio(covered: int, measured: int, complete: bool) -> dict[str, Any]:
    return {"covered": covered, "measured": measured,
            "status": ("inconclusive" if not complete else "observed" if measured else "not_applicable"),
            "percent": policy._percent(covered, measured) if complete else None}


def _classify(fmt: str, cells: dict, evidence: Optional[dict]) -> dict[str, Any]:
    # Never infer a complete hit/partial from aggregate branch counters, a
    # missing census or another producer's branch identities. Native misses
    # remain separately visible even when the experimental score is withheld.
    exact = (fmt in EXACT_OUTCOME_FORMATS and evidence is not None
             and evidence["status"] == "measured" and not evidence["aggregates"])
    missing: set[int] = set()
    reason = "exact same-line outcomes unavailable"
    if exact:
        assert evidence is not None
        for (line, _), hit in evidence["outcomes"].items():
            if line not in cells or (hit and not cells[line]):
                exact = False
                reason = "branch identities contradict the native measured lines"
                break
            if not hit:
                missing.add(line)
    elif fmt not in EXACT_OUTCOME_FORMATS or (evidence is not None and evidence.get("aggregates")):
        reason = "aggregate-only or unsupported branch identity format"
    counts = {"hit": 0, "partial": 0, "miss": 0, "unknown": 0}
    partial: list[int] = []
    for line, executed in cells.items():
        if not executed:
            counts["miss"] += 1
        elif not exact:
            counts["unknown"] += 1
        elif line in missing:
            counts["partial"] += 1
            partial.append(line)
        else:
            counts["hit"] += 1
    return {**counts, "partial_lines": sorted(partial),
            "status": "observed" if exact and cells else "not_applicable" if not cells else "inconclusive",
            "reason": None if exact else reason,
            "percent": policy._percent(counts["hit"], len(cells)) if exact else None}


def _aggregate(flags: dict) -> dict[str, Any]:
    groups: dict[str, dict] = {}
    for name, flag in sorted(flags.items()):
        groups.setdefault(flag["format"], {})[name] = flag
    by_format = {}
    candidates: dict[str, list[tuple[str, dict, Optional[dict]]]] = {}
    issues: list[dict] = []
    line_flags: list[str] = []
    statement_flags: list[str] = []
    input_complete = True
    line_complete = True
    for fmt, group in sorted(groups.items()):
        # Union only exact compatible line identities in the same native
        # format; statement profiles remain separate, never converted to lines.
        files, merge_problems = policy.union(group)
        complete = not merge_problems and not any(f["problems"] for f in group.values())
        covered, measured, _ = policy.project_counts(files, lambda p: True)
        complete = complete and bool(measured)
        input_complete = input_complete and complete
        by_format[fmt] = {"flags": sorted(group), "unit": "statements" if fmt == "go" else "lines",
                          "files": len(files), **_ratio(covered, measured, complete)}
        if merge_problems:
            issues.append({"kind": "incompatible_same_format_identity", "format": fmt, "count": len(merge_problems)})
        for name, flag in group.items():
            if flag["problems"]:
                issues.append({"kind": "strict_flag_evidence_incomplete", "flag": name,
                               "count": len(flag["problems"])})
        if fmt == "go":
            statement_flags.extend(group)
            continue
        line_flags.extend(group)
        line_complete = line_complete and complete
        branches = metrics.union(group, "branches")
        for path, entry in files.items():
            candidates.setdefault(path, []).append((fmt, entry, branches.get(path)))
    line_rows = []
    total_covered = total_measured = 0
    classes = {"hit": 0, "partial": 0, "miss": 0, "unknown": 0}
    score_complete = True
    for path, entries in sorted(candidates.items()):
        if len(entries) != 1:
            # Same path, distinct format universe: neither double-count nor
            # infer cross-producer identity equivalence. Per-format native
            # observations remain available without a common aggregate claim.
            issues.append({"kind": "same_source_multiple_line_formats", "path": path,
                           "formats": sorted(fmt for fmt, _, _ in entries)})
            line_complete = False
            continue
        fmt, entry, evidence = entries[0]
        cells = entry["cells"]
        covered = sum(cells.values())
        measured = len(cells)
        total_covered += covered
        total_measured += measured
        classification = _classify(fmt, cells, evidence)
        for kind in classes:
            classes[kind] += classification[kind]
        score_complete = score_complete and classification["status"] in ("observed", "not_applicable")
        line_rows.append({"path": path, "format": fmt, "native": _ratio(covered, measured, True),
                          "experimental": classification})
    _need(sum(classes.values()) == total_measured and total_measured <= MAX_CELLS)
    score_complete = score_complete and line_complete and not classes["unknown"]
    aggregate = {**classes, "status": ("not_applicable" if not line_flags else
                 "inconclusive" if not score_complete or not total_measured else "observed"),
                 "percent": policy._percent(classes["hit"], total_measured) if score_complete and line_flags else None}
    if not line_flags:
        line_native = _ratio(0, 0, True)
    else:
        line_native = _ratio(total_covered, total_measured, line_complete)
    return {"schema": SCHEMA, "inventory_status": "complete" if input_complete else "inconclusive",
            "by_format": by_format, "line_subset": {"included_flags": sorted(line_flags),
               "excluded_statement_flags": sorted(statement_flags), "all_selected_flags_are_line_formats": not statement_flags,
               "native": line_native, "experimental": aggregate, "files": line_rows},
            "issues": issues, "limits": list(LIMITS)}


def evaluate(config_path: Path) -> dict[str, Any]:
    config, base, root = _load(config_path)
    return _aggregate(_collect(config, base, _BoundedSource(root)))


def aggregate_verified_reports(reports_by_flag: Mapping[str, Mapping[str, bytes]],
                               formats: Mapping[str, str], source_root: Path, *,
                               expected_counts: Mapping[str, int], inventory_complete: bool,
                               path_fixes: Optional[list[dict[str, str]]] = None,
                               ignore: Optional[list[str]] = None, normalize_separators: bool = False) -> dict[str, Any]:
    """Parse a complete already-validated immutable report inventory from ingress.

    The caller must validate the manifest identity and file digests and bind
    these exact byte objects to its complete receipt. This is not that trust
    boundary. Never calls back to the original report paths or accepts a
    partial receipt. Private temporary generated names adapt bytes to the
    existing strict collector, not a retained spool or external service.
    """
    _need(inventory_complete is True and set(reports_by_flag) == set(formats) == set(expected_counts))
    _need(1 <= len(formats) <= MAX_FLAGS and source_root.is_dir())
    total = count = 0
    for flag, group in reports_by_flag.items():
        _need(formats[flag] in policy.FORMATS and type(expected_counts[flag]) is int
              and 0 < expected_counts[flag] == len(group))
        count += len(group)
        _need(count <= MAX_REPORTS)
        for data in group.values():
            _need(type(data) is bytes)
            total += len(data)
            _need(total <= MAX_REPORT_BYTES)
    # A temporary directory holds only the supplied verified bytes; the policy
    # collector's permitted report root is that directory, source reads the
    # caller-selected checkout. Keep manifest metadata with the ingress caller.
    with tempfile.TemporaryDirectory(prefix="coverwhy-verified-lines-") as tmp:
        base = Path(tmp).resolve()
        raw_flags = {}
        staged = {}
        for index, flag in enumerate(sorted(reports_by_flag)):
            names = []
            for item, report_id in enumerate(sorted(reports_by_flag[flag])):
                name = f"r{index:04d}-{item:04d}.report"
                data = reports_by_flag[flag][report_id]
                with (base / name).open("xb") as file:
                    file.write(data)
                staged[name] = (len(data), hashlib.sha256(data).hexdigest())
                names.append(name)
            raw_flags[flag] = {"format": formats[flag], "reports": names, "expected_reports": expected_counts[flag]}
        raw = {"schema_version": 1, "flags": raw_flags, "path_fixes": path_fixes or [], "ignore": ignore or [],
               "normalize_separators": normalize_separators}
        config_path = base / "config.json"
        config_path.write_text(json.dumps(raw), encoding="utf-8")
        config, _, _ = _load(config_path)
        flags = _collect(config, base, _BoundedSource(source_root.resolve(strict=True)))
        for flag in flags.values():
            for report in flag["reports"]:
                _need(staged.get(report["file"]) == (report["bytes"], report["sha256"]))
        return _aggregate(flags)



def aggregate_jobs(reports: dict[str, bytes], manifest: dict[str, dict], source_root: Path,
                   *, path_fixes: Optional[list[dict[str, str]]] = None) -> dict:
    """Combine an explicit local inventory of one native report per job.

    Each manifest job supplies format, report sha256, configuration digest,
    and the normalized relative source paths with raw source-byte SHA256s.
    These are caller-selected references, not proof of provenance or execution.
    Repeated report bytes require review rather than being counted as jobs.
    Overlapping source paths must share configuration and native format;
    disjoint paths may use different measurement configurations. Per-format
    branch/function observations are never added to line/statement counts.
    """
    _need(type(reports) is dict and type(manifest) is dict and
          1 <= len(reports) <= MAX_FLAGS and reports.keys() == manifest.keys()
          and all(type(name) is str for name in reports))
    _need(all(type(data) is bytes for data in reports.values())
          and sum(map(len, reports.values())) <= MAX_REPORT_BYTES)
    source = _BoundedSource(source_root.resolve(strict=True))
    seen: set[str] = set()
    with tempfile.TemporaryDirectory(prefix="coverwhy-jobs-") as tmp:
        base = Path(tmp)
        inventory = {}
        for i, name in enumerate(sorted(reports)):
            spec = manifest[name]
            _need(type(spec) is dict and set(spec) == {"format", "sha256", "sources", "configuration"})
            _need(spec["format"] in policy.FORMATS and policy._snapshot_digest(spec["configuration"])
                  and type(spec["sources"]) is dict and 0 < len(spec["sources"]) <= MAX_SOURCE_FILES)
            digest = hashlib.sha256(reports[name]).hexdigest()
            _need(spec["sha256"] == digest and digest not in seen)
            seen.add(digest)
            file = f"job-{i}.report"
            (base / file).write_bytes(reports[name])
            inventory[name] = {"format": spec["format"], "reports": [file], "expected_reports": 1}
        config_path = base / "jobs.json"
        config_path.write_text(json.dumps({"schema_version": 1, "flags": inventory,
                                           "path_fixes": path_fixes or []}), encoding="utf8")
        config, base, _ = _load(config_path)
        # Use the current parser capability table, including native GCC
        # function evidence. Unsupported metrics stay absent, not zero.
        for flag in config["flags"].values():
            flag["gates"] = {metric: {"project": {"min": "0"}}
                             for metric, (_, supported) in metrics.METRICS.items()
                             if flag["format"] in supported}
        flags = _collect(config, base, source)

    owners, groups = {}, {}
    overlap = set()
    for name, flag in sorted(flags.items()):
        spec = manifest[name]
        _need(not flag["problems"] and len(flag["reports"]) == 1
              and flag["reports"][0]["sha256"] == spec["sha256"])
        _need(flag["files"].keys() == spec["sources"].keys())
        fmt = flag["format"]
        groups.setdefault(fmt, {})[name] = flag
        for path in sorted(flag["files"]):
            data = source.read(path)
            _need(data is not None and hashlib.sha256(data).hexdigest() == spec["sources"][path])
            key = (fmt, spec["configuration"])
            if path in owners:
                overlap.add(path)
                _need(owners[path] == key)
            else:
                owners[path] = key

    coverage = _aggregate(flags)
    _need(coverage["inventory_status"] == "complete" and not coverage["issues"])
    partitions = {}
    for fmt, group in sorted(groups.items()):
        paths = {p: None for f in group.values() for p in f["files"]}
        partitions[fmt] = {}
        for metric in metrics.METRICS:
            evidence = metrics.union(group, metric)
            hits, total, problems = metrics.count(metric, evidence, paths, source.read)
            partitions[fmt][metric] = None if problems or not total else _ratio(hits, total, True)
    return {"schema": "coverwhy-job-aggregate-preview-v1", "coverage": coverage,
            "metrics": partitions, "overlap": sorted(overlap)}


def main(argv: Optional[list[str]] = None) -> int:
    parser = EvidenceArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path,
                        help="dedicated local measurement-only policy inventory; no gates, carry or glob discovery")
    args = parser.parse_args(argv)
    try:
        result = evaluate(args.config)
        return emit_stdout(json.dumps(result, indent=2, sort_keys=True, ensure_ascii=True).replace("##[", "#\\u0023["))
    except (OSError, ValueError, RuntimeError, TypeError, KeyError, OverflowError):
        _fixed_error("coverwhy-line-aggregate: invalid, inaccessible or over-limit measurement inventory")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
