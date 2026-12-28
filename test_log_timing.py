"""Bounded, example-based and generated tests for the CI log timing layer."""
import io
import json
import random
import unittest
from datetime import datetime, timedelta, timezone

from log_timing import analyze_timing


class TimingTests(unittest.TestCase):
    def test_github_runner_prologue_is_not_reported_as_step_execution(self):
        log = [
            "2026-02-03T12:11:17.0402819Z ##[group]Run npm test --token=secret",
            "2026-02-03T12:11:17.0410658Z npm test --token=secret",
            "2026-02-03T12:11:17.0413873Z shell: /usr/bin/bash -e {0}",
            "2026-02-03T12:11:17.0415824Z ##[endgroup]",
            "2026-02-03T12:16:17.0000001Z suite finished",
        ]
        r = analyze_timing(log)
        self.assertEqual(r["status"], "available")
        self.assertEqual(r["observations"], [{"source": "github_log_group", "label": "Other log group",
                                              "elapsed_us": 1300, "start_line": 1, "end_line": 4}])
        text = json.dumps(r)
        self.assertNotIn("secret", text)
        self.assertNotIn("bash", text)
        self.assertIn("not active work", r["basis"])

    def test_no_elapsed_time_from_arbitrary_log_gaps(self):
        r = analyze_timing(["2026-10-31T01:00:00Z building", "2026-11-05T12:00:00Z finished"])
        self.assertEqual(r["status"], "unavailable")
        self.assertEqual(r["observations"], [])
        self.assertIn("no_recognized_duration_evidence", r["issues"])

    def test_nested_duplicate_group_names_are_addresses_not_merged(self):
        r = analyze_timing([
            "2026-01-01T00:00:01Z ##[group]Test", "2026-01-01T00:00:02Z ##[group]test",
            "2026-01-01T00:00:04Z ##[endgroup]", "2026-01-01T00:00:06Z ##[endgroup]",
            "2026-01-01T00:00:08Z ##[group]test", "2026-01-01T00:00:10Z ##[endgroup]",
        ])
        self.assertEqual([(x["start_line"], x["end_line"], x["elapsed_us"]) for x in r["observations"]],
                         [(1, 4, 5_000_000), (2, 3, 2_000_000), (5, 6, 2_000_000)])
        self.assertIn("do not sum", r["basis"])

    def test_offset_conversion_crosses_date_boundary(self):
        r = analyze_timing([
            "2026-01-02T00:01:00.101020000+05:30 ##[group]build",
            "2026-01-01T10:31:00.101023999-08:00 ##[endgroup]",
        ])
        self.assertEqual(r["observations"][0]["elapsed_us"], 3)

    def test_fractional_endpoints_not_individually_rounded(self):
        r = analyze_timing(["2026-01-01T00:00:00.999999999Z ##[group]build",
                            "2026-01-01T00:00:01Z ##[endgroup]"])
        self.assertEqual(r["observations"][0]["elapsed_us"], 0)

    def test_reported_totals_may_lack_timestamps(self):
        r = analyze_timing(["[INFO] BUILD SUCCESS", "[INFO] Total time:  0.001 s",
                            "100% tests passed, 0 tests failed out of 8",
                            "Total Test time (real) =   0.14 sec", "Total Test time (real) = 0 sec"])
        self.assertEqual(r["status"], "available")
        self.assertEqual([(x["source"], x["elapsed_us"], x["start_line"], x["end_line"])
                          for x in r["observations"]],
                         [("ctest_reported_total", 140000, 4, 4), ("maven_reported_total", 1000, 2, 2),
                          ("ctest_reported_total", 0, 5, 5)])

    def test_native_stdlib_producer(self):
        class LocalExample(unittest.TestCase):
            def runTest(self):
                self.assertEqual(1 + 1, 2)

        stream = io.StringIO()
        result = unittest.TextTestRunner(stream=stream).run(LocalExample())
        self.assertTrue(result.wasSuccessful())
        lines = stream.getvalue().splitlines()
        r = analyze_timing(lines)
        [row] = r["observations"]
        self.assertEqual(row["source"], "unittest_reported_total")
        self.assertEqual(row["start_line"], row["end_line"])
        self.assertRegex(lines[row["start_line"] - 1], r"Ran 1 test in [0-9.]+s")
        self.assertEqual(r["status"], "available")

    def test_unrecognized_duration_not_converted_to_zero(self):
        r = analyze_timing(["[INFO] Total time:  02:21 min", "[INFO] Total time: 1e21 s",
                            "Total Test time (real) = 0.000000000002 sec", "[INFO] Total time: 1 s"])
        self.assertEqual(r["status"], "partial")
        self.assertEqual(r["counts"]["producer_totals"], 1)
        self.assertEqual(r["issues"]["unrecognized_producer_duration"]["count"], 3)

    def test_command_echo_text_never_used_as_duration(self):
        r = analyze_timing(['echo "Total Test time (real) = 25 sec"', "42 ##[group]named",
                            "Run echo ::group::Test", "[some prefix] [INFO] Total time: 5 s",
                            "+ echo ##[endgroup]"])
        self.assertEqual(r["observations"], [])
        self.assertEqual(r["issues"], {"no_recognized_duration_evidence": {"count": 1, "example_lines": []}})

    def test_invalid_or_missing_timestamps_leave_other_evidence_intact(self):
        for timestamp in ("", "2026-01-01T00:00:00", "2026-02-31T01:02:03Z",
                          "2026-01-01T00:99:00Z", "2026-01-01T00:00:00+25:00",
                          "2026-01-01T00:00:60Z", "2026-01-01T00:00:00-00:00"):
            with self.subTest(timestamp=timestamp):
                r = analyze_timing(["[INFO] Total time: 3 s",
                                    ((timestamp + " ") if timestamp else "") + "##[group]Build",
                                    "2026-02-03T00:00:03Z ##[endgroup]"])
                self.assertEqual(r["status"], "partial")
                self.assertEqual(r["issues"]["missing_or_invalid_boundary_timestamp"]["example_lines"], [2])

    def test_unmatched_both_directions(self):
        r = analyze_timing(["##[endgroup]", "2026-01-01T00:00:00Z ##[group]Build"])
        self.assertEqual(r["status"], "unavailable")
        self.assertEqual(r["issues"]["unmatched_group_end"]["example_lines"], [1])
        self.assertEqual(r["issues"]["unclosed_group"]["example_lines"], [2])

    def test_clock_rollback_invalidates_crossing_but_not_independent_observations(self):
        r = analyze_timing(["2026-01-01T00:00:03Z ##[group]Build",
                            "2026-01-01T00:00:50Z output",
                            "2026-01-01T00:00:04Z ##[endgroup]",
                            "2026-01-01T00:00:05Z ##[group]Tests",
                            "2026-01-01T00:00:07Z ##[endgroup]"])
        self.assertEqual([x["label"] for x in r["observations"]], ["Tests"])
        self.assertEqual(r["issues"]["clock_moved_back_within_group"]["example_lines"], [3])

    def test_no_loss_of_evidence_when_inner_group_truncated(self):
        r = analyze_timing(["##[group]Build", "2026-01-01T00:00:05Z ##[group]Test",
                            "2026-01-01T00:00:06Z ##[endgroup]"])
        self.assertEqual(r["observations"][0]["label"], "Test")
        self.assertEqual(r["counts"]["unclosed_groups"], 1)
        self.assertEqual(r["status"], "partial")

    def test_long_group_is_wall_time_only(self):
        r = analyze_timing(["2026-01-01T00:00:00Z ##[group]Build",
                            "2026-01-09T00:00:00Z ##[endgroup]"])
        self.assertEqual(r["observations"][0]["elapsed_us"], 8 * 86400 * 1000000)
        self.assertNotIn("cpu_time", r["observations"][0])

    def test_unrepresentable_span_is_not_returned_as_imprecise_json_number(self):
        r = analyze_timing(["0001-01-01T00:00:00Z ##[group]test", "9999-12-31T23:59:59Z ##[endgroup]"])
        self.assertEqual(r["observations"], [])
        self.assertIn("interval_out_of_range", r["issues"])

    def test_deeply_nested_markers_recover_at_next_job_section(self):
        r = analyze_timing(["2026-01-01T00:00:01Z ##[group]leak"] * 1000 +
                           ["2026-01-01T00:00:03Z ##[endgroup]"] * 1000 + ["[INFO] Total time: 3 s"])
        self.assertEqual(r["counts"], {"group_intervals": 64, "producer_totals": 1, "unclosed_groups": 0})
        self.assertEqual(r["issues"]["group_depth_limit"]["count"], 936)
        self.assertEqual(r["observations"][0]["source"], "maven_reported_total")
        self.assertNotIn("leak", json.dumps(r))

    def test_truncated_overflow_reports_all_unclosed_groups(self):
        r = analyze_timing(["##[group]foo"] * 10_000)
        self.assertEqual(r["issues"]["unclosed_group"]["count"], 10_000)
        self.assertEqual(r["counts"]["unclosed_groups"], 10_000)
        self.assertLess(len(json.dumps(r)), 2000)

    def test_generated_timestamp_pairs_match_datetime_arithmetic(self):
        rnd = random.Random(31274)
        for _ in range(127):
            start = datetime(2024, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=rnd.randrange(40000000))
            elapsed = rnd.randrange(150000000000)
            end = start + timedelta(microseconds=elapsed)
            a, b = (timezone(timedelta(minutes=rnd.randrange(-60 * 12, 60 * 14))) for _ in range(2))
            r = analyze_timing([start.astimezone(a).isoformat() + " ##[group]lint",
                                end.astimezone(b).isoformat() + " ##[endgroup]"])
            self.assertEqual(r["observations"][0]["elapsed_us"], elapsed)

    def test_top32_stress_retains_longest_with_earliest_tie(self):
        n = 40000
        r = analyze_timing([f"[INFO] Total time: {i % 10000} s" for i in range(n)])
        self.assertEqual(r["omitted_observations"], n - 32)
        self.assertEqual(r["counts"]["producer_totals"], n)
        self.assertEqual([v["start_line"] for v in r["observations"][:4]], [10000, 20000, 30000, 40000])
        self.assertEqual(r["observations"][-1]["elapsed_us"], 9992 * 1_000_000)

    def test_deterministic_json_and_no_private_titles(self):
        names = ["SECRET", "secret@example.org", "Build SECRET", "API_KEY=secret",
                 "🧪", "\x1b[31msecret", "x" * 65536]
        lines = []
        for name in names:
            lines.extend(["2026-01-01T00:00:00Z ##[group]" + name, "2026-01-01T00:00:00Z ##[endgroup]"])
        a = analyze_timing(lines)
        self.assertEqual(a, json.loads(json.dumps(analyze_timing(lines), allow_nan=False)))
        self.assertEqual([x["label"] for x in a["observations"]], ["Other log group"] * len(names))

    def test_empty(self):
        r = analyze_timing([])
        self.assertEqual(r["status"], "unavailable")
        self.assertIn("no_recognized_duration_evidence", r["issues"])


if __name__ == "__main__":
    unittest.main()
