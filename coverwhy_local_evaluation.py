"""Offline service-facing report evaluation with redacted, typed results."""
from __future__ import annotations

import argparse
import json
import os
import re
import uuid
from contextlib import ExitStack
from hashlib import sha256
from pathlib import Path
from typing import Any, Optional

import coverwhy_ingest as ingress
import coverwhy_line_aggregate as aggregate
from coverwhy_evidence_io import (
    EvidenceArgumentParser,
    _check_windows_drive,
    _lexical_path,
    emit_stdout,
    read_selected_bytes,
)
from coverwhy_report_writer import _absent, _mkdir, _publish, _same_directory
from coverwhy_workspace import safeio

SCHEMA = "coverwhy-local-evaluation-v1"
CONFIG_SCHEMA = "coverwhy-local-evaluation-config-v1"
MAX_CONFIG = aggregate.MAX_CONFIG_BYTES
MAX_COUNT = (1 << 53) - 1  # JSON-safe exact integer in downstream JS clients.
MAX_RESPONSE = 64 * 1024
LIMITS = (
    "Local declared inputs and approved roots only; identifiers are deterministic hashes, not authentication.",
    "Native report bytes and private source-relative paths remain local. No upload, server, database or deployment.",
    "Native line and Go statement measurements are distinct. Experimental outcomes are not Codecov or source-semantic equivalence.",
    "A measurement result is advisory, not a coverage policy gate or a passing CI/merge verdict.",
    "Caller must independently establish report inventory, source revision and actual native exit; provenance is not verified.",
)
_ISSUES = ("strict_flag_evidence_incomplete", "incompatible_same_format_identity", "same_source_multiple_line_formats")
_OUTCOMES = ("observed", "inconclusive", "not_applicable")
_RC = {
    "measurement_available": 0, "partial_metrics": 1, "incomplete_inventory": 1,
    "aggregate_inconclusive": 1, "invalid_request": 2, "invalid_inventory": 2,
    "inventory_conflict": 2, "aggregate_unavailable": 2, "receipt_output_failed": 2,
}


class EvaluationError(ValueError):
    """Internal bounded validation error; never echo its raw details."""


def _need(ok: bool) -> None:
    if not ok:
        raise EvaluationError("invalid local evaluation input")


def _object(value: Any, fields: Optional[set[str]] = None) -> dict:
    _need(type(value) is dict and (fields is None or set(value) == fields))
    return value


def _integer(value: Any, maximum: int = MAX_COUNT, minimum: int = 0) -> int:
    _need(type(value) is int and minimum <= value <= maximum)
    return value


def _pairs(values: list) -> dict:
    result: dict = {}
    for key, value in values:
        _need(key not in result)
        result[key] = value
    return result


def _invalid(_: str) -> Any:
    raise EvaluationError("invalid local evaluation input")


def _canonical(value: dict) -> bytes:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def _identifier(domain: str, value: dict) -> str:
    return domain + "-" + sha256((SCHEMA + ":" + domain + "\0").encode("ascii") + _canonical(value)).hexdigest()


def _text(value: Any, *, empty: bool = False) -> str:
    _need(type(value) is str and (empty or bool(value)) and len(value) <= 4096 and safeio.printable(value))
    return value


def _config(data: Optional[bytes]) -> dict:
    if data is None:
        return {"schema": CONFIG_SCHEMA, "path_fixes": [], "ignore": [], "normalize_separators": False}
    _need(type(data) is bytes and len(data) <= MAX_CONFIG)
    obj = _object(json.loads(data.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_invalid),
                  {"schema", "path_fixes", "ignore", "normalize_separators"})
    _need(obj["schema"] == CONFIG_SCHEMA and type(obj["normalize_separators"]) is bool)
    _need(type(obj["path_fixes"]) is list and len(obj["path_fixes"]) <= 128
          and type(obj["ignore"]) is list and len(obj["ignore"]) <= 128)
    fixes = []
    for raw in obj["path_fixes"]:
        fix = _object(raw, {"from", "to"})
        fixes.append({"from": _text(fix["from"]), "to": _text(fix["to"], empty=True)})
    config = {"schema": CONFIG_SCHEMA, "path_fixes": fixes, "ignore": [_text(p) for p in obj["ignore"]],
              "normalize_separators": obj["normalize_separators"]}
    _need(len(_canonical(config)) <= MAX_CONFIG)
    # Strict collector owns actual mapping semantics; preserve significant
    # order, never reinterpret mapping strings as executable commands.
    return config


def _percent(covered: int, measured: int) -> str:
    hundredths = covered * 10000 // measured
    return f"{hundredths // 100}.{hundredths % 100:02d}"


def _ratio(raw: Any) -> dict:
    source = _object(raw)
    covered, measured = _integer(source.get("covered")), _integer(source.get("measured"))
    state, pct = source.get("status"), source.get("percent")
    _need(covered <= measured and state in _OUTCOMES)
    if state == "observed":
        _need(measured > 0 and pct == _percent(covered, measured))
    elif state == "not_applicable":
        _need(covered == measured == 0 and pct is None)
    else:
        _need(pct is None)
    # Partial measured totals inside an incompatible line universe are not a
    # common scope. Keep the status, not tempting unqualified partial counts.
    return {"covered": covered if state != "inconclusive" else None,
            "measured": measured if state != "inconclusive" else None,
            "status": state, "percent": pct}


def _issue_counts(raw: Any) -> dict:
    _need(type(raw) is list and len(raw) <= aggregate.MAX_SOURCE_FILES + 2 * aggregate.MAX_FLAGS)
    counts = dict.fromkeys(_ISSUES, 0)
    for item in raw:
        row = _object(item)
        kind = row.get("kind")
        _need(type(kind) is str and kind in counts)
        assert isinstance(kind,str)
        counts[kind] += _integer(row.get("count", 1), MAX_COUNT, 1)
        _need(counts[kind] <= MAX_COUNT)
    return counts


def _project(raw: Any, formats: dict[str, str]) -> tuple[str, Optional[dict], dict]:
    result = _object(raw)
    _need(result.get("schema") == aggregate.SCHEMA)
    state = result.get("inventory_status")
    _need(state in ("complete", "inconclusive"))
    issue_counts = _issue_counts(result.get("issues"))
    if state == "inconclusive":
        # Do not allow valid fragments of an invalid inventory to appear as
        # a usable current aggregate.
        return "aggregate_inconclusive", None, issue_counts
    by_format = _object(result.get("by_format"))
    _need(set(by_format) == set(formats.values()))
    projected = {}
    for fmt, value in sorted(by_format.items()):
        _need(fmt in ingress.FORMATS)
        native = _object(value)
        flags = sorted(k for k, f in formats.items() if f == fmt)
        unit = "statements" if fmt == "go" else "lines"
        _need(native.get("unit") == unit and native.get("flags") == flags)
        ratio = _ratio(native)
        _need(ratio["status"] == "observed")
        projected[fmt] = {"unit": unit, "flag_count": len(flags),
                          "file_count": _integer(native.get("files"), aggregate.MAX_SOURCE_FILES), **ratio}

    subset = _object(result.get("line_subset"))
    line_flags = sorted(k for k, f in formats.items() if f != "go")
    statement_flags = sorted(k for k, f in formats.items() if f == "go")
    _need(subset.get("included_flags") == line_flags and subset.get("excluded_statement_flags") == statement_flags
          and subset.get("all_selected_flags_are_line_formats") is (not statement_flags))
    native = _ratio(subset.get("native"))
    _need((native["status"] == "not_applicable") == (not line_flags))
    experimental = _object(subset.get("experimental"))
    classes = {k: _integer(experimental.get(k), aggregate.MAX_CELLS) for k in ("hit", "partial", "miss", "unknown")}
    total = sum(classes.values())
    _need(total <= aggregate.MAX_CELLS and experimental.get("status") in _OUTCOMES)
    score = experimental.get("percent")
    exp_state = experimental["status"]
    if exp_state == "observed":
        _need(native["status"] == "observed" and total > 0 and not classes["unknown"]
              and total == native["measured"] and score == _percent(classes["hit"], total))
    elif exp_state == "not_applicable":
        _need(not line_flags and total == 0 and score is None)
    else:
        _need(bool(line_flags) and score is None)
    if native["status"] == "observed":
        _need(total == native["measured"])
    visible: dict[str, Optional[int]]
    if native["status"] == "inconclusive":
        # The native union itself is incomplete. Its branch subset is not a
        # complete line classification either; disclose no subset counts.
        _need(exp_state == "inconclusive")
        visible = dict.fromkeys(classes)
    else:
        visible = {k: v for k, v in classes.items()}
    measurement = {
        "by_format": projected,
        "line_subset": {
            "line_flag_count": len(line_flags), "excluded_statement_flag_count": len(statement_flags),
            "all_selected_flags_are_line_formats": not statement_flags,
            "native": native,
            "experimental": {**visible, "status": exp_state, "percent": score},
        },
    }
    return ("partial_metrics" if native["status"] == "inconclusive" else "measurement_available",
            measurement, issue_counts)


def _approved(root: Path) -> Path:
    _need(isinstance(root, Path))
    path = safeio.validate_root(root)
    _lexical_path(path, windows=os.name == "nt")
    if os.name == "nt":
        _check_windows_drive(path)
    return path


def _write_receipt(destination: Path, data: bytes, report_dir: Any, source_dir: Any) -> None:
    """Publish exact private receipt bytes exclusively outside both inputs.

    Reuse the existing protected directory and complete-file publication
    primitive; a write failure never turns the existing destination into a
    new receipt. No staging or durable output without an explicit destination.
    """
    path = _approved(destination)
    _need(path.suffix.lower() == ".json" and safeio.allowed(path.name) and len(data) <= ingress.MAX_RECEIPT)
    report_stat, source_stat = os.fstat(report_dir.fd), os.fstat(source_dir.fd)
    _need(report_dir.path not in path.parents and source_dir.path not in path.parents)
    with safeio.directory(path.parent, forbidden=report_stat) as parent, safeio.directory(path.parent, forbidden=source_stat) as checked:
        _need(os.path.samestat(os.fstat(parent.fd), os.fstat(checked.fd)))
        _absent(parent, path.name)
        stage_name = ".cw-local-" + uuid.uuid4().hex
        name = "content"
        _same_directory(parent, report_stat)
        _same_directory(parent, source_stat)
        _mkdir(parent, stage_name)
        try:
            with parent.child(stage_name, parent.stat(stage_name)) as stage:
                try:
                    stage.create(name, data)
                    _same_directory(parent, source_stat)
                    _publish(parent, stage, name, path.name, report_stat)
                finally:
                    if os.name == "nt":
                        (stage.path / name).unlink(missing_ok=True)
                    else:
                        try:
                            os.unlink(name, dir_fd=stage.fd)
                        except FileNotFoundError:
                            pass
        finally:
            if os.name == "nt":
                (parent.path / stage_name).rmdir()
            else:
                os.rmdir(stage_name, dir_fd=parent.fd)

def _response(native_exit: Optional[int], *, evidence: str, workspace: Optional[str] = None,
              request: Optional[str] = None, mapping_sha256: Optional[str] = None,
              receipt: Optional[dict] = None, measurement: Optional[dict] = None,
              issues: Optional[dict] = None, receipt_status: str = "not_requested") -> dict:
    return {
        "schema": SCHEMA, "workspace_id": workspace, "request_id": request, "mapping_config_sha256": mapping_sha256,
        "status": "native_failed" if native_exit else evidence, "evidence_status": evidence,
        "exit_code": native_exit or _RC[evidence], "native_exit": native_exit,
        "ingress": receipt, "measurement": measurement, "issues": issues,
        "private_receipt_output": receipt_status,
        "policy_evaluated": False, "gate_verdict": None,
        "identity_verified": False, "report_provenance_verified": False, "network_verified": False,
        "limits": list(LIMITS),
    }


def run_evaluation(manifest_data: bytes, report_root: Path, source_root: Path, *, native_exit: int,
                   config_data: Optional[bytes] = None, previous_receipt: Optional[bytes] = None,
                   receipt_out: Optional[Path] = None) -> dict:
    """Use exact trusted local report bytes, then discard path/detail fields."""
    native = native_exit if type(native_exit) is int and 0 <= native_exit <= 255 else None
    output = "withheld" if receipt_out is not None else "not_requested"
    if native is None:
        return _response(None, evidence="invalid_request", receipt_status=output)
    try:
        config = _config(config_data)
        report_root, source_root = _approved(report_root), _approved(source_root)
        with ExitStack() as stack:
            report_dir = stack.enter_context(safeio.directory(report_root))
            source_dir = stack.enter_context(safeio.directory(source_root))
            try:
                validated = ingress.validate_manifest(manifest_data, report_dir.path, previous_receipt=previous_receipt)
            except ingress.IngestError as error:
                evidence = "inventory_conflict" if str(error) == ingress.CONFLICT else "invalid_inventory"
                return _response(native, evidence=evidence, receipt_status=output)
            private = validated.receipt
            manifest = private["manifest"]
            workspace = _identifier("workspace", {k: manifest[k] for k in ("project", "repository", "branch", "scope")})
            mapping_sha256 = sha256(_canonical(config)).hexdigest()
            request = _identifier("request", {"workspace_id": workspace, "inventory_sha256": private["inventory_sha256"],
                                  "config_sha256": mapping_sha256, "native_exit": native})
            receipt = {"status": private["status"], "inventory_sha256": private["inventory_sha256"],
                       "receipt_sha256": sha256(validated.receipt_bytes).hexdigest(),
                       "expected_report_count": private["expected_report_count"],
                       "verified_report_count": private["verified_report_count"]}
            measurement, issues = None, None
            evidence = "incomplete_inventory"
            if validated.complete:
                try:
                    result = aggregate.aggregate_verified_reports(
                        validated.reports_by_flag, validated.formats, source_dir.path,
                        expected_counts={flag: group["expected_reports"] for flag, group in manifest["flags"].items()},
                        inventory_complete=True, path_fixes=config["path_fixes"], ignore=config["ignore"],
                        normalize_separators=config["normalize_separators"],
                    )
                    evidence, measurement, issues = _project(result, dict(validated.formats))
                except (OSError, ValueError, TypeError, KeyError, RuntimeError, OverflowError, RecursionError):
                    evidence, measurement, issues = "aggregate_unavailable", None, None
            if receipt_out is not None:
                try:
                    _write_receipt(receipt_out, validated.receipt_bytes, report_dir, source_dir)
                except (OSError, ValueError, TypeError, RuntimeError):
                    return _response(native, evidence="receipt_output_failed", workspace=workspace,
                                     request=request, mapping_sha256=mapping_sha256,
                                     receipt=receipt, receipt_status="write_failed")
                output = "written"
            return _response(native, evidence=evidence, workspace=workspace, request=request, mapping_sha256=mapping_sha256,
                             receipt=receipt, measurement=measurement, issues=issues, receipt_status=output)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, RecursionError, OverflowError):
        return _response(native, evidence="invalid_request", receipt_status=output)


class _Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest) is not None:
            parser.error("duplicate metadata")
        setattr(namespace, self.dest, values)


def main(argv: Optional[list[str]] = None) -> int:
    parser = EvidenceArgumentParser(description=__doc__)
    parser.add_argument("manifest", help="trusted expected local ingress manifest")
    parser.add_argument("--report-root", required=True, type=Path, action=_Once)
    parser.add_argument("--source-root", required=True, type=Path, action=_Once)
    parser.add_argument("--native-exit", required=True, action=_Once, help="actual caller-captured native test process exit")
    parser.add_argument("--mapping-config", action=_Once, help="optional trusted local mapping-only config JSON")
    parser.add_argument("--previous-receipt", action=_Once, help="optional trusted same-run canonical ingress receipt")
    parser.add_argument("--receipt-out", type=Path, action=_Once,
                        help="optional NEW private ingress receipt outside both input roots")
    args = parser.parse_args(argv)
    output = "withheld" if args.receipt_out is not None else "not_requested"
    if re.fullmatch(r"0|[1-9][0-9]{0,2}", args.native_exit) is None or int(args.native_exit) > 255:
        result = _response(None, evidence="invalid_request", receipt_status=output)
    else:
        native = int(args.native_exit)
        try:
            result = run_evaluation(
                read_selected_bytes(args.manifest, ingress.MAX_MANIFEST), args.report_root, args.source_root,
                native_exit=native,
                config_data=read_selected_bytes(args.mapping_config, MAX_CONFIG) if args.mapping_config else None,
                previous_receipt=read_selected_bytes(args.previous_receipt, ingress.MAX_RECEIPT) if args.previous_receipt else None,
                receipt_out=args.receipt_out,
            )
        except (OSError, ValueError, TypeError, RuntimeError, RecursionError, OverflowError):
            result = _response(native, evidence="invalid_request", receipt_status=output)
    emitted = emit_stdout(json.dumps(result, ensure_ascii=True, sort_keys=True), limit_bytes=MAX_RESPONSE)
    return int(result["native_exit"] or emitted or result["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())
