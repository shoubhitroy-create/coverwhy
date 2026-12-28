"""Explicit caller-trusted external checker over copied local source files.

This opt-in POSIX-only execution route is NOT an OS sandbox. Do not choose an
untrusted executable or plugin. No report, mapping or repository configuration
is executed or used to discover a checker. The checker must emit one bounded
neutral JSON report (or explicitly mapped JSON) on stdout.
"""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import json
import re
import sys
from typing import Any, Optional

from coverwhy import parse_threshold
from coverwhy_changed_quality import MAX_PATCH_BYTES, MAX_SOURCE_BYTES, _patch, review_custom_quality, render_quality_output
from coverwhy_custom_quality import canonical_custom_path
from coverwhy_evidence_io import EvidenceArgumentParser, emit_stdout, read_selected_bytes
from coverwhy_quality import MAX_BYTES, MAX_FINDINGS, QualityError
from coverwhy_external_adapter import ExternalAdapterError, run_trusted_external

ERROR = "Unsupported, unsafe or incompatible explicitly trusted external checker input."


def _need(condition: bool) -> None:
    if not condition:
        raise QualityError(ERROR)


def _execution_receipt(raw: dict[str, Any], report: bytes, source_root: Path, selected: list[str]) -> tuple[dict[str, Any], set[str]]:
    """Check copied-source identity against the current local source before projection."""
    fields = {"kind", "executable_sha256", "argv_sha256", "source_files", "source_scope_sha256",
              "stdout_sha256", "exit_code", "source_snapshot_verified", "caller_attested_execution",
              "report_provenance_verified", "isolation"}
    _need(set(raw) == fields and raw["kind"] == "explicit_trusted_external_executable"
          and raw["isolation"] == "copied_sources_not_os_sandbox"
          and raw["source_snapshot_verified"] is True and raw["caller_attested_execution"] is True
          and raw["report_provenance_verified"] is False
          and type(raw["exit_code"]) is int and raw["exit_code"] in (0, 1)
          and raw["stdout_sha256"] == sha256(report).hexdigest())
    files = raw["source_files"]
    _need(type(files) is list and 0 < len(files) <= 256)
    _need(raw["source_scope_sha256"] == sha256(json.dumps(files,ensure_ascii=False,separators=(",",":")).encode("utf-8")).hexdigest())
    paths: set[str] = set()
    for item in files:
        _need(type(item) is dict and set(item) == {"path", "sha256", "bytes"})
        path = canonical_custom_path(item["path"])
        _need(path not in paths and type(item["bytes"]) is int and 0 <= item["bytes"] <= MAX_SOURCE_BYTES
              and type(item["sha256"]) is str and re.fullmatch(r"[0-9a-f]{64}", item["sha256"]) is not None)
        data = read_selected_bytes(source_root / path, max(1, item["bytes"]))
        _need(len(data) == item["bytes"] and sha256(data).hexdigest() == item["sha256"])
        paths.add(path)
    _need(len(selected) == len(paths) and set(selected) == paths)
    # No raw executable path, argv, source path list or code is projected.
    receipt = {key: value for key, value in raw.items() if key != "source_files"}
    receipt["source_file_count"] = len(paths)
    return receipt, paths


def main(argv: Optional[list[str]] = None) -> int:
    parser = EvidenceArgumentParser(description=__doc__)
    parser.add_argument("patch", help="explicit saved Git patch")
    parser.add_argument("--trusted-executable", type=Path, required=True)
    parser.add_argument("--trusted-executable-sha256", required=True)
    parser.add_argument("--trusted-arg", action="append", default=[], help="explicit literal argument; use --trusted-arg=VALUE for options")
    parser.add_argument("--trusted-source", action="append", required=True, help="one selected canonical repository-relative source file; repeat")
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--attest-trusted-execution", action="store_true")
    parser.add_argument("--timeout-seconds", type=int, default=30)
    parser.add_argument("--format", choices=("custom-json", "mapped-json"), required=True)
    parser.add_argument("--checker-map", help="explicit bounded declarative JSON mapping; advisory only")
    parser.add_argument("--attest-complete-scope", action="store_true", help="separate caller assertion of neutral report scope")
    parser.add_argument("--max-changed-findings", type=int)
    parser.add_argument("--min-clean-changed-percent")
    parser.add_argument("--show-identifiers", action="store_true")
    parser.add_argument("--output-format", choices=("json", "markdown", "html"), default="json")
    args = parser.parse_args(argv)
    try:
        _need(args.attest_trusted_execution and (args.checker_map is not None) == (args.format == "mapped-json"))
        _need(args.max_changed_findings is None or 0 <= args.max_changed_findings <= MAX_FINDINGS)
        if args.min_clean_changed_percent is not None:
            parse_threshold(args.min_clean_changed_percent, name="minimum clean changed percent", maximum=100)
        patch = read_selected_bytes(args.patch, MAX_PATCH_BYTES)
        _patch(patch, False)  # validate the selected patch before any execution
        mapping = read_selected_bytes(args.checker_map, MAX_BYTES) if args.checker_map is not None else None
        if mapping is not None:
            from coverwhy_checker_mapping import validate_checker_mapping
            validate_checker_mapping(mapping)
        execution = run_trusted_external(args.trusted_executable, args.trusted_executable_sha256,
            args.trusted_arg, args.trusted_source, args.source_root,
            attest_execution=args.attest_trusted_execution, timeout_seconds=args.timeout_seconds)
        receipt, paths = _execution_receipt(execution.receipt, execution.stdout, args.source_root, args.trusted_source)
        _need(receipt["executable_sha256"] == args.trusted_executable_sha256)
        result = review_custom_quality(execution.stdout, patch, source_root=args.source_root,
            mapping=mapping, attest_complete_scope=args.attest_complete_scope,
            max_changed_findings=args.max_changed_findings, min_clean_changed_percent=args.min_clean_changed_percent,
            show_identifiers=args.show_identifiers, executed_paths=paths)
        _need(receipt["exit_code"] == 0 or sum(result["counts"].values()) > 0)
        result["external_execution_receipt"] = receipt
        output = render_quality_output(result, args.output_format)
    except ExternalAdapterError as error:
        # Built-in helper emits curated errors only, including the supported
        # fallback of externally producing and explicitly saving the report.
        print(str(error), file=sys.stderr)
        return 2
    except (ValueError, TypeError, KeyError, OSError, RecursionError, OverflowError):
        print(ERROR, file=sys.stderr)
        return 2
    rc = emit_stdout(output)
    return rc if rc else int(result.get("changed_quality_gate", {}).get("status") == "fail")


if __name__ == "__main__":
    raise SystemExit(main())
