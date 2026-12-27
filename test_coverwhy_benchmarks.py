"""Saved benchmark producer shapes, comparison arithmetic, malformed evidence."""
from decimal import Decimal
import errno
import io
from pathlib import Path
import json
import random
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from coverwhy_benchmarks import (
    InputError, MAX_BYTES, MAX_IDENTITIES, MAX_ROWS, compare, parse_json,
    parse_snapshot, read_saved, summary,
)


def pyrow(name="tests/test_math.py::test_add[2]", median=1, spread=0.1, rounds=5,
          timer="perf_counter", raw=None):
    return {"fullname": name, "name": name.split("::")[-1], "group": "math",
            "options": {"timer": timer},
            "stats": {"min": median, "max": median, "mean": median, "median": median,
                      "stddev": spread, "iterations": 10, "rounds": rounds, "data": raw}}


def py(*rows, machine=None):
    return parse_snapshot({"benchmarks": list(rows), "machine_info": machine or {"python_version": "3.12"}},
                          "pytest-benchmark")


def grow(name="BM_Add/2", val=1000, unit="ns", cpu=500, repeat=1, index=0, threads=1):
    return {"name": name, "run_name": name, "run_type": "iteration",
            "time_unit": unit, "real_time": val, "cpu_time": cpu, "iterations": 100,
            "repetitions": repeat, "repetition_index": index, "threads": threads}


def agg(name="BM_Add/2", kind="median", value=1000, unit="ns", repeat=3, cpu=500, threads=1):
    return {"name": name + "_" + kind, "run_name": name, "run_type": "aggregate",
            "aggregate_name": kind, "aggregate_unit": "percentage" if kind == "cv" else "time",
            "time_unit": unit, "real_time": value, "cpu_time": cpu,
            "repetitions": repeat, "threads": threads, "iterations": repeat}


def google(*rows, clock="wall"):
    return parse_snapshot({"benchmarks": list(rows), "context": {"num_cpus": 4}}, "google-benchmark", clock)


class InputTests(unittest.TestCase):
    def test_explicit_native_schema(self):
        for obj in (None, [], {}, {"benchmarks": None}, {"benchmarks": ["bad"]}):
            with self.subTest(obj=obj), self.assertRaises(InputError):
                parse_snapshot(obj, "pytest-benchmark")
        with self.assertRaises(InputError):
            parse_snapshot({"benchmarks":[]}, "unknown")

    def test_duplicate_keys_invalid_numbers_bounded_structure(self):
        for raw in (b'{"benchmarks":[],"benchmarks":[1]}', b'{"x":NaN}', b'{"x":Infinity}',
                    b'{"x":-Infinity}', b'{"x":1e999999}', b'{"x":12345678901234567890123456}',
                    b'['*65+b']'*65,b'\xff',b'{"a":}'):
            with self.subTest(raw=raw[:32]), self.assertRaises(InputError):
                parse_json(raw)
        orig={"x":"["*1000 + '\\"' + "}"*1000}
        self.assertEqual(parse_json(json.dumps(orig).encode()),orig)

    def test_caps(self):
        with self.assertRaises(InputError):
            parse_json(b" "*(MAX_BYTES+1))
        with self.assertRaises(InputError):
            py(*([pyrow()]* (MAX_IDENTITIES+1)))
        with self.assertRaises(InputError):
            google(*([grow()]* (MAX_ROWS+1)))
        with self.assertRaises(InputError):
            py(pyrow(name="a"*1025))

    def test_local_file_only(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/"saved.json"
            path.write_text('{"benchmarks":[]}')
            self.assertEqual(read_saved(str(path)),{"benchmarks":[]})
            for bad in ("https://example.com/report",str(Path(temp)),str(Path(temp)/"missing")):
                with self.subTest(bad=bad),self.assertRaises(InputError):
                    read_saved(bad)
            link=Path(temp)/"link.json"
            try:
                link.symlink_to(path)
            except OSError:
                return
            with self.assertRaises(InputError):
                read_saved(str(link))


class PytestProducerTests(unittest.TestCase):
    def test_native_stats_and_metadata(self):
        b=py(pyrow(median=Decimal("0.000012")),machine={"python_version":"3.12","hostname":"PRIVATE"})
        r=summary(b)
        self.assertEqual(r["benchmark_entries"],1)
        self.assertEqual(Decimal(r["entries"][0]["seconds"]),Decimal("0.000012"))
        self.assertEqual(r["entries"][0]["sample_count"],5)
        self.assertNotIn("PRIVATE",json.dumps(r))
        self.assertTrue(r["machine_context_available"])

    def test_required_counts_identity_and_statistics(self):
        for key in ("median","mean","min","max","rounds","iterations"):
            row=pyrow()
            del row["stats"][key]
            with self.subTest(key=key),self.assertRaises(InputError):
                py(row)
        row=pyrow()
        del row["fullname"]
        with self.assertRaises(InputError):
            py(row)
        with self.assertRaises(InputError):
            py(pyrow(rounds=False))

    def test_bad_stats_and_raw_sample_mismatch(self):
        for value in (-1, True, "0.1", Decimal("NaN"), Decimal("1e100"), Decimal("1e-30")):
            with self.subTest(value=value),self.assertRaises(InputError):
                py(pyrow(median=value))
        with self.assertRaises(InputError):
            py(pyrow(raw=[1,1]))
        with self.assertRaises(InputError):
            py(pyrow(raw=[1,1,2,1,1]))
        a=pyrow()
        a["stats"]["min"]=2
        with self.assertRaises(InputError):
            py(a)

    def test_sample_and_reported_median_agree(self):
        row=pyrow(median=3,rounds=4,raw=[1,2,4,7])
        row["stats"].update(min=1,max=7,mean=3.5)
        self.assertEqual(summary(py(row))["usable_entries"],1)

    def test_missing_or_non_elapsed_timer_not_compared(self):
        for timer in (None,"time.process_time","some_custom_timer"):
            r=compare(py(pyrow(timer=timer)),py(pyrow(timer=timer)),Decimal(10))
            self.assertEqual(r["compared_pairs"],0)
            self.assertEqual(r["unavailable_pairs"][0]["reason"],"pytest_elapsed_timer_unverified")
        with self.assertRaises(InputError):
            parse_snapshot({"benchmarks":[pyrow()]}, "pytest-benchmark", "cpu")

    def test_timer_aliases_match_different_elapsed_source_does_not(self):
        a=py(pyrow(timer="perf_counter"))
        self.assertEqual(compare(a,py(pyrow(timer="time.perf_counter")),Decimal(10))["compared_pairs"],1)
        r=compare(a,py(pyrow(timer="monotonic")),Decimal(10))
        self.assertEqual(r["unavailable_pairs"][0]["reason"],"incompatible_statistic_basis")

    def test_round_one_spread_unavailable(self):
        self.assertIsNone(summary(py(pyrow(rounds=1)))["entries"][0]["spread_seconds"])

    def test_duplicate_fullname_not_matched(self):
        r=compare(py(pyrow(),pyrow()),py(pyrow()),Decimal(10))
        self.assertEqual(r["compared_pairs"],0)
        self.assertEqual(r["ambiguous_identity_groups"],[{"before_slots":[1,2],"after_slots":[1]}])


class GoogleProducerTests(unittest.TestCase):
    def test_unit_conversion_exact_across_ns_us_ms_s(self):
        old=google(grow(val=1000,unit="ns",cpu=500))
        for val,unit in [(Decimal("1"),"us"),(Decimal("0.001"),"ms"),(Decimal("0.000001"),"s")]:
            r=compare(old,google(grow(val=val,unit=unit,cpu=0)),Decimal("0.01"))
            with self.subTest(unit=unit):
                self.assertEqual(r["within_threshold"],1)
                self.assertEqual(Decimal(r["pairs"][0]["change_percent"]),0)

    def test_clock_choice_isolated(self):
        b=google(grow(val=100,cpu=50),clock="cpu")
        h=google(grow(val=500,cpu=50),clock="cpu")
        self.assertEqual(compare(b,h,Decimal(10))["within_threshold"],1)
        with self.assertRaises(InputError):
            compare(b,google(grow(val=500,cpu=50)),Decimal(10))

    def test_repetition_median_of_averages_and_spread(self):
        rows=[grow(val=x,repeat=3,index=i) for i,x in enumerate((100,300,200))]
        s=summary(google(*rows))
        self.assertEqual(Decimal(s["entries"][0]["seconds"]),Decimal("200e-9"))
        self.assertEqual(Decimal(s["entries"][0]["spread_seconds"]),Decimal("100e-9"))
        self.assertEqual(s["entries"][0]["sample_count"],3)
        self.assertEqual(s["entries"][0]["statistic"],"google_repetition_median_of_averages")

    def test_aggregate_only_vs_iterations_comparable_cv_ignored(self):
        rows=[grow(val=x,repeat=3,index=i) for i,x in enumerate((100,300,200))]
        current=google(agg(value=Decimal("0.25"),unit="us"),
                       agg(kind="stddev",value=Decimal("0.10"),unit="us"),
                       agg(kind="cv",value=Decimal("0.42"),unit="us"))
        r=compare(google(*rows),current,Decimal(20))
        self.assertEqual(r["regression_candidates"],1)
        self.assertEqual(Decimal(r["pairs"][0]["change_percent"]),25)
        self.assertEqual(r["after"]["issues"]["non_time_aggregates_ignored"],1)
        self.assertEqual(r["after"]["issues"]["aggregate_only_benchmarks"],1)

    def test_even_median_matches_reported(self):
        rows=[grow(val=x,repeat=4,index=i) for i,x in enumerate((100,200,300,400))]
        s=summary(google(*rows,agg(value=250,repeat=4)))
        self.assertEqual(s["usable_entries"],1)
        self.assertEqual(Decimal(s["entries"][0]["seconds"]),Decimal("250e-9"))

    def test_inconsistent_reported_median_not_replaced(self):
        rows=[grow(val=x,repeat=3,index=i) for i,x in enumerate((100,200,300))]
        s=summary(google(*rows,agg(value=900)))
        self.assertEqual(s["usable_entries"],0)
        self.assertIn("inconsistent_google_median",s["issues"])

    def test_single_iteration_vs_median_not_matched_measure(self):
        a=google(grow())
        b=google(agg(value=1000))
        r=compare(a,b,Decimal(10))
        self.assertEqual(r["unavailable_pairs"][0]["reason"],"incompatible_statistic_basis")

    def test_incomplete_or_duplicate_repetitions(self):
        a=google(grow(repeat=3,index=0),grow(repeat=3,index=2))
        self.assertEqual(summary(a)["issues"]["incomplete_google_repetitions"],1)
        b=google(grow(repeat=2,index=0),grow(repeat=2,index=0))
        r=compare(b,google(grow()),Decimal(10))
        self.assertEqual(len(r["ambiguous_identity_groups"]),1)

    def test_duplicates_aggregate_and_mixed_declared_repeats(self):
        for rows in [(agg(),agg()),(grow(repeat=1),agg(repeat=3))]:
            with self.subTest(rows=rows):
                self.assertIn("ambiguous_google_rows",summary(google(*rows))["issues"])

    def test_unknown_unit_wrong_numbers_and_bad_index(self):
        for row in [grow(unit="minutes"),grow(val=-4),grow(val=True),grow(cpu="bad"),grow(repeat=2,index=2)]:
            with self.subTest(row=row),self.assertRaises(InputError):
                google(row)
        row=agg()
        row["aggregate_unit"]="bytes"
        with self.assertRaises(InputError):
            google(row)

    def test_missing_thread_count_and_distinct_thread_count(self):
        row=grow()
        del row["threads"]
        r=compare(google(row),google(row),Decimal(10))
        self.assertEqual(r["unavailable_pairs"][0]["reason"],"unavailable_google_thread_count")
        r=compare(google(grow(threads=1)),google(grow(threads=2)),Decimal(10))
        self.assertEqual((len(r["only_before"]),len(r["only_after"])),(1,1))

    def test_skipped_and_error_rows_unavailable(self):
        for flag in ("error_occurred","skipped"):
            row=grow()
            row[flag]=True
            row["error_message"]="PRIVATE_TOKEN"
            row["iterations"]=0
            self.assertEqual(summary(google(row))["usable_entries"],0)
            self.assertNotIn("PRIVATE_TOKEN",json.dumps(summary(google(row))))

    def test_complexity_and_rms_not_per_operation_timings(self):
        big=agg(kind="BigO")
        rms=agg(kind="RMS")
        for row in (big,rms):
            row.pop("real_time")
            row.pop("cpu_time")
        rms.pop("time_unit")
        rms["rms"]=Decimal(".01")
        big["big_o"]="N"
        big["real_coefficient"]=10
        r=summary(google(grow(),big,rms))
        self.assertEqual(r["usable_entries"],1)
        self.assertEqual(r["issues"]["non_time_aggregates_ignored"],2)


class ComparisonTests(unittest.TestCase):
    def test_threshold_inclusive_exact_and_display_rounding(self):
        a=py(pyrow(median=1))
        b=py(pyrow(median=Decimal("1.0999999999999999")))
        c=py(pyrow(median=Decimal("1.1")))
        self.assertEqual(compare(a,b,Decimal(10))["within_threshold"],1)
        self.assertEqual(compare(a,c,Decimal(10))["regression_candidates"],1)
        self.assertEqual(compare(a,py(pyrow(median=Decimal(".9"))),Decimal(10))["improvement_candidates"],1)
        self.assertEqual(compare(a,a,Decimal(0))["within_threshold"],1)

    def test_zero_baseline_undefined_not_infinite(self):
        r=compare(py(pyrow(median=0,spread=0)),py(pyrow()),Decimal(10))
        self.assertEqual(r["compared_pairs"],0)
        self.assertEqual(r["unavailable_pairs"][0]["reason"],"zero_baseline_percentage_undefined")

    def test_matching_exact_fully_qualified_identity(self):
        a=py(pyrow("a::test"),pyrow("b::test"))
        b=py(pyrow("b::test"),pyrow("c::test"))
        r=compare(a,b,Decimal(10))
        self.assertEqual(r["pairs"][0]["before_slot"],2)
        self.assertEqual(r["pairs"][0]["after_slot"],1)
        self.assertEqual([x["slot"] for x in r["only_before"]],[1])
        self.assertEqual([x["slot"] for x in r["only_after"]],[2])

    def test_descriptive_bands_not_statistical_confidence(self):
        a=py(pyrow(median=1,spread=0.5))
        b=py(pyrow(median=2,spread=0.6))
        r=compare(a,b,Decimal(10))
        self.assertEqual(r["pairs"][0]["variability"],"descriptive_spread_bands_overlap")
        self.assertEqual(r["regression_candidates"],1)
        self.assertIn("not confidence intervals",r["basis"])

    def test_reported_machine_context_values_never_exposed(self):
        secret="PRIVATE_MACHINE_X"
        a=py(pyrow(),machine={"python_version":secret,"machine":"x"})
        b=py(pyrow(),machine={"python_version":"3.13","foo":secret})
        r=compare(a,b,Decimal(10))
        self.assertEqual(r["machine_context"]["changed_fields"],["python_version"])
        self.assertEqual(r["machine_context"]["one_side_only_fields"],["machine"])
        self.assertNotIn(secret,json.dumps(r))

    def test_explicit_machine_context_drift_withholds_candidate_classification(self):
        first = py(pyrow("regressed", median=1, spread=0.5),
                   pyrow("improved", median=2), pyrow("unchanged", median=1),
                   machine={"python_version": "3.12"})
        second = py(pyrow("regressed", median=Decimal("1.16057"), spread=0.5),
                    pyrow("improved", median=1), pyrow("unchanged", median=1),
                    machine={"python_version": "3.13"})
        r = compare(first, second, Decimal(10))
        self.assertEqual(r["machine_context"]["status"], "changed")
        self.assertEqual(r["observed_pairs"], 3)
        self.assertEqual(r["compared_pairs"], 0)
        self.assertEqual(r["environment_drift_inconclusive"], 3)
        self.assertEqual((r["regression_candidates"], r["improvement_candidates"], r["within_threshold"]), (0,0,0))
        self.assertEqual(r["largest_regressions"]["count"], 0)
        self.assertEqual(r["largest_improvements"]["count"], 0)
        self.assertEqual(r["largest_environment_drift_observations"]["count"], 2)
        self.assertEqual(Decimal(r["pairs"][0]["change_percent"]), Decimal("16.057"))
        self.assertTrue(r["pairs"][0]["observed_effect_threshold_crossed"])
        self.assertEqual(r["pairs"][0]["variability"], "descriptive_spread_bands_overlap")
        self.assertEqual(r["pairs"][0]["state"], "environment_drift_inconclusive")
        from coverwhy_benchmarks import render_comparison
        text = render_comparison(r)
        self.assertIn("classification inconclusive", text)
        self.assertIn("16.057000%", text)

    def test_clock_reading_is_disclosed_but_is_not_a_machine_change(self):
        from coverwhy_benchmarks import render_comparison
        def machine(hz, **cpu):
            return {"cpu": {"brand_raw": "CPU A", "count": 4, "hz_actual": [hz, 0], "hz_advertised": [hz, 0],
                            "hz_actual_friendly": f"{hz} Hz", **cpu}, "machine": "x86_64"}
        def run(before, after):
            return compare(py(pyrow(median=1), machine=before), py(pyrow(median=2), machine=after), Decimal(10))
        r = run(machine(3100000001), machine(2400000002))
        self.assertEqual((r["regression_candidates"], r["environment_drift_inconclusive"]), (1, 0))
        context = r["machine_context"]
        self.assertEqual((context["status"], context["clock_readings"]), ("no_change_in_shared_metadata", "different"))
        text = render_comparison(r)
        self.assertIn("throttling", text)
        for value in ("3100000001", "2400000002"):
            self.assertNotIn(value, text + json.dumps(r))
        same = run(machine(3100000001), machine(3100000001))
        self.assertEqual(same["machine_context"]["clock_readings"], "same")
        self.assertNotIn("throttling", render_comparison(same))
        # Real processor differences stay inconclusive, whatever the clock says.
        for changed in ({"brand_raw": "CPU B"}, {"count": 8}, {"flags": ["avx2"]}):
            with self.subTest(changed=changed):
                r = run(machine(3100000001), machine(3100000001, **changed))
                self.assertEqual(r["machine_context"]["changed_fields"], ["cpu"])
                self.assertEqual((r["regression_candidates"], r["environment_drift_inconclusive"]), (0, 1))

    def test_clock_reading_alone_leaves_the_hardware_unknown(self):
        from coverwhy_benchmarks import render_comparison
        for extra in ({}, {"python_version": "3.12", "cpuinfo_version": [9, 0, 0]}):
            for second in (3100000001, 2400000002):
                with self.subTest(extra=extra, second=second):
                    a, b = ({"cpu": {"hz_actual": [hz, 0], **extra}, "machine": "x86_64"} for hz in (3100000001, second))
                    r = compare(py(pyrow(), machine=a), py(pyrow(), machine=b), Decimal(10))
                    self.assertEqual(r["machine_context"]["status"], "partial")
                    self.assertIn("same hardware is unknown", render_comparison(r))

    def test_google_clock_reading_is_not_a_machine_change(self):
        def run(**context):
            before = parse_snapshot({"benchmarks": [grow(val=100)], "context": {"num_cpus": 4, "mhz_per_cpu": 3100}},
                                    "google-benchmark")
            after = parse_snapshot({"benchmarks": [grow(val=200)], "context": context}, "google-benchmark")
            return compare(before, after, Decimal(10))
        r = run(num_cpus=4, mhz_per_cpu=2400)
        self.assertEqual(r["regression_candidates"], 1)
        self.assertEqual(r["machine_context"]["clock_readings"], "different")
        r = run(num_cpus=4)
        self.assertEqual((r["regression_candidates"], r["machine_context"]["clock_readings"]), (1, "recorded_fields_differ"))
        self.assertEqual(run(num_cpus=8, mhz_per_cpu=3100)["environment_drift_inconclusive"], 1)

    def test_clock_change_without_a_processor_name_or_caches_is_partial(self):
        from coverwhy_benchmarks import render_comparison
        def google(mhz, caches):
            return parse_snapshot({"benchmarks": [grow(val=mhz)], "context": {"num_cpus": 8, "caches": caches, "mhz_per_cpu": mhz}},
                                  "google-benchmark")
        def native(hz, **cpu):
            return py(pyrow(median=hz), machine={"cpu": {"arch": "X86_64", "bits": 64, "count": 8, "hz_actual": [hz, 0], **cpu}})
        cache = [{"type": "Data", "level": 1, "size": 32768, "num_sharing": 1}]
        named = {"brand_raw": "CPU A"}
        for name, a, b, status in (
            ("google no caches", google(2200, []), google(4400, []), "partial"),
            ("google caches", google(2200, cache), google(4400, cache), "no_change_in_shared_metadata"),
            ("google same clock", google(2200, []), google(2200, []), "no_change_in_shared_metadata"),
            ("unnamed", native(15), native(24), "partial"),
            ("empty name", native(15, brand_raw=""), native(24, brand_raw=""), "partial"),
            ("named", native(15, **named), native(24, **named), "no_change_in_shared_metadata"),
            ("cache size", native(15, l2_cache_size=1), native(24, l2_cache_size=1), "no_change_in_shared_metadata"),
            ("name on one side", native(15, **named), native(24), "changed"),
        ):
            with self.subTest(name=name):
                r = compare(a, b, Decimal(10))
                self.assertEqual(r["machine_context"]["status"], status)
                self.assertEqual("may come from different machines" in render_comparison(r), status != "no_change_in_shared_metadata")

    def test_google_context_drift_also_downgraded(self):
        before = parse_snapshot({"benchmarks":[grow(val=100)], "context":{"num_cpus":4}}, "google-benchmark")
        after = parse_snapshot({"benchmarks":[grow(val=125)], "context":{"num_cpus":8}}, "google-benchmark")
        r = compare(before, after, Decimal(10))
        self.assertEqual(r["environment_drift_inconclusive"], 1)
        self.assertEqual(r["regression_candidates"], 0)
        self.assertEqual(Decimal(r["pairs"][0]["change_percent"]), 25)

    def test_random_exact_percentage_crossings(self):
        rng=random.Random(2304)
        for _ in range(100):
            x=rng.randrange(1,1000)
            y=rng.randrange(1,1000)
            threshold=rng.randrange(1,100)
            a=google(grow(val=x))
            b=google(grow(val=y))
            r=compare(a,b,Decimal(threshold))
            expected=abs(y-x)*100>=x*threshold
            self.assertEqual(r["regression_candidates"]+r["improvement_candidates"],int(expected and x!=y))

    def test_top_twenty_ranked_and_identities_bounded(self):
        a=google(*(grow(name=str(i),val=1000) for i in range(41)))
        b=google(*(grow(name=str(i),val=1000+100*i) for i in range(41)))
        r=compare(a,b,Decimal(10))
        self.assertEqual(r["largest_regressions"]["count"],40)
        self.assertEqual(len(r["largest_regressions"]["rows"]),20)
        self.assertEqual(r["largest_regressions"]["rows"][0]["before_slot"],41)
        self.assertEqual(r["largest_regressions"]["rows"][-1]["before_slot"],22)

    def test_privacy_default_and_opt_in_control_escaping(self):
        secret="PRIVATE_BENCH_\x1b[31m"
        a=py(pyrow(secret))
        b=py(pyrow(secret,median=2))
        self.assertNotIn("PRIVATE_BENCH",json.dumps(compare(a,b,Decimal(10))))
        self.assertIn("PRIVATE_BENCH",json.dumps(compare(a,b,Decimal(10),True)))
        from coverwhy_benchmarks import render_comparison
        text=render_comparison(compare(a,b,Decimal(10),True))
        self.assertNotIn("\x1b",text)
        self.assertIn("\\u001b",text)


class CliTests(unittest.TestCase):
    def test_stdin_json_and_no_default_gate(self):
        cmd=[sys.executable,str(Path(__file__).with_name("coverwhy_benchmarks.py")),"--format","pytest-benchmark"]
        a=json.dumps({"benchmarks":[pyrow()]}).encode()
        b=json.dumps({"benchmarks":[pyrow(median=2)]}).encode()
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/"before.json"
            path.write_bytes(a)
            result=subprocess.run(cmd+[str(path),"-","--threshold","10","--json"],input=b,capture_output=True)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(json.loads(result.stdout)["regression_candidates"],1)
            fail=subprocess.run(cmd+[str(path),"-"],input=b,capture_output=True)
            self.assertEqual(fail.returncode,2)

    def test_safe_cli_error(self):
        payload=b'{"PRIVATE_TOKEN":broken}'
        result=subprocess.run([sys.executable,str(Path(__file__).with_name("coverwhy_benchmarks.py")),
                               "--format","pytest-benchmark","-"],input=payload,capture_output=True)
        self.assertEqual(result.returncode,2)
        self.assertNotIn(b"PRIVATE_TOKEN",result.stderr)
        self.assertNotIn(b"Traceback",result.stderr)

    def test_pipe_closed_no_shutdown_traceback(self):
        payload=json.dumps({"benchmarks":[pyrow()]}).encode()
        args=[sys.executable,str(Path(__file__).with_name("coverwhy_benchmarks.py")),
              "--format","pytest-benchmark","--json","-"]
        proc=subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        assert proc.stdout is not None
        proc.stdout.close()
        proc.stdout = None  # read end remains closed; do not start a reader thread on it
        _,err=proc.communicate(input=payload,timeout=10)
        self.assertEqual(proc.returncode,0,err)
        self.assertNotIn(b"BrokenPipeError",err)
        self.assertNotIn(b"Traceback",err)

    def test_windows_pipe_error_classification_is_not_general_output_success(self):
        import coverwhy_benchmarks as module
        with patch.object(module.os, "name", "nt"):
            err = OSError(errno.EINVAL, "simulated closed Windows CRT pipe")
            self.assertTrue(module._broken_stdout_error(err, True))
            self.assertFalse(module._broken_stdout_error(err, False))
            self.assertFalse(module._broken_stdout_error(OSError(errno.ENOSPC, "disk full"), True))
        self.assertTrue(module._broken_stdout_error(BrokenPipeError(errno.EPIPE, "closed"), False))

    def test_failed_buffer_is_quarantined_even_when_redirect_does_not_fix_it(self):
        import coverwhy_benchmarks as module
        stale = Mock()
        stale.fileno.return_value = 1
        stale.flush.side_effect = OSError(errno.EINVAL, "simulated persistent Windows buffer")
        stale.close.side_effect = OSError(errno.EINVAL, "simulated bad handle")
        sink = Mock()
        sink.fileno.return_value = 9
        with patch.object(module.sys, "stdout", stale), patch.object(module.sys, "__stdout__", stale), \
                patch("coverwhy_safe_output.open", return_value=sink, create=True), \
                patch.object(module.os, "dup2") as redirect:
            module._discard_failed_stdout()
            redirect.assert_called_once_with(9, 1)
            stale.flush.assert_called_once()
            stale.close.assert_called_once()
            self.assertIs(module.sys.stdout, sink)
            self.assertIs(module.sys.__stdout__, sink)

    def test_ordinary_output_failure_remains_error(self):
        import coverwhy_benchmarks as module
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "saved.json"
            path.write_text(json.dumps({"benchmarks":[pyrow()]}))
            # Python 3.14 argparse probes stdout's real descriptor for color
            # support before reaching the deliberately failing report write.
            broken = Mock(spec=io.TextIOBase)
            broken.fileno.return_value = 1
            broken.isatty.return_value = False
            broken.encoding = "utf-8"
            broken.write.side_effect = OSError(errno.ENOSPC, "simulated full output")
            with patch.object(module.sys, "stdout", broken), patch.object(module.sys, "stderr", io.StringIO()) as errors, \
                    patch.object(module, "_stdout_is_pipe", return_value=False), \
                    patch.object(module, "_discard_failed_stdout") as discard:
                code = module.main(["--format", "pytest-benchmark", str(path)])
                self.assertEqual(code, 2)
                self.assertIn("Cannot write report output", errors.getvalue())
                discard.assert_called_once()


if __name__ == "__main__":
    unittest.main()
