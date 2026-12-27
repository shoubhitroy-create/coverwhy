"""Execution receipt and advisory command-contract regression tests."""
import errno
import hashlib
import io
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock,patch

from coverwhy_command_changes import (
    InputError,MAX_CASES,MAX_STREAM_BYTES,MAX_STREAM_LINES,
    _text,compare,parse_contract,parse_receipt,
)
from job_health import InputError as JsonInputError,parse_json

SCRIPT=Path(__file__).with_name("coverwhy_command_changes.py")


def stream(text="",complete=True):
    return {"text":text,"complete":complete}


def case(id_="PRIVATE-Case",input_id="PRIVATE-Input",code=0,stdout="same\n",stderr="",termination=None,
         stdout_complete=True,stderr_complete=True):
    return {"case_id":id_,"input_id":input_id,
            "termination":{"kind":"exited","code":code} if termination is None else termination,
            "stdout":None if stdout is None else stream(stdout,stdout_complete),
            "stderr":None if stderr is None else stream(stderr,stderr_complete)}


def receipt(*rows,command="PRIVATE-Command",scope="PRIVATE-Scope",complete=True):
    return {"version":1,"command_id":command,"scope_id":scope,"cases_complete":complete,"cases":list(rows)}


def contract(*rows,command="PRIVATE-Command",scope="PRIVATE-Scope"):
    return {"version":1,"command_id":command,"scope_id":scope,"cases":list(rows)}


def rule(id_="PRIVATE-Case",input_id="PRIVATE-Input",**expectations):
    return {"case_id":id_,"input_id":input_id,**expectations}


def c(a,b,contract_=None,**options):
    return compare(parse_receipt(a),parse_receipt(b),parse_contract(contract_) if contract_ is not None else None,**options)


class ParserTests(unittest.TestCase):
    def test_duplicate_cases_and_strict_fields(self):
        for obj in (receipt(case(),case()),receipt({**case(),"command_line":"PRIVATE-COMMAND"}),
                    {**receipt(case()),"execute":True},{**receipt(case()),"version":True},
                    {**receipt(case()),"cases_complete":"true"},receipt({**case(),"case_id":""})):
            with self.subTest(obj=obj),self.assertRaises(InputError) as cm:
                parse_receipt(obj)
            self.assertNotIn("PRIVATE",str(cm.exception))
        for raw in (b'{"version":1,"version":1}',b'{"x":NaN}',b"["*65+b"]"*65):
            with self.assertRaises(JsonInputError): parse_json(raw)

    def test_invalid_termination_and_nonzero_not_inferred_signal(self):
        for term in ({"kind":"exited","code":True},{"kind":"exited","code":1.2},{"kind":"exited","code":2**32},
                     {"kind":"signal","signal":0},{"kind":"signal","signal":True},{"kind":"timeout","code":124},
                     {"kind":"signal","code":137},{"kind":"unsafe","command":"PRIVATE"}):
            with self.assertRaises(InputError):
                parse_receipt(receipt(case(termination=term)))
        # Explicit negative/137 values in an exited receipt remain exit codes.
        for code in (-9,137,0xC0000005):
            r=parse_receipt(receipt(case(code=code))).cases["PRIVATE-Case"].termination
            self.assertEqual(r.kind,"exited")
            self.assertEqual(r.outcome,"exit_nonzero")
            self.assertIsNone(r.signal)
        with self.assertRaises(InputError):
            parse_receipt(receipt(case(termination={"kind":"not_run"})))
        r=parse_receipt(receipt(case(termination={"kind":"not_run"},stdout=None,stderr=None)))
        self.assertEqual(r.cases["PRIVATE-Case"].termination.outcome,"not_run")

    def test_stream_limits_unicode_and_partial_shape(self):
        for stdout in ("x"*(MAX_STREAM_BYTES+1),"é"*(MAX_STREAM_BYTES//2+1),"\r"*(MAX_STREAM_LINES+1),"\ud800"):
            with self.assertRaises(InputError): parse_receipt(receipt(case(stdout=stdout)))
        for bad in ("raw",{"text":"x"},{"complete":False,"text":1},{"complete":"true","text":"x"}):
            row=case(); row["stdout"]=bad
            with self.assertRaises(InputError): parse_receipt(receipt(row))
        with self.assertRaises(InputError):
            parse_receipt(receipt(*(case(str(i)) for i in range(MAX_CASES+1))))
        with patch("coverwhy_command_changes.MAX_CAPTURE_BYTES",5):
            with self.assertRaises(InputError): parse_receipt(receipt(case(stdout="123456")))

    def test_contract_rejects_regex_commands_ambiguous_and_invalid_rules(self):
        for spec in (
            contract(rule(stdout={"regex":".*"})),contract(rule(stdout={"text":"x","sha256":"0"*64})),
            contract(rule(stdout={"sha256":"invalid"})),contract(rule(stdout={"text":"x","normalize_newlines":"yes"})),
            contract(rule(termination={"kind":"unknown"})),contract(rule()),contract(rule(stdout={"text":"x"}),rule(stdout={"text":"y"})),
            contract(rule(termination={"kind":"not_run"},stdout={"text":""})),
            contract(rule(stdout={"text":"PRIVATE","execute":"echo"})),
        ):
            with self.subTest(spec=spec),self.assertRaises(InputError) as cm: parse_contract(spec)
            self.assertNotIn("PRIVATE",str(cm.exception))


class BehaviorTests(unittest.TestCase):
    def test_equal_exit_zero_total_hides_two_opposing_cases(self):
        a=receipt(case("one",code=0),case("two",code=5))
        b=receipt(case("two",code=0),case("one",code=4))
        r=c(a,b)
        self.assertTrue(r["equal_exit_zero_totals_with_opposite_paired_transitions"])
        counts=r["counts"]
        self.assertEqual((counts["paired_cases"],counts["exit_zero_to_nonzero"],counts["exit_nonzero_to_zero"]),(2,1,1))
        self.assertEqual(counts["stdout_exact_changed_cases"],0)
        self.assertFalse(r["cases"][0]["termination_comparison"]["exact_termination_equal"])
        self.assertTrue(r["cases"][0]["stdout_comparison"]["complete_sha256_equal"])
        self.assertEqual(r["cases"][0]["after"]["position"],2)

    def test_equal_exit_zero_total_hides_a_crash_or_timeout(self):
        for term in ({"kind":"signal","signal":11},{"kind":"timeout"},{"kind":"cancelled"}):
            with self.subTest(term=term):
                failed,passed=case("one",termination=term),case("one")
                r=c(receipt(passed,case("two",code=1)),receipt(failed,case("two")))
                self.assertTrue(r["equal_exit_zero_totals_with_opposite_paired_transitions"])
                self.assertEqual((r["counts"]["exit_zero_to_nonzero"],r["counts"]["exit_nonzero_to_zero"]),(0,1))
                self.assertIn("1 left exit zero, 1 reached it",_text(r))
                r=c(receipt(failed,case("two")),receipt(passed,case("two",code=1)))
                self.assertTrue(r["equal_exit_zero_totals_with_opposite_paired_transitions"])

    def test_no_opposite_exit_zero_claim_without_two_known_moves(self):
        unknown=case("one",termination={"kind":"unknown"})
        for before,after in (((case("one"),case("two",code=1)),(unknown,case("two"))),
                             ((case("one"),case("two",code=1)),(case("one",code=1),case("two",termination={"kind":"timeout"}))),
                             ((case("one"),case("two",code=1)),(case("one"),case("two",termination={"kind":"timeout"})))):
            r=c(receipt(*before),receipt(*after))
            self.assertFalse(r["equal_exit_zero_totals_with_opposite_paired_transitions"])

    def test_distinguish_exit_signal_timeout_and_cancellation_same_output(self):
        a=receipt(case("one",code=137),case("two",termination={"kind":"signal","signal":9}),
                  case("three",termination={"kind":"timeout"}),case("four",code=1))
        b=receipt(case("one",termination={"kind":"signal","signal":9}),case("two",termination={"kind":"cancelled"}),
                  case("three",code=124),case("four",code=6))
        r=c(a,b)
        self.assertEqual(r["counts"]["termination_changed_cases"],4)
        self.assertEqual(r["counts"]["stdout_exact_changed_cases"],0)
        self.assertEqual(r["cases"][0]["termination_comparison"]["outcome_transition"],"exit_nonzero_to_signal")
        self.assertEqual(r["cases"][1]["termination_comparison"]["outcome_transition"],"signal_to_cancelled")
        self.assertEqual(r["cases"][2]["termination_comparison"]["outcome_transition"],"timeout_to_exit_nonzero")
        self.assertTrue(r["cases"][3]["termination_comparison"]["exit_code_changed"])

    def test_unknown_not_clean_and_absent_case_not_deleted(self):
        a=receipt(case("one"),case("two",termination={"kind":"unknown"},stdout=None,stderr=None),complete=False)
        b=receipt(case("two"),case("three"),complete=False)
        r=c(a,b)
        self.assertEqual(r["counts"]["only_before_receipt"],1)
        self.assertEqual(r["counts"]["only_after_receipt"],1)
        self.assertEqual(r["counts"]["paired_cases"],1)
        self.assertIsNone(r["cases"][1]["termination_comparison"]["exact_termination_equal"])
        self.assertEqual(r["cases"][1]["stdout_comparison"]["status"],"capture_unavailable")
        self.assertFalse(r["equal_exit_zero_totals_with_opposite_paired_transitions"])

    def test_scope_and_input_mismatch_abstain(self):
        a=receipt(case(code=0))
        b=receipt(case(code=1),scope="OTHER-SCOPE")
        r=c(a,b)
        self.assertEqual(r["counts"]["scope_conflict_cases"],1)
        self.assertEqual(r["counts"]["termination_changed_cases"],0)
        self.assertIsNone(r["cases"][0]["stdout_comparison"])
        r=c(a,receipt(case(input_id="OTHER-INPUT",code=1)))
        self.assertEqual(r["counts"]["input_conflict_cases"],1)
        self.assertEqual(r["counts"]["paired_cases"],0)
        self.assertIsNone(r["cases"][0]["termination_comparison"])

    def test_stderr_appearance_warning_prefix_and_stdout_independence(self):
        a=receipt(case("one",stderr=""),case("two",stderr="warning: old\n"),case("three",stdout="a"))
        b=receipt(case("one",stderr="warning: new\nPRIVATE\n"),case("two",stderr=""),case("three",stdout="b"))
        r=c(a,b)
        self.assertEqual(r["counts"]["stdout_exact_changed_cases"],1)
        self.assertEqual(r["counts"]["stderr_exact_changed_cases"],2)
        self.assertEqual(r["counts"]["new_stderr_output_cases"],1)
        self.assertEqual(r["counts"]["stderr_output_disappeared_cases"],1)
        self.assertEqual(r["counts"]["stderr_warning_prefix_increased_cases"],1)
        output=r["cases"][0]["stderr_comparison"]
        self.assertEqual(output["observed_lf_line_delta"],2)
        self.assertEqual(output["observed_warning_prefix_line_delta"],1)
        self.assertNotIn("PRIVATE",json.dumps(r))

    def test_same_line_count_and_size_can_hide_content_change(self):
        a=receipt(case(stdout="start\nabc\nend\n"))
        b=receipt(case(stdout="start\nxzy\nend\n"))
        row=c(a,b)["cases"][0]["stdout_comparison"]
        self.assertEqual((row["observed_utf8_byte_delta"],row["observed_lf_line_delta"]),(0,0))
        self.assertFalse(row["complete_sha256_equal"])
        self.assertEqual(row["complete_record_window"],{
            "common_prefix_lf_records":1,"common_suffix_lf_records":1,
            "before_middle_records":1,"after_middle_records":1,
            "first_differing_before_line":2,"first_differing_after_line":2})
        insertion=c(a,receipt(case(stdout="start\nabc\nend\nnew\n")))["cases"][0]["stdout_comparison"]
        self.assertIsNone(insertion["complete_record_window"]["first_differing_before_line"])
        self.assertEqual(insertion["complete_record_window"]["first_differing_after_line"],4)
        final_newline=c(receipt(case(stdout="a\n")),receipt(case(stdout="a")))["cases"][0]["stdout_comparison"]
        self.assertEqual(final_newline["complete_record_window"]["first_differing_after_line"],1)

    def test_partial_equal_retained_bytes_do_not_establish_full_equality(self):
        a=receipt(case(stdout="prefix\n",stderr="",stdout_complete=False,stderr_complete=False))
        b=receipt(case(stdout="prefix\n",stderr="warning: new\n"))
        r=c(a,b)
        self.assertEqual(r["counts"]["partial_or_missing_stream_cases"],1)
        self.assertEqual(r["counts"]["new_stderr_output_cases"],0)
        self.assertEqual(r["counts"]["stderr_warning_prefix_increased_cases"],0)
        self.assertTrue(r["cases"][0]["stdout_comparison"]["retained_sha256_equal"])
        self.assertIsNone(r["cases"][0]["stdout_comparison"]["complete_sha256_equal"])
        self.assertIsNone(r["cases"][0]["stdout_comparison"]["complete_record_window"])
        self.assertIsNone(r["cases"][0]["stderr_comparison"]["complete_output_appeared"])
        self.assertEqual(r["cases"][0]["stderr_comparison"]["observed_warning_prefix_line_delta"],1)

    def test_whitespace_normalization_opt_in_preserves_exact_difference(self):
        a=receipt(case(stdout="  α \t\r\nline\r\n"))
        b=receipt(case(stdout="  α\nline\n"))
        strict=c(a,b)
        self.assertFalse(strict["cases"][0]["stdout_comparison"]["complete_sha256_equal"])
        self.assertIsNone(strict["cases"][0]["stdout_comparison"]["complete_normalized_sha256_equal"])
        normalized=c(a,b,normalize_newlines=True,trim_trailing_space=True)
        self.assertTrue(normalized["cases"][0]["stdout_comparison"]["exact_changed_but_normalized_equal"])
        self.assertEqual(normalized["counts"]["stdout_normalized_only_cases"],1)
        self.assertEqual(normalized["counts"]["stdout_exact_changed_cases"],1)
        for changed in ("α\nline\n","  α\nline","  α\nline\n\n","  β\nline\n"):
            r=c(a,receipt(case(stdout=changed)),normalize_newlines=True,trim_trailing_space=True)
            self.assertFalse(r["cases"][0]["stdout_comparison"]["complete_normalized_sha256_equal"])
        self.assertFalse(c(a,b,normalize_newlines=True)["cases"][0]["stdout_comparison"]["complete_normalized_sha256_equal"])

    def test_long_nontrailing_whitespace_remains_linear_and_significant(self):
        text=" "*200_000+"x \r\n"
        a=receipt(case(stdout=text))
        b=receipt(case(stdout=" "*200_000+"x\n"))
        r=c(a,b,normalize_newlines=True,trim_trailing_space=True)
        self.assertTrue(r["cases"][0]["stdout_comparison"]["exact_changed_but_normalized_equal"])
        other=receipt(case(stdout="x\n"))
        self.assertFalse(c(a,other,normalize_newlines=True,trim_trailing_space=True)["cases"][0]["stdout_comparison"]["complete_normalized_sha256_equal"])

    def test_random_case_partition(self):
        rng=random.Random(76)
        for _ in range(100):
            left=rng.sample(range(20),rng.randrange(21))
            right=rng.sample(range(20),rng.randrange(21))
            a=receipt(*(case(str(i),code=rng.choice([0,1])) for i in left))
            b=receipt(*(case(str(i),code=rng.choice([0,1])) for i in right))
            r=c(a,b)
            self.assertEqual(r["counts"]["paired_cases"],len(set(left)&set(right)))
            self.assertEqual(r["counts"]["only_before_receipt"],len(set(left)-set(right)))
            self.assertEqual(r["counts"]["only_after_receipt"],len(set(right)-set(left)))


class ContractTests(unittest.TestCase):
    def test_exact_digest_and_text_rule_independent_of_comparison_flags(self):
        digest=hashlib.sha256(b"hello\n").hexdigest()
        con=contract(rule(termination={"kind":"exited","code":0},
                          stdout={"sha256":digest,"normalize_newlines":True},
                          stderr={"text":"", "trim_trailing_space":True}))
        a=receipt(case(stdout="hello\r\n",stderr=" \t"))
        b=receipt(case(stdout="hello\n",stderr="warning: new"))
        r=c(a,b,con)
        x,y=r["cases"][0]["contract_before"],r["cases"][0]["contract_after"]
        self.assertEqual((x["state"],y["state"]),("satisfied","violated"))
        self.assertNotIn(digest,json.dumps(r))
        # Global normalization does not make an exact, non-normalized contract pass.
        con=contract(rule(stdout={"text":"hello\n"}))
        self.assertEqual(c(a,b,con,normalize_newlines=True)["cases"][0]["contract_before"]["state"],"violated")

    def test_opposing_contract_changes_hidden_by_same_satisfied_total(self):
        con=contract(rule("a",stdout={"text":"expected"}),rule("b",stdout={"text":"expected"}))
        a=receipt(case("a",stdout="expected"),case("b",stdout="unexpected"))
        b=receipt(case("a",stdout="unexpected"),case("b",stdout="expected"))
        r=c(a,b,con)
        self.assertEqual(r["before"]["contract"]["states"]["satisfied"],1)
        self.assertEqual(r["after"]["contract"]["states"]["satisfied"],1)
        self.assertTrue(r["equal_contract_satisfied_totals_with_opposite_paired_transitions"])
        self.assertEqual(r["counts"]["contract_satisfied_to_violated"],1)
        self.assertEqual(r["counts"]["contract_violated_to_satisfied"],1)
        self.assertEqual(r["counts"]["termination_changed_cases"],0)

    def test_missing_case_partial_stream_mismatch_and_conclusive_violation(self):
        con=contract(rule("one",termination={"kind":"exited","code":0},stdout={"text":"ok"}),
                      rule("two",stdout={"text":"ok"}),rule("three",stderr={"text":""}))
        a=receipt(case("one",code=1,stdout="ok",stdout_complete=False),case("two",stdout="ok"))
        b=receipt(case("one",stdout="ok",stdout_complete=False),case("two",input_id="DIFFERENT",stdout="ok"))
        r=c(a,b,con)
        self.assertEqual(r["cases"][0]["contract_before"]["state"],"violated")
        self.assertFalse(r["cases"][0]["contract_before"]["all_requested_checks_conclusive"])
        self.assertEqual(r["cases"][0]["contract_after"]["state"],"inconclusive")
        self.assertEqual(r["cases"][1]["contract_after"]["identity_reason"],"contract_input_identity_mismatch")
        self.assertEqual(r["cases"][2]["relation"],"contract_only_case")
        self.assertEqual(r["cases"][2]["contract_after"]["identity_reason"],"expected_case_not_observed")
        self.assertEqual(r["after"]["contract"]["states"]["inconclusive"],3)
        mismatch=c(a,receipt(case("one"),scope="other"),con)
        self.assertEqual(mismatch["cases"][0]["contract_after"]["state"],"inconclusive")

    def test_nonzero_exit_can_satisfy_explicit_contract_and_unknown_not_run(self):
        con=contract(rule(termination={"kind":"exited","code":2}))
        r=c(receipt(case(code=2)),receipt(case(termination={"kind":"unknown"},stdout=None,stderr=None)),con)
        self.assertEqual(r["cases"][0]["contract_before"]["state"],"satisfied")
        self.assertEqual(r["cases"][0]["contract_after"]["state"],"inconclusive")
        self.assertEqual(r["before"]["exit_zero_cases"],0)
        con=contract(rule(termination={"kind":"not_run"}))
        not_run=receipt(case(termination={"kind":"not_run"},stdout=None,stderr=None))
        self.assertEqual(c(not_run,not_run,con)["cases"][0]["contract_before"]["state"],"satisfied")


class CliTests(unittest.TestCase):
    def test_controlled_native_producer_and_privacy_no_command_reexecution(self):
        # Test only: run exactly this fixed, local Python producer. Receipt
        # contents never become executable commands in the analyzer.
        outputs=[]
        for code in (0,5):
            proc=subprocess.run([sys.executable,"-c",f"import sys; print('PRIVATE-stdout'); print('warning: PRIVATE-stderr',file=sys.stderr); sys.exit({code})"],
                                capture_output=True)
            outputs.append(case(code=proc.returncode,stdout=proc.stdout.decode("utf-8"),stderr=proc.stderr.decode("utf-8")))
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            a=root/"PRIVATE-a.json"; b=root/"PRIVATE-b.json"; spec=root/"PRIVATE-contract.json"
            a.write_text(json.dumps(receipt(outputs[0])),encoding="utf-8")
            b.write_text(json.dumps(receipt(outputs[1])),encoding="utf-8")
            spec.write_text(json.dumps(contract(rule(termination={"kind":"exited","code":0},stdout={"text":outputs[0]["stdout"]["text"]}))),encoding="utf-8")
            files={p.name:p.read_bytes() for p in (a,b,spec)}
            cmd=[sys.executable,str(SCRIPT),str(a),str(b),"--contract",str(spec)]
            for extra in ([],["--json"]):
                proc=subprocess.run(cmd+extra,capture_output=True,text=True,check=True)
                self.assertNotIn("PRIVATE",proc.stdout+proc.stderr)
                if extra:
                    r=json.loads(proc.stdout)
                    self.assertEqual(r["counts"]["exit_zero_to_nonzero"],1)
                    self.assertEqual(r["counts"]["stdout_exact_changed_cases"],0)
                    self.assertEqual(r["cases"][0]["contract_after"]["state"],"violated")
                else:
                    self.assertIn("recorded termination changed",proc.stdout)
            self.assertEqual({p.name:p.read_bytes() for p in (a,b,spec)},files)
            # Receipt fields that purport to be commands fail closed as schema errors.
            bad=receipt(outputs[0]); bad["cases"][0]["execute"]="PRIVATE-COMMAND"
            b.write_text(json.dumps(bad),encoding="utf-8")
            proc=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(proc.returncode,2)
            self.assertNotIn("PRIVATE",proc.stdout+proc.stderr)

    def test_stdin_error_privacy_large_closed_pipe_and_output_eio(self):
        from coverwhy_command_changes import main
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)/"receipt.json"
            saved=receipt(*(case(str(i),stdout=f"line {i}\n") for i in range(MAX_CASES)))
            p.write_text(json.dumps(saved),encoding="utf-8")
            proc=subprocess.run([sys.executable,str(SCRIPT),"-",str(p),"--json"],input=json.dumps(saved),
                                capture_output=True,text=True,check=True)
            self.assertEqual(json.loads(proc.stdout)["counts"]["paired_cases"],MAX_CASES)
            proc=subprocess.Popen([sys.executable,str(SCRIPT),str(p),str(p),"--json"],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
            assert proc.stdout is not None
            proc.stdout.close()
            proc.stdout=None
            _,stderr=proc.communicate(timeout=15)
            self.assertEqual(proc.returncode,0,stderr)
            self.assertNotIn(b"Traceback",stderr)
            fake=Mock(spec=io.TextIOBase)
            fake.fileno.return_value=1
            fake.isatty.return_value=False
            fake.encoding="utf-8"
            fake.write.side_effect=OSError(errno.ENOSPC,"PRIVATE")
            err=io.StringIO()
            with patch("coverwhy_command_changes.sys.stdout",fake),patch("coverwhy_command_changes.sys.stderr",err),patch(
                "coverwhy_command_changes._discard_failed_stdout"
            ):
                self.assertEqual(main([str(p),str(p)]),2)
            self.assertNotIn("PRIVATE",err.getvalue())
            proc=subprocess.run([sys.executable,str(SCRIPT),str(p),str(p),"--PRIVATE"],capture_output=True,text=True)
            self.assertEqual(proc.returncode,2)
            self.assertNotIn("PRIVATE",proc.stderr)


if __name__=="__main__":
    unittest.main()
