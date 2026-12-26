"""Controlled saved response cases; no service/network access."""
from __future__ import annotations

import errno
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import coverwhy_response_contract as cw

ROOT = Path(__file__).parent
EXAMPLE = ROOT/"examples/response-contract"
CANARY = "PRIVATE_CANARY_RESPONSE_587"


def f(path: list, kind: str = "string", **kwargs: object) -> dict:
    return {"path":path,"type":kind,"required":True,**kwargs}


def c(*fields: dict, scope: str = "synthetic", name: str = "case",
      expected_status: list[int] | None = None) -> cw.Contract:
    case = {"case":name,"fields":fields}
    if expected_status is not None:
        case["expected_status"] = expected_status
    return cw.parse_contract(json.dumps({"schema":"coverwhy-response-contract-v1","scope":scope,"cases":[case]}))


def b(body: object, *, scope: str = "synthetic", name: str = "case",
      complete: bool = True, status: int | None = None) -> cw.Bundle:
    item = {"case":name,"body":body}
    if status is not None:
        item["status"] = status
    return cw.parse_bundle(json.dumps({"schema":"coverwhy-response-cases-v1","scope":scope,
                                       "complete":complete,"cases":[item]}))


def report(contract: cw.Contract, body: object, **kwargs: object) -> dict:
    return cw.validate(contract,b(body,**kwargs))  # type: ignore[arg-type]


class ContractTests(unittest.TestCase):
    def test_explicit_ancestors_and_root_required(self) -> None:
        cases = [
            (f(["x"]),), (f([], "object", required=False),),
            (f([], "object"), f(["a","x"])),
            (f([], "string"), f(["x"])),
            (f([], "array"), f(["x"])),
            (f([], "object"), f([0])),
        ]
        for fields in cases:
            with self.subTest(fields=fields), self.assertRaises(cw.ContractError):
                c(*fields)

    def test_path_order_independent(self) -> None:
        contract = c(f(["a","b"]), f([], "object"), f(["a"],"object"))
        result = report(contract, {"a":{"b":"x"}})
        self.assertEqual(result["cases"][0]["structural_status"],"conforms_observed")

    def test_duplicate_and_invalid_field_path(self) -> None:
        for fields in [
            (f([], "object"), f(["x"]),f(["x"])),
            (f([], "array"), f([-1])),
            (f([], "array"), f([True])),
            (f([], "object"), f([None])),
            (f([], "object"), f(["\x00"])),
        ]:
            with self.assertRaises(cw.ContractError):
                c(*fields)

    def test_unsupported_schema_and_unknown_fields(self) -> None:
        for fields in [
            (f([], "null"),), (f([], "object", properties={}),),
            (f([], "string", pattern=".*"),), (f([], "object", **{"$ref":"https://invalid.example"}),),
            (f([], "boolean", required="true"),),
        ]:
            with self.assertRaises(cw.ContractError):
                c(*fields)

    def test_expected_status_bounds_and_duplicates(self) -> None:
        for codes in ([], [99], [600], [200,200], [True]):
            with self.assertRaises(cw.ContractError):
                c(f([], "object"), expected_status=codes)

    def test_enum_type_and_duplicate(self) -> None:
        for field in (f([], "string", enum=[]), f([], "integer", enum=[1,1.0]),
                      f([], "integer", enum=[True]), f([], "boolean", enum=[1]),
                      f([], "string", enum=[None]), f([], "array", enum=[[]])):
            with self.assertRaises(cw.ContractError):
                c(field)

    def test_bounds_invalid_or_contradictory_enum(self) -> None:
        for field in (f([], "string", minimum=1), f([], "number", minimum=2,maximum=1),
                      f([], "integer", min_length=1), f([], "string",min_length=3,max_length=1),
                      f([], "string",min_length=2,enum=["a"]),
                      f([], "integer",minimum=2,enum=[1]),
                      f([], "string",additional_keys="deny"), f([], "object",additional_keys="guess")):
            with self.assertRaises(cw.ContractError):
                c(field)

    def test_duplicate_json_keys_rejected(self) -> None:
        for raw in ('{"a":1,"a":2}', '{"a":1,"\\u0061":2}', '{"a":{"b":1,"b":2}}'):
            with self.assertRaises(cw.ContractError):
                cw.parse_bundle(raw, raw_case="case")

    def test_numeric_precision_and_node_bounds(self) -> None:
        for raw in ("NaN","Infinity","1e129","9"*65,"["*41+"]"*41,'{"x":"\\ud800"}'):
            with self.assertRaises(cw.ContractError):
                cw.parse_bundle(raw,raw_case="case")
        with patch.object(cw,"MAX_NODES",3), self.assertRaises(cw.ContractError):
            cw.parse_bundle("[1,2,3,4]",raw_case="case")

    def test_duplicate_cases_rejected(self) -> None:
        case={"case":"case","fields":[f([],"object")]}
        with self.assertRaises(cw.ContractError):
            cw.parse_contract(json.dumps({"schema":"coverwhy-response-contract-v1","scope":"s","cases":[case,case]}))
        case_response={"case":"case","body":{}}
        with self.assertRaises(cw.ContractError):
            cw.parse_bundle(json.dumps({"schema":"coverwhy-response-cases-v1","scope":"s","complete":True,
                                        "cases":[case_response,case_response]}))


class ValidationTests(unittest.TestCase):
    def test_missing_vs_nullable_and_wrong_type(self) -> None:
        contract=c(f([],"object"),f(["required"]),f(["nullable"],nullable=True),
                   f(["number"],"integer"),f(["optional"],required=False))
        result=report(contract,{"nullable":None,"number":"a"})
        counts=result["cases"][0]["counts"]
        self.assertEqual(counts["required_absent"],1)
        self.assertEqual(counts["nullable_present"],1)
        self.assertEqual(counts["optional_absent"],1)
        self.assertEqual(result["violation_counts"],{"required_field_absent":1,"type_mismatch":1})

    def test_required_nullable_absent_still_missing(self) -> None:
        contract=c(f([],"object"),f(["value"],nullable=True))
        self.assertEqual(report(contract,{})["violation_counts"],{"required_field_absent":1})
        self.assertEqual(report(contract,{"value":None})["violation_counts"],{})

    def test_absent_optional_parent_descendant_conditional(self) -> None:
        contract=c(f([],"object"),f(["parent"],"object",required=False),
                   f(["parent","child"],min_length=1))
        result=report(contract,{})
        self.assertEqual(result["cases"][0]["structural_status"],"conforms_observed")
        self.assertEqual(result["cases"][0]["counts"]["conditional_field_not_evaluated"],1)
        self.assertEqual(result["cases"][0]["counts"]["behavior_constraints_not_applicable"],1)

    def test_nullable_parent_child_conditional(self) -> None:
        contract=c(f([],"object"),f(["parent"],"object",nullable=True),f(["parent","child"]))
        self.assertEqual(report(contract,{"parent":None})["violation_counts"],{})
        self.assertEqual(report(contract,{"parent":{}})["violation_counts"],{"required_field_absent":1})

    def test_invalid_parent_blocks_descendant(self) -> None:
        contract=c(f([],"object"),f(["parent"],"object"),f(["parent","child"],min_length=1))
        r=report(contract,{"parent":[]})
        self.assertEqual(r["violation_counts"],{"type_mismatch":1})
        self.assertEqual(r["cases"][0]["counts"]["blocked_by_invalid_parent"],1)
        self.assertEqual(r["cases"][0]["behavior_status"],"unknown")

    def test_explicit_array_index_and_bounds(self) -> None:
        contract=c(f([],"array",min_length=2),f([0],"object"),f([0,"id"],"integer"),f([1],"boolean"))
        r=report(contract,[{"id":1}])
        self.assertEqual(r["violation_counts"],{"below_declared_min_length":1,"required_field_absent":1})

    def test_additional_keys_explicit_only(self) -> None:
        for policy in ({"additional_keys":"allow"},{}):
            contract=c(f([],"object",**policy),f(["known"]))
            self.assertEqual(report(contract,{"known":"v","extra":"v"})["violation_counts"],{})
        contract=c(f([],"object",additional_keys="deny"),f(["known"]))
        r=report(contract,{"known":"v","extra":"v","other":1})
        self.assertEqual(r["violation_counts"],{"additional_key_observed":2})
        self.assertEqual({v["candidate_contract_field"] for v in r["violations"]},{1})
        self.assertEqual(len({v["path_slot"] for v in r["violations"]}),2)

    def test_nested_additional_key_policy(self) -> None:
        contract=c(f([],"object"),f(["parent"],"object",additional_keys="deny"),f(["parent","known"]))
        r=report(contract,{"parent":{"known":"ok","unexpected":True},"other":False})
        self.assertEqual(r["violation_counts"],{"additional_key_observed":1})
        self.assertEqual(r["violations"][0]["candidate_contract_field"],2)

    def test_decimal_numeric_precision(self) -> None:
        contract=cw.parse_contract('{"schema":"coverwhy-response-contract-v1","scope":"s","cases":['
            '{"case":"case","fields":[{"path":[],"type":"number","required":true,'
            '"maximum":0.1000000000000000000000000000000000000001}]}]}')
        equal=cw.parse_bundle("0.1000000000000000000000000000000000000001",raw_case="case")
        more=cw.parse_bundle("0.1000000000000000000000000000000000000002",raw_case="case")
        self.assertEqual(cw.validate(contract,equal)["violation_counts"],{})
        self.assertEqual(cw.validate(contract,more)["violation_counts"],{"above_declared_maximum":1})

    def test_integer_semantics_and_boolean_distinct(self) -> None:
        contract=c(f([],"integer"))
        self.assertEqual(report(contract,1.0)["violation_counts"],{})
        self.assertEqual(report(contract,True)["violation_counts"],{"type_mismatch":1})
        self.assertEqual(report(contract,1.1)["violations"][0]["observed_type"],"number")

    def test_enum_and_numeric_bounds(self) -> None:
        contract=c(f([],"number",enum=[1.25,2.5],minimum=1,maximum=3))
        self.assertEqual(report(contract,1.25)["violation_counts"],{})
        self.assertEqual(report(contract,4)["violation_counts"],
                         {"above_declared_maximum":1,"outside_declared_enum":1})

    def test_string_length_counts_unicode_codepoints(self) -> None:
        contract=c(f([],"string",min_length=2,max_length=2))
        self.assertEqual(report(contract,"é🙂")["violation_counts"],{})
        self.assertEqual(report(contract,"🙂")["violation_counts"],{"below_declared_min_length":1})
        self.assertEqual(report(contract,"abc")["violation_counts"],{"above_declared_max_length":1})

    def test_status_expectation_vs_absence(self) -> None:
        contract=c(f([],"object"),expected_status=[200,201])
        self.assertEqual(report(contract,{},status=200)["cases"][0]["behavior_status"],"conforms_observed")
        r=report(contract,{},status=500)
        self.assertEqual(r["violation_counts"],{"status_outside_declared_expectation":1})
        self.assertEqual(r["violations"][0]["location"],"response_status")
        self.assertEqual(report(contract,{})["cases"][0]["behavior_status"],"unknown")

    def test_missing_and_undeclared_cases_unknown(self) -> None:
        contract=c(f([],"object"))
        r=report(contract,{},name="unlisted")
        self.assertEqual(r["case_counts"]["missing_case"],1)
        self.assertEqual(r["case_counts"]["undeclared_case"],1)
        self.assertEqual(r["status"],"incomplete_observed_evidence")
        self.assertFalse(r["violations"])

    def test_mismatched_scope_no_evaluation(self) -> None:
        contract=c(f([],"string"))
        r=report(contract,123,scope="different")
        self.assertEqual(r["status"],"scope_mismatch")
        self.assertEqual(r["violations"],[])

    def test_partial_bundle_not_claimed_complete(self) -> None:
        contract=c(f([],"object"))
        r=report(contract,{},complete=False)
        self.assertEqual(r["status"],"incomplete_observed_evidence")
        self.assertFalse(r["capture_complete_declared"])

    def test_select_case_and_unobserved_selection(self) -> None:
        contract=c(f([],"object"))
        result=cw.validate(contract,b({}),selected="missing")
        self.assertTrue(result["selected_case_not_observed"])
        self.assertEqual(result["status"],"no_selected_case")

    def test_bounded_rows_with_true_totals(self) -> None:
        contract=c(f([],"object",additional_keys="deny"))
        r=report(contract,{str(i):i for i in range(300)})
        self.assertEqual(r["violation_counts"],{"additional_key_observed":300})
        self.assertEqual(len(r["violations"]),250)
        self.assertEqual(r["omitted_violation_rows"],50)


class CompareTests(unittest.TestCase):
    def test_equal_violation_count_different_identities(self) -> None:
        contract=c(f([],"object"),f(["a"]),f(["b"]))
        r=cw.compare(contract,b({"a":"x"}),b({"b":"x"}))
        a=r["cases"][0]["base"]["counts"]["structural_violations"]
        z=r["cases"][0]["candidate"]["counts"]["structural_violations"]
        self.assertEqual((a,z),(1,1))
        self.assertEqual(r["violation_counts"]["only_in_base_observations"],1)
        self.assertEqual(r["violation_counts"]["only_in_candidate_observations"],1)
        self.assertEqual(len({i["path_slot"] for i in r["violations"]}),2)

    def test_equal_extra_count_different_paths(self) -> None:
        contract=c(f([],"object",additional_keys="deny"))
        r=cw.compare(contract,b({"old":1}),b({"new":1}))
        self.assertEqual(len(r["violations"]),2)
        self.assertEqual(r["violation_counts"]["only_in_candidate_observations"],1)
        self.assertEqual(r["violation_counts"]["only_in_base_observations"],1)

    def test_same_rule_different_observed_types(self) -> None:
        contract=c(f([],"object"),f(["a"],"string"))
        r=cw.compare(contract,b({"a":1}),b({"a":False}))
        self.assertEqual(len(r["violations"]),2)
        self.assertEqual({i["observed_type"] for i in r["violations"]},{"integer","boolean"})

    def test_same_violation_kind_not_value_comparison(self) -> None:
        contract=c(f([],"string",enum=["expected"]))
        r=cw.compare(contract,b("wrong1"),b("wrong2"))
        self.assertEqual(r["violation_counts"]["same_violation_kind_observed"],1)

    def test_missing_case_not_fix(self) -> None:
        contract=c(f([],"string"))
        r=cw.compare(contract,b(123),b({},name="different",complete=False))
        self.assertEqual(r["violation_counts"]["case_pair_inconclusive"],1)
        self.assertNotIn("only_in_base_observations",r["violation_counts"])

    def test_compatibility_uses_same_payload(self) -> None:
        a=c(f([],"object"),f(["id"],"integer"))
        z=c(f([],"object"),f(["id"],"integer"),f(["currency"]))
        r=cw.compatibility(a,z,b({"id":7}))
        self.assertEqual(r["cases"][0]["status"],"observed_payload_conforms_to_base_only")
        self.assertEqual(r["violation_counts"]["only_in_candidate_observations"],1)

    def test_compatibility_both_and_candidate_only(self) -> None:
        a=c(f([],"integer",minimum=1))
        z=c(f([],"integer",minimum=0))
        self.assertEqual(cw.compatibility(a,z,b(1))["cases"][0]["status"],
                         "observed_payload_conforms_to_both")
        self.assertEqual(cw.compatibility(a,z,b(0))["cases"][0]["status"],
                         "observed_payload_conforms_to_candidate_only")
        self.assertEqual(cw.compatibility(a,z,b(-1))["cases"][0]["status"],
                         "observed_violations_in_both")

    def test_compatibility_unknown_behavior_and_scope(self) -> None:
        a=c(f([],"object"),expected_status=[200])
        z=c(f([],"object"))
        self.assertEqual(cw.compatibility(a,z,b({}))["cases"][0]["status"],
                         "observed_compatibility_inconclusive")
        self.assertEqual(cw.compatibility(a,c(f([],"object"),scope="other"),b({}))["status"],
                         "scope_mismatch")

    def test_compatibility_added_case_unknown_other_contract(self) -> None:
        a=c(f([],"object"),name="old")
        z=c(f([],"object"),name="new")
        r=cw.compatibility(a,z,b({},name="new"))
        self.assertEqual(r["case_counts"]["observed_compatibility_inconclusive"],2)


class CliTests(unittest.TestCase):
    def invoke(self,*args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable,"-m","coverwhy_response_contract",*args],
                              cwd=ROOT,text=True,capture_output=True,timeout=10)

    def test_fixture_producer_check_and_standalone(self) -> None:
        subprocess.run([sys.executable,str(EXAMPLE/"generate.py"),"--check"],cwd=ROOT,check=True)
        contract=str(EXAMPLE/"contract-base.json")
        cases=[
            ["validate",contract,str(EXAMPLE/"base.json")],
            ["compare",contract,str(EXAMPLE/"base.json"),str(EXAMPLE/"candidate.json")],
            ["compatibility",contract,str(EXAMPLE/"contract-candidate.json"),str(EXAMPLE/"base.json")],
            ["validate",contract,str(EXAMPLE/"raw-inventory.json"),"--raw-case","inventory","--select-case","inventory"],
        ]
        for args in cases:
            for flag in ([],["--json"]):
                p=self.invoke(*args,*flag)
                self.assertEqual(p.returncode,0,p.stderr)
                if flag:
                    self.assertTrue(json.loads(p.stdout)["advisory_only"])
                else:
                    self.assertIn("advisory only",p.stdout)

    def test_private_case_path_value_and_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            contract=Path(tmp)/(CANARY+"-contract")
            value=Path(tmp)/(CANARY+"-value")
            declaration={"schema":"coverwhy-response-contract-v1","scope":CANARY,
                         "cases":[{"case":CANARY,"fields":[f([],"object",additional_keys="deny"),
                                  f([CANARY],"string",enum=[CANARY+"allowed"])]}]}
            contract.write_text(json.dumps(declaration),encoding="utf-8")
            value.write_text(json.dumps({CANARY:CANARY+"private",CANARY+"extra":CANARY}),encoding="utf-8")
            for flags in ([],["--json"]):
                p=self.invoke("validate",str(contract),str(value),"--raw-case",CANARY,*flags)
                self.assertEqual(p.returncode,0,p.stderr)
                self.assertNotIn(CANARY,p.stdout+p.stderr)
            p=self.invoke("validate",str(contract),str(value),CANARY)
            self.assertEqual(p.returncode,2)
            self.assertNotIn(CANARY,p.stderr)
            value.write_text('{"'+CANARY+'":',encoding="utf-8")
            p=self.invoke("validate",str(contract),str(value),"--raw-case",CANARY)
            self.assertEqual(p.returncode,2)
            self.assertNotIn(CANARY,p.stderr)
            self.assertNotIn("Traceback",p.stderr)

    def test_nonregular_and_url_refused(self) -> None:
        contract=str(EXAMPLE/"contract-base.json")
        for path in (str(EXAMPLE),"https://invalid.example/"+CANARY):
            p=self.invoke("validate",contract,path)
            self.assertEqual(p.returncode,2)
            self.assertNotIn(CANARY,p.stderr)

    def test_closed_pipe_no_shutdown_traceback(self) -> None:
        proc=subprocess.Popen([sys.executable,"-m","coverwhy_response_contract","validate",
                              str(EXAMPLE/"contract-base.json"),str(EXAMPLE/"base.json"),"--json"],
                              cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        assert proc.stdout is not None
        proc.stdout.close()
        proc.stdout=None
        _,err=proc.communicate(timeout=10)
        self.assertEqual(proc.returncode,0,err)
        self.assertEqual(err,b"")

    def test_output_failure_not_success(self) -> None:
        stream=Mock(spec=io.TextIOBase)
        stream.fileno.return_value=1
        stream.isatty.return_value=False
        stream.encoding="utf-8"
        stream.write.side_effect=OSError(errno.ENOSPC,CANARY)
        with patch.object(cw.sys,"stdout",stream),patch.object(cw.sys,"stderr",io.StringIO()) as err, \
                patch.object(cw,"_stdout_is_pipe",return_value=False),patch.object(cw,"_discard_failed_stdout"):
            r=cw.main(["validate",str(EXAMPLE/"contract-base.json"),str(EXAMPLE/"base.json")])
            self.assertEqual(r,2)
            self.assertNotIn(CANARY,err.getvalue())


if __name__=="__main__":
    unittest.main()
