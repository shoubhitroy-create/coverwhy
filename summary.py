"""Write only bounded, escaped data to the GitHub Actions job summary."""
import hashlib
import html
import json
import os
import re
import stat
import sys
import tempfile
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from coverwhy import (
    FORMAT_CHOICES,
    _exit_code,
    _printable,
    compare,
    coverage_gaps,
    evaluate_thresholds,
    explain_delta,
    format_pct,
    inspect_profile,
    read_profile,
    scope_hint,
)
from diagnose import diagnose

MAX_ROWS = 30
MAX_PATH = 200
# Notes, failures and warnings: long enough that only a very long path inside one is ever shortened.
MAX_MESSAGE = 1000
VALID_MODES = ("gate", "advisory")
VALID_NATIVE_STATUSES = (
    "success",
    "failure",
    "cancelled",
    "skipped",
    "passed",
    "failed",
    "timed_out",
    "unknown",
)
FAILING_NATIVE_STATUSES = frozenset({"failure", "failed", "cancelled", "timed_out"})


def _parse_bool(name, default="false"):
    raw = os.environ.get(name, default).strip().lower()
    if raw == "":
        raw = default
    if raw not in ("true", "false"):
        raise ValueError(f"{name} must be true or false")
    return raw == "true"


def _parse_mode():
    raw = os.environ.get("COVER_MODE", "").strip().lower()
    if raw == "":
        return "gate", False
    if raw not in VALID_MODES:
        raise ValueError(f"COVER_MODE must be one of {', '.join(VALID_MODES)}")
    return raw, True


def _parse_native_outcome():
    raw_status = os.environ.get("COVER_NATIVE_TEST_STATUS", "").strip().lower()
    raw_code = os.environ.get("COVER_NATIVE_EXIT_CODE", "").strip()
    provided = bool(raw_status or raw_code)
    if raw_status and raw_status not in VALID_NATIVE_STATUSES:
        raise ValueError(
            f"COVER_NATIVE_TEST_STATUS must be one of {', '.join(VALID_NATIVE_STATUSES)}"
        )
    exit_code = None
    if raw_code:
        if not re.fullmatch(r"[+-]?[0-9]+", raw_code):
            raise ValueError("COVER_NATIVE_EXIT_CODE must be an integer")
        exit_code = int(raw_code)
    failed = raw_status in FAILING_NATIVE_STATUSES or (exit_code is not None and exit_code != 0)
    return raw_status, exit_code, failed, provided


def _native_failure_exit(exit_code):
    if exit_code is not None and 1 <= exit_code <= 255:
        return exit_code
    return 1


def _parse_excludes(raw):
    if not raw:
        return []
    return [line.strip() for line in raw.splitlines() if line.strip()]


def _shorten(text, limit):
    """Cut from the middle: a message starts with what failed and ends with why."""
    if len(text) <= limit:
        return text
    head = limit // 3
    return text[:head] + "\u2026" + text[head + 1 - limit:]


def _escape_controls(text):
    return "".join(
        c if c.isprintable() else (f"\\x{ord(c):02x}" if ord(c) < 256 else repr(c)[1:-1])
        for c in text
    )


def _cell(value, limit=MAX_PATH):
    truncated = _shorten(str(value), limit).replace("\r", " ").replace("\n", " ")
    truncated = _escape_controls(truncated)
    escaped = html.escape(truncated, quote=True)
    # Entities keep report-supplied text from becoming Markdown links, images or emphasis.
    for char in "\\|[]`*_~":
        escaped = escaped.replace(char, f"&#{ord(char)};")
    # Neutralize workflow command prefixes (##[ is already broken by [ -> &#91;).
    escaped = escaped.replace("::", "&#58;&#58;")
    # GitHub links bare addresses on its own.
    return escaped.replace("://", "&#58;//").replace("www.", "www&#46;")


def _sanitize_output(value):
    clean = str(value).replace("\r", " ").replace("\n", " ")
    clean = _escape_controls(clean)
    return clean.replace("##[", "#\\x23[").replace("::", ":\\x3a")


def _print_verdict(out, report, failures, gated, strict=False, mode="gate"):
    """Every reason and safety warning the CLI prints, in the summary and the failures in the job log."""
    advisory_note = " (advisory mode: not failing the job)" if mode == "advisory" else ""
    if failures:
        print(f"\n**Threshold check failed{advisory_note}:**", file=out)
        for msg in failures:
            print(f"- {_cell(msg, MAX_MESSAGE)}", file=out)
            print(f"Threshold failed: {_printable(msg)}", file=sys.stderr)
    strict_failed = strict and report["scope_changed"]
    if strict_failed:
        reason = "strict-scope: the file lists differ"
        label = "Warning" if mode == "advisory" else "Failed"
        print(f"\n**{label}:** {reason}{advisory_note}.", file=out)
        print(f"{label}: {reason}", file=sys.stderr)
    if gated:
        passed = "" if failures or strict_failed else "passed, but "
        for message in coverage_gaps(report, strict=strict):
            print(f"\n**Warning:** thresholds {passed}{_cell(message, MAX_MESSAGE)}", file=out)


def _pct_str(pair):
    from coverwhy import _percent_text

    cov, tot = pair
    return _percent_text(float(Fraction(cov, tot) * 100), cov in (0, tot))


def _fail(message):
    print(_printable(message), file=sys.stderr)
    return 2


def _require_action_env():
    for name in ("GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY"):
        if not os.environ.get(name, "").strip():
            return _fail(f"{name} environment variable is required")
    return None


def _write_outputs(pairs):
    output_path = os.environ.get("GITHUB_OUTPUT", "").strip()
    if not output_path:
        raise ValueError("GITHUB_OUTPUT environment variable is required")
    with open(output_path, "a", encoding="utf-8") as out:
        for key, value in pairs:
            print(f"{key}={_sanitize_output(value)}", file=out)


def _summary_path():
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY", "").strip()
    if not summary_path:
        raise ValueError("GITHUB_STEP_SUMMARY environment variable is required")
    return summary_path


def _write_native_status_section(status, exit_code, failed):
    summary_path = _summary_path()
    if failed:
        label = "failed"
    elif status in ("skipped", "unknown"):
        label = status
    else:
        label = "passed"
    with open(summary_path, "a", encoding="utf-8") as out:
        print("\n## Native test status\n", file=out)
        details = []
        if status:
            details.append(f"status=`{_cell(status, 64)}`")
        if exit_code is not None:
            details.append(f"exit_code=`{exit_code}`")
        joined = ", ".join(details) if details else "not reported"
        print(f"- Outcome: **{label}** ({joined})", file=out)
        if failed:
            print(
                "\n**Failed:** the native test job failed. Coverage diagnostics above do not override this failure.",
                file=out,
            )


def _render_delta_table(out, rows, key_name, title, include_excl=False):
    print(f"\n### {title} (up to {MAX_ROWS})\n", file=out)
    if not rows:
        print("No changes.", file=out)
        return
    if include_excl:
        print(f"| {key_name.title()} | Scope | Before | After | Excluded | Impact |", file=out)
        print("| --- | --- | --- | --- | --- | --- |", file=out)
    else:
        print(f"| {key_name.title()} | Scope | Before | After | Impact |", file=out)
        print("| --- | --- | --- | --- | --- |", file=out)
    for row in rows[:MAX_ROWS]:
        a, b = row["before"]
        c, d = row["after"]
        if include_excl:
            excl = f"{row.get('excluded_before', 0)} → {row.get('excluded_after', 0)}"
            print(
                f"| <code>{_cell(row[key_name])}</code> | {_cell(row['scope'])} | {a}/{b} | {c}/{d} | {excl} | {row['impact_pp']:+.3f} pp |",
                file=out,
            )
        else:
            print(
                f"| <code>{_cell(row[key_name])}</code> | {_cell(row['scope'])} | {a}/{b} | {c}/{d} | {row['impact_pp']:+.3f} pp |",
                file=out,
            )


def _render_single_table(out, rows, key_name, title, unit, include_excl=False):
    print(f"\n### {title} (up to {MAX_ROWS}, lowest first)\n", file=out)
    if not rows:
        print("No entries.", file=out)
        return
    if include_excl:
        print(f"| {key_name.title()} | {_cell(unit.title())} | Excluded | Coverage |", file=out)
        print("| --- | --- | --- | --- |", file=out)
    else:
        print(f"| {key_name.title()} | {_cell(unit.title())} | Coverage |", file=out)
        print("| --- | --- | --- |", file=out)
    for row in rows[:MAX_ROWS]:
        if include_excl:
            print(
                f"| <code>{_cell(row[key_name])}</code> | {row['covered']}/{row['total']} | {row.get('excluded', 0)} | {format_pct(row['pct'])} |",
                file=out,
            )
        else:
            print(
                f"| <code>{_cell(row[key_name])}</code> | {row['covered']}/{row['total']} | {format_pct(row['pct'])} |",
                file=out,
            )


def main():
    return _exit_code(_run_all, "Cannot compare coverage")


_PROVENANCE_KEYS = (
    ("base-manifest", "COVER_BASE_MANIFEST"),
    ("head-manifest", "COVER_HEAD_MANIFEST"),
    ("base-commit", "COVER_BASE_COMMIT"),
    ("head-commit", "COVER_HEAD_COMMIT"),
    ("manifest-repository", "COVER_MANIFEST_REPOSITORY"),
    ("manifest-config-hash", "COVER_MANIFEST_CONFIG_HASH"),
)
# Paired schema-v2 Action provenance guard remains Go and coverage.py JSON only.
_PROVENANCE_FORMATS = ("go", "coverage-py")


def _snapshot_input(source, target, max_bytes):
    """Stage bounded regular-file bytes; compare and verify the same private copy."""
    initial = os.lstat(source)
    if not stat.S_ISREG(initial.st_mode) or stat.S_ISLNK(initial.st_mode):
        raise ValueError(f"provenance input must be a regular non-symlink file: {source}")
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    if getattr(initial, "st_file_attributes", 0) & reparse:
        raise ValueError(f"provenance input must not be a reparse point: {source}")
    if initial.st_size > max_bytes:
        raise ValueError(f"provenance input exceeds maximum size ({max_bytes} bytes): {source}")
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(source, flags), "rb") as stream, target.open("xb") as out:
        opened = os.fstat(stream.fileno())
        if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(initial, opened):
            raise ValueError(f"provenance input changed while opening: {source}")
        total = 0
        while True:
            block = stream.read(65536)
            if not block:
                break
            total += len(block)
            if total > max_bytes:
                raise ValueError(f"provenance input exceeds maximum size ({max_bytes} bytes): {source}")
            out.write(block)


def _diagnostic_status(*, native_failed, missing_input, tests_read_failed, threshold_failed, scope_failed, provenance_failed=False):
    if native_failed:
        return "native_failed"
    if provenance_failed:
        return "provenance_failed"
    if missing_input:
        return "missing_input"
    if tests_read_failed:
        return "tests_unreadable"
    if threshold_failed:
        return "threshold_failed"
    if scope_failed:
        return "scope_changed"
    return "ok"


def _provenance_failed(message, *, mode="gate", native_status="", native_code=None, native_failed=False, native_provided=False, emit_extended=False):
    outputs = [("provenance_status", "failed")]
    if emit_extended:
        outputs.extend([
            ("tests_read_failed", ""),
            ("native_failed", str(native_failed).lower()),
            ("effective_mode", mode),
            ("diagnostic_status", _diagnostic_status(
                native_failed=native_failed,
                provenance_failed=True,
                missing_input=False,
                tests_read_failed=False,
                threshold_failed=False,
                scope_failed=False,
            )),
        ])
    _write_outputs(outputs)
    with open(_summary_path(), "a", encoding="utf-8") as out:
        print(f"## Coverage report provenance\n\n**Failed:** {_cell(message, MAX_MESSAGE)}", file=out)
        print("\nCoverage was not compared. No verified coverage or test verdict was produced.", file=out)
    if native_provided:
        _write_native_status_section(native_status, native_code, native_failed)
    _fail(f"Coverage report provenance failed: {_shorten(str(message), MAX_MESSAGE)}")
    return _native_failure_exit(native_code) if native_failed else 2


def _verify_config_payload(manifest, expected_hash):
    """Bind the already verified manifest's exact producer metadata to its hash.

    Reconstruct only the documented schema-v2 payload; do not resolve, open,
    or re-hash any file named by an artifact. No coercion or repair of malformed
    metadata, and no artifact-supplied content in these failure messages.
    """
    import baseline

    fields = ("schema_version", "language", "format", "unit", "metric", "toolchain",
              "test_command", "config_files", "exclude", "extra")
    invalid = "manifest configuration metadata is missing, invalid or noncanonical"
    if any(field not in manifest for field in fields):
        raise ValueError(invalid)
    payload = {field: manifest[field] for field in fields}
    # The baseline verifier already checked schema/version and format identity.
    for field in ("toolchain", "test_command"):
        if not isinstance(payload[field], str) or not payload[field].strip():
            raise ValueError(invalid)
    command = payload["test_command"]
    if baseline.SIMPLE_COMMAND_RE.fullmatch(command) and command != " ".join(command.split()):
        raise ValueError(invalid)

    files = payload["config_files"]
    if not isinstance(files, list):
        raise ValueError(invalid)
    paths = []
    for entry in files:
        if (not isinstance(entry, dict) or set(entry) != {"path", "sha256", "bytes"}
                or not isinstance(entry["path"], str) or not entry["path"]
                or not isinstance(entry["sha256"], str) or not baseline.SHA256_RE.fullmatch(entry["sha256"])
                or type(entry["bytes"]) is not int or not 0 <= entry["bytes"] <= baseline.MAX_REPORT_BYTES):
            raise ValueError(invalid)
        paths.append(entry["path"])
    if paths != sorted(set(paths)):
        raise ValueError(invalid)

    excludes = payload["exclude"]
    if (not isinstance(excludes, list) or any(not isinstance(value, str) or not value for value in excludes)
            or excludes != sorted(set(excludes))):
        raise ValueError(invalid)
    extra = payload["extra"]
    if not isinstance(extra, dict) or any(not isinstance(value, str) for value in extra.values()):
        raise ValueError(invalid)

    # Same serialization as baseline.compute_config_hash, over *stored* fields.
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    computed = hashlib.sha256(canonical).hexdigest()
    if computed != manifest["config_hash"] or computed != expected_hash.lower():
        raise ValueError("manifest configuration payload hash mismatch")


def _run_all():
    env_error = _require_action_env()
    if env_error is not None:
        return env_error
    try:
        mode, mode_provided = _parse_mode()
        native_status, native_code, native_failed, native_provided = _parse_native_outcome()
    except ValueError as exc:
        return _fail(str(exc))
    emit_extended = mode_provided or native_provided
    prov_ctx = dict(
        mode=mode,
        native_status=native_status,
        native_code=native_code,
        native_failed=native_failed,
        native_provided=native_provided,
        emit_extended=emit_extended,
    )

    values = {label: os.environ.get(key, "").strip() for label, key in _PROVENANCE_KEYS}
    age_raw = os.environ.get("COVER_MANIFEST_MAX_AGE_DAYS", "").strip()
    try:
        required = _parse_bool("COVER_REQUIRE_PROVENANCE")
    except ValueError as exc:
        return _provenance_failed(exc, **prov_ctx)
    if not required and not any(values.values()) and not age_raw:
        # Keep the released Action contract unchanged unless provenance is requested.
        return _run_reports(**prov_ctx)

    import baseline

    base_raw, head_raw = (os.environ.get(key, "").strip() for key in ("COVER_BASE", "COVER_HEAD"))
    missing = [label for label, value in {**values, "base": base_raw, "head": head_raw}.items() if not value]
    if missing:
        return _provenance_failed("required inputs missing: " + ", ".join(missing), **prov_ctx)
    if age_raw and (len(age_raw) > 4 or not age_raw.isascii() or not age_raw.isdigit() or int(age_raw) > 3650):
        return _provenance_failed("manifest-max-age-days must be an integer from 0 to 3650", **prov_ctx)
    age = int(age_raw) if age_raw else baseline.DEFAULT_MAX_AGE_DAYS
    fmt = os.environ.get("COVER_FORMAT", "auto").strip().lower() or "auto"
    if fmt not in ("auto", *_PROVENANCE_FORMATS):
        return _provenance_failed("paired schema-v2 manifests support only Go and coverage.py JSON", **prov_ctx)

    with tempfile.TemporaryDirectory(prefix="coverwhy-action-provenance-") as temporary:
        directory = Path(temporary)
        reports, verified_formats = {}, []
        try:
            for side, report in (("base", base_raw), ("head", head_raw)):
                manifest = directory / f"{side}-manifest.json"
                snapshot = directory / f"{side}-report"
                _snapshot_input(Path(values[f"{side}-manifest"]), manifest, baseline.MAX_MANIFEST_BYTES)
                _snapshot_input(Path(report), snapshot, baseline.MAX_REPORT_BYTES)
                result = baseline.verify_baseline(
                    manifest_path=manifest,
                    report_path_override=snapshot,
                    expected_commit=values[f"{side}-commit"],
                    expected_repo=values["manifest-repository"],
                    expected_config_hash=values["manifest-config-hash"],
                    expected_format=None if fmt == "auto" else fmt,
                    max_age_days=age,
                )
                if not result["verified"]:
                    return _provenance_failed(f"{side} manifest {result['status']}: " + "; ".join(result["reasons"]), **prov_ctx)
                _verify_config_payload(result["manifest"], values["manifest-config-hash"])
                reports[side] = str(snapshot)
                verified_formats.append(result["manifest"]["format"])
        except (ValueError, OSError) as exc:
            return _provenance_failed(exc, **prov_ctx)
        if verified_formats[0] != verified_formats[1]:
            return _provenance_failed("base and head manifest report formats differ", **prov_ctx)
        if verified_formats[0] not in _PROVENANCE_FORMATS:
            return _provenance_failed("paired schema-v2 manifests support only Go and coverage.py JSON", **prov_ctx)
        _write_outputs([("provenance_status", "verified")])
        with open(_summary_path(), "a", encoding="utf-8") as out:
            print("## Coverage report provenance\n\n**Verified:** both report snapshots match their schema-v2 manifests and independently supplied repository, commit and configuration fingerprint.", file=out)
            print("\nThis checks declared identity, passing test status, age and report bytes; it is not a signature or proof of complete CI execution. Coverage thresholds and JUnit diagnostics are separate.", file=out)
        return _run_reports(reports["base"], reports["head"], **prov_ctx)


def _run_reports(base_override=None, head_override=None, *, mode="gate", native_status="", native_code=None, native_failed=False, native_provided=False, emit_extended=False):
    """Coverage first and unchanged; test results and native status follow without masking failures."""
    base_tests, head_tests = (os.environ.get(name, "").strip() for name in ("COVER_TESTS_BASE", "COVER_TESTS_HEAD"))
    has_tests = bool(base_tests or head_tests)

    if not has_tests:
        code, state = _run_with_state(base_override, head_override, mode=mode)
        if state["missing_input"] and emit_extended and native_failed:
            with open(_summary_path(), "a", encoding="utf-8") as out:
                print("\n**Warning:** coverage report input was missing or unreadable.", file=out)
        if native_provided:
            _write_native_status_section(native_status, native_code, native_failed)
        if emit_extended:
            _write_outputs([
                ("tests_read_failed", ""),
                ("native_failed", str(native_failed).lower()),
                ("effective_mode", mode),
                ("diagnostic_status", _diagnostic_status(
                    native_failed=native_failed,
                    missing_input=state["missing_input"],
                    tests_read_failed=False,
                    threshold_failed=state["threshold_failed"],
                    scope_failed=state["scope_failed"],
                )),
            ])
        if native_failed:
            return _native_failure_exit(native_code)
        return code

    only_tests = not os.environ.get("COVER_HEAD", "").strip()
    if only_tests:
        given = [name for name, key in (("base", "COVER_BASE"), ("min-coverage", "COVER_MIN_COVERAGE"), ("max-drop-pp", "COVER_MAX_DROP_PP"))
                 if os.environ.get(key, "").strip()]
        if os.environ.get("COVER_STRICT", "").strip().lower() not in ("", "false"):
            given.append("strict-scope")
        if given:
            # A coverage check without its report must not end as a success.
            _fail(f"head input is required for {', '.join(given)}")
            if emit_extended and native_failed:
                with open(_summary_path(), "a", encoding="utf-8") as out:
                    print("\n**Warning:** coverage report input was missing or unreadable.", file=out)
            if native_provided:
                _write_native_status_section(native_status, native_code, native_failed)
            if emit_extended:
                _write_outputs([
                    ("tests_read_failed", ""),
                    ("native_failed", str(native_failed).lower()),
                    ("effective_mode", mode),
                    ("diagnostic_status", _diagnostic_status(
                        native_failed=native_failed,
                        missing_input=True,
                        tests_read_failed=False,
                        threshold_failed=False,
                        scope_failed=False,
                    )),
                ])
            return _native_failure_exit(native_code) if native_failed else 2
        code = 0
        state = {"missing_input": False, "threshold_failed": False, "scope_failed": False}
    else:
        code, state = _run_with_state(base_override, head_override, mode=mode)

    tests_ok = True
    if not state["missing_input"]:
        tests_ok = _tests(base_tests, head_tests)
    elif emit_extended and native_failed:
        with open(_summary_path(), "a", encoding="utf-8") as out:
            print("\n**Warning:** coverage report input was missing or unreadable.", file=out)
    if native_provided:
        _write_native_status_section(native_status, native_code, native_failed)
    if emit_extended:
        _write_outputs([
            ("tests_read_failed", "" if state["missing_input"] else str(not tests_ok).lower()),
            ("native_failed", str(native_failed).lower()),
            ("effective_mode", mode),
            ("diagnostic_status", _diagnostic_status(
                native_failed=native_failed,
                missing_input=state["missing_input"],
                tests_read_failed=(not state["missing_input"] and not tests_ok),
                threshold_failed=state["threshold_failed"],
                scope_failed=state["scope_failed"],
            )),
        ])
    if native_failed:
        return _native_failure_exit(native_code)
    if state["missing_input"]:
        return 2
    return max(code, 2 if not tests_ok and only_tests else 0)


def _tests(base, head):
    """Append the test results to the job summary; return whether they could be read."""
    import coverwhy_tests_cli
    import coverwhy_triage as triage
    from testhealth import ReportError

    try:
        if not head:
            raise ReportError("tests-base needs tests-head")
        run = triage.read_run(head)
        result = triage.compare_runs(triage.read_run(base), run) if base else triage.diagnose_run(run)
    except (ReportError, OSError) as exc:
        print(f"Test results were not read: {_printable(exc)}", file=sys.stderr)
        with open(_summary_path(), "a", encoding="utf-8") as out:
            print(f"\n## Test results\n\n**Warning:** test results were not read: {_cell(exc, MAX_MESSAGE)}", file=out)
        return False
    counts = result["after"] if base else result["counts"]
    _write_outputs([("tests_failing", counts["failed"] + counts["errors"]),
                    ("tests_missing", result["counts"]["missing"] + result["ambiguous_missing"] if base else "")])
    raw_rendered = coverwhy_tests_cli.render(result, markdown=True).replace("\r\n", "\n").replace("\r", " ")
    safe_rendered = "".join(
        c if (c in ("\n", "\t") or c.isprintable()) else (f"\\x{ord(c):02x}" if ord(c) < 256 else repr(c)[1:-1])
        for c in raw_rendered
    )
    rendered_tests = safe_rendered.replace("##[", "##&#91;").replace("::", "&#58;&#58;")
    with open(_summary_path(), "a", encoding="utf-8") as out:
        print("\n## Test results\n\n" + rendered_tests, file=out)
        print("\nThis section explains the test report (JUnit diagnostics). It does not pass or fail the job.", file=out)
    return True


def _run(base_override=None, head_override=None):
    code, _ = _run_with_state(base_override, head_override, mode="gate")
    return code


def _run_with_state(base_override=None, head_override=None, *, mode="gate"):
    state = {"missing_input": False, "threshold_failed": False, "scope_failed": False}
    try:
        strict = _parse_bool("COVER_STRICT")
        normalize = _parse_bool("COVER_NORMALIZE")
        by_package = _parse_bool("COVER_BY_PACKAGE")
    except ValueError as exc:
        state["missing_input"] = True
        return _fail(str(exc)), state
    excludes = _parse_excludes(os.environ.get("COVER_EXCLUDE", ""))
    base_raw = base_override if base_override is not None else os.environ.get("COVER_BASE", "").strip()
    head_raw = head_override if head_override is not None else os.environ.get("COVER_HEAD", "").strip()
    fmt = os.environ.get("COVER_FORMAT", "auto").strip().lower() or "auto"
    min_cov_raw = os.environ.get("COVER_MIN_COVERAGE", "").strip() or None
    max_drop_raw = os.environ.get("COVER_MAX_DROP_PP", "").strip() or None

    if fmt not in FORMAT_CHOICES:
        state["missing_input"] = True
        return _fail(f"COVER_FORMAT must be one of {', '.join(FORMAT_CHOICES)}"), state
    if not head_raw:
        state["missing_input"] = True
        return _fail("head input is required"), state

    try:
        for label, value in (("base", base_raw), ("head", head_raw)):
            if value and Path(value).is_dir():
                raise ValueError(f"{label} input is a directory. This Action needs one coverage report file "
                                 "per input. For directory comparisons, use the CLI: coverwhy BASE_DIR HEAD_DIR")
        if not base_raw:
            if strict:
                raise ValueError("strict-scope requires both base and head profiles")
            if max_drop_raw is not None:
                raise ValueError("max-drop-pp requires both base and head profiles")
            report = inspect_profile(
                read_profile(Path(head_raw), fmt=fmt),
                normalize_separators=normalize,
                exclude=excludes,
            )
            failures = evaluate_thresholds(report, min_coverage=min_cov_raw, max_drop_pp=None)
            after_pct = _pct_str(report["total"])
            unit = report.get("unit", "statements")
            include_excl = "excluded_total" in report
            state["threshold_failed"] = bool(failures)
            _write_outputs([
                ("delta", ""),
                ("changed", "false"),
                ("before_pct", ""),
                ("after_pct", after_pct),
                ("threshold_failed", str(bool(failures)).lower()),
            ])
            with open(_summary_path(), "a", encoding="utf-8") as out:
                cov, tot = report["total"]
                print(f"## CoverWhy · {after_pct}% coverage\n", file=out)
                print(f"- Total {cov}/{tot} {_cell(unit)} ({after_pct}%)", file=out)
                if include_excl and report["excluded_total"]:
                    print(f"- Excluded lines: {report['excluded_total']}", file=out)
                if report.get("branch_data_ignored"):
                    print("\n**Note:** Branch data is present; v1 measures executable-line coverage only.", file=out)
                for note in report.get("notes", []):
                    print(f"\n**Note:** {_cell(note, MAX_MESSAGE)}", file=out)
                _print_verdict(out, report, failures, bool(min_cov_raw), mode=mode)
                if by_package:
                    _render_single_table(out, report["packages"], "package", "Coverage by package", unit, include_excl=include_excl)
                _render_single_table(out, report["files"], "file", "Coverage by file", unit, include_excl=include_excl)
            return (0 if mode == "advisory" else int(bool(failures))), state

        report = compare(
            read_profile(Path(base_raw), fmt=fmt),
            read_profile(Path(head_raw), fmt=fmt),
            normalize_separators=normalize,
            exclude=excludes,
            by_package=by_package,
        )
        failures = evaluate_thresholds(report, min_coverage=min_cov_raw, max_drop_pp=max_drop_raw)
    except (ValueError, OSError) as exc:
        state["missing_input"] = True
        return _fail(f"Cannot compare coverage: {exc}"), state

    delta = report["delta_pp"]
    changed = str(report["scope_changed"]).lower()
    before_pct = _pct_str(report["before"])
    after_pct = _pct_str(report["after"])
    unit = report.get("unit", "statements")
    include_excl = "excluded_before" in report or "excluded_after" in report
    threshold_failed = str(bool(failures)).lower()
    scope_failed = bool(strict and report["scope_changed"])
    state["threshold_failed"] = bool(failures)
    state["scope_failed"] = scope_failed
    _write_outputs([
        ("delta", delta),
        ("changed", changed),
        ("before_pct", before_pct),
        ("after_pct", after_pct),
        ("threshold_failed", threshold_failed),
    ])
    with open(_summary_path(), "a", encoding="utf-8") as out:
        print(f"## CoverWhy · {delta:+.3f} percentage points\n", file=out)
        for label, key in [("Base", "before"), ("Head", "after")]:
            a, b = report[key]
            print(f"- {label} {a}/{b} {_cell(unit)} ({_pct_str(report[key])}%)", file=out)
        if include_excl and (report.get("excluded_before", 0) or report.get("excluded_after", 0)):
            print(f"- Excluded lines: {report.get('excluded_before', 0)} → {report.get('excluded_after', 0)}", file=out)
        verdict = diagnose(report)
        print(f"\n**{_cell(verdict['headline'], MAX_MESSAGE)}**", file=out)
        print(f"\n> {_cell(explain_delta(report), MAX_MESSAGE)}", file=out)
        for note in report.get("notes", []):
            print(f"\n**Note:** {_cell(note, MAX_MESSAGE)}", file=out)
        if report.get("branch_data_ignored"):
            print("\n**Note:** Branch data is present; v1 measures executable-line coverage only.", file=out)
        if report["scope_changed"]:
            print(f"\n**{_cell(scope_hint(report))}**", file=out)
        elif min_cov_raw or max_drop_raw:
            print("\n**Note:** Matching file lists do not show that every CI shard or test ran.", file=out)
        gated = bool(strict or min_cov_raw or max_drop_raw)
        _print_verdict(out, report, failures, gated, strict=strict, mode=mode)
        if by_package and "packages" in report:
            _render_delta_table(out, report["packages"], "package", "Largest changes by package", include_excl=include_excl)
        _render_delta_table(out, report["files"], "file", "Largest changes by file", include_excl=include_excl)
    gate_exit = int(scope_failed or bool(failures))
    return (0 if mode == "advisory" else gate_exit), state


if __name__ == "__main__":
    raise SystemExit(main())
