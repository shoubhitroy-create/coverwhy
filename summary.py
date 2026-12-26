"""Write only bounded, escaped data to the GitHub Actions job summary."""
import html
import os
import sys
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


def _parse_bool(name, default="false"):
    raw = os.environ.get(name, default).strip().lower()
    if raw == "":
        raw = default
    if raw not in ("true", "false"):
        raise ValueError(f"{name} must be true or false")
    return raw == "true"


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


def _cell(value, limit=MAX_PATH):
    truncated = _shorten(str(value), limit).replace("\r", " ").replace("\n", " ")
    escaped = html.escape(truncated, quote=True)
    # Entities keep report-supplied text from becoming Markdown links, images or emphasis.
    for char in "\\|[]`*_~":
        escaped = escaped.replace(char, f"&#{ord(char)};")
    # GitHub links bare addresses on its own.
    return escaped.replace("://", "&#58;//").replace("www.", "www&#46;")


def _print_verdict(out, report, failures, gated, strict=False):
    """Every reason and safety warning the CLI prints, in the summary and the failures in the job log."""
    if failures:
        print("\n**Threshold check failed:**", file=out)
        for msg in failures:
            print(f"- {_cell(msg, MAX_MESSAGE)}", file=out)
            print(f"Threshold failed: {_printable(msg)}", file=sys.stderr)
    strict_failed = strict and report["scope_changed"]
    if strict_failed:
        reason = "strict-scope: the file lists differ"
        print(f"\n**Failed:** {reason}.", file=out)
        print(f"Failed: {reason}", file=sys.stderr)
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


def _write_outputs(pairs):
    output_path = os.environ["GITHUB_OUTPUT"]
    with open(output_path, "a", encoding="utf-8") as out:
        for key, value in pairs:
            clean = str(value).replace("\r", " ").replace("\n", " ")
            print(f"{key}={clean}", file=out)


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


def _run_all():
    """Coverage first and unchanged; test results are added below it and never change its exit code."""
    base_tests, head_tests = (os.environ.get(name, "").strip() for name in ("COVER_TESTS_BASE", "COVER_TESTS_HEAD"))
    if not base_tests and not head_tests:
        return _run()
    if not head_tests:
        return _fail("tests-base needs tests-head")
    for name, value in (("tests-base", base_tests), ("tests-head", head_tests)):
        if value and not Path(value).exists():
            return _fail(f"{name}: {value} does not exist")
    only_tests = not os.environ.get("COVER_HEAD", "").strip()
    if only_tests:
        given = [name for name, key in (("base", "COVER_BASE"), ("min-coverage", "COVER_MIN_COVERAGE"), ("max-drop-pp", "COVER_MAX_DROP_PP"))
                 if os.environ.get(key, "").strip()]
        if os.environ.get("COVER_STRICT", "").strip().lower() not in ("", "false"):
            given.append("strict-scope")
        if given:
            # A coverage check without its report must not end as a success.
            return _fail(f"head input is required for {', '.join(given)}")
    code = 0 if only_tests else _run()
    if code == 2:
        return code
    return max(code, 2 if not _tests(base_tests, head_tests) and only_tests else 0)


def _tests(base, head):
    """Append the test results to the job summary; return whether they could be read."""
    import coverwhy_tests_cli
    import coverwhy_triage as triage
    from testhealth import ReportError

    try:
        run = triage.read_run(head)
        result = triage.compare_runs(triage.read_run(base), run) if base else triage.diagnose_run(run)
    except ReportError as exc:
        print(f"Test results were not read: {_printable(exc)}", file=sys.stderr)
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as out:
            print(f"\n## Test results\n\n**Warning:** test results were not read: {_cell(exc, MAX_MESSAGE)}", file=out)
        return False
    counts = result["after"] if base else result["counts"]
    _write_outputs([("tests_failing", counts["failed"] + counts["errors"]),
                    ("tests_missing", result["counts"]["missing"] + result["ambiguous_missing"] if base else "")])
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as out:
        print("\n## Test results\n\n" + coverwhy_tests_cli.render(result, markdown=True), file=out)
        print("\nThis section explains the test report. It does not pass or fail the job.", file=out)
    return True


def _run():
    try:
        strict = _parse_bool("COVER_STRICT")
        normalize = _parse_bool("COVER_NORMALIZE")
        by_package = _parse_bool("COVER_BY_PACKAGE")
    except ValueError as exc:
        return _fail(str(exc))
    excludes = _parse_excludes(os.environ.get("COVER_EXCLUDE", ""))
    base_raw = os.environ.get("COVER_BASE", "").strip()
    head_raw = os.environ.get("COVER_HEAD", "").strip()
    fmt = os.environ.get("COVER_FORMAT", "auto").strip().lower() or "auto"
    min_cov_raw = os.environ.get("COVER_MIN_COVERAGE", "").strip() or None
    max_drop_raw = os.environ.get("COVER_MAX_DROP_PP", "").strip() or None

    if fmt not in FORMAT_CHOICES:
        return _fail(f"COVER_FORMAT must be one of {', '.join(FORMAT_CHOICES)}")
    if not head_raw:
        return _fail("head input is required")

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
            _write_outputs([
                ("delta", ""),
                ("changed", "false"),
                ("before_pct", ""),
                ("after_pct", after_pct),
                ("threshold_failed", str(bool(failures)).lower()),
            ])
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as out:
                cov, tot = report["total"]
                print(f"## CoverWhy · {after_pct}% coverage\n", file=out)
                print(f"- Total {cov}/{tot} {_cell(unit)} ({after_pct}%)", file=out)
                if include_excl and report["excluded_total"]:
                    print(f"- Excluded lines: {report['excluded_total']}", file=out)
                if report.get("branch_data_ignored"):
                    print("\n**Note:** Branch data is present; v1 measures executable-line coverage only.", file=out)
                for note in report.get("notes", []):
                    print(f"\n**Note:** {_cell(note, MAX_MESSAGE)}", file=out)
                _print_verdict(out, report, failures, bool(min_cov_raw))
                if by_package:
                    _render_single_table(out, report["packages"], "package", "Coverage by package", unit, include_excl=include_excl)
                _render_single_table(out, report["files"], "file", "Coverage by file", unit, include_excl=include_excl)
            return int(bool(failures))

        report = compare(
            read_profile(Path(base_raw), fmt=fmt),
            read_profile(Path(head_raw), fmt=fmt),
            normalize_separators=normalize,
            exclude=excludes,
            by_package=by_package,
        )
        failures = evaluate_thresholds(report, min_coverage=min_cov_raw, max_drop_pp=max_drop_raw)
    except (ValueError, OSError) as exc:
        return _fail(f"Cannot compare coverage: {exc}")

    delta = report["delta_pp"]
    changed = str(report["scope_changed"]).lower()
    before_pct = _pct_str(report["before"])
    after_pct = _pct_str(report["after"])
    unit = report.get("unit", "statements")
    include_excl = "excluded_before" in report or "excluded_after" in report
    threshold_failed = str(bool(failures)).lower()
    _write_outputs([
        ("delta", delta),
        ("changed", changed),
        ("before_pct", before_pct),
        ("after_pct", after_pct),
        ("threshold_failed", threshold_failed),
    ])
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as out:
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
        _print_verdict(out, report, failures, gated, strict=strict)
        if by_package and "packages" in report:
            _render_delta_table(out, report["packages"], "package", "Largest changes by package", include_excl=include_excl)
        _render_delta_table(out, report["files"], "file", "Largest changes by file", include_excl=include_excl)
    return int((strict and report["scope_changed"]) or bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
