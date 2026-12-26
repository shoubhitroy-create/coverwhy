"""Source-only experimental saved-runtime/deployment evidence preview.

This preview is intentionally separate from the released CoverWhy CLI.
"""
from __future__ import annotations

import contextlib
import importlib
import io
import json
from pathlib import Path
import sys
from typing import Any, Optional

_ROUTES = {
    "config": "coverwhy_config_contract",
    "data": "coverwhy_data_changes",
    "database": "coverwhy_database_changes",
    "http": "coverwhy_http_changes",
    "i18n": "coverwhy_i18n_changes",
    "package": "coverwhy_package_artifacts",
    "profile": "coverwhy_profile_changes",
    "telemetry": "coverwhy_telemetry_changes",
    "web": "coverwhy_web_quality",
}

_HELP = """CoverWhy experimental runtime/deployment diagnostics (source checkout only)

  python -m coverwhy_expansion_preview demo
  python -m coverwhy_expansion_preview <workflow> --help

Workflows:
  config     Explicit configuration contract, example and evolution review
  data       Saved CSV schema, keyed record and distribution changes
  database   Saved query-plan and schema inventory changes
  http       Saved HAR request, status, timing and transfer changes
  i18n       Saved locale completeness and placeholder contract changes
  package    Actual saved wheel/npm package content and inventory review
  profile    Saved folded CPU/sample/allocation profile changes
  telemetry  Saved typed metrics and OTLP trace observations
  web        Saved Lighthouse and axe-core quality evidence

Use explicitly saved local files; no website requests, database connections,
package installation, executable input, live scans or deployment gates.
This preview is not part of the installed CoverWhy release. Review outputs
before sharing; default names are minimized but metrics may be sensitive.
"""


def _saved(relative: str) -> str:
    return str(Path(__file__).resolve().parent / "examples" / relative)


def _fixture(workflow: str, *argv: str) -> dict[str, Any]:
    """Invoke a real analyzer CLI on only the bundled, selected fixtures."""
    module = importlib.import_module(_ROUTES[workflow])
    with contextlib.redirect_stdout(io.StringIO()) as output:
        code = module.main([*argv, "--json"])
    if code != 0:
        raise ValueError("Example diagnostic unavailable")
    result = json.loads(output.getvalue())
    if not isinstance(result, dict):
        raise ValueError("Example diagnostic unavailable")
    return result


def _demo_lines() -> list[str]:
    package = _fixture("package", "compare", _saved("package-artifacts/base.whl"),
                       _saved("package-artifacts/candidate.whl"))
    inventory = _fixture("package", "verify-inventory", _saved("package-artifacts/candidate.whl"),
                         _saved("package-artifacts/candidate.expected.json"))
    profile = _fixture("profile", _saved("profile-changes/base.folded"),
                       _saved("profile-changes/candidate.folded"), "--metric", "samples",
                       "--attest-comparable-scope", "--stack-share-increase-pp", "10")
    metrics = _fixture("telemetry", "metrics", _saved("telemetry/base.prom"),
                       _saved("telemetry/candidate.prom"), "--same-scope", "--same-counter-epoch",
                       "--elapsed-seconds", "10")
    counter = next(row for row in metrics["series"] if row["kind"] == "counter")
    traces = _fixture("telemetry", "traces", _saved("telemetry/base.otlp.json"),
                      _saved("telemetry/candidate.otlp.json"), "--same-scope")
    errors = sum(row["candidate"]["explicit_error_spans"] for row in traces["operations"])
    schema = _fixture("database", "schema", _saved("database-changes/schema-base.json"),
                      _saved("database-changes/schema-candidate.json"), "--same-scope")
    plan = _fixture("database", "plan", _saved("database-changes/plan-base.json"),
                    _saved("database-changes/plan-candidate.json"), "--same-scope")
    http = _fixture("http", _saved("http-changes/synthetic-before.har"),
                    _saved("http-changes/synthetic-after.har"), "--confirm-comparable",
                    "--first-party-origin", "https://example.test")
    axe = _fixture("web", "axe", _saved("web-quality/axe-native-before.json"),
                   _saved("web-quality/axe-native-after.json"), "--confirm-comparable")
    lighthouse = _fixture("web", "lighthouse", _saved("web-quality/lhr-synthetic-before.json"),
                          _saved("web-quality/lhr-synthetic-after.json"), "--confirm-comparable")
    ratio = counter["exact_increment_per_second"]
    lines = [
        "CoverWhy experimental diagnostics: compare saved evidence, not live systems",
        "",
        "1. Package (native-built synthetic wheel): "
        f"{package['base']['file_members']} -> {package['candidate']['file_members']} recorded files; "
        f"{package['counts']['content_changed']} common member payloads changed. "
        f"Candidate expected inventory matched {inventory['verified_files']}/{inventory['expected_files']} files.",
        "2. Profile (synthetic folded samples): "
        f"{profile['baseline']['total_recorded_weight']} -> {profile['candidate']['total_recorded_weight']} observations; "
        f"new exact stack share increased {profile['hot_stack_growth'][0]['share_delta_pp']} pp. "
        "Sample count alone is not a slowdown.",
        "3. Telemetry (synthetic metric/trace exports): "
        f"counter increment {counter['observed_increment']}; "
        f"attested interval rate {ratio['numerator']}/{ratio['denominator']} per second; "
        f"{errors} candidate explicit error span(s). Recorded observations only.",
        "4. Database (native SQLite PRAGMA rows from synthetic schema; synthetic PostgreSQL plan): "
        f"{schema['finding_counts']['breaking_candidate']} schema review candidates; "
        f"{plan['base']['root']['node_kind']} -> {plan['candidate']['root']['node_kind']} reported root node. "
        "No database execution or confirmed breaking behavior.",
        "5. HTTP (synthetic HAR): "
        f"request count delta {http['request_count_delta']}; net HTTP error count delta "
        f"{http['http_error_count_delta']}, but {http['matched_status_transitions']['http_error_appeared']} "
        f"newly observed matching-request error and {http['matched_status_transitions']['http_error_disappeared']} "
        "error disappearance. No requests sent.",
    ]
    lines.append(
        "6. Web (native axe DOM-only synthetic pages; synthetic Lighthouse lab report): "
        f"{axe['counts']['new_violation_at_matched_target']} newly observed violation nodes at matched targets; "
        f"reported lab LCP {lighthouse['metrics']['lcp']['base']} -> "
        f"{lighthouse['metrics']['lcp']['candidate']} ms. Not browser/layout or field performance evidence."
    )
    config = _fixture("config", "check", _saved("config-contract/contract-before.json"),
                      _saved("config-contract/template.env.example"))
    evolution = _fixture("config", "evolve", _saved("config-contract/contract-before.json"),
                         _saved("config-contract/contract-after.json"),
                         "--exceptions", _saved("config-contract/review-exceptions.json"))
    data = _fixture("data", _saved("data-changes/before.csv"), _saved("data-changes/after.csv"),
                    "--schema", _saved("data-changes/schema.json"), "--confirm-comparable-scope")
    lines.append(
        "7. Configuration (synthetic explicit contract and template): "
        f"{config['counts']['required_missing']} required key missing, "
        f"{config['counts']['default_differs']} declared default mismatches, "
        f"{config['counts']['alias_collision']} alias collision. "
        f"{evolution['matched_exceptions']} exact review annotation; no runtime config read."
    )
    lines.append(
        "8. Data (synthetic CSV written by native standard CSV writer): "
        f"{data['before']['rows']} -> {data['after']['rows']} recorded rows, "
        f"{data['after']['primary_key']['duplicate_key_groups']} duplicate key group, "
        f"{data['keyed_records']['changed_on_shared_columns']} matched unique records changed. "
        "No row-level values emitted."
    )
    i18n = _fixture("i18n", "changes", _saved("i18n/en-before.json"), _saved("i18n/en-after.json"),
                    "--source-label", "en", "--scope", "ui", "--before-target", "fr",
                    _saved("i18n/fr-before.json"), "--after-target", "fr",
                    _saved("i18n/fr-after.json"), "--plural-spec", _saved("i18n/plural-spec.json"))
    locale = i18n["locale_comparisons"][0]
    lines.append(
        "9. Localization (synthetic locale resources): "
        f"{locale['nonplural_completeness_changes']['new_source_scope_missing']} untranslated new source key, "
        f"{locale['new_placeholder_mismatches_after_previous_match']} new placeholder mismatch on a prior matching key, "
        f"{locale['plural_category_changes']['state_transitions'].get('missing_to_empty', 0)} expected plural category "
        "changed from missing to empty. Not a translation quality or runtime fallback claim."
    )
    lines.append("")
    lines.append("These are example observations, not real-user adoption, causal regressions or deployment approval.")
    return lines


def _write(text: str) -> int:
    # The proven output quarantine is shared with the local profile preview;
    # it preserves ordinary non-pipe output errors and avoids shutdown 120.
    from coverwhy_profile_changes import _broken_stdout_error, _discard_failed_stdout, _stdout_is_pipe
    pipe = _stdout_is_pipe()
    try:
        sys.stdout.write(text)
        sys.stdout.flush()
    except OSError as error:
        _discard_failed_stdout()
        if _broken_stdout_error(error, pipe):
            return 0
        print("Could not write preview output.", file=sys.stderr)
        return 2
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args == ["--help"] or args == ["-h"]:
        return _write(_HELP)
    command, rest = args[0], args[1:]
    if command == "demo" and not rest:
        try:
            lines = _demo_lines()
        except (ValueError, TypeError, KeyError, IndexError, StopIteration):
            print("Bundled example diagnostic unavailable. Check the preview checkout.", file=sys.stderr)
            return 2
        return _write("\n".join(lines) + "\n")
    if command not in _ROUTES:
        print("Unsupported preview workflow. Use --help.", file=sys.stderr)
        return 2
    module = importlib.import_module(_ROUTES[command])
    return int(module.main(rest))


if __name__ == "__main__":
    raise SystemExit(main())
