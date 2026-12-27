"""Exact candidate/platform/check evidence, provider adapter and safe CLI tests."""
import errno
import io
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock,patch

from coverwhy_compatibility_matrix import (
    InputError,MAX_CELLS,
    _text,compare_candidates,evaluate,parse_contract,parse_results,
)
from job_health import InputError as JsonInputError,parse_json

SCRIPT=Path(__file__).with_name("coverwhy_compatibility_matrix.py")
A="a"*40
B="b"*40
TREE="c"*40
OTHER_TREE="d"*40
ARTIFACT="e"*64
OTHER_ARTIFACT="f"*64


def axes(os_="macos",arch="arm64",version="3.12.16",tools=None):
    return {"os":os_,"architecture":arch,"runtime":{"name":"PRIVATE-runtime","version":version},
            "tools":{"PRIVATE-tool":"1.2.3"} if tools is None else tools}


def check(id_="PRIVATE-test",kind="test",native=True,artifact=None):
    obj={"check_id":id_,"kind":kind,"native_required":native}
    if artifact is not None: obj["artifact_required"]=artifact
    return obj


def cell(id_="PRIVATE-cell",axes_=None,checks=None):
    return {"cell_id":id_,"axes":axes_ if axes_ is not None else axes(),"checks":checks if checks is not None else [check()]}


def contract(*cells,matrix="PRIVATE-matrix"):
    return {"version":1,"matrix_id":matrix,"cells":list(cells)}


def record(cell_="PRIVATE-cell",check_="PRIVATE-test",status="passed",commit=A,tree=TREE,
           observed=True,axes_=None,execution="native",source="runtime_probe",build=None,reuse=None,produced=None):
    obj={"cell_id":cell_,"check_id":check_,"status":status,"commit":commit,"tree":tree}
    if observed:
        obj["observed"]={"axes":axes_ if axes_ is not None else axes(),"execution":execution,"source":source}
    if build is not None: obj["build_id"]=build
    if reuse is not None: obj["identical_tree_attestation"]=reuse
    if produced is not None: obj["artifact_produced"]=produced
    return obj


def artifact(cell_="PRIVATE-cell",check_="PRIVATE-install",build=ARTIFACT):
    return {"cell_id":cell_,"check_id":check_,"build_id":build}


def results(*records,commit=A,tree=TREE,artifacts=None,complete=True,matrix="PRIVATE-matrix",github=None):
    candidate={"commit":commit,"tree":tree}
    if artifacts is not None: candidate["artifacts"]=artifacts
    obj={"version":1,"matrix_id":matrix,"candidate":candidate,"records":list(records),"records_complete":complete}
    if github is not None: obj["github"]=github
    return obj


def r(c,rs,**options):
    return evaluate(parse_contract(c),parse_results(rs),**options)


def single(c,rs):
    return r(c,rs)["cells"][0]["checks"][0]


def gh_job(name="PRIVATE-macos-arm64",conclusion="success",status="completed",head=A,id_=1,run=9,attempt=1):
    # Minimized synthetic shape matching public GitHub Actions Jobs API.
    return {"id":id_,"run_id":run,"run_attempt":attempt,"head_sha":head,
            "name":name,"status":status,"conclusion":conclusion,
            "started_at":None,"completed_at":None,"workflow_name":"PRIVATE-workflow",
            "labels":["macos-latest","ARM64"],"runner_name":"PRIVATE-runner",
            "html_url":"https://example.test/PRIVATE-job","steps":[]}


def gh(jobs,mapping,total=None):
    return {"jobs":{"total_count":len(jobs) if total is None else total,"jobs":jobs},"mapping":mapping}


class ParserTests(unittest.TestCase):
    def test_strict_contract_duplicate_axes_and_checks(self):
        for bad in (
            contract(),contract(cell(),cell()),contract(cell("a"),cell("b")),
            contract(cell(checks=[check(),check()])),contract(cell(checks=[check(kind="bogus")])),
            contract(cell(axes_=axes(os_="other"))),contract(cell(axes_=axes(arch="unknown"))),
            contract(cell(axes_=axes(version="unknown"))),
            {**contract(cell()),"version":True},
        ):
            with self.subTest(bad=bad),self.assertRaises(InputError) as cm: parse_contract(bad)
            self.assertNotIn("PRIVATE",str(cm.exception))
        with self.assertRaises(InputError): parse_contract(contract(*(cell(str(i),axes_=axes(version=str(i))) for i in range(MAX_CELLS+1))))

    def test_full_revision_digest_and_duplicate_result_not_last_success_wins(self):
        bad=(
            results(record(),commit="short"),
            results(record(),tree="c"*64),
            results(record(),record(status="failed")),
            results(record(commit="short")),
            results(record(build="short")),
            results(record(produced=True)),
            results(record(produced=False,build=ARTIFACT)),
            results(record(status="unrecognized")),
            results(record(source="provider_label")),
            results(record(execution="guessed")),
            results(record(),artifacts=[artifact(),artifact(build=OTHER_ARTIFACT)]),
            {**results(record()),"run_commands":True},
        )
        for item in bad:
            with self.subTest(item=item),self.assertRaises(InputError) as cm: parse_results(item)
            self.assertNotIn("PRIVATE",str(cm.exception))
        with self.assertRaises(JsonInputError): parse_json(b'{"version":1,"version":1}')
        with self.assertRaises(JsonInputError): parse_json(b'{"x":NaN}')

    def test_limits_and_unreported_version_labels(self):
        from coverwhy_compatibility_matrix import MAX_CHECKS_PER_CELL
        with self.assertRaises(InputError):
            parse_contract(contract(cell(checks=[check(str(i)) for i in range(MAX_CHECKS_PER_CELL+1)])))
        with patch("coverwhy_compatibility_matrix.MAX_RECORDS",1):
            with self.assertRaises(InputError):
                parse_results(results(record(check_="a"),record(check_="b")))
        wrong=axes()
        wrong["runtime"]["name"]="unknown"
        with self.assertRaises(InputError):
            parse_contract(contract(cell(axes_=wrong)))
        with self.assertRaises(InputError):
            parse_results(results(record(axes_=axes(version="unknown"))))

    def test_exact_matrix_id_and_tool_count(self):
        with self.assertRaises(InputError):
            r(contract(cell()),results(record(),matrix="other"))
        with self.assertRaises(InputError):
            parse_contract(contract(cell(axes_=axes(tools={str(i):"1" for i in range(33)}))))


class NativeEvidenceTests(unittest.TestCase):
    def test_actual_macos_architecture_problem_cancelled_unavailable_and_pass_not_interchangeable(self):
        c=contract(cell("mac-intel",axes(arch="x86_64")),
                   cell("mac-arm",axes(arch="arm64")),
                   cell("linux",axes(os_="linux",arch="x86_64")),
                   cell("windows",axes(os_="windows",arch="x86_64")))
        result=results(record("mac-intel",status="passed",axes_=axes(arch="x86_64")),
                       record("mac-arm",status="cancelled",observed=False),
                       record("linux",status="runner_unavailable",observed=False),
                       record("windows",status="failed",axes_=axes(os_="windows",arch="x86_64")))
        report=r(c,result)
        self.assertEqual(report["expected_cells"],4)
        self.assertEqual(report["cells_with_exact_candidate_native_pass_or_failure"],2)
        self.assertEqual(report["cells_with_all_required_checks_report_satisfied"],1)
        self.assertEqual(report["cells_with_recorded_native_failure"],1)
        self.assertEqual(report["required_evidence_states"]["cancelled_not_native_pass_or_failure"],1)
        self.assertEqual(report["required_evidence_states"]["runner_unavailable_not_native_pass_or_failure"],1)
        self.assertEqual(report["required_check_kinds"]["test"]["recorded_failure"],1)
        self.assertEqual(report["cells"][1]["architecture"],"arm64")
        self.assertNotIn("PRIVATE",json.dumps(report))

    def test_probe_only_cancelled_and_label_only_pass_not_native(self):
        c=contract(cell(checks=[check("one"),check("two"),check("three"),check("four")]))
        rs=results(record(check_="one",status="cancelled",observed=True),
                   record(check_="two",observed=False),
                   record(check_="three",source="caller_attested"),
                   record(check_="four",execution="emulated"))
        report=r(c,rs)
        states=[x["evidence_state"] for x in report["cells"][0]["checks"]]
        self.assertEqual(states,["cancelled_not_native_pass_or_failure","runtime_axes_unreported",
                                 "caller_attested_execution_only","non_native_pass_needs_native"])
        self.assertEqual(report["cells_with_any_saved_runtime_probe"],1)
        self.assertEqual(report["cells_with_saved_completed_result_and_runtime_probe"],1)
        self.assertEqual(report["cells_with_exact_candidate_native_pass_or_failure"],0)
        self.assertTrue(all(not x["requirement_satisfied"] for x in report["cells"][0]["checks"]))

    def test_axes_architecture_version_and_tool_missing_or_extra(self):
        c=contract(cell())
        for wrong,dimension in ((axes(arch="x86_64"),"architecture"),(axes(os_="linux"),"os"),
                                 (axes(version="3.12"),"runtime_version"),
                                 (axes(tools={"PRIVATE-tool":"1.2.4"}),"required_tool_versions")):
            e=single(c,results(record(axes_=wrong)))
            self.assertEqual(e["evidence_state"],"recorded_axes_conflict")
            self.assertIn(dimension,e["axes_relation"]["mismatched_dimensions"])
        e=single(c,results(record(axes_=axes(tools={}))))
        self.assertEqual(e["evidence_state"],"recorded_axes_incomplete")
        self.assertEqual(e["axes_relation"]["unreported_required_tool_count"],1)
        e=single(c,results(record(axes_=axes(tools={"PRIVATE-tool":None}))))
        self.assertEqual(e["evidence_state"],"recorded_axes_incomplete")
        e=single(c,results(record(axes_=axes(tools={"PRIVATE-tool":"1.2.3","extra":"9"}))))
        self.assertEqual(e["evidence_state"],"native_pass_recorded")
        self.assertEqual(e["axes_relation"]["additional_unrequired_tool_count"],1)

    def test_native_required_false_only_explicitly_permitted_not_native(self):
        c=contract(cell(checks=[check(native=False)]))
        e=single(c,results(record(execution="emulated")))
        self.assertEqual(e["evidence_state"],"permitted_non_native_pass_recorded")
        self.assertTrue(e["requirement_satisfied"])
        self.assertEqual(r(c,results(record(execution="emulated")))["cells_with_exact_candidate_native_pass_or_failure"],0)

    def test_test_success_does_not_satisfy_install_packaging_producer(self):
        c=contract(cell(checks=[check(),check("PRIVATE-package","packaging"),check("PRIVATE-install","install"),
                                check("PRIVATE-producer","producer")]))
        report=r(c,results(record()))
        counts=report["required_check_kinds"]
        self.assertEqual(counts["test"]["satisfied"],1)
        for kind in ("packaging","install","producer"):
            self.assertEqual(counts[kind]["missing"],1)
            self.assertEqual(counts[kind]["satisfied"],0)
        self.assertEqual(len(report["verification_checklist"]),3)
        private=r(c,results(record()),local_identifiers=True)
        self.assertEqual(private["verification_checklist"][0]["cell_id"],"PRIVATE-cell")
        self.assertEqual(private["verification_checklist"][0]["check_id"],"PRIVATE-package")
        self.assertEqual(private["verification_checklist"][0]["expected_axes"]["runtime"]["version"],"3.12.16")

    def test_every_noncompletion_state_separate_no_native_failure(self):
        for state in ("queued","running","cancelled","runner_unavailable","skipped","not_run","timed_out","unknown","neutral"):
            result=r(contract(cell()),results(record(status=state,observed=False)))
            self.assertIn(state+"_not_native_pass_or_failure",result["required_evidence_states"])
            self.assertEqual(result["cells_with_recorded_native_failure"],0)
            self.assertEqual(result["cells_with_all_required_checks_report_satisfied"],0)


class IdentityTests(unittest.TestCase):
    def test_old_commit_same_tree_without_explicit_attestation_not_reused(self):
        c=contract(cell())
        ev=single(c,results(record(commit=A),commit=B))
        self.assertEqual(ev["evidence_state"],"record_commit_conflict")
        self.assertFalse(ev["requirement_satisfied"])
        ev=single(c,results(record(commit=B,tree=OTHER_TREE),commit=B,tree=TREE))
        self.assertEqual(ev["evidence_state"],"record_tree_conflict")
        ev=single(c,results(record(commit=None,tree=None),commit=B))
        self.assertEqual(ev["evidence_state"],"record_commit_unreported")

    def test_identical_tree_attestation_separate_not_fresh_native_verification(self):
        c=contract(cell())
        att={"from_commit":A,"to_commit":B,"tree":TREE}
        report=r(c,results(record(reuse=att),commit=B))
        ev=report["cells"][0]["checks"][0]
        self.assertEqual(ev["revision_relation"],"attested_identical_tree_reuse")
        self.assertEqual(ev["evidence_state"],"attested_tree_reuse_pass_recorded")
        self.assertFalse(ev["requirement_satisfied"])
        self.assertEqual(report["cells_with_exact_candidate_native_pass_or_failure"],0)
        self.assertIn("fresh",report["verification_checklist"][0]["action"])
        with self.assertRaises(InputError): parse_results(results(record(reuse=att),commit=B,tree=OTHER_TREE))
        with self.assertRaises(InputError): parse_results(results(record(reuse={**att,"from_commit":B}),commit=B))

    def test_artifact_per_check_digest_and_packaging_failure_without_artifact(self):
        c=contract(cell(checks=[check("PRIVATE-install","install")]))
        ev=single(c,results(record(check_="PRIVATE-install",build=ARTIFACT)))
        self.assertEqual(ev["evidence_state"],"expected_artifact_identity_unreported")
        ev=single(c,results(record(check_="PRIVATE-install",build=OTHER_ARTIFACT),artifacts=[artifact()]))
        self.assertEqual(ev["evidence_state"],"record_artifact_identity_conflict")
        ev=single(c,results(record(check_="PRIVATE-install"),artifacts=[artifact()]))
        self.assertEqual(ev["evidence_state"],"record_artifact_identity_unreported")
        ev=single(c,results(record(check_="PRIVATE-install",build=ARTIFACT),artifacts=[artifact()]))
        self.assertEqual(ev["evidence_state"],"native_pass_recorded")
        p=contract(cell(checks=[check("pack","packaging")]))
        ev=single(p,results(record(check_="pack",status="failed",produced=False)))
        self.assertEqual(ev["evidence_state"],"native_failure_recorded")
        self.assertEqual(ev["artifact_relation"],"explicit_packaging_failure_no_artifact_produced")
        self.assertFalse(ev["requirement_satisfied"])
        # Missing digest without explicit production evidence remains inconclusive.
        ev=single(p,results(record(check_="pack",status="failed")))
        self.assertEqual(ev["evidence_state"],"expected_artifact_identity_unreported")

    def test_package_artifact_identity_does_not_fill_install_identity(self):
        c=contract(cell(checks=[check("package","packaging"),check("install","install")]))
        rs=results(record(check_="package",build=ARTIFACT),record(check_="install",build=ARTIFACT),
                   artifacts=[artifact(check_="package")])
        checks=r(c,rs)["cells"][0]["checks"]
        self.assertEqual(checks[0]["evidence_state"],"native_pass_recorded")
        self.assertEqual(checks[1]["evidence_state"],"expected_artifact_identity_unreported")

    def test_tree_attestation_does_not_excuse_wrong_artifact(self):
        c=contract(cell(checks=[check("PRIVATE-install","install")]))
        att={"from_commit":A,"to_commit":B,"tree":TREE}
        ev=single(c,results(record(check_="PRIVATE-install",reuse=att,build=OTHER_ARTIFACT),commit=B,artifacts=[artifact()]))
        self.assertEqual(ev["revision_relation"],"attested_identical_tree_reuse")
        self.assertEqual(ev["evidence_state"],"record_artifact_identity_conflict")


class ProviderTests(unittest.TestCase):
    def test_saved_github_label_success_never_native_and_cancel_not_runner_unavailable(self):
        c=contract(cell(checks=[check("unit"),check("pack","packaging"),check("missing")]))
        maps=[{"name":"PRIVATE-macos-arm64","cell_id":"PRIVATE-cell","check_id":"unit"},
              {"name":"PRIVATE-pack","cell_id":"PRIVATE-cell","check_id":"pack"},
              {"name":"PRIVATE-absent","cell_id":"PRIVATE-cell","check_id":"missing"}]
        jobs=[gh_job(),gh_job("PRIVATE-pack","cancelled",id_=2)]
        report=r(c,results(github=gh(jobs,maps,total=3)))
        self.assertEqual(report["cells_with_exact_candidate_native_pass_or_failure"],0)
        ev=report["cells"][0]["checks"]
        self.assertEqual(ev[0]["evidence_state"],"provider_job_status_only")
        self.assertEqual(ev[0]["recorded_status"],"passed")
        self.assertEqual(ev[1]["evidence_state"],"cancelled_not_native_pass_or_failure")
        self.assertEqual(ev[2]["evidence_state"],"github_mapping_unobserved")
        self.assertIsNone(ev[2]["recorded_status"])
        self.assertFalse(report["github_provider_scope"]["pagination_complete_by_reported_count"])
        self.assertNotIn("PRIVATE",json.dumps(report))
        self.assertNotIn("example.test",json.dumps(report))

    def test_ambiguous_name_no_guess_and_unmapped_jobs_not_auto_matched(self):
        c=contract(cell())
        mapping=[{"name":"PRIVATE-duplicate","cell_id":"PRIVATE-cell","check_id":"PRIVATE-test"}]
        jobs=[gh_job("PRIVATE-duplicate"),gh_job("PRIVATE-duplicate",id_=2)]
        report=r(c,results(github=gh(jobs,mapping)))
        self.assertEqual(report["cells"][0]["checks"][0]["evidence_state"],"github_mapping_ambiguous")
        self.assertEqual(report["github_provider_scope"]["ambiguous_mapped_job_names"],1)
        report=r(c,results(github=gh([gh_job("PRIVATE-cell")],[])))
        self.assertEqual(report["cells"][0]["checks"][0]["evidence_state"],"required_check_not_observed")

    def test_duplicate_provider_mapping_and_mixed_runs_rejected(self):
        mapping=[{"name":"PRIVATE-macos-arm64","cell_id":"PRIVATE-cell","check_id":"PRIVATE-test"}]
        for jobs,maps,rows in (([gh_job()],mapping+mapping,[]),
                               ([gh_job()],mapping,[record()]),
                               ([gh_job(),gh_job("other",id_=2,run=2)],mapping,[])):
            with self.assertRaises((InputError,JsonInputError)):
                parse_results(results(*rows,github=gh(jobs,maps)))


class ComparisonTests(unittest.TestCase):
    def test_candidate_native_regression_vs_newly_unverified_and_recovery(self):
        c=parse_contract(contract(cell("mac-arm",axes(arch="arm64")),
                                  cell("mac-intel",axes(arch="x86_64")),
                                  cell("linux",axes(os_="linux",arch="x86_64"))))
        before=parse_results(results(record("mac-arm"),record("mac-intel",axes_=axes(arch="x86_64")),
                                     record("linux",axes_=axes(os_="linux",arch="x86_64"),status="failed")))
        after=parse_results(results(record("mac-arm",commit=B,status="cancelled",observed=False),
                                    record("mac-intel",commit=B,axes_=axes(arch="x86_64"),status="failed"),
                                    record("linux",commit=B,axes_=axes(os_="linux",arch="x86_64")),commit=B))
        report=compare_candidates(c,before,after)
        counts=report["transition_counts"]
        self.assertEqual(counts["native_pass_to_failure"],1)
        self.assertEqual(counts["native_pass_newly_unverified"],1)
        self.assertEqual(counts["native_failure_to_pass"],1)
        self.assertEqual(counts["required_satisfied_to_unsatisfied"],2)
        self.assertFalse(report["candidate_identity_comparison"]["same_commit"])
        self.assertNotIn("PRIVATE",json.dumps(report))
        self.assertNotIn(A,json.dumps(report))

    def test_random_partition_of_required_check_evidence(self):
        rng=random.Random(42)
        c=contract(cell(checks=[check(str(i)) for i in range(20)]))
        for _ in range(100):
            rows=[record(check_=str(i),status=rng.choice(["passed","failed","cancelled","unknown"]),
                         observed=bool(rng.randrange(2))) for i in rng.sample(range(20),rng.randrange(21))]
            report=r(c,results(*rows))
            counts=report["required_check_kinds"]["test"]
            self.assertEqual(counts["expected"],counts["satisfied"]+counts["recorded_failure"]+counts["unverified"])
            self.assertEqual(len(report["verification_checklist"]),counts["expected"]-counts["satisfied"])
            self.assertEqual(sum(report["required_evidence_states"].values()),20)
            self.assertEqual(sum(report["recorded_required_status_counts"].values()),len(rows))

    def test_unexpected_result_does_not_fill_missing_platform(self):
        c=contract(cell())
        report=r(c,results(record(cell_="unmapped")))
        self.assertEqual(report["unexpected_result_records"]["count"],1)
        self.assertEqual(report["cells_with_exact_candidate_native_pass_or_failure"],0)
        self.assertEqual(report["required_evidence_states"]["required_check_not_observed"],1)


class CliTests(unittest.TestCase):
    def test_cli_private_exact_checklist_and_default_no_private_data(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); c=root/"PRIVATE-contract.json"; a=root/"PRIVATE-before.json"; b=root/"PRIVATE-after.json"
            c.write_text(json.dumps(contract(cell(checks=[check(),check("PRIVATE-install","install")]))),encoding="utf-8")
            a.write_text(json.dumps(results(record(),record(check_="PRIVATE-install",build=ARTIFACT),artifacts=[artifact()])),encoding="utf-8")
            b.write_text(json.dumps(results(record(status="cancelled",commit=B,observed=False),
                                            record(check_="PRIVATE-install",commit=B,status="queued",observed=False),commit=B)),encoding="utf-8")
            original={p.name:p.read_bytes() for p in (c,a,b)}
            cmd=[sys.executable,str(SCRIPT),str(c),str(b),"--before",str(a)]
            for flag in ([],["--json"]):
                proc=subprocess.run(cmd+flag,text=True,capture_output=True,check=True)
                self.assertNotIn("PRIVATE",proc.stdout+proc.stderr)
                self.assertNotIn(A,proc.stdout)
                self.assertNotIn(B,proc.stdout)
                if flag:
                    report=json.loads(proc.stdout)
                    self.assertEqual(report["transition_counts"]["native_pass_newly_unverified"],2)
                else:
                    self.assertIn("newly unverified: 2",proc.stdout)
            private=subprocess.run(cmd+["--json","--local-identifiers"],text=True,capture_output=True,check=True)
            data=json.loads(private.stdout)
            self.assertEqual(data["after"]["candidate_identity"]["commit"],B)
            self.assertEqual(data["after"]["verification_checklist"][0]["cell_id"],"PRIVATE-cell")
            self.assertEqual(data["before"]["cells"][0]["checks"][1]["recorded_build_id"],ARTIFACT)
            self.assertEqual({p.name:p.read_bytes() for p in (c,a,b)},original)

    def test_large_closed_pipe_and_ordinary_output_failure(self):
        from coverwhy_compatibility_matrix import main
        with tempfile.TemporaryDirectory() as temp:
            c=Path(temp)/"contract.json"; rs=Path(temp)/"results.json"
            c.write_text(json.dumps(contract(*(cell(str(i),axes(version=str(i))) for i in range(100)))),encoding="utf-8")
            rs.write_text(json.dumps(results()),encoding="utf-8")
            proc=subprocess.Popen([sys.executable,str(SCRIPT),str(c),str(rs),"--json"],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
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
            with patch("coverwhy_compatibility_matrix.sys.stdout",fake),patch("coverwhy_compatibility_matrix.sys.stderr",err),patch(
                "coverwhy_compatibility_matrix._discard_failed_stdout"
            ):
                self.assertEqual(main([str(c),str(rs)]),2)
            self.assertNotIn("PRIVATE",err.getvalue())


class UnverifiedFailureTextTests(unittest.TestCase):
    def test_unverified_failed_results_are_named_as_failed(self):
        c=contract(cell(checks=[check("probe"),check("job")]))
        report=r(c,results(record(check_="probe",status="failed",axes_=axes(version=None)),
                           github=gh([gh_job(conclusion="failure")],[{"name":"PRIVATE-macos-arm64","cell_id":"PRIVATE-cell","check_id":"job"}])))
        self.assertEqual(report["required_check_kinds"]["test"]["recorded_failure"],0)
        self.assertEqual(report["required_check_kinds"]["test"]["unverified"],2)
        text=_text(report)
        self.assertNotIn("0 recorded failures",text)
        self.assertIn("0 verified failures; 2 unverified (including missing; 2 of them recorded as failed).",text)
        self.assertIn("unverified results recorded as failed 2.",text)
        self.assertEqual(text.count("(result recorded as failed)"),2)

    def test_verified_failure_and_missing_check_are_unchanged(self):
        c=contract(cell(checks=[check("a"),check("b")]))
        text=_text(r(c,results(record(check_="a",status="failed"))))
        self.assertIn("1 missing; 1 verified failures; 1 unverified (including missing).",text)
        self.assertNotIn("recorded as failed",text)


class UnlistedResultTextTests(unittest.TestCase):
    def test_unlisted_failure_is_mentioned_beside_a_satisfied_contract(self):
        text=_text(r(contract(cell()),results(record(),record(cell_="PRIVATE-unmapped",status="failed"))))
        self.assertIn("All declared requirements report satisfied",text)
        self.assertIn("Supplied results outside the contract, not assessed: 1.",text)
        self.assertNotIn("PRIVATE",text)

    def test_unlisted_results_in_the_earlier_file_are_mentioned_separately(self):
        listed,extra=results(record()),results(record(),record(cell_="PRIVATE-unmapped",status="failed"))
        text=_text(compare_candidates(parse_contract(contract(cell())),parse_results(extra),parse_results(listed)))
        self.assertIn("Earlier supplied results outside the contract, not assessed: 1.",text)
        self.assertNotIn("\nSupplied results outside",text)

    def test_no_line_without_unlisted_results(self):
        self.assertNotIn("outside the contract",_text(r(contract(cell()),results(record()))))


if __name__=="__main__":
    unittest.main()
