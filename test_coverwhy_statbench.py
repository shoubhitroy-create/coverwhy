"""Native repeated-run producer contracts and hostile evidence checks."""
from decimal import Decimal
from pathlib import Path
import errno
import io
import json
import random
import statistics
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from coverwhy_statbench import (
    InputError, MAX_BYTES, analyze_benchstat, assess_environment, compare_hyperfine,
    hyperfine_summary, parse_benchstat, parse_hyperfine, parse_json, read_saved,
)

EXAMPLES=Path(__file__).parent/"examples"/"statbench"


def csv_table(*rows,unit="sec/op"):
    return (f",old,,new,,,\n,{unit},CI,{unit},CI,vs base,P\n"+"\n".join(rows)+"\n").encode()


def env(change=None):
    a={"benchmark":"x","cpu":"cpu","toolchain":"go 1","config":"bench config"}
    b={**a}
    if change is not None:
        b[change]="different"
    return {"before":a,"after":b}


def result(name="command PRIVATE",times=None,codes=None,params=None):
    if times is None:
        times=[1,2,2,3,3,4]
    if codes is None:
        codes=[0]*len(times)
    row={"command":name,"times":times,"exit_codes":codes,
         "mean":statistics.mean(times),"median":statistics.median(times),
         "min":min(times),"max":max(times),"stddev":statistics.stdev(times) if len(times)>1 else None,
         "user":0.01,"system":0.001}
    if params is not None:
        row["parameters"]=params
    return row


def h(*rows):
    return parse_hyperfine({"results":list(rows)})


class InputTests(unittest.TestCase):
    def test_duplicate_invalid_large_or_deep_json(self):
        for raw in (b'{"x":1,"x":2}',b'{"x":NaN}',b'{"x":Infinity}',b'{"x":1e9999}',
                    b'['*65+b']'*65,b'\xff',b'{"x":}',b'{"x":9999999999999999999999999}'):
            with self.subTest(raw=raw[:40]),self.assertRaises(InputError):
                parse_json(raw)
        with self.assertRaises(InputError):
            parse_json(b" "*(MAX_BYTES+1))
        with self.assertRaises(InputError):
            parse_benchstat(b" "*(MAX_BYTES+1))

    def test_regular_local_file_only(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/"native.csv"
            path.write_bytes(csv_table("A,1,0%,2,0%,+100.00%,p=0.001 n=10"))
            self.assertEqual(read_saved(str(path)),path.read_bytes())
            for bad in ("https://example.test",str(Path(temp)),str(Path(temp)/"missing")):
                with self.subTest(bad=bad),self.assertRaises(InputError):
                    read_saved(bad)
            link=Path(temp)/"link"
            try:
                link.symlink_to(path)
            except OSError:
                return
            with self.assertRaises(InputError):
                read_saved(str(link))


class BenchstatTests(unittest.TestCase):
    def test_real_native_csv_three_metrics(self):
        data=parse_benchstat((EXAMPLES/"benchstat-demo.csv").read_bytes())
        self.assertEqual(data.supported_tables,3)
        self.assertEqual(data.skipped_geomeans,3)
        r=analyze_benchstat(data,Decimal(15),Decimal(".05"),True,env())
        self.assertEqual(r["disposition_counts"]["trusted_p_effect_increase_advisory"],3)
        self.assertEqual(set(r["metric_rankings"]),{"time_per_operation","allocated_bytes_per_operation","allocations_per_operation"})

    def test_default_no_trust_no_advisory(self):
        raw=csv_table("A,1,2%,2,2%,+100.00%,p=0.001 n=10")
        r=analyze_benchstat(parse_benchstat(raw),Decimal(10),context=env())
        self.assertEqual(r["records"][0]["disposition"],"observed_increase_no_significance_claim")
        self.assertNotIn("trusted_p_effect_increase_advisory",r["disposition_counts"])

    def test_opt_in_requires_context_and_drift_overrides_both_thresholds(self):
        data=parse_benchstat(csv_table("A,1,2%,2,2%,+100.00%,p=0.001 n=10"))
        r=analyze_benchstat(data,Decimal(10),Decimal(".05"),True)
        self.assertEqual(r["environment"]["status"],"unverified")
        self.assertEqual(r["records"][0]["disposition"],"observed_increase_no_significance_claim")
        for key in ("benchmark","cpu","toolchain","config"):
            with self.subTest(key=key):
                r=analyze_benchstat(data,Decimal(10),Decimal(".05"),True,env(key))
                self.assertEqual(r["records"][0]["disposition"],"environment_drift_inconclusive")
                self.assertEqual(r["environment"]["changed_fields"],[key])

    def test_synthetic_compiler_drift_counterexample(self):
        # Illustrates a reported 16.057% change under differing toolchains,
        # not a reproduction of any external project's benchmark artifacts.
        raw=csv_table("A,1,1%,1.16057,1%,+16.06%,p=0.001 n=10")
        r=analyze_benchstat(parse_benchstat(raw),Decimal(10),Decimal(".05"),True,env("toolchain"))
        self.assertEqual(Decimal(r["records"][0]["change_percent"]),Decimal("16.057"))
        self.assertEqual(r["records"][0]["disposition"],"environment_drift_inconclusive")

    def test_p_rounding_bound_not_exact_zero(self):
        data=parse_benchstat(csv_table("A,1,2%,2,2%,+100.00%,p=0.000 n=10"))
        r=analyze_benchstat(data,Decimal(10),Decimal(".0005"),True,env())
        self.assertEqual(r["records"][0]["reported_p"],"0.000")
        self.assertEqual(Decimal(r["records"][0]["p_rounding_upper_bound"]),Decimal(".0005"))
        self.assertEqual(r["records"][0]["disposition"],"observed_increase_no_significance_claim")

    def test_p_near_alpha_conservative(self):
        d=parse_benchstat(csv_table("A,1,1%,2,1%,+100.00%,p=0.050 n=10"))
        for alpha in (Decimal(".05"),Decimal(".0504"),Decimal(".0505")):
            r=analyze_benchstat(d,Decimal(10),alpha,True,env())
            self.assertEqual(r["records"][0]["disposition"],"observed_increase_no_significance_claim")

    def test_missing_p_and_suppressed_delta_never_advisory(self):
        raw=csv_table("A,1,2%,2,2%,+100.00%,n=10","B,1,2%,2,2%,~,p=0.001 n=10")
        r=analyze_benchstat(parse_benchstat(raw),Decimal(10),Decimal(".05"),True,env())
        self.assertEqual(r["records"][0]["reported_p"],None)
        self.assertEqual(r["records"][1]["producer_delta_state"],"producer_suppressed")
        self.assertEqual(r["disposition_counts"]["observed_increase_no_significance_claim"],2)
        self.assertEqual(Decimal(r["records"][1]["change_percent"]),100)

    def test_insufficient_counts_or_ci_no_advisory(self):
        raw=csv_table("A,1,∞,2,∞,+100.00%,p=0.000 n=3+4",
                      "B,1,∞,2,∞,+100.00%,p=0.000 n=10",
                      "C,1,2%,2,2%,+100.00%,p=0.000 n=6+5")
        r=analyze_benchstat(parse_benchstat(raw),Decimal(10),Decimal(".05"),True,env())
        self.assertEqual(r["disposition_counts"]["insufficient_repeated_samples"],3)
        self.assertEqual(r["records"][0]["after_samples"],4)

    def test_unequal_counts_and_one_sided_rows(self):
        raw=csv_table("A,1,2%,2,2%,+100.00%,p=0.001 n=8+7","Old,3,∞","New,,,4,∞")
        r=analyze_benchstat(parse_benchstat(raw),Decimal(10))
        self.assertEqual((r["records"][0]["before_samples"],r["records"][0]["after_samples"]),(8,7))
        self.assertEqual(r["disposition_counts"]["only_before"],1)
        self.assertEqual(r["disposition_counts"]["only_after"],1)

    def test_duplicate_names_within_table_ambiguous(self):
        row="A,1,2%,2,2%,+100.00%,p=0.001 n=10"
        r=analyze_benchstat(parse_benchstat(csv_table(row,row)),Decimal(10),Decimal(".05"),True,env())
        self.assertEqual(r["disposition_counts"]["ambiguous_identity"],2)
        self.assertEqual(r["metric_rankings"]["time_per_operation"]["increase_count"],0)

    def test_unsupported_throughput_table_not_conflated(self):
        r=analyze_benchstat(parse_benchstat(csv_table("A,1,2%,2,2%,+100.00%,p=0.001 n=10",unit="MB/s")),
                            Decimal(10))
        self.assertEqual(r["unsupported_tables"],1)
        self.assertEqual(r["records"],[])

    def test_zero_baseline_and_inconsistent_delta_rejected(self):
        r=analyze_benchstat(parse_benchstat(csv_table("A,0,0%,2,0%,?,p=0.001 n=10")),Decimal(10))
        self.assertEqual(r["records"][0]["disposition"],"zero_baseline_percentage_undefined")
        for row in ("A,1,2%,2,2%,+10.00%,p=0.001 n=10","A,0,0%,2,0%,+100.00%,p=0.001 n=10",
                    "A,1,2%,2,2%,+100.00%,p=1.001 n=10","A,1,2%,2,2%,+100.00%,p=0.001 n=0",
                    "A,-1,2%,2,2%,+100.00%,p=0.001 n=10","A,NaN,2%,2,2%,+100.00%,p=0.001 n=10"):
            with self.subTest(row=row),self.assertRaises(InputError):
                parse_benchstat(csv_table(row))

    def test_incompatible_columns_and_more_than_two_rejected(self):
        for raw in (b",old,,new,,,\n,sec/op,CI,B/op,CI,vs base,P\n",
                    b"wrong\n",b",one,,two,,,three,,,\n",b",old,,new,,,\n"):
            with self.subTest(raw=raw),self.assertRaises(InputError):
                parse_benchstat(raw)

    def test_units_convert_time_exact_and_keep_allocations_distinct(self):
        r=analyze_benchstat(parse_benchstat(csv_table("A,1000,2%,1250,2%,+25.00%,p=0.001 n=10",unit="ns/op")),
                            Decimal(10))
        row=r["records"][0]
        self.assertEqual(row["unit"],"s/op")
        self.assertEqual(Decimal(row["before"]),Decimal("0.000001"))
        self.assertEqual(Decimal(row["change_percent"]),25)


class HyperfineTests(unittest.TestCase):
    def test_native_real_exports_checked_from_samples(self):
        a=parse_hyperfine(parse_json((EXAMPLES/"hyperfine-before.json").read_bytes()))
        b=parse_hyperfine(parse_json((EXAMPLES/"hyperfine-after.json").read_bytes()))
        r=compare_hyperfine(a,b,Decimal(10))
        self.assertEqual(len(r["records"]),1)
        self.assertEqual(r["records"][0]["before"]["samples"],7)
        self.assertIsNone(r["records"][0]["reported_p"])

    def test_robust_median_iqr_sample_stddev(self):
        r=hyperfine_summary(h(result(times=[1,2,3,4,5,6,100])))
        row=r["records"][0]
        self.assertEqual(Decimal(row["median_seconds"]),4)
        self.assertEqual(Decimal(row["iqr_seconds"]),3)
        self.assertEqual(row["samples"],7)
        self.assertNotIn("PRIVATE",json.dumps(r))

    def test_synthetic_outlier_in_mean_not_median(self):
        a=h(result(times=[1,1,1,1,1,1,1]))
        b=h(result(times=[1,1,1,1,1,1,100]))
        r=compare_hyperfine(a,b,Decimal(10),env())
        self.assertEqual(r["records"][0]["disposition"],"within_effect_threshold")
        self.assertEqual(Decimal(r["records"][0]["change_percent"]),0)

    def test_single_run_and_failed_run_not_significant(self):
        a=h(result(times=[1]))
        b=h(result(times=[2]))
        r=compare_hyperfine(a,b,Decimal(10),env())
        self.assertEqual(r["records"][0]["disposition"],"insufficient_repeated_samples")
        c=h(result(times=[1]*6,codes=[0,0,0,1,0,0]))
        d=compare_hyperfine(c,h(result(times=[2]*6)),Decimal(10),env())
        self.assertEqual(d["records"][0]["disposition"],"nonzero_exit_samples_inconclusive")
        self.assertIsNone(d["records"][0]["change_percent"])

    def test_cpu_changes_do_not_change_wall_comparison(self):
        a=result(times=[1]*6)
        b=result(times=[1]*6)
        b["user"]=100
        b["system"]=10
        r=compare_hyperfine(h(a),h(b),Decimal(10))
        self.assertEqual(r["records"][0]["disposition"],"within_effect_threshold")
        self.assertEqual(r["records"][0]["unit"],"s/run")

    def test_identity_exact_labels_and_parameter_values(self):
        a=h(result("same",params={"n":"1"}),result("same",params={"n":"2"}))
        b=h(result("same",params={"n":"2"}),result("renamed",params={"n":"1"}))
        r=compare_hyperfine(a,b,Decimal(10))
        self.assertEqual(r["disposition_counts"]["only_before"],1)
        self.assertEqual(r["disposition_counts"]["only_after"],1)
        matched=[x for x in r["records"] if x["before"] and x["after"]]
        self.assertEqual((matched[0]["before_slot"],matched[0]["after_slot"]),(2,1))

    def test_duplicate_identity_ambiguous(self):
        r=compare_hyperfine(h(result(),result()),h(result()),Decimal(10))
        self.assertEqual(r["records"],[])
        self.assertEqual(r["ambiguous_identity_groups"],[{"before_slots":[1,2],"after_slots":[1]}])

    def test_missing_invalid_or_inconsistent_samples(self):
        for changes in ({"mean":99},{"median":99},{"min":0},{"max":99},{"stddev":99},{"exit_codes":[0]},
                      {"times":[]},{"unit":"ms"},{"exit_codes":[True]*6},{"times":[-1]*6}):
            with self.subTest(changes=changes),self.assertRaises(InputError):
                h({**result(),**changes})

    def test_exact_randomized_threshold_direction(self):
        rng=random.Random(250)
        for _ in range(100):
            x=rng.randrange(1,100)
            y=rng.randrange(1,100)
            limit=rng.randrange(1,100)
            a=h(result(times=[x]*6)); b=h(result(times=[y]*6))
            r=compare_hyperfine(a,b,Decimal(limit))["records"][0]
            want=("increase" if y>x else "decrease") if abs(y-x)*100>=x*limit and x!=y else "within_threshold"
            self.assertEqual(r["direction"],want)
            self.assertIsNone(r["reported_p"])


class ContextCliTests(unittest.TestCase):
    def test_private_environment_values_never_echoed(self):
        x=env()
        x["before"]["cpu"]="PRIVATE_CPU"
        r=assess_environment(x)
        self.assertEqual(r["changed_fields"],["cpu"])
        self.assertNotIn("PRIVATE_CPU",json.dumps(r))

    def test_cli_no_default_gate_and_trust_alpha_validation(self):
        args=[sys.executable,str(Path(__file__).with_name("coverwhy_statbench.py")),
              "--format","benchstat","--effect-threshold","10","--json"]
        payload=csv_table("A,1,2%,2,2%,+100.00%,p=0.001 n=10")
        p=subprocess.run(args+["-"],input=payload,capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertEqual(json.loads(p.stdout)["records"][0]["disposition"],"observed_increase_no_significance_claim")
        p=subprocess.run(args+["--trust-p-values","-"],input=payload,capture_output=True)
        self.assertEqual(p.returncode,2)

    def test_error_redacts_raw_cells_or_commands(self):
        p=subprocess.run([sys.executable,str(Path(__file__).with_name("coverwhy_statbench.py")),
                          "--format","hyperfine","-"],input=b'{"SECRET_TOKEN":broken}',capture_output=True)
        self.assertEqual(p.returncode,2)
        self.assertNotIn(b"SECRET_TOKEN",p.stderr)
        self.assertNotIn(b"Traceback",p.stderr)

    def test_pipe_closed(self):
        args=[sys.executable,str(Path(__file__).with_name("coverwhy_statbench.py")),
              "--format","hyperfine","--json","-"]
        proc=subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        assert proc.stdout is not None
        proc.stdout.close()
        proc.stdout = None  # read end remains closed; do not start a reader thread on it
        _,err=proc.communicate(input=json.dumps({"results":[result()]}).encode(),timeout=10)
        self.assertEqual(proc.returncode,0,err)
        self.assertNotIn(b"BrokenPipeError",err)
        self.assertNotIn(b"Traceback",err)


    def test_windows_pipe_error_classification_is_not_general_output_success(self):
        import coverwhy_statbench as module
        with patch.object(module.os, "name", "nt"):
            err = OSError(errno.EINVAL, "simulated closed Windows CRT pipe")
            self.assertTrue(module._broken_stdout_error(err, True))
            self.assertFalse(module._broken_stdout_error(err, False))
            self.assertFalse(module._broken_stdout_error(OSError(errno.ENOSPC, "disk full"), True))
        self.assertTrue(module._broken_stdout_error(BrokenPipeError(errno.EPIPE, "closed"), False))

    def test_failed_buffer_is_quarantined_even_when_redirect_does_not_fix_it(self):
        import coverwhy_statbench as module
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
        import coverwhy_statbench as module
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "saved.json"
            path.write_text(json.dumps({"results":[result()]}))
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
                code = module.main(["--format", "hyperfine", str(path)])
                self.assertEqual(code, 2)
                self.assertIn("Cannot write report output", errors.getvalue())
                discard.assert_called_once()


if __name__=="__main__":
    unittest.main()
