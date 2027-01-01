"""First-run assistant over saved report evidence. No project command is executed."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import ExitStack, suppress
from dataclasses import dataclass, field
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import sys
from typing import Any, NoReturn, Optional, Sequence
from xml.parsers import expat

from coverwhy_workspace import formats
from coverwhy_workspace.plan import plan as workspace_plan
from coverwhy_workspace import preflight
from coverwhy_workspace.safeio import allowed, directory, relative, validate_root
from coverwhy_workspace.scan import Limits, MIB, Scan

ROOT = Path(__file__).absolute().parent
BOOT = (
    "import sys; sys.path.insert(0,sys.argv[1]); "
    "from coverwhy_doctor import _worker; sys.exit(_worker())"
)
MAX_BYTES = 32 * MIB
SCHEMA = "coverwhy-doctor-v1"
SHA = re.compile(r"[0-9a-f]{64}\Z")
FORMATS = {
    "go": "Go coverprofile",
    "coverage-py": "coverage.py JSON",
    "lcov": "LCOV tracefile",
    "cobertura": "Cobertura XML",
    "junit": "JUnit XML",
}
LIMITATION = (
    "Saved-report observations only. A readable file does not prove a complete test run, "
    "comparable settings, correct coverage, or a safe merge. No tests, builds, network, "
    "gates or discovered commands were run."
)
EXPORT_HINTS = [
    "Go: add -coverprofile=coverage.out to your usual trusted go test command.",
    "Python: export coverage.json with coverage json, or use pytest-cov XML; add --junitxml for test results.",
    "JavaScript/TypeScript, Flutter/Dart, or C/C++: configure your existing runner to export LCOV.",
    ".NET: export Cobertura coverage and compatible JUnit test results, not TRX.",
    "Java: use JUnit-compatible test result XML, or export coverage in Cobertura/LCOV format.",
]
RECOVERY = [
    "Choose the report file produced by a completed run, not a package manifest, HTML page or binary coverage database.",
    "Re-export in a supported format or check whether the report stopped early.",
]


class DoctorError(ValueError):
    def __init__(self, status: str, message: str):
        self.status = status
        super().__init__(message)


@dataclass(frozen=True)
class Snapshot:
    data: bytes = field(repr=False)
    sha256: str = field(repr=False)
    identity: os.stat_result = field(repr=False)


def _snapshot(root: str, path: str, maximum: int) -> Snapshot:
    """Reuse workspace's held-directory and safe-open boundary, never re-open parser paths."""
    parts = relative(path)
    with directory(root) as folder, ExitStack() as stack:
        parent = folder
        for name in parts[:-1]:
            parent = stack.enter_context(parent.child(name, parent.stat(name)))
        before = parent.stat(parts[-1])
        data = parent.read(parts[-1], before, maximum)
    return Snapshot(data, hashlib.sha256(data).hexdigest(), before)


def _explicit(path: str, maximum: int) -> Snapshot:
    # validate_root rejects Windows device/stream/UNC paths, even for a file.
    target = validate_root(path)
    if not allowed(target.name):
        raise DoctorError("blocked", "Select a regular report with a non-private, portable filename.")
    return _snapshot(str(target.parent), target.name, maximum)


def _check_hash(snapshot: Snapshot, fingerprint: str) -> None:
    if snapshot.sha256 != fingerprint:
        raise DoctorError("changed", "A selected report no longer matches its reviewed bytes. Run the doctor again.")


def _junit(data: bytes, *, strict: bool = True, include_count_details: bool = False,
           suite_hostname_is_project: bool = False) -> Any:
    # Exact same strict in-memory adapter and token guard as workspace formats.
    # A relaxed re-read is used ONLY to describe an explicit partial current report.
    import testhealth

    reader = testhealth._Reader(file_root=None, strict_totals=strict,
                                suite_hostname_is_project=suite_hostname_is_project)
    try:
        reader.parser.XmlDeclHandler = formats._check_encoding
        for start in range(0, len(data), 65536):
            end = min(start + 65536, len(data))
            reader.parser.Parse(data[start:end], end == len(data))
            if end - reader.parser.CurrentByteIndex > 256 * 1024:
                raise ValueError("oversized XML token")
        if not data:
            raise ValueError("empty XML")
    finally:
        del reader.parser
    return testhealth.Report(tuple(reader.cases), reader.aggregate_checks, reader.suites,
                             reader.unchecked_suites, reader.summary_mismatches,
                             suite_hostname_is_project=suite_hostname_is_project,
                             test_total_mismatches=tuple(reader.test_total_mismatches) if include_count_details else (),
                             test_total_mismatches_omitted=reader.test_total_mismatches_omitted if include_count_details else 0)


def _coverage(data: bytes, fmt: str) -> Any:
    import cobertura
    import coverwhy

    if fmt == "cobertura":
        return cobertura.parse_cobertura(data)
    text = data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    return coverwhy.parse_profile(text, fmt=fmt)


def _current_junit(report: Any) -> dict[str, Any]:
    import testhealth

    counts = testhealth._report_json(report)
    outcomes = counts["outcomes"]
    issues = []
    if not counts["records"]:
        issues.append("No testcase records: confirm that tests were selected and the report finished writing.")
    if counts.get("summary_mismatches"):
        issues.append("Declared suite totals disagree with recorded testcases.")
    if counts["suites_without_tests_count"]:
        issues.append("Some suites do not declare a test count; run completeness cannot be checked there.")
    if outcomes["unknown"] or counts["retry_marked_records"]:
        issues.append("Unknown or retried outcomes need the original test log.")
    if counts["duplicate_identities"]:
        issues.append("Duplicate test identities prevent a reliable automatic identity match.")
    if outcomes["failure"] + outcomes["error"]:
        issues.append("Inspect recorded failing or errored tests before interpreting coverage.")
    if counts["records"] and not counts["executed_records"]:
        issues.append("No pass/failure/error records; review skipped and unknown outcomes.")
    partial = not counts["records"] or bool(counts.get("summary_mismatches"))
    return {
        "status": "partial" if partial else "current",
        "headline": (f"{'Partial' if partial else 'Current'} report: {counts['records']} test records, {outcomes['passed']} passed, "
                     f"{outcomes['failure'] + outcomes['error']} failing or errored, "
                     f"{outcomes['skipped']} skipped, {outcomes['unknown']} unknown."),
        "metrics": counts,
        "review_reasons": issues,
    }


def _current_coverage(profile: Any) -> dict[str, Any]:
    import coverwhy

    report = coverwhy.inspect_profile(profile)
    covered, measured = report["total"]
    issues = []
    if report.get("incomplete") or profile.incomplete:
        issues.append("Coverage records are incomplete; do not treat the measured fraction as the full run.")
    if report.get("branch_data_ignored"):
        issues.append("Branch data is not included in this statement/line summary.")
    if report.get("notes"):
        issues.append("The parser has report consistency notes; inspect the report locally before using it.")
    partial = bool(report.get("incomplete") or profile.incomplete)
    return {
        "status": "partial" if partial else "current",
        "headline": (f"{'Partial' if partial else 'Current'} report: {covered} of {measured} measured {profile.unit} covered."
                     + (" Full-run coverage is unknown." if partial else "")),
        "metrics": {
            "covered": covered, "measured": measured, "unit": profile.unit,
            "file_count": len(profile.files), "branch_data_ignored": bool(report.get("branch_data_ignored")),
            "files_with_no_covered_measurements": sum(bool(total) and not cov for cov, total in profile.files.values()),
            "excluded": report.get("excluded_total"),
        },
        "review_reasons": issues,
    }


def _xml_like(data: bytes) -> bool:
    return data.startswith((b"\xff\xfe", b"\xfe\xff")) or data.lstrip(b"\xef\xbb\xbf \r\n\t").startswith(b"<")


def _partial_current(data: bytes) -> Optional[dict[str, Any]]:
    """Known partial dialects only, with the same token/size guard. Never used to compare."""
    import coverwhy

    if not data:
        return None
    if _xml_like(data):
        for fmt in ("cobertura", "junit"):
            try:
                result = _current_junit(_junit(data, strict=False)) if fmt == "junit" else _current_coverage(_coverage(data, fmt))
            except (ValueError, LookupError, OverflowError, RecursionError, expat.ExpatError):
                continue
            if result["status"] == "partial":
                result["signature"] = [fmt, "tests" if fmt == "junit" else "lines", None]
                return result
    else:
        try:
            text = data.decode("utf-8-sig")
            if coverwhy._is_lcov_start(text):
                profile = _coverage(data, "lcov")
                result = _current_coverage(profile)
                if result["status"] == "partial":
                    result["signature"] = ["lcov", "lines", None]
                    return result
        except (ValueError, LookupError, OverflowError, RecursionError):
            pass
    return None


def _signature(data: bytes) -> list[Optional[str]]:
    fmt, unit, mode = formats.identify(data)
    return [fmt, unit, mode or None]


def _single(data: bytes) -> dict[str, Any]:
    if not data:
        return {"status": "missing", "headline": "The selected report is empty.", "metrics": {},
                "review_reasons": RECOVERY, "signature": None}
    try:
        sig = _signature(data)
    except ValueError:
        return _partial_current(data) or {"status": "unusable", "headline": "This file is unsupported, incomplete or invalid.",
                                          "signature": None, "metrics": {}, "review_reasons": RECOVERY}
    result = _current_junit(_junit(data)) if sig[0] == "junit" else _current_coverage(_coverage(data, str(sig[0])))
    result["signature"] = sig
    return result


def _comparison(left: bytes, right: bytes) -> dict[str, Any]:
    import coverwhy
    import diagnose
    import testhealth

    a, b = _signature(left), _signature(right)
    if a != b:
        return {"status": "incompatible", "headline": "Reports have different formats, units or Go modes.",
                "signatures": [a, b], "metrics": {}, "review_reasons": ["Re-export both runs using the same settings and format."]}
    fmt = str(a[0])
    result: dict[str, Any]
    if fmt == "junit":
        report = testhealth.compare_reports(_junit(left), _junit(right), comparable=True)
        old, new = report["baseline"], report["candidate"]
        changes = report["change_counts"]
        issues = list(report["scope"]["gate_uncertainty"])
        if changes["baseline_only"] or changes["candidate_only"]:
            issues.append("Listed test identities differ; missing does not prove deleted or not executed.")
        if new["outcomes"]["failure"] + new["outcomes"]["error"]:
            issues.append("Review failing or errored records in the current report.")
        result = {
            "status": "compared",
            "headline": (f"Test records: {old['records']} to {new['records']}. "
                         f"{changes['regression']} matched regressions, {changes['recovered']} recovered, "
                         f"{changes['newly_skipped']} newly skipped."),
            "metrics": {"baseline": old, "candidate": new, "change_counts": changes,
                        "matched_identities": report["scope"]["matched_identities"], "presence": report["presence"]},
            "review_reasons": issues,
        }
    else:
        old_profile, new_profile = _coverage(left, fmt), _coverage(right, fmt)
        compared = coverwhy.compare(old_profile, new_profile)
        explanation = diagnose.diagnose(compared)
        rows = compared["files"]
        issues = []
        if compared.get("scope_changed"):
            issues.append("Reported file lists differ; verify measured scope, not just the percentage.")
        if old_profile.files.keys().isdisjoint(new_profile.files):
            issues.append("No exact file identities match. Check source roots and report configuration.")
        if compared.get("incomplete") or compared.get("notes"):
            issues.append("Report consistency or completeness needs review in the specialized command.")
        if compared.get("branch_data_ignored"):
            issues.append("Branch coverage is not compared in this summary.")
        result = {
            "status": "compared", "headline": explanation["headline"],
            "metrics": {"baseline": compared["before"], "candidate": compared["after"], "unit": a[1],
                        "diagnosis_code": explanation["code"],
                        "scope_changed": compared["scope_changed"],
                        "files_only_baseline": sum(row["scope"] == "base-only" for row in rows),
                        "files_only_candidate": sum(row["scope"] == "head-only" for row in rows),
                        "files_with_changed_counts": sum(row["scope"] == "both" for row in rows),
                        "branch_data_ignored": bool(compared.get("branch_data_ignored"))},
            "review_reasons": issues,
        }
    result["signatures"] = [a, b]
    return result


def _worker() -> int:
    # Trusted subprocess; no paths or commands from project/report bytes. Use
    # the same Linux ceiling as the workspace probe and a parent wall timeout.
    if sys.platform.startswith("linux"):
        import resource
        cap = 384 * MIB
        _, hard = resource.getrlimit(resource.RLIMIT_AS)
        resource.setrlimit(resource.RLIMIT_AS, (cap if hard < 0 else min(cap, hard), hard))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    try:
        stream = sys.stdin.buffer
        count = stream.read(1)
        if count not in (b"\x01", b"\x02"):
            return 3
        inputs = []
        for _ in range(count[0]):
            raw = stream.read(4)
            if len(raw) != 4:
                return 3
            size = struct.unpack("!I", raw)[0]
            if size > MAX_BYTES:
                return 3
            data = stream.read(size)
            if len(data) != size:
                return 3
            inputs.append(data)
        if stream.read(1):
            return 3
        result = _single(inputs[0]) if len(inputs) == 1 else _comparison(inputs[0], inputs[1])
    except (ValueError, LookupError, OverflowError, RecursionError, expat.ExpatError):
        return 3
    print(json.dumps(result, ensure_ascii=True, sort_keys=True))
    return 0


def _engine(snapshots: Sequence[Snapshot], timeout: int) -> dict[str, Any]:
    payload = bytes((len(snapshots),)) + b"".join(struct.pack("!I", len(s.data)) + s.data for s in snapshots)
    try:
        child = subprocess.run([sys.executable, "-I", "-B", "-S", "-c", BOOT, str(ROOT)],
                               cwd=ROOT, input=payload, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               env={"SystemRoot": os.environ["SystemRoot"]} if os.name == "nt" else {},
                               timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        raise DoctorError("partial", "The report validation reached its time limit. Use smaller stable reports.") from None
    if child.returncode == 3:
        raise DoctorError("unusable", "The selected reports are incomplete, unsupported or invalid for this comparison.")
    if child.returncode or len(child.stdout) > 128 * 1024:
        raise DoctorError("partial", "The bounded report parser stopped. Try a smaller report or a supported export.")
    try:
        result = json.loads(child.stdout)
        if not isinstance(result, dict) or result.get("status") not in {
            "current", "partial", "missing", "unusable", "compared", "incompatible",
        }:
            raise ValueError
        return result
    except (ValueError, UnicodeError):
        raise DoctorError("partial", "No usable result from the bounded parser.") from None


def _report_info(report: dict[str, Any], index: int, local: bool) -> dict[str, Any]:
    row = {"id": index, "format": report["format"], "unit": report["unit"], "mode": report["mode"], "size": report["size"]}
    if local:
        row.update(path=report["path"], sha256=report["sha256"])
    return row


def _selected(snapshot: Snapshot, signature: Any, local: bool, path: str) -> dict[str, Any]:
    row = {"signature": signature, "size": len(snapshot.data)}
    if local:
        row.update(path=path, sha256=snapshot.sha256)
    return row


def _new(mode: str, status: str, headline: str) -> dict[str, Any]:
    return {"schema": SCHEMA, "mode": mode, "status": status, "headline": headline,
            "advisory_only": True, "scope_confirmed_by_user": False, "metrics": {},
            "review_reasons": [], "next_steps": [], "limitations": LIMITATION}


def _static_hints(args: argparse.Namespace, limits: Limits, root: str) -> dict[str, Any]:
    obj = Scan(limits, configs=True).run(root, args.config or ())
    configs = obj["configs"]
    if not args.config:
        # Reuse the producer allowlist. Only these exact conventional root
        # filenames, never an additional recursive or content-driven scan.
        known = Scan(limits, configs=True).run(root, sorted(preflight._PROJECT_FILES), missing_ok=True)
        configs += known["configs"]
        obj["partial"] |= known["partial"]
        omitted = Counter(obj["omitted"])
        omitted.update({key: n for key, n in known["omitted"].items() if key != "requested file missing"})
        obj["omitted"] = dict(omitted)
    return {"status": "partial" if obj["partial"] else "static-only", "config_count": len(configs),
            "commands": sorted({label for row in configs for label in row["commands"]}),
            "output_formats": sorted({fmt for row in configs for fmt in row["outputs"]}),
            "guidance": sorted({hint for row in configs for hint in row["guidance"]}),
            "retention_hints": dict(Counter(row["retention"] for row in configs)),
            "omissions": obj["omitted"]}


def workspace(args: argparse.Namespace, limits: Limits) -> dict[str, Any]:
    scanner = Scan(limits)
    inventory = scanner.run(args.root, args.only or ())
    scanner.recheck(args.root)
    reports = inventory["reports"]
    result = _new("workspace", "selection-required", "Choose a report to inspect; no baseline has been assumed.")
    result.update(reports=[_report_info(r, n, args.local_view) for n, r in enumerate(reports, 1)],
                  omissions=inventory["omitted"], scan_partial=inventory["partial"],
                  recognized_reports=len(reports), metrics={"recognized_reports": len(reports)})
    if inventory["partial"]:
        result.update(status="partial", headline="Report discovery is partial. Some paths or reports could not be checked.")
        result["next_steps"] = ["Select a smaller report directory, or use --only to name the report you intend to inspect."]
    elif not reports:
        result.update(status="missing", headline="No usable saved coverage or test report was identified in this search.")
        result["next_steps"] = RECOVERY + EXPORT_HINTS
    elif len(reports) == 1:
        row = reports[0]
        snap = _snapshot(args.root, row["path"], limits.size)
        _check_hash(snap, row["sha256"])
        current = _engine([snap], limits.seconds)
        if current["signature"] != [row["format"], row["unit"], row["mode"]]:
            raise DoctorError("changed", "Selected report validation differs from discovery; check the saved file again.")
        result.update(current)
        result["next_steps"] = ["This is a current-report observation, not a regression comparison.",
                                "Save another completed run with matching settings to compare later."]
    else:
        result["headline"] = f"Found {len(reports)} usable reports. No older/newer report is guessed."
        result["next_steps"] = ["Use --local-view to identify a report, then --only RELATIVE_PATH or --file FILE.",
                                "Use --pair BASE_DIR HEAD_DIR for two separately saved run directories."]
    if args.config or not reports:
        try:
            result["producer_hints"] = _static_hints(args, limits, args.root)
        except (ValueError, OSError):
            result["producer_hints"] = {"status": "unavailable", "guidance": ["Selected config hints could not be read safely."]}
    return result


def file_result(args: argparse.Namespace, limits: Limits) -> dict[str, Any]:
    snap = _explicit(args.file, limits.size)
    observed = _engine([snap], limits.seconds)
    result = _new("file", observed["status"], observed["headline"])
    result.update(observed, selected=[_selected(snap, observed["signature"], args.local_view, args.file)])
    result["next_steps"] = ["Only the selected current report was inspected; no historical change is established.",
                            "For a comparison, save separate baseline/current reports using equivalent settings."]
    # The selected bytes were already inspected; do not assume a foreign
    # package manifest is a broken Python coverage report or re-open it.
    from coverwhy import _nuget_input_kind, _nuget_package_guidance
    kind = _nuget_input_kind(args.file, snap.data) if observed["status"] == "unusable" else None
    if kind is not None:
        result["headline"] = f"This looks like {kind}, not a saved coverage or JUnit report."
        result["review_reasons"] = ["NuGet package inputs are unsupported; no dependency interpretation was performed."]
        result["next_steps"] = ["For .NET test analysis, export Cobertura coverage or compatible JUnit results from your test runner.",
                                _nuget_package_guidance(kind)] + result["next_steps"]
    elif observed["status"] != "current":
        result["next_steps"] = RECOVERY + EXPORT_HINTS + result["next_steps"]
    return result


def _verified_compare(args: argparse.Namespace, limits: Limits, left: Snapshot, right: Snapshot,
                      paths: Sequence[str], mode: str) -> dict[str, Any]:
    _check_hash(left, args.verify[0])
    _check_hash(right, args.verify[1])
    result = _new(mode, "identical", "Both selections have identical bytes; no distinct run can be established.")
    if os.path.samestat(left.identity, right.identity) and left.sha256 != right.sha256:
        raise DoctorError("changed", "The same underlying file changed between reads. Save distinct stable reports.")
    if left.sha256 != right.sha256:
        result.update(_engine([left, right], limits.seconds))
    result["scope_confirmed_by_user"] = True
    result["exact_bytes_revalidated"] = True
    sigs = result.get("signatures") or [None, None]
    result["selected"] = [_selected(s, sig, args.local_view, p) for s, sig, p in zip((left, right), sigs, paths)]
    result["next_steps"] = ["Check the saved run revisions, same test selection, tools, source roots and all CI shards.",
                            "If needed, inspect the specialized report comparator locally for detailed file/test identities."]
    return result


def direct_compare(args: argparse.Namespace, limits: Limits) -> dict[str, Any]:
    paths = args.compare
    left, right = [_explicit(p, limits.size) for p in paths]
    if args.confirm_scope:
        return _verified_compare(args, limits, left, right, paths, "explicit-comparison")
    current = [_engine([s], limits.seconds) for s in (left, right)]
    status = "comparison-ready"
    message = "Both saved reports are readable and share a format. Confirm scope and fingerprints before comparing."
    if any(r["status"] != "current" for r in current):
        status, message = "blocked", "At least one report is incomplete, unsupported or invalid; no comparison is ready."
    elif current[0]["signature"] != current[1]["signature"]:
        status, message = "incompatible", "The two reports use different formats, units or coverage modes."
    elif os.path.samestat(left.identity, right.identity) and left.sha256 != right.sha256:
        status, message = "changed", "The same underlying file changed between reads; choose separate stable saved reports."
    elif left.sha256 == right.sha256:
        status, message = "identical", "Both selections have identical bytes; distinct runs are not established."
    result = _new("explicit-comparison", status, message)
    result.update(selected=[_selected(s, r["signature"], args.local_view, p) for s, r, p in zip((left, right), current, paths)],
                  metrics={"baseline": current[0]["metrics"], "candidate": current[1]["metrics"]},
                  review_reasons=current[0]["review_reasons"] + current[1]["review_reasons"])
    # Providing two paths does not assert comparable time, settings or scope.
    result["next_steps"] = (["Use --local-view to review paths and full SHA-256 fingerprints.",
                             "Re-run with --confirm-scope --verify BASE_HASH HEAD_HASH after confirming equivalent completed runs."]
                            if status == "comparison-ready" else RECOVERY)
    return result


def pair_result(args: argparse.Namespace, limits: Limits) -> dict[str, Any]:
    roots = args.pair
    scanners = [Scan(limits), Scan(limits)]
    scans = [s.run(root, args.only or (), missing_ok=True) for s, root in zip(scanners, roots)]
    plans = workspace_plan(roots[0], roots[1], scans, [args.base_manifest, args.head_manifest])
    for scanner, root in zip(scanners, roots):
        scanner.recheck(root)
    indices = [{row["path"]: row for row in s["reports"]} for s in scans]
    options = []
    for i, match in enumerate(plans["matches"], 1):
        records = [idx.get(match[side]) for idx, side in zip(indices, ("base", "head"))]
        row = {"id": i, "status": match["status"], "reason": match["reason"],
               "selectable": match["status"] == "exact" and match["argv"] is not None,
               "baseline": None if records[0] is None else _report_info(records[0], i, args.local_view),
               "candidate": None if records[1] is None else _report_info(records[1], i, args.local_view)}
        options.append(row)
    if args.select is not None:
        if not 1 <= args.select <= len(options) or not options[args.select - 1]["selectable"]:
            raise DoctorError("blocked", "This pair is not an exact, distinct, unblocked match. Review the plan or name two reports explicitly.")
        match = plans["matches"][args.select - 1]
        paths = [match["base"], match["head"]]
        snapshots = [_snapshot(root, path, limits.size) for root, path in zip(roots, paths)]
        for snap, idx, path in zip(snapshots, indices, paths):
            _check_hash(snap, idx[path]["sha256"])
        result = _verified_compare(args, limits, snapshots[0], snapshots[1], paths, "workspace-comparison")
        # A selected pair must retain the exact recognized formats and mode.
        expected = [[idx[p][k] for k in ("format", "unit", "mode")] for idx, p in zip(indices, paths)]
        if result.get("signatures") != expected:
            raise DoctorError("changed", "Selected pair differs from the reviewed report signatures.")
        return result
    counts = Counter(r["status"] for r in options)
    total = sum(r["selectable"] for r in options)
    status = "blocked" if plans["partial"] or plans["warnings"] else "comparison-ready" if total else "selection-required"
    result = _new("workspace-comparison", status, f"Found {total} exact, distinct report pair(s) to review. None has been compared.")
    result.update(pairs=options, metrics={"pair_statuses": dict(counts), "selectable_pairs": total},
                  scan_partial=plans["partial"], omissions=plans["omitted"], review_reasons=plans["warnings"])
    result["next_steps"] = ["Review --local-view for exact relative paths and fingerprints.",
                            "For a chosen selectable ID, use --select ID --confirm-scope --verify BASE_HASH HEAD_HASH.",
                            "For an ambiguous or moved report, explicitly choose its actual saved files; never infer provenance from names or timestamps."]
    return result


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        super().error("invalid doctor arguments; review --help")


def _bounded(low: int, high: int) -> Any:
    def parse(value: str) -> int:
        if not re.fullmatch(r"[0-9]{1,6}", value) or not low <= int(value) <= high:
            raise argparse.ArgumentTypeError("outside accepted numeric limit")
        return int(value)
    return parse


def _parser() -> _Parser:
    p = _Parser(prog="coverwhy-doctor", description=__doc__, allow_abbrev=False)
    p.add_argument("root", nargs="?", help="explicit local workspace/report directory")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--file", help="inspect one explicitly saved current report")
    mode.add_argument("--pair", nargs=2, metavar=("BASE_DIR", "HEAD_DIR"), help="review matching saved run directories")
    mode.add_argument("--compare", nargs=2, metavar=("BASE_FILE", "HEAD_FILE"), help="review two explicitly selected reports")
    p.add_argument("--only", action="append", help="restrict report discovery to an explicit relative path")
    p.add_argument("--config", action="append", help="inspect a specified known config for static format hints (workspace only)")
    p.add_argument("--base-manifest")
    p.add_argument("--head-manifest")
    p.add_argument("--select", type=_bounded(1, 1000), help="select an exact, unblocked pair by ID")
    p.add_argument("--confirm-scope", action="store_true", help="assert these are comparable completed runs (does not prove provenance)")
    p.add_argument("--verify", nargs=2, metavar=("BASE_SHA256", "HEAD_SHA256"), help="recheck both previously reviewed exact fingerprints")
    p.add_argument("--max-mib", type=_bounded(1, 32), default=8)
    p.add_argument("--max-seconds", type=_bounded(1, 120), default=15)
    p.add_argument("--max-depth", type=_bounded(0, 32), default=8)
    p.add_argument("--local-view", action="store_true", help="include private paths and file fingerprints locally; review before sharing")
    p.add_argument("--json", action="store_true", help="one stable JSON advisory result")
    return p


def _validate_args(p: _Parser, args: argparse.Namespace) -> None:
    if sum(bool(x) for x in (args.root, args.file, args.pair, args.compare)) != 1:
        p.error("one input mode required")
    if (args.only and not (args.root or args.pair) or args.config and not args.root
            or (args.base_manifest or args.head_manifest or args.select is not None) and not args.pair):
        p.error("option incompatible with input mode")
    if bool(args.verify) != args.confirm_scope or (args.confirm_scope and not (args.compare or args.pair and args.select)):
        p.error("confirmed comparison requires exact fingerprints")
    if args.select is not None and not args.confirm_scope:
        p.error("selection requires confirmed scope and fingerprints")
    if args.verify and not all(SHA.fullmatch(x) for x in args.verify):
        p.error("expected full lower-case SHA-256 fingerprints")


def _fmt_size(size: Any) -> str:
    if not isinstance(size, int) or size < 0:
        return "?"
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KiB"
    return f"{size / (1024 * 1024):.1f} MiB"


def _fmt_metrics(metrics: dict[str, Any]) -> list[str]:
    out: list[str] = []
    if "covered" in metrics and "measured" in metrics:
        unit = metrics.get("unit") or "units"
        line = f"  Coverage: {metrics['covered']}/{metrics['measured']} {unit} covered"
        if "file_count" in metrics:
            line += f" across {metrics['file_count']} file(s)"
        if metrics.get("files_with_no_covered_measurements"):
            line += f" ({metrics['files_with_no_covered_measurements']} with 0 covered)"
        out.append(line)
        if metrics.get("excluded") is not None:
            out.append(f"  Excluded lines: {metrics['excluded']}")
        if metrics.get("branch_data_ignored"):
            out.append("  Branch data: present in report, not counted in line/statement summary")
    elif isinstance(metrics.get("baseline"), list) and isinstance(metrics.get("candidate"), list):
        a, b = metrics["baseline"], metrics["candidate"]
        unit = metrics.get("unit") or "units"
        out.append(f"  Baseline -> Candidate: {a[0]}/{a[1]} -> {b[0]}/{b[1]} {unit}")
        scope_text = "yes" if metrics.get("scope_changed") else "no"
        out.append(
            f"  File scope changed: {scope_text} "
            f"(baseline-only: {metrics.get('files_only_baseline', 0)}, "
            f"candidate-only: {metrics.get('files_only_candidate', 0)}, "
            f"changed in both: {metrics.get('files_with_changed_counts', 0)})"
        )
        if metrics.get("diagnosis_code"):
            out.append(f"  Diagnosis code: {metrics['diagnosis_code']}")
    elif isinstance(metrics.get("outcomes"), dict) and "records" in metrics:
        o = metrics["outcomes"]
        out.append(
            f"  Tests: {metrics['records']} recorded "
            f"({o.get('passed', 0)} passed, {o.get('failure', 0)} failed, "
            f"{o.get('error', 0)} errors, {o.get('skipped', 0)} skipped, {o.get('unknown', 0)} unknown)"
        )
        if metrics.get("summary_mismatches"):
            out.append(f"  Declared suite total mismatches: {metrics['summary_mismatches']}")
    elif isinstance(metrics.get("baseline"), dict) and isinstance(metrics.get("candidate"), dict):
        b_rec = metrics["baseline"].get("records", 0)
        c_rec = metrics["candidate"].get("records", 0)
        cc = metrics.get("change_counts") or {}
        if isinstance(cc, dict) and cc:
            out.append(f"  Tests: {b_rec} -> {c_rec} recorded (matched: {metrics.get('matched_identities', 0)})")
            out.append(
                f"  Changes: {cc.get('regression', 0)} regressions, {cc.get('recovered', 0)} recovered, "
                f"{cc.get('newly_skipped', 0)} newly skipped, {cc.get('baseline_only', 0)} baseline-only, "
                f"{cc.get('candidate_only', 0)} candidate-only"
            )
        else:
            for side_label, side_key in (("Baseline", "baseline"), ("Candidate", "candidate")):
                side = metrics[side_key]
                if "covered" in side and "measured" in side:
                    unit = side.get("unit") or "units"
                    out.append(f"  {side_label}: {side['covered']}/{side['measured']} {unit} covered")
                elif "records" in side:
                    out.append(f"  {side_label}: {side['records']} test records")
                else:
                    out.append(f"  {side_label}: {json.dumps(side, ensure_ascii=True, sort_keys=True)}")
    elif "selectable_pairs" in metrics:
        statuses = metrics.get("pair_statuses") or {}
        summary = ", ".join(f"{k}: {v}" for k, v in sorted(statuses.items())) or "none"
        out.append(f"  Selectable exact pairs: {metrics['selectable_pairs']} ({summary})")
    elif "recognized_reports" in metrics:
        out.append(f"  Recognized reports: {metrics['recognized_reports']}")
    else:
        out.append("  " + json.dumps(metrics, ensure_ascii=True, sort_keys=True))
    return out


def _fmt_report_row(item: dict[str, Any]) -> str:
    fmt = FORMATS.get(str(item.get("format") or ""), str(item.get("format") or "unknown"))
    unit = item.get("unit") or ""
    mode = f", {item['mode']}" if item.get("mode") else ""
    parts = [f"#{item.get('id', '?')} [{fmt}, {unit}{mode}] {_fmt_size(item.get('size'))}"]
    if item.get("path"):
        parts.append(str(item["path"]))
    if item.get("sha256"):
        parts.append(f"sha256: {item['sha256']}")
    return "  - " + " | ".join(parts)


def _fmt_selected_row(item: dict[str, Any]) -> str:
    sig = item.get("signature")
    if isinstance(sig, list) and sig:
        fmt = FORMATS.get(str(sig[0]), str(sig[0]))
        sig_text = f"{fmt} ({sig[1]})"
    else:
        sig_text = "unrecognized"
    parts = [f"[{sig_text}] {_fmt_size(item.get('size'))}"]
    if item.get("path"):
        parts.append(str(item["path"]))
    if item.get("sha256"):
        parts.append(f"sha256: {item['sha256']}")
    return "  - " + " | ".join(parts)


def _fmt_pair_row(item: dict[str, Any]) -> str:
    tag = "selectable" if item.get("selectable") else str(item.get("status") or "blocked")
    base = item.get("baseline") or {}
    cand = item.get("candidate") or {}
    b_label = base.get("path") or base.get("format") or "(missing)"
    c_label = cand.get("path") or cand.get("format") or "(missing)"
    line = f"  - Pair #{item.get('id', '?')} [{tag}]: {b_label} -> {c_label} ({item.get('reason', '')})"
    if base.get("sha256") and cand.get("sha256"):
        if item.get("selectable"):
            line += (
                f"\n    Confirm: --select {item.get('id', '?')} --confirm-scope "
                f"--verify {base['sha256']} {cand['sha256']}"
            )
        else:
            line += f"\n    sha256: {base['sha256']} -> {cand['sha256']}"
    return line


def _render(result: dict[str, Any]) -> str:
    lines = [result["headline"], f"Status: {result['status']} (advisory only)."]
    if result["metrics"]:
        lines.append("Summary:")
        lines.extend(_fmt_metrics(result["metrics"]))
    for heading, label, fmt_fn in (
        ("reports", "Discovered reports", _fmt_report_row),
        ("pairs", "Candidate pairs", _fmt_pair_row),
        ("selected", "Selected inputs", _fmt_selected_row),
    ):
        rows = result.get(heading, [])
        if rows:
            lines.append(f"{label}:")
            for item in rows[:8]:
                lines.append(fmt_fn(item))
            if len(rows) > 8:
                lines.append(f"  ... {len(rows) - 8} additional {heading} omitted; pass --json for all retained observations.")
    omissions = result.get("omissions")
    if isinstance(omissions, dict) and omissions:
        omitted = ", ".join(f"{k}: {v}" for k, v in sorted(omissions.items()))
        lines.append(f"Discovery omissions: {omitted}")
    elif isinstance(omissions, list):
        for side_label, group in zip(("base", "head"), omissions):
            if isinstance(group, dict) and group:
                omitted = ", ".join(f"{k}: {v}" for k, v in sorted(group.items()))
                lines.append(f"Discovery omissions ({side_label}): {omitted}")
    hints = result.get("producer_hints")
    if isinstance(hints, dict) and hints:
        cmds = ", ".join(hints.get("commands") or ()) or "none detected"
        fmts = ", ".join(hints.get("output_formats") or ()) or "none detected"
        lines.append(f"Static config hints (not executed): commands={cmds}; formats={fmts}")
        for note in (hints.get("guidance") or ())[:4]:
            lines.append("  - " + str(note))
    if result["review_reasons"]:
        lines.append("Review:")
        lines.extend("  - " + x for x in result["review_reasons"])
    if result["next_steps"]:
        lines.append("Next:")
        lines.extend("  - " + x for x in result["next_steps"])
    lines.append("Limits: " + result["limitations"])
    return "\n".join(lines)


def _quarantine_stdout() -> None:
    # Merely replacing fd 1 can leave a failed Windows buffered wrapper.
    # Keep a working null stream alive through interpreter shutdown.
    old = sys.stdout
    with suppress(OSError, ValueError):
        sink = open(os.devnull, "w", encoding="utf-8")
        with suppress(AttributeError, OSError, ValueError):
            os.dup2(sink.fileno(), old.fileno())
        with suppress(OSError, ValueError):
            old.flush()
        sys.stdout = sink
        if sys.__stdout__ is old:
            sys.__stdout__ = sink  # type: ignore[misc]  # quarantine broken original stream
        with suppress(OSError, ValueError):
            old.close()


def _emit(output: str, status: int) -> int:
    pipe = False
    with suppress(OSError, ValueError, AttributeError):
        pipe = stat.S_ISFIFO(os.fstat(sys.stdout.fileno()).st_mode)
    # Also neutralize report names for a GitHub workflow renderer when the
    # user explicitly asked for local paths. JSON remains valid and reversible.
    output = output.replace("##[", r"\u0023#[").replace("::", r"\u003a:")
    try:
        try:
            print(output, flush=True)
        except UnicodeEncodeError:
            print(output.encode("ascii", "backslashreplace").decode("ascii"), flush=True)
    except OSError as error:
        _quarantine_stdout()
        if not (isinstance(error, BrokenPipeError) or error.errno == errno.EPIPE
                or os.name == "nt" and pipe and (error.errno == errno.EINVAL
                                                  or getattr(error, "winerror", None) in (109, 232, 233))):
            with suppress(OSError, ValueError):
                print("CoverWhy doctor: could not write advisory output.", file=sys.stderr, flush=True)
            return 2
    return status


def main(argv: Optional[Sequence[str]] = None) -> int:
    p = _parser()
    args = p.parse_args(argv)
    _validate_args(p, args)
    limits = Limits(depth=args.max_depth, size=args.max_mib * MIB, seconds=args.max_seconds)
    try:
        result = (workspace(args, limits) if args.root else file_result(args, limits) if args.file
                  else pair_result(args, limits) if args.pair else direct_compare(args, limits))
    except DoctorError as error:
        result = _new("request", error.status, str(error))
        result["next_steps"] = RECOVERY + ["Run the first-use inspection again on stable local files."]
    except FileNotFoundError:
        result = _new("request", "missing", "The selected path or report does not exist.")
        result["next_steps"] = RECOVERY
    except (OSError, ValueError, OverflowError, RecursionError):
        result = _new("request", "blocked", "The selected paths could not be read safely within limits.")
        result["next_steps"] = ["Use local regular files, separate snapshot directories, and a readable non-linked path."]
    # The doctor is never a coverage/test outcome gate. Only unavailable or
    # invalid explicitly requested evidence gets exit 2 (and some plan blocks).
    unavailable = result["status"] in {"blocked", "changed", "unusable", "partial", "incompatible"} or (
        result["status"] == "missing" and result["mode"] != "workspace")
    return _emit(json.dumps(result, ensure_ascii=True, sort_keys=True, indent=2) if args.json else _render(result), 2 if unavailable else 0)


if __name__ == "__main__":
    raise SystemExit(main())
