"""Explicit receipt, real saved PR-health projection, and chronology controls."""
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

import coverwhy_evidence_timeline as et
import coverwhy_pr_health as health

ROOT = Path(__file__).resolve().parent
EXAMPLES = ROOT / "examples" / "evidence-timeline"
CANARY = "PRIVATE_TIMELINE_7239"


def fixture():
    return json.loads((EXAMPLES / "receipts.json").read_text())


def compare(obj):
    return et.timeline(et.parse_receipt(json.dumps(obj).encode()))


def basic(a="1", b="2", *, unit="count", scope0="test", scope1="test"):
    spec = {"id": "x", "kind": "number", "unit": unit, "required": True, "source": {"kind": "explicit"}}
    runs = []
    for i, value, scope in ((1, a, scope0), (2, b, scope1)):
        runs.append({"id": f"r{i}", "revision": str(i)*40, "observed_at": f"2026-01-01T00:0{i}:00Z",
                     "scope": scope, "complete": True, "known_good": i == 1,
                     "observations": [{"series": "x", "status": "observed", "identity_attested": True,
                                       "comparable": True, "value": value}]})
    return {"schema": et.INPUT, "series": [spec], "runs": runs}


class TimelineTests(unittest.TestCase):
    def test_fixture_real_pr_projections_and_exact_expected(self):
        report = compare(fixture())
        self.assertEqual(report, json.loads((EXAMPLES / "expected.json").read_text()))
        self.assertEqual(report["status"], "observed_with_limits")
        self.assertEqual(report["baseline_candidate"]["selected_prior_run"], 1)
        self.assertFalse(report["baseline_candidate"]["known_good_independently_verified"])
        for series in report["series"]:
            onset = series["first_observed_departure_window"]
            self.assertEqual((onset["from_run"], onset["to_run"], onset["intervening_uncompared_runs"]), (1, 3, 1))
            self.assertEqual(series["observed_departures_from_reference"], 2)
            self.assertEqual(series["observed_returns_to_reference"], 1)
            self.assertEqual(series["additional_observed_departures"], 1)
            self.assertFalse(series["continuity_independently_verified"])
        self.assertEqual(report["series"][2]["observations"][-1]["value"], "1")
        self.assertEqual(report["series"][3]["observations"][-1]["value"], "review_observed")
        self.assertEqual(report["top_observed_change_windows"][0]["changed_series_count"], 4)
        self.assertIn("not proof of a fix", et.render(report))

    def test_no_auto_known_good_selection(self):
        data = fixture()
        for row in data["runs"]:
            row["known_good"] = False
        report = compare(data)
        self.assertIsNone(report["baseline_candidate"]["selected_prior_run"])
        self.assertEqual(report["baseline_candidate"]["status"], "no_eligible_caller_marked_reference")
        self.assertEqual(report["series"][0]["reference_basis"], "first_comparable_observation_not_known_good")
        self.assertEqual(report["series"][0]["observed_departures_from_reference"], 2)

    def test_latest_missing_is_not_return_to_reference(self):
        data = fixture()
        data["runs"][-1]["observations"] = []
        report = compare(data)
        self.assertEqual(report["baseline_candidate"]["status"], "latest_required_evidence_incomparable")
        self.assertIsNone(report["baseline_candidate"]["selected_prior_run"])
        self.assertEqual(report["series"][0]["latest_reference_observation"], "latest_observation_unavailable")
        self.assertEqual(report["series"][0]["observed_returns_to_reference"], 1)
        self.assertIsNone(report["series"][0]["observations"][-1]["value"])

    def test_scope_drift_never_pairs_across_scopes(self):
        data = basic(scope1="other")
        report = compare(data)
        self.assertEqual(report["scope_count"], 2)
        self.assertEqual(report["status"], "observed_with_limits")
        self.assertEqual(report["series"][0]["comparable_windows"], [])
        self.assertIsNone(report["baseline_candidate"]["selected_prior_run"])
        # A return to the original declared scope can be compared with an
        # earlier observed point, but the intervening other scope stays a gap.
        data = fixture()
        data["runs"][1]["scope"] = "other"
        report = compare(data)
        self.assertEqual(report["series"][0]["first_observed_departure_window"]["intervening_uncompared_runs"], 1)
        self.assertEqual(report["scope_count"], 2)

    def test_false_attestation_or_incomplete_run_not_comparable(self):
        for key in ("identity_attested", "comparable"):
            with self.subTest(key=key):
                data = basic()
                data["runs"][1]["observations"][0][key] = False
                report = compare(data)
                sample = report["series"][0]["observations"][1]
                self.assertEqual(sample["value"], "2")
                self.assertEqual(sample["status"], "incomparable")
                self.assertFalse(report["series"][0]["comparable_windows"])
                self.assertIsNone(report["baseline_candidate"]["selected_prior_run"])
        data = basic()
        data["runs"][0]["complete"] = False
        report = compare(data)
        self.assertEqual(report["baseline_candidate"]["compatible_marked_reference_runs"], 0)
        self.assertEqual(report["series"][0]["observations"][0]["reasons"], ["run_declared_incomplete"])

    def test_unknown_not_collected_or_omitted_never_zero(self):
        data = basic("0", "0")
        for state in ("unknown", "not_collected"):
            with self.subTest(state=state):
                data["runs"][1]["observations"] = [{"series": "x", "status": state,
                                                     "identity_attested": False, "comparable": False}]
                row = compare(data)["series"][0]
                self.assertEqual(row["observations"][1]["status"], state)
                self.assertIsNone(row["observations"][1]["value"])
                self.assertFalse(row["comparable_windows"])
        data["runs"][1]["observations"] = []
        self.assertEqual(compare(data)["series"][0]["observations"][1]["status"], "not_supplied")

    def test_conflicting_unknown_assertion_rejected(self):
        data = basic()
        data["runs"][0]["observations"][0]["status"] = "unknown"
        with self.assertRaises(et.TimelineError):
            compare(data)

    def test_exact_decimal_fraction_and_large_value(self):
        data = basic("999999999999999.000000000001", "999999999999999.000000000002", unit="ms")
        result = compare(data)["series"][0]
        self.assertEqual(result["comparable_windows"][0]["delta"], "0.000000000001")
        self.assertEqual(result["largest_numeric_change_window"]["after"], "999999999999999.000000000002")
        data = basic("999999999999999", "0")
        self.assertEqual(compare(data)["series"][0]["comparable_windows"][0]["delta"], "-999999999999999")
        for val, unit in (("NaN", "count"), ("1e6", "count"), ("1.2", "count"), ("-1", "bytes"),
                          ("100.01", "percent"), ("1000000000000001", "count"), ("0.0000000000001", "ms")):
            with self.subTest(val=val, unit=unit), self.assertRaises(et.TimelineError):
                compare(basic("0", val, unit=unit))

    def test_bad_time_order_duplicates_and_full_revision(self):
        for mutate in (
            lambda d: d["runs"][1].update(id=d["runs"][0]["id"]),
            lambda d: d["runs"][1].update(observed_at=d["runs"][0]["observed_at"]),
            lambda d: d["runs"][1].update(observed_at="2025-12-31T23:59:59Z"),
            lambda d: d["runs"][1].update(observed_at="2026-01-01T00:02:00+00:00"),
            lambda d: d["runs"][1].update(observed_at="2026-02-30T00:02:00Z"),
            lambda d: d["runs"][1].update(revision="main"),
            lambda d: d["series"].append(d["series"][0]),
            lambda d: d["runs"][1]["observations"].append(d["runs"][1]["observations"][0]),
        ):
            data = basic()
            mutate(data)
            with self.assertRaises(et.TimelineError):
                compare(data)
        data = basic()
        data["runs"][1]["revision"] = data["runs"][0]["revision"]
        self.assertTrue(compare(data)["runs"][1]["same_revision_as_previous"])

    def test_latest_marked_good_with_missing_required_does_not_override_prior(self):
        data = fixture()
        data["runs"][3]["known_good"] = True
        data["runs"][3]["observations"] = [r for r in data["runs"][3]["observations"] if r["series"] != "test-failures"]
        report = compare(data)
        self.assertEqual(report["baseline_candidate"]["selected_prior_run"], 1)
        self.assertEqual(report["baseline_candidate"]["prior_marked_reference_runs"], 2)
        self.assertEqual(report["baseline_candidate"]["compatible_marked_reference_runs"], 1)

    def test_pr_health_uncertainty_beats_caller_attestation(self):
        data = fixture()
        combined = json.loads((ROOT / "examples/pr-health/summary.json").read_text())
        target = next(row["slot"] for row in combined["rows"] if row["family"] == "tests" and row["status"] != "missing")
        data["runs"][-1]["pr_health"] = combined
        for obs in data["runs"][-1]["observations"]:
            if "health_slot" in obs:
                obs["health_slot"] = target
        report = compare(data)
        sample = report["series"][2]["observations"][-1]
        self.assertEqual(sample["status"], "incomparable")
        self.assertIn("pr_health_scope_or_selected_row_uncertain", sample["reasons"])
        self.assertEqual(report["baseline_candidate"]["status"], "latest_required_evidence_incomparable")

    def test_contradictory_pr_health_summary_and_metric_family(self):
        for mutate in (
            lambda d: d["runs"][0]["pr_health"]["counts"].update(review_observed=99),
            lambda d: d["runs"][0]["pr_health"].update(overall_status="review_observations_present"),
            lambda d: d["runs"][0]["pr_health"]["rows"][0]["metrics"][0].update(label=CANARY),
            lambda d: d["series"][2]["source"].update(metric="destructive_plan_records"),
            lambda d: d["runs"][0]["observations"][2].update(health_slot=2),
            lambda d: d["series"][2]["source"].update(component="after"),
        ):
            data = fixture()
            mutate(data)
            with self.assertRaises(et.TimelineError):
                compare(data)
        self.assertEqual(set().union(*et._FAMILY_METRICS.values()), set(health.METRIC_LABELS))

    def test_projection_shape_pair_and_value_units(self):
        # A real pair metric can be selected explicitly; its underlying
        # coverage scope uncertainty remains even with receipt attestation.
        data = fixture()
        health_doc = json.loads((ROOT / "examples/pr-health/summary.json").read_text())
        slot = next(r["slot"] for r in health_doc["rows"] if r["family"] == "coverage")
        data["series"].append({"id": "covered", "kind": "number", "unit": "count", "required": False,
                               "source": {"kind": "pr-health", "family": "coverage",
                                          "metric": "covered", "component": "after"}})
        data["runs"][-1]["pr_health"] = health_doc
        testslot = next(r["slot"] for r in health_doc["rows"] if r["family"] == "tests" and r["status"] != "missing")
        for obs in data["runs"][-1]["observations"]:
            if "health_slot" in obs:
                obs["health_slot"] = testslot
        data["runs"][-1]["observations"].append({"series": "covered", "status": "observed",
                                                 "identity_attested": True, "comparable": True, "health_slot": slot})
        sample = compare(data)["series"][-1]["observations"][-1]
        self.assertEqual(sample["value"], "8")
        self.assertEqual(sample["status"], "incomparable")

    def test_privacy_ordinal_ids_timestamps_and_scope(self):
        data = basic("1", "2")
        data["series"][0]["id"] = CANARY
        for i, run in enumerate(data["runs"], 1):
            run["id"] = CANARY + str(i)
            run["scope"] = CANARY + "-scope"
            run["revision"] = str(i) * 40
            run["observations"][0]["series"] = CANARY
        result = compare(data)
        for output in (json.dumps(result), et.render(result)):
            self.assertNotIn(CANARY, output)
            self.assertNotIn("1"*40, output)
            self.assertNotIn("2"*40, output)
            self.assertNotIn("2026-01-01", output)

    def test_duplicate_json_and_unknown_receipt_fields(self):
        with self.assertRaises(et.TimelineError):
            et.parse_receipt(b'{"schema":"a","schema":"b"}')
        data = basic()
        data["runs"][0]["script"] = CANARY
        with self.assertRaises(et.TimelineError):
            compare(data)

    def test_cli_exact_saved_fixture_and_invalid_private_path(self):
        args = [sys.executable, "-B", "-m", "coverwhy_evidence_timeline"]
        p = subprocess.run(args + [str(EXAMPLES / "receipts.json"), "--json"], cwd=ROOT, capture_output=True, timeout=10)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout), json.loads((EXAMPLES / "expected.json").read_text()))
        p = subprocess.run(args + [CANARY, "--json"], cwd=ROOT, capture_output=True, timeout=10)
        self.assertEqual(p.returncode, 2)
        self.assertNotIn(CANARY.encode(), p.stderr + p.stdout)
        with tempfile.TemporaryDirectory() as tmp:
            link = Path(tmp) / CANARY
            try:
                link.symlink_to(EXAMPLES / "receipts.json")
            except OSError:
                return
            p = subprocess.run(args + [str(link)], cwd=ROOT, capture_output=True, timeout=10)
            self.assertEqual(p.returncode, 2)
            self.assertNotIn(CANARY.encode(), p.stderr + p.stdout)

    def test_closed_pipe_and_realistic_output_failure_mock(self):
        p = subprocess.Popen([sys.executable, "-B", "-m", "coverwhy_evidence_timeline",
                              str(EXAMPLES / "receipts.json"), "--json"], cwd=ROOT,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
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
            with patch.object(et.sys, "stdout", bad), patch.object(et.sys, "stderr", io.StringIO()) as errors, \
                    patch.object(health, "_stdout_is_pipe", return_value=False), patch.object(health, "_discard_stdout") as discard:
                self.assertEqual(et.main([str(EXAMPLES / "receipts.json")]), 2)
                self.assertNotIn(CANARY, errors.getvalue())
                discard.assert_called_once()

    def test_stress_max_bounded_receipt(self):
        from datetime import datetime, timedelta
        d = basic()
        d["series"] = [{"id": f"s{i}", "kind": "number", "unit": "count", "required": True,
                        "source": {"kind": "explicit"}} for i in range(et.MAX_SERIES)]
        start = datetime(2026, 1, 1)
        d["runs"] = []
        for j in range(et.MAX_RUNS):
            d["runs"].append({"id": f"run-{j}", "revision": f"{j:040x}",
                              "observed_at": (start + timedelta(seconds=j)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                              "scope": "scope", "known_good": j == 0, "complete": True,
                              "observations": [{"series": s["id"], "status": "observed", "identity_attested": True,
                                                "comparable": True, "value": str(j)} for s in d["series"]]})
        report = compare(d)
        self.assertEqual(report["observation_counts"]["observed"], et.MAX_RUNS * et.MAX_SERIES)
        self.assertEqual(len(report["series"][0]["comparable_windows"]), et.MAX_RUNS - 1)
        self.assertEqual(report["top_observed_change_windows"][0]["changed_series_count"], et.MAX_SERIES)
        self.assertEqual(report["omitted_grouped_change_windows"], et.MAX_RUNS - 1 - 20)


class SelfReferenceTests(unittest.TestCase):
    def test_only_latest_value_has_no_reference(self):
        data = basic()
        data["runs"][0]["observations"] = []
        report = compare(data)
        row = report["series"][0]
        self.assertIsNone(row["reference_run"])
        self.assertEqual(row["reference_basis"], "no_comparable_reference")
        self.assertEqual(row["latest_reference_observation"], "reference_unavailable")
        self.assertIn("| run unavailable | observed (2) | not compared |", et.render(report))

    def test_earlier_unmarked_value_is_still_a_reference(self):
        data = basic("4", "4")
        data["runs"][0]["known_good"] = False
        row = compare(data)["series"][0]
        self.assertEqual((row["reference_run"], row["latest_reference_observation"]), (1, "reference_value_observed"))


if __name__ == "__main__":
    unittest.main()
