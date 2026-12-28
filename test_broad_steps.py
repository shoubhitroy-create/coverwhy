import unittest
from test_job_health import gh, gl, step
import job_health as jobs


class StepEvidence(unittest.TestCase):
    def test_skip_visible_despite_job_success(self):
        item = gh(steps=[step(conclusion="skipped")])
        snapshot = jobs.parse_snapshot({"total_count": 1, "jobs": [item]}, "github")
        result = jobs.summarize(snapshot)
        self.assertEqual(result["verdict"], "all_listed_jobs_report_success")
        self.assertIn("skipped=1", jobs._render_summary(result))
        self.assertNotIn("private-step", jobs._render_summary(result))


    def test_serious_and_skipped_counts_survive_bounded_detail_tables(self):
        noisy = gh(1, name="private-noisy-job", steps=[step(i, "failure") for i in range(1, jobs.TOP + 1)])
        timeout = gh(2, name="private-timeout-job", steps=[step(1, "timed_out")])
        skipped = gh(3, name="private-skipped-job", steps=[step(1, "skipped")])
        snapshot = jobs.parse_snapshot({"total_count":3,"jobs":[noisy,timeout,skipped]}, "github")
        result = jobs.summarize(snapshot)
        self.assertEqual(result["verdict"], "step_failures_observed")
        self.assertEqual(result["failing_steps"]["total_available"], jobs.TOP + 1)
        self.assertEqual(len(result["failing_steps"]["rows"]), jobs.TOP)
        text = jobs._render_summary(result)
        self.assertIn(f"Recorded step states: failure={jobs.TOP}, timed_out=1, skipped=1", text)
        self.assertIn(f"{jobs.TOP + 1} recorded failing/timed-out step(s); first {jobs.TOP}", text)
        self.assertIn("Job 1, step 1: failure.", text)
        self.assertNotIn("private-step", text)
        self.assertNotIn("private-timeout-job", text)
        self.assertLess(len(text), 8192)

    def test_comparison_retains_before_only_skipped_or_failed_evidence(self):
        before = jobs.parse_snapshot({"total_count":1,"jobs":[gh(steps=[step(1,"skipped"),step(2,"timed_out")])]},"github")
        after = jobs.parse_snapshot({"total_count":1,"jobs":[gh(steps=[step(1),step(2)])]},"github")
        result = jobs.compare(before, after)
        text = jobs._render_compare(result)
        self.assertIn("Recorded step states before: timed_out=1, skipped=1", text)
        self.assertIn("Recorded step states: success=2", text)
        self.assertEqual(result["before"]["verdict"], "step_failures_observed")
        self.assertEqual(result["after"]["verdict"], "all_listed_jobs_report_success")

    def test_empty_or_unavailable_steps_not_claimed_absent(self):
        empty = jobs.summarize(jobs.parse_snapshot({"total_count":1,"jobs":[gh()]}, "github"))
        item = gh()
        del item["steps"]
        missing = jobs.summarize(jobs.parse_snapshot({"total_count":1,"jobs":[item]}, "github"))
        gitlab = jobs.summarize(jobs.parse_snapshot([gl()], "gitlab"))
        for report in (empty, missing, gitlab):
            with self.subTest(provider=report["provider"],verdict=report["verdict"]):
                self.assertIn("Recorded step states: none recorded (not proof no steps ran)",jobs._render_summary(report))
                self.assertEqual(report["step_status_counts"],{})
        self.assertEqual(missing["verdict"], "inconclusive")
