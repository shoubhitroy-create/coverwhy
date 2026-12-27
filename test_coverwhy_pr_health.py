"""Actual saved source-output fixtures and independent summary controls."""
from __future__ import annotations

import errno
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import coverwhy_pr_health as health

ROOT = Path(__file__).resolve().parent
EXAMPLES = ROOT / "examples" / "pr-health"
FAMILIES = health.FAMILIES
CANARY = "PRIVATE_PR_HEALTH_CANARY_79"
BASE, HEAD = "a" * 40, "b" * 40


def fixture(family):
    return health.parse_json((EXAMPLES / (family + ".json")).read_bytes())


def ci_support():
    statuses = {k: 0 for k in health._CI_STATUS}
    statuses["success"], statuses["failure"] = 2, 1
    return {"schema_version": 1, "kind": "coverwhy-ci-doctor-support", "advisory_only": True,
            "verdict": "metadata_failure_observed", "metadata_status_counts": statuses,
            "metadata_listed_jobs": 3, "metadata_failure_jobs": 1,
            "paired_failure_jobs_with_logs": 0, "failed_jobs_without_logs": 1,
            "log_units": 1, "partial_log_units": 1, "matched_marker_lines": 1,
            "top_markers": [], "limits": [], "comparison": None}


class AdapterTests(unittest.TestCase):
    def test_actual_source_report_fixtures(self):
        for family in FAMILIES:
            with self.subTest(family=family):
                obs = health.adapt(family, fixture(family))
                self.assertTrue(obs.metrics)
        self.assertIn("measured_coverage_scope_or_total_changed", health.adapt("coverage", fixture("coverage")).review)
        self.assertIn("matched_test_regression", health.adapt("tests", fixture("tests")).review)
        self.assertIn("new_recorded_lint_findings", health.adapt("quality", fixture("quality")).review)
        self.assertIn("recorded_dependency_metadata_changed", health.adapt("dependencies", fixture("dependencies")).review)
        self.assertIn("candidate_high_or_critical_reported_vulnerabilities", health.adapt("security", fixture("security")).review)
        self.assertIn("reported_timing_regression_candidates", health.adapt("benchmark", fixture("benchmark")).review)
        self.assertIn("documented_api_breaking_candidates", health.adapt("api", fixture("api")).review)
        self.assertIn("destructive_actions_recorded_in_candidate_plan", health.adapt("terraform", fixture("terraform")).review)
        self.assertIn("distribution_bytes_or_inventory_changed", health.adapt("package", fixture("package")).changes)
        self.assertIn("http_error_observations_increased_or_changed", health.adapt("http", fixture("http")).review)
        self.assertIn("new_reported_lighthouse_accessibility_failures", health.adapt("web-quality", fixture("web-quality")).review)

    def test_unidentified_processor_keeps_benchmark_comparability_inconclusive(self):
        from decimal import Decimal
        import coverwhy_benchmarks as bench
        def saved(mhz, caches):
            row = {"name": "BM_A", "run_name": "BM_A", "run_type": "iteration", "time_unit": "ns", "real_time": mhz, "cpu_time": mhz,
                   "iterations": 100, "repetitions": 1, "repetition_index": 0, "threads": 1}
            return bench.parse_snapshot({"benchmarks": [row], "context": {"num_cpus": 8, "caches": caches, "mhz_per_cpu": mhz}},
                                        "google-benchmark")
        for caches, unknown in (([], True), ([{"type": "Data", "level": 1, "size": 32768, "num_sharing": 1}], False)):
            with self.subTest(caches=bool(caches)):
                obs = health.adapt("benchmark", json.loads(json.dumps(
                    bench.compare(saved(2200, caches), saved(4400, caches), Decimal(10)))))
                self.assertIn("reported_timing_regression_candidates", obs.review)
                self.assertEqual("benchmark_scope_or_comparability_inconclusive" in obs.unknown, unknown)

    def test_reproduce_real_source_cli_outputs(self):
        for family, module, args in (
            ("coverage", "coverwhy", ["examples/base.out", "examples/head.out", "--explain"]),
            ("tests", "testhealth", ["examples/diagnosis-demos/05-tests-changed-too/reports/failing-base.junit.xml",
                                    "examples/diagnosis-demos/05-tests-changed-too/reports/failing-head.junit.xml",
                                    "--comparable", "--base-revision", BASE, "--head-revision", HEAD]),
            ("benchmark", "coverwhy_benchmarks", ["examples/benchmarks/pytest-before.json", "examples/benchmarks/pytest-after.json",
                                                  "--format", "pytest-benchmark", "--threshold", "5"]),
            ("security", "coverwhy_security_changes", ["examples/security-changes/trivy-before.json",
                                                       "examples/security-changes/trivy-after.json", "--format", "trivy"]),
            ("web-quality", "coverwhy_web_quality", ["axe", "examples/web-quality/axe-native-before.json",
                                                     "examples/web-quality/axe-native-after.json", "--confirm-comparable"]),
        ):
            with self.subTest(family=family):
                p = subprocess.run([sys.executable, "-B", "-m", module, *args, "--json"], cwd=ROOT,
                                   capture_output=True, timeout=30)
                self.assertEqual(p.returncode, 0, p.stderr)
                obs = health.adapt(family, health.parse_json(p.stdout))
                self.assertTrue(obs.review)

    def test_coverage_equal_totals_hide_offsetting_file_loss(self):
        report = {"before": [10, 20], "after": [10, 20], "delta_pp": 0, "scope_changed": False,
                  "files": [{"file": CANARY, "scope": "both", "before": [7, 10], "after": [6, 10]},
                            {"file": CANARY + "2", "scope": "both", "before": [3, 10], "after": [4, 10]}]}
        obs = health.adapt("coverage", report)
        self.assertIn("matched_files_with_covered_unit_loss", obs.review)
        self.assertEqual(obs.metrics[-1]["value"], 1)
        # Contradictory totals must not be rendered as selected no-change.
        report["files"].pop()
        with self.assertRaises(health.HealthInputError):
            health.adapt("coverage", report)

    def test_legacy_unversioned_adapters_reject_explicit_schema_markers(self):
        for family in ("coverage", "benchmark", "http"):
            for field, value in (("schema_version", 2), ("schema_version", 1),
                                 ("schema_version", None), ("schema", "future-comparison-v2")):
                obj = fixture(family)
                self.assertTrue(health.adapt(family, obj).metrics)
                obj[field] = value
                with self.subTest(family=family, field=field, value=value), self.assertRaises(health.HealthInputError):
                    health.adapt(family, obj)

    def test_native_coverage_shape_and_impossible_per_side_totals(self):
        # Controlled coverage.py 7.18.0 experiment: exercise both arms then
        # only one arm of a four-executable-line function. This is the actual
        # ordinary CoverWhy comparison shape, not a raw coverage.py input.
        report = {
            "before": [4, 4], "after": [3, 4], "delta_pp": -25.0, "scope_changed": False,
            "format": "coverage-py", "unit": "executable lines",
            "excluded_before": 0, "excluded_after": 0, "files": [
                {"file": CANARY + ".py", "scope": "both", "before": [4, 4], "after": [3, 4],
                 "impact_pp": -25.0, "excluded_before": 0, "excluded_after": 0}
            ]
        }
        # Use the real parser's Decimal handling for numeric report fields.
        def parse(obj):
            return health.parse_json(json.dumps(obj).encode())
        real = health.adapt("coverage", parse(report))
        self.assertEqual(real.metrics[0]["value"], "4 -> 3")
        self.assertIn("matched_files_with_covered_unit_loss", real.review)
        # Both mutations retain the original per-file net deltas; the old
        # delta-only check therefore accepted impossible global totals.
        for before, after in (([4, 100], [3, 100]), ([100, 100], [99, 100])):
            changed = parse(report)
            changed["files"][0].update(before=before, after=after)
            with self.subTest(before=before, after=after), self.assertRaises(health.HealthInputError):
                health.adapt("coverage", changed)
        # Individually plausible rows can also exceed global totals together.
        changed = parse(report)
        changed["files"].append({"file": "extra.py", "scope": "both", "before": [1, 1], "after": [1, 1]})
        with self.assertRaises(health.HealthInputError):
            health.adapt("coverage", changed)
        with tempfile.TemporaryDirectory() as directory:
            valid = Path(directory) / "valid.json"
            invalid = Path(directory) / "invalid.json"
            valid.write_text(json.dumps(report), encoding="utf-8")
            changed = json.loads(json.dumps(report))
            changed["files"][0].update(before=[100, 100], after=[99, 100])
            invalid.write_text(json.dumps(changed), encoding="utf-8")
            proc = subprocess.run([sys.executable, "-B", "-m", "coverwhy_pr_health",
                                   "--report", "coverage", str(valid), "--report", "coverage", str(invalid),
                                   "--expect", "coverage", "--expect", "coverage", "--same-pr-scope", "--json"],
                                  cwd=ROOT, capture_output=True, timeout=30)
            self.assertEqual(proc.returncode, 2, proc.stderr)
            summary = json.loads(proc.stdout)
            self.assertEqual(summary["counts"]["review_observed"], 1)
            self.assertEqual(summary["counts"]["invalid"], 1)
            self.assertNotIn(CANARY.encode(), proc.stdout + proc.stderr)

    def test_wrong_schema_discriminators(self):
        for family in FAMILIES:
            other = "tests" if family == "coverage" else "coverage"
            with self.subTest(family=family), self.assertRaises(health.HealthInputError):
                health.adapt(family, fixture(other))
        with self.assertRaises(health.HealthInputError):
            health.adapt("api", {"schema_version": True, "advisory_only": True})
        with self.assertRaises(health.HealthInputError):
            health.adapt("coverage", {"mode": "directory", "profiles": {}})

    def test_inconsistent_counts_rejected_per_family(self):
        cases = [
            ("coverage", lambda r: r.update(delta_pp=0)),
            ("tests", lambda r: r["candidate"]["outcomes"].update(passed=9999)),
            ("quality", lambda r: r["counts"].update(only_in_candidate=0)),
            ("dependencies", lambda r: r["counts"].update(added=1234)),
            ("security", lambda r: r["status_counts"].update(new=999)),
            ("benchmark", lambda r: r.update(observed_pairs=0)),
            ("api", lambda r: r["finding_counts"].update(breaking_candidate=0)),
            ("terraform", lambda r: r["candidate"].update(managed_destructive_records=999999)),
            ("package", lambda r: r.update(archive_bytes_equal=True)),
            ("http", lambda r: r.update(http_error_count_delta=99)),
            ("web-quality", lambda r: r["metrics"]["lcp"].update(delta="-1")),
        ]
        for family, alter in cases:
            with self.subTest(family=family):
                obj = fixture(family)
                alter(obj)
                with self.assertRaises(health.HealthInputError):
                    health.adapt(family, obj)

    def test_ci_metadata_is_observation_not_pass(self):
        report = ci_support()
        obs = health.adapt("ci-doctor", report)
        self.assertIn("recorded_ci_failure_or_timeout", obs.review)
        self.assertIn("partial_ci_log_evidence", obs.unknown)
        report["failed_jobs_without_logs"] = 0
        with self.assertRaises(health.HealthInputError):
            health.adapt("ci-doctor", report)
        report = ci_support()
        report["verdict"] = "metadata_all_listed_success"
        with self.assertRaises(health.HealthInputError):
            health.adapt("ci-doctor", report)


class SummaryTests(unittest.TestCase):
    def test_combined_fixture_review_and_unknown_parallel(self):
        reports = [(f, str(EXAMPLES / (f + ".json"))) for f in FAMILIES]
        result = health.summarize(reports, [*FAMILIES, "tests"])
        self.assertEqual(result["schema"], health.SCHEMA)
        self.assertEqual(result["overall_status"], "review_observations_present")
        self.assertEqual(result["counts"]["missing"], 1)
        self.assertEqual(sum(result["counts"].values()), 13)
        self.assertEqual(result["counts"]["invalid"], 0)
        self.assertTrue(result["advisory_only"])
        self.assertTrue(any(r["review_reasons"] and r["uncertainty_reasons"] for r in result["rows"]))
        self.assertEqual(result["rows"][0]["status"], "review_observed")
        text = health.render_markdown(result)
        self.assertIn("no merge approval or quality score", text)
        self.assertIn("ci-doctor", text)
        self.assertIn("Rows with evidence limits", text)
        self.assertEqual(result, json.loads((EXAMPLES / "summary.json").read_text()))
        vocab = json.loads((ROOT / "docs" / "pr-health-vocabulary.json").read_text())
        self.assertEqual(set(result), set(vocab["top_keys"]))
        self.assertEqual(vocab["metrics"], health.METRIC_LABELS)
        for row in result["rows"]:
            self.assertEqual(set(row), set(vocab["row_keys"]))
            for key in ("review_reasons", "change_reasons", "uncertainty_reasons"):
                self.assertLessEqual(set(row[key]), set(vocab["reason_codes"]))

    def test_no_selected_change_is_only_observation(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "report"
            p.write_text(json.dumps({"before": [7, 12], "after": [7, 12], "delta_pp": 0,
                                     "scope_changed": False, "files": []}))
            result = health.summarize([("coverage", str(p))], ["coverage"], same_scope=True)
            self.assertEqual(result["overall_status"], "observations_only")
            self.assertEqual(result["rows"][0]["status"], "no_selected_change_observed")
            result = health.summarize([("coverage", str(p))], [], same_scope=True)
            self.assertEqual(result["overall_status"], "evidence_incomplete")
            self.assertIn("expected_evidence_list_not_declared", result["rows"][0]["uncertainty_reasons"])

    def test_exact_revisions_match_mismatch_and_unavailable(self):
        supplied = [("tests", str(EXAMPLES / "tests.json")), ("coverage", str(EXAMPLES / "coverage.json"))]
        report = health.summarize(supplied, ["tests", "coverage"], same_scope=True, revisions=(BASE, HEAD))
        by_family = {r["family"]: r for r in report["rows"]}
        self.assertEqual(by_family["tests"]["provenance"], "recorded_match")
        self.assertEqual(by_family["coverage"]["provenance"], "unavailable")
        report = health.summarize(supplied, ["tests", "coverage"], same_scope=True, revisions=(HEAD, BASE))
        by_family = {r["family"]: r for r in report["rows"]}
        self.assertEqual(by_family["tests"]["provenance"], "recorded_mismatch")
        self.assertIn("recorded_revision_labels_conflict", by_family["tests"]["uncertainty_reasons"])
        self.assertNotIn(BASE, json.dumps(report))
        self.assertNotIn(HEAD, json.dumps(report))

    def test_distinct_conflicting_report_label_pairs(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "new.json"
            report = json.loads((EXAMPLES / "tests.json").read_text())
            report["caller_labels"]["candidate_revision"] = "c" * 40
            p.write_text(json.dumps(report))
            summary = health.summarize([("tests", str(EXAMPLES / "tests.json")), ("tests", str(p))],
                                       ["tests", "tests"], same_scope=True)
            self.assertEqual([r["provenance"] for r in summary["rows"]], ["recorded_mismatch"] * 2)
            self.assertEqual(summary["counts"]["review_observed"], 2)

    def test_missing_multiplicity_and_duplicate_file(self):
        p = str(EXAMPLES / "coverage.json")
        result = health.summarize([("coverage", p)], ["coverage", "coverage"], same_scope=True)
        self.assertEqual(result["counts"]["missing"], 1)
        result = health.summarize([("coverage", p), ("tests", p)], ["coverage", "tests"], same_scope=True)
        self.assertEqual(result["counts"]["invalid"], 1)
        self.assertIn("duplicate_report_file", json.dumps(result))
        with self.assertRaises(health.HealthInputError):
            health.summarize([], [])
        with self.assertRaises(health.HealthInputError):
            health.summarize([], ["coverage"] * (health.MAX_REPORTS + 1))

    def test_partial_still_shows_review_observations(self):
        report = health.summarize([("api", str(EXAMPLES / "api.json"))], ["api"], same_scope=True)
        row = report["rows"][0]
        self.assertEqual(row["status"], "review_observed")
        self.assertIn("api_contract_partial_or_unknown", row["uncertainty_reasons"])

    def test_private_strings_and_unsafe_command_markers_never_leak(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / (CANARY + ".json")
            data = json.loads((EXAMPLES / "coverage.json").read_text())
            data["files"][0]["file"] = CANARY + "\n##[error]<img src=x>"
            data["diagnosis"]["headline"] = CANARY + "::error::"
            data["notes"] = [CANARY]
            p.write_text(json.dumps(data))
            report = health.summarize([("coverage", str(p))], ["coverage"], same_scope=True)
            for text in (json.dumps(report), health.render_markdown(report)):
                self.assertNotIn(CANARY, text)
                self.assertNotIn("##[", text)
                self.assertNotIn("<img", text)
                self.assertNotIn("::error::", text)
            p.write_text('{"private":"' + CANARY + '", "private": 1}')
            report = health.summarize([("coverage", str(p))], ["coverage"])
            self.assertEqual(report["counts"]["invalid"], 1)
            self.assertNotIn(CANARY, json.dumps(report))

    def test_bad_json_depth_numbers_and_nonlocal_paths(self):
        for raw in (b'{"a":1,"a":2}', b'{"a":NaN}', b'{"a":1e99999}', b'{"a":'+b'9'*45+b'}',
                    b'{"a":'+b'['*70+b'1'+b']'*70+b'}'):
            with self.subTest(raw=raw), self.assertRaises(health.HealthInputError):
                health.parse_json(raw)
        report = health.summarize([("coverage", "https://private.invalid/" + CANARY)], ["coverage"])
        self.assertEqual(report["counts"]["invalid"], 1)
        self.assertNotIn(CANARY, json.dumps(report))
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "selected.json"
            try:
                p.symlink_to(EXAMPLES / "coverage.json")
            except OSError:
                return
            report = health.summarize([("coverage", str(p))], ["coverage"])
            self.assertEqual(report["counts"]["invalid"], 1)

    def test_markdown_bounded_detail_and_full_json_rows(self):
        report = health.summarize([], ["coverage"] * 32)
        markdown = health.render_markdown(report)
        self.assertEqual(len(report["rows"]), 32)
        self.assertEqual(report["counts"]["missing"], 32)
        self.assertIn("20 more evidence rows", markdown)

    def test_cli_missing_is_advisory_invalid_is_explicit_error(self):
        args = [sys.executable, "-B", "-m", "coverwhy_pr_health", "--expect", "coverage", "--json"]
        p = subprocess.run(args, cwd=ROOT, capture_output=True, timeout=10)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["counts"]["missing"], 1)
        p = subprocess.run(args + ["--report", "coverage", CANARY], cwd=ROOT, capture_output=True, timeout=10)
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertEqual(json.loads(p.stdout)["counts"]["invalid"], 1)
        self.assertNotIn(CANARY.encode(), p.stdout + p.stderr)
        p = subprocess.run(args + ["--baseline-revision", CANARY], cwd=ROOT, capture_output=True, timeout=10)
        self.assertEqual(p.returncode, 2)
        self.assertNotIn(CANARY.encode(), p.stderr)

    def test_real_closed_pipe_and_nonpipe_write_errors(self):
        p = subprocess.Popen([sys.executable, "-B", "-m", "coverwhy_pr_health", "--expect", "coverage", "--json"],
                             cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        assert p.stdout is not None
        p.stdout.close()
        p.stdout = None
        _, err = p.communicate(timeout=10)
        self.assertEqual(p.returncode, 0, err)
        self.assertEqual(err, b"")
        for code in (errno.EIO, errno.ENOSPC, errno.EINVAL):
            bad = Mock(spec=io.TextIOBase)
            bad.fileno.return_value = 1
            bad.isatty.return_value = False
            bad.encoding = "utf-8"
            bad.write.side_effect = OSError(code, CANARY)
            with patch.object(health.sys, "stdout", bad), patch.object(health.sys, "stderr", io.StringIO()) as errors, \
                    patch.object(health, "_stdout_is_pipe", return_value=False), patch.object(health, "_discard_stdout") as discard:
                self.assertEqual(health.main(["--expect", "coverage"]), 2)
                self.assertNotIn(CANARY, errors.getvalue())
                discard.assert_called_once()


class CiMarkerTests(unittest.TestCase):
    @staticmethod
    def observe(**changes):
        report = ci_support()
        report["metadata_status_counts"].update(success=3, failure=0)
        report.update(verdict="metadata_all_listed_success", metadata_failure_jobs=0,
                      failed_jobs_without_logs=0, partial_log_units=0, matched_marker_lines=0)
        report.update(changes)
        return health.adapt("ci-doctor", report)

    def test_markers_in_successful_jobs_are_uncertain_not_failures(self):
        seen = self.observe(matched_marker_lines=1)
        self.assertEqual(seen.unknown, ["ci_job_evidence_incomplete_or_noncomplete"])
        self.assertEqual((seen.review, seen.changes), ([], []))

    def test_clean_report_stays_clean_and_bad_count_is_invalid(self):
        self.assertEqual(self.observe().unknown, [])
        for bad in (-1, True, "1"):
            with self.subTest(bad=bad), self.assertRaises(health.HealthInputError):
                self.observe(matched_marker_lines=bad)


class ExpectedPairTests(unittest.TestCase):
    def test_stale_report_does_not_taint_matching_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            stale = Path(tmp) / "stale.json"
            report = json.loads((EXAMPLES / "tests.json").read_text())
            report["caller_labels"]["candidate_revision"] = "c" * 40
            stale.write_text(json.dumps(report))
            supplied = [("tests", str(EXAMPLES / "tests.json")), ("tests", str(stale))]
            def provenance(revisions):
                rows = health.summarize(supplied, ["tests", "tests"], same_scope=True, revisions=revisions)["rows"]
                return {row["slot"]: row["provenance"] for row in rows}
            self.assertEqual(provenance((BASE, HEAD)), {1: "recorded_match", 2: "recorded_mismatch"})
            self.assertEqual(provenance(None), {1: "recorded_mismatch", 2: "recorded_mismatch"})


if __name__ == "__main__":
    unittest.main()
