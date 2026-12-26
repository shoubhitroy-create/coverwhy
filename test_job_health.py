"""Contract, malformed evidence, privacy, comparison and timeline properties."""
import errno
import io
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from job_health import InputError, MAX_BYTES, MAX_JOBS, MAX_STEPS, compare, load_json, parse_json, parse_snapshot, summarize


def ts(second):
    return f"2026-02-01T00:{second // 60:02d}:{second % 60:02d}Z"


def gh(id_=1, name="test", status="completed", conclusion="success", start=0, end=20,
       created=0, steps=None, run=42, attempt=1, workflow="Quality"):
    return {"id": id_, "name": name, "run_id": run, "run_attempt": attempt, "workflow_name": workflow,
            "status": status, "conclusion": conclusion, "created_at": None if created is None else ts(created),
            "started_at": None if start is None else ts(start),
            "completed_at": None if end is None else ts(end),
            "steps": [] if steps is None else steps}


def step(number=1, conclusion="success", start=0, end=5, status="completed"):
    return {"number": number, "name": "private-step", "status": status, "conclusion": conclusion,
            "started_at": None if start is None else ts(start),
            "completed_at": None if end is None else ts(end)}


def gl(id_=1, name="test", status="success", stage="test", start=10, end=20,
       created=0, pipeline=2, allow_failure=False):
    return {"id": id_, "name": name, "stage": stage, "status": status,
            "created_at": None if created is None else ts(created),
            "started_at": None if start is None else ts(start),
            "finished_at": None if end is None else ts(end),
            "allow_failure": allow_failure, "pipeline": {"id": pipeline}}


def github(*rows, total=None):
    return parse_snapshot({"total_count": len(rows) if total is None else total, "jobs": list(rows)}, "github")


class ParsingTests(unittest.TestCase):
    def test_actual_api_shape_and_partial_page(self):
        raw = {"total_count": 3, "jobs": [gh(1), gh(2)]}
        r = summarize(parse_snapshot(parse_json(json.dumps(raw).encode()), "github"))
        self.assertFalse(r["metadata"]["pagination_complete"])
        self.assertEqual(r["verdict"], "inconclusive")

    def test_gitlab_array_cannot_independently_prove_complete(self):
        r = summarize(parse_snapshot([gl()], "gitlab"))
        self.assertEqual(r["job_status_counts"]["success"], 1)
        self.assertEqual(r["metadata"]["issues"]["pagination_completeness_unverified"], 1)
        self.assertEqual(r["verdict"], "inconclusive")
        self.assertIsNone(r["jobs"][0]["failed_step_count"])

    def test_missing_required_or_wrong_type_rejected(self):
        for obj in ({}, [], {"jobs": [gh()]}, {"total_count": True, "jobs": []},
                    {"total_count": 0, "jobs": [gh()]}, {"total_count": 1, "jobs": [None]},
                    {"total_count": 1, "jobs": [{"id": 1}]}):
            with self.subTest(obj=obj), self.assertRaises(InputError):
                parse_snapshot(obj, "github")
        with self.assertRaises(InputError):
            parse_snapshot({"jobs": []}, "gitlab")

    def test_guard_ignores_structure_inside_strings(self):
        original = {"k": "["*1000 + '"'+ "}"*1000 + "\\" + "["*1000}
        self.assertEqual(parse_json(json.dumps(original).encode()), original)

    def test_duplicate_keys_and_invalid_numbers(self):
        for raw in (b'{"total_count":0,"total_count":1}', b'{"foo": NaN}',
                    b'{"x": 1e999}', b'{' + b'1'*1000 + b'}', b'\xff', b'['*5000+b']'*5000,
                    b'{"n": 9999999999999999999999}'):
            with self.subTest(raw=raw[:30]), self.assertRaises(InputError):
                parse_json(raw)

    def test_ids_not_boolean_or_negative_duplicate(self):
        for row in (gh(True), gh(-1), gh(0), gh(2**63)):
            with self.subTest(row=row), self.assertRaises(InputError):
                github(row)
        with self.assertRaises(InputError):
            github(gh(), gh())
        with self.assertRaises(InputError):
            github(gh(steps=[step(1), step(1)]))

    def test_mixed_runs_attempts_rejected(self):
        for a,b in ((gh(1), gh(2,run=43)), (gh(1), gh(2,attempt=2))):
            with self.subTest(a=a,b=b), self.assertRaises(InputError):
                github(a,b)
        with self.assertRaises(InputError):
            parse_snapshot([gl(1,pipeline=1), gl(2,pipeline=2)], "gitlab")

    def test_absent_scope_and_attempt_not_green(self):
        j = gh()
        del j["run_attempt"]
        r = summarize(github(j))
        self.assertFalse(r["metadata"]["single_scope_verified"])
        self.assertEqual(r["verdict"], "inconclusive")

    def test_limit_jobs_steps_strings_bytes(self):
        with self.assertRaises(InputError):
            github(*([gh()] * (MAX_JOBS+1)))
        with self.assertRaises(InputError):
            github(gh(steps=[step()]*(MAX_STEPS+1)))
        with self.assertRaises(InputError):
            github(gh(name="x"*1025))
        with self.assertRaises(InputError):
            parse_json(b" "*(MAX_BYTES+1))

    def test_local_file_symlink_directory_and_url(self):
        with tempfile.TemporaryDirectory() as temp:
            temp = Path(temp)
            file = temp / "input.json"
            file.write_text('{"total_count":0,"jobs":[]}')
            self.assertEqual(load_json(str(file))["total_count"], 0)
            for bad in (str(temp), str(temp/"missing"), "http://local.example/report.json"):
                with self.subTest(bad=bad), self.assertRaises(InputError):
                    load_json(bad)
            link = temp/"link"
            try:
                link.symlink_to(file)
            except OSError:
                return
            with self.assertRaises(InputError):
                load_json(str(link))

    def test_no_private_data_in_report_or_error(self):
        secret = "ghp_KeepThisSecret"
        # Name, workflow, step title and unknown nested response data must not leak.
        a = gh(name=secret, workflow=secret, steps=[{**step(), "name": secret}])
        a["runner"] = {"token": secret, "private": secret}
        r = summarize(github(a))
        self.assertNotIn(secret, json.dumps(r))
        a["status"] = secret
        self.assertEqual(summarize(github(a))["job_status_counts"]["unknown"], 1)
        self.assertNotIn(secret, json.dumps(summarize(github(a))))
        a["started_at"] = secret
        with self.assertRaises(InputError) as err:
            github(a)
        self.assertNotIn(secret, str(err.exception))


class HealthTests(unittest.TestCase):
    def test_all_recorded_outcomes_distinct(self):
        rows = [gh(1), gh(2,conclusion="failure"), gh(3,conclusion="timed_out"),
                gh(4,conclusion="cancelled"), gh(5,conclusion="skipped"),
                gh(6,conclusion="neutral"), gh(7,status="queued",conclusion=None,start=None,end=None),
                gh(8,status="in_progress",conclusion=None,end=None),
                gh(9,status="waiting",conclusion=None,start=None,end=None),
                gh(10,conclusion=None)]
        r = summarize(github(*rows))
        self.assertEqual(set(r["job_status_counts"].values()), {1})
        self.assertEqual(r["verdict"], "job_failures_observed")
        self.assertEqual(r["longest_execution_jobs"]["total_available"], 5)

    def test_gitlab_status_and_allowed_failure_distinct(self):
        rows = [gl(1, status="failed", allow_failure=True), gl(2,status="pending",start=None,end=None),
                gl(3,status="manual",start=None,end=None), gl(4,status="skipped",start=None,end=None),
                gl(5,status="canceled"), gl(6,status="running",end=None)]
        r = summarize(parse_snapshot(rows, "gitlab"))
        self.assertEqual(r["verdict"], "job_failures_observed")
        self.assertTrue(r["jobs"][0]["allow_failure"])
        for state in ["queued","not_run","skipped","cancelled","running"]:
            self.assertEqual(r["job_status_counts"][state],1)

    def test_step_failure_even_when_job_succeeds(self):
        r = summarize(github(gh(steps=[step(1, "success"), step(2, "failure"), step(3, "timed_out") ])))
        self.assertEqual(r["verdict"], "step_failures_observed")
        self.assertEqual(r["failing_steps"]["rows"], [{"job":1,"step":2,"state":"failure"},
                                                       {"job":1,"step":3,"state":"timed_out"}])

    def test_unknown_step_or_missing_step_data_inconclusive(self):
        r = summarize(github(gh(steps=[step(1, "not-a-conclusion")])))
        self.assertEqual(r["verdict"],"inconclusive")
        j = gh()
        del j["steps"]
        self.assertEqual(summarize(github(j))["verdict"],"inconclusive")

    def test_success_is_scoped_to_list_and_empty_not_green(self):
        self.assertEqual(summarize(github(gh()))["verdict"], "all_listed_jobs_report_success")
        self.assertEqual(summarize(github())["verdict"],"inconclusive")
        self.assertEqual(summarize(github(gh(conclusion="skipped")))["verdict"],"not_all_listed_jobs_report_success")

    def test_disagreeing_nonterminal_conclusion_unknown(self):
        r = summarize(github(gh(status="queued",conclusion="success")))
        self.assertEqual(r["job_status_counts"]["unknown"], 1)
        self.assertEqual(r["verdict"],"inconclusive")


class TimingTests(unittest.TestCase):
    def test_distinct_pre_start_execution_and_longest_steps(self):
        r = summarize(github(gh(1,name="build",created=0,start=10,end=20,
                                steps=[step(1,start=10,end=14),step(2,start=14,end=20)]),
                             gh(2,name="test",created=0,start=5,end=25)))
        self.assertEqual(r["longest_execution_jobs"]["rows"][0]["job"],2)
        self.assertEqual(r["longest_pre_start"]["rows"][0]["job"],1)
        self.assertEqual(r["longest_pre_start"]["rows"][0]["pre_start_ms"],10000)
        self.assertEqual(r["longest_execution_steps"]["rows"][0]["execution_ms"],6000)
        self.assertIn("not measured runner queue time",r["basis"])

    def test_missing_and_reversed_times_not_zero(self):
        r = summarize(github(gh(1,start=10,end=5),gh(2,start=None,end=None)))
        self.assertEqual(r["longest_execution_jobs"]["total_available"],0)
        self.assertIsNone(r["observed_timeline"]["span_ms"])
        self.assertEqual(r["metadata"]["issues"]["invalid_interval_order_or_span"],1)
        self.assertEqual(r["metadata"]["issues"]["execution_timing_unavailable"],2)

    def test_explicit_timezone_and_subsecond(self):
        j = gh()
        j["created_at"] = "2026-02-01T05:30:00.000000000+05:30"
        j["started_at"] = "2026-02-01T01:00:01.001999999+01:00"
        j["completed_at"] = "2026-02-01T00:00:02.002000001Z"
        r = summarize(github(j))
        self.assertEqual(r["jobs"][0]["execution_ms"],1000)
        self.assertEqual(r["jobs"][0]["pre_start_ms"],1001)

    def test_malformed_timestamps_rejected_not_coerced(self):
        for stamp in ("2026-02-01T00:00:00", "2026-02-31T00:00:00Z",
                      "2026-02-01T00:00:00-00:00", "2026-02-01T00:00:00+25:00", 1.2):
            j = gh()
            j["started_at"] = stamp
            with self.subTest(stamp=stamp), self.assertRaises(InputError):
                github(j)

    def test_outside_step_interval_not_claimed(self):
        r = summarize(github(gh(start=5,end=10,steps=[step(1,start=2,end=6)])))
        self.assertEqual(r["longest_execution_steps"]["total_available"],0)
        self.assertEqual(r["metadata"]["issues"]["step_outside_job_interval"],1)

    def test_overlapping_wall_time_union_not_sum(self):
        r = summarize(github(gh(1,start=0,end=10),gh(2,start=5,end=15),gh(3,start=20,end=30)))
        t = r["observed_timeline"]
        self.assertEqual((t["span_ms"],t["covered_interval_ms"],t["overlapping_interval_ms"],t["peak_concurrent_intervals"]),
                         (30000,25000,5000,2))
        self.assertEqual(r["dependencies"],"unavailable")

    def test_touching_and_zero_length_do_not_overlap(self):
        t = summarize(github(gh(1,start=0,end=5),gh(2,start=5,end=10),gh(3,start=5,end=5)))["observed_timeline"]
        self.assertEqual(t["overlapping_interval_ms"],0)
        self.assertEqual(t["peak_concurrent_intervals"],1)

    def test_random_interval_sweep_matches_discrete_oracle(self):
        rnd = random.Random(501)
        for _ in range(100):
            intervals = []
            for _ in range(rnd.randrange(1,15)):
                a=rnd.randrange(59)
                b=rnd.randrange(a+1,60)
                intervals.append((a,b))
            t=summarize(github(*(gh(i+1,start=a,end=b,name=str(i)) for i,(a,b) in enumerate(intervals))))["observed_timeline"]
            occupied=[sum(a<=sec<b for a,b in intervals) for sec in range(60)]
            self.assertEqual(t["covered_interval_ms"],sum(n>=1 for n in occupied)*1000)
            self.assertEqual(t["overlapping_interval_ms"],sum(n>=2 for n in occupied)*1000)
            self.assertEqual(t["peak_concurrent_intervals"],max(occupied))


class ComparisonTests(unittest.TestCase):
    def test_exact_matrix_name_and_status_changes(self):
        a= github(gh(1,name="Python (3.12)",end=10),gh(2,name="Python (3.13)",end=10))
        b= github(gh(17,name="Python (3.13)",conclusion="failure",end=15),
                  gh(18,name="Python (3.12)",end=20),gh(19,name="Python (3.14)"))
        r=compare(a,b)
        self.assertEqual(r["matches"][0]["after_job"],2)
        self.assertEqual(r["matches"][0]["execution_change_ms"],10000)
        self.assertTrue(r["matches"][1]["status_changed"])
        self.assertIsNone(r["matches"][1]["execution_change_ms"])
        self.assertEqual(r["unmatched_after"],[3])

    def test_duplicate_names_and_known_workflow_mismatch_not_matched(self):
        a=github(gh(1,name="x"),gh(2,name="x"),gh(3,name="y",workflow="W1"))
        b=github(gh(3,name="x"),gh(4,name="y",workflow="W2"))
        r=compare(a,b)
        self.assertEqual(r["matches"],[])
        self.assertEqual(r["identity_ambiguous"], [{"before_jobs":[1,2],"after_jobs":[1]}])
        self.assertEqual(r["known_workflow_mismatch"], [{"before_job":3,"after_job":2}])

    def test_gitlab_stage_is_identity_and_missing_stage_unmatched(self):
        a=parse_snapshot([gl(1,stage="build"),gl(2,stage="test")],"gitlab")
        b=parse_snapshot([gl(3,stage="test"),{**gl(4),"stage":None}],"gitlab")
        r=compare(a,b)
        self.assertEqual(r["matches"][0]["before_job"],2)
        self.assertEqual(r["identity_unavailable_after"],[2])
        self.assertFalse(r["coverage_confirmed"])

    def test_unmatched_from_partial_page_not_removal(self):
        a=github(gh(1,name="x"),total=3)
        b=github(gh(2,name="z"))
        r=compare(a,b)
        self.assertFalse(r["coverage_confirmed"])
        self.assertIn("absent from the selected lists only",r["scope"])
        self.assertEqual(r["unmatched_before"],[1])

    def test_no_fuzzy_name_or_id_matching(self):
        a=github(gh(1,name="x"))
        b=github(gh(1,name="X"))
        self.assertEqual(compare(a,b)["matches"],[])

    def test_no_cross_provider_comparison(self):
        with self.assertRaises(InputError):
            compare(github(gh()),parse_snapshot([gl()],"gitlab"))


class CliTests(unittest.TestCase):
    def test_stdin_json_and_compare_with_file(self):
        payload=json.dumps({"total_count":1,"jobs":[gh(steps=[step()])]}).encode()
        args=[sys.executable,str(Path(__file__).with_name("job_health.py")),"--format","github"]
        proc=subprocess.run(args+["--json","-"],input=payload,capture_output=True)
        self.assertEqual(proc.returncode,0,proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["job_status_counts"]["success"],1)
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/"saved.json"
            path.write_bytes(payload)
            proc=subprocess.run(args+[str(path),"-"],input=payload,capture_output=True)
        self.assertEqual(proc.returncode,0,proc.stderr)
        self.assertIn(b"Exact unique matches: 1",proc.stdout)

    def test_closed_output_pipe(self):
        payload = json.dumps({"total_count": 1, "jobs": [gh()]}).encode()
        args = [sys.executable, str(Path(__file__).with_name("job_health.py")), "--format", "github", "--json", "-"]
        child = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        assert child.stdout is not None
        child.stdout.close()
        # Windows communicate starts a reader thread for each non-None pipe;
        # stdout is already intentionally closed, so do not start its reader.
        child.stdout = None
        _, stderr = child.communicate(input=payload, timeout=10)
        self.assertEqual(child.returncode, 0, stderr)
        self.assertNotIn(b"BrokenPipeError", stderr)
        self.assertNotIn(b"Traceback", stderr)

    def test_ordinary_output_failure_remains_error(self):
        from job_health import main
        payload = json.dumps({"total_count": 1, "jobs": [gh()]}).encode()
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "saved.json"
            path.write_bytes(payload)
            for code in (errno.EIO, errno.ENOSPC):
                # Python 3.14 argparse probes fileno/isatty while setting
                # up the parser; give the double realistic stream behavior.
                fake = Mock(spec=io.TextIOBase)
                fake.fileno.return_value = 1
                fake.isatty.return_value = False
                fake.encoding = "utf-8"
                fake.write.side_effect = OSError(code, "private output path")
                stderr = io.StringIO()
                with patch("job_health.sys.stdout", fake), patch("job_health.sys.stderr", stderr), patch(
                    "job_health._discard_failed_stdout"
                ):
                    self.assertEqual(main(["--format", "github", "--json", str(path)]), 2)
                self.assertIn("cannot write report output", stderr.getvalue())
                self.assertNotIn("private output path", stderr.getvalue())

    def test_windows_closed_pipe_errno_only_for_pipe(self):
        from job_health import _broken_stdout_error
        with patch("job_health.os.name", "nt"):
            self.assertTrue(_broken_stdout_error(OSError(errno.EINVAL, "pipe closed"), True))
            self.assertFalse(_broken_stdout_error(OSError(errno.EINVAL, "not a pipe"), False))
            self.assertFalse(_broken_stdout_error(OSError(errno.EIO, "device error"), True))
            self.assertFalse(_broken_stdout_error(OSError(errno.ENOSPC, "disk full"), False))
        with patch("job_health.os.name", "posix"):
            self.assertFalse(_broken_stdout_error(OSError(errno.EINVAL, "ordinary error"), True))
        self.assertTrue(_broken_stdout_error(BrokenPipeError(errno.EPIPE, "closed"), False))

    def test_parse_error_no_secret_or_traceback(self):
        payload=b'{"token": "ghp_private_token", INVALID}'
        proc=subprocess.run([sys.executable,str(Path(__file__).with_name("job_health.py")),
                             "--format","github","-"],input=payload,capture_output=True)
        self.assertEqual(proc.returncode,2)
        self.assertNotIn(b"private_token",proc.stderr)
        self.assertNotIn(b"Traceback",proc.stderr)
        self.assertFalse(proc.stdout)

if __name__ == "__main__":
    unittest.main()
