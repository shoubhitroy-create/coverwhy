"""Controlled sanitized saved event observations; never remote crash access."""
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

import coverwhy_crash_changes as cw

ROOT=Path(__file__).parent
EXAMPLE=ROOT/"examples/crash-changes"
CANARY="PRIVATE_CANARY_CRASH_821"


def event(id_:str,key:str|None="group", *, kind:str="fingerprint", **kw:object)->dict:
    r={"event_id":id_,"environment":"prod","severity":"error","handled":True,**kw}
    if key is not None:
        r["identity"]={"kind":kind,"key":key}
    return r


def document(events:list[dict], *, release:str="base", scope:str="scope",
             environments:list[str]|None=None, complete:bool=True,sampling:str="unsampled",
             window:float|int|None=60,population:dict|None=None)->dict:
    cap={"complete":complete,"sampling":sampling}
    if window is not None:
        cap["window_seconds"]=window
    d={"schema":"coverwhy-crash-events-v1","scope":scope,"release":release,
       "environments":environments if environments is not None else ["prod"],"capture":cap,"events":events}
    if population is not None:
        d["population"]=population
    return d


def snapshot(events:list[dict],**kw:object)->cw.Snapshot:
    return cw.parse_snapshot(json.dumps(document(events,**kw))) # type: ignore[arg-type]


def compare(a:list[dict],b:list[dict],**kw:object)->dict:
    return cw.compare(snapshot(a),snapshot(b,release="head"),**kw) # type: ignore[arg-type]


def population(total:int,affected:int, *, attested:bool=True,kind:str="sessions")->dict:
    return {"attested_by_caller":attested,kind:{"total":total,"affected":affected}}


class ParseTests(unittest.TestCase):
    def test_unknown_labels_retained_as_unknown(self)->None:
        r=cw.inspect(snapshot([{"event_id":"a"}]))["capture"]
        self.assertEqual(r["events_without_family_identity"],1)
        self.assertEqual(r["events_without_environment_identity"],1)
        self.assertEqual(r["severity_counts"]["unknown"],1)
        self.assertEqual(r["handling_counts"]["unknown"],1)

    def test_native_and_private_fields_refused(self)->None:
        for extra in ({"message":CANARY},{"stacktrace":{"frames":[]}},{"user":{"id":CANARY}},
                      {"http_headers":{"Authorization":CANARY}},{"user_id":CANARY}):
            with self.subTest(extra=extra),self.assertRaises(cw.CrashError):
                snapshot([event("a",**extra)])
        with self.assertRaises(cw.CrashError):
            cw.parse_snapshot('{"event_id":"abc","exception":{"values":[]}}')

    def test_duplicate_event_ids_and_json_keys(self)->None:
        with self.assertRaises(cw.CrashError):
            snapshot([event("a"),event("a","other")])
        with self.assertRaises(cw.CrashError):
            cw.parse_snapshot('{"schema":"x","schema":"y"}')

    def test_invalid_identity_kind_or_token(self)->None:
        for e in (event("a","key",kind="unknown"),event("a","path/secret"),event("bad id"),
                  event("a","http://invalid.example"),event("a","group",environment="other")):
            with self.assertRaises(cw.CrashError):
                snapshot([e])

    def test_unknown_identity_null_is_not_inferred(self)->None:
        d=document([{"event_id":"a","identity":None,"frame_keys":["frame1"]}])
        r=cw.inspect(cw.parse_snapshot(json.dumps(d)))
        self.assertEqual(r["capture"]["unidentified_events_with_frame_records"],1)
        self.assertFalse(r["families"])

    def test_optional_record_lists_distinguish_empty_and_absent(self)->None:
        a=snapshot([event("a",frame_keys=[]),event("b")])
        r=cw.inspect(a)["families"][0]["candidate"]
        self.assertEqual(r["events_with_frame_records"],1)
        self.assertEqual(r["observed_events"],2)

    def test_duplicate_association_and_environment_rejected(self)->None:
        with self.assertRaises(cw.CrashError):
            snapshot([event("a",frame_keys=["a","a"])])
        with self.assertRaises(cw.CrashError):
            snapshot([event("a")],environments=["prod","prod"])

    def test_explicit_capture_metadata_types(self)->None:
        for kw in ({"complete":1},{"sampling":"probably"},{"window":0},{"window":-1},{"environments":[]}):
            with self.assertRaises(cw.CrashError):
                snapshot([],**kw)

    def test_actual_aggregate_constraints(self)->None:
        for p in (population(1,2),population(-1,0),population(2,-1),population(1.5,1), # type: ignore[arg-type]
                  {"attested_by_caller":True,"sessions":{"total":2,"affected":1,"ids":[CANARY]}}):
            with self.assertRaises(cw.CrashError):
                snapshot([],population=p)

    def test_depth_and_numeric_bounds(self)->None:
        for text in ("["*33+"]"*33,'{"schema":NaN}','{"schema":'+"9"*100+'}'):
            with self.assertRaises(cw.CrashError):
                cw.parse_snapshot(text)
        with patch.object(cw,"MAX_NODES",3),self.assertRaises(cw.CrashError):
            snapshot([event("a")])

    def test_event_count_limit(self)->None:
        with patch.object(cw,"MAX_EVENTS",1),self.assertRaises(cw.CrashError):
            snapshot([event("a"),event("b")])


class ComparisonTests(unittest.TestCase):
    def test_equal_total_family_and_cohort_change(self)->None:
        r=compare([event("a","old"),event("b","common")],
                  [event("c","new",severity="fatal",handled=False),event("d","common",handled=False)],
                  same_scope=True)
        self.assertEqual(r["observed_event_count_change"],0)
        self.assertTrue(r["same_total_different_recorded_cohorts"])
        self.assertEqual(r["handling_count_changes"]["unhandled"],2)
        self.assertEqual(r["family_status_counts"],{"matched_observations":1,
                          "only_in_base_observations":1,"only_in_candidate_observations":1})

    def test_repeated_family_is_distinct_events_not_distinct_users(self)->None:
        r=cw.inspect(snapshot([event("a"),event("b"),event("c","other")]))
        self.assertEqual(r["capture"]["families_repeated_in_capture"],1)
        self.assertEqual(r["capture"]["observed_events"],3)
        self.assertEqual(r["capture"]["observed_families"],2)

    def test_issue_fingerprint_never_alias(self)->None:
        r=compare([event("a","same",kind="issue")],[event("b","same",kind="fingerprint")],same_scope=True)
        self.assertEqual(r["family_status_counts"],{"only_in_base_observations":1,"only_in_candidate_observations":1})

    def test_scope_and_sampling_blocks_count_change(self)->None:
        a=snapshot([event("a")])
        for kw, reason in (({"scope":"different"},"declared_scope_changed"),
                           ({"sampling":"sampled"},"sampling_not_declared_unsampled"),
                           ({"complete":False},"capture_completeness_not_declared"),
                           ({"window":None},"capture_window_unrecorded"),({"window":61},"recorded_window_changed"),
                           ({"environments":["prod","stage"]},"declared_environment_scope_changed")):
            r=cw.compare(a,snapshot([event("b")],**kw),same_scope=True)
            self.assertEqual(r["status"],"comparison_inconclusive")
            self.assertIn(reason,r["comparability_reasons"])
            self.assertNotIn("observed_event_count_change",r)

    def test_no_attestation_no_deltas_even_matching(self)->None:
        r=compare([event("a")],[event("b")])
        self.assertEqual(r["comparability_reasons"],["caller_scope_unattested"])
        self.assertNotIn("observed_event_count_change",r["families"][0])
        self.assertNotIn("observed_count_change",r["cohorts"][0])

    def test_overlapping_event_ids_refuse_comparison(self)->None:
        r=compare([event("same")],[event("same","other")],same_scope=True)
        self.assertEqual(r["overlapping_event_id_count"],1)
        self.assertEqual(r["comparability_reasons"],["overlapping_event_ids_observed"])
        self.assertNotIn("observed_event_count_change",r)

    def test_unknown_family_suppresses_absence_claim_even_complete(self)->None:
        r=compare([event("a",None)],[event("b","new")],same_scope=True)
        self.assertTrue(r["status"]=="comparable_observed_captures")
        self.assertFalse(r["family_identity_comparable"])
        self.assertEqual(r["family_status_counts"],{"observed_in_candidate_other_capture_unknown":1})
        self.assertNotIn("observed_event_count_change",r["families"][0])

    def test_unknown_environment_remains_separate(self)->None:
        r=compare([event("a",environment=None)],[event("b")],same_scope=True)
        self.assertEqual(r["base"]["events_without_environment_identity"],1)
        self.assertTrue(any(row["environment_slot"] is None for row in r["cohorts"]))

    def test_nonoverlapping_environment_scope_not_zero(self)->None:
        a=snapshot([event("a")],environments=["prod"])
        b=snapshot([event("b",environment="stage")],environments=["stage"])
        r=cw.compare(a,b,same_scope=True)
        self.assertTrue(any(x["candidate_observations"] is None for x in r["cohorts"]))
        self.assertTrue(any(x["base_observations"] is None for x in r["cohorts"]))
        self.assertNotIn("observed_event_count_change",r)

    def test_release_labels_explicit_relation_without_echo(self)->None:
        r=cw.compare(snapshot([]),snapshot([],release="new"),same_scope=True)
        self.assertEqual(r["release_label_relation"],"different")
        self.assertEqual(r["observed_event_count_change"],0)

    def test_frame_and_context_associations_exact_observed_event_counts(self)->None:
        a=[event("a",frame_keys=["frame"],context_keys=["context1"]),
           event("b",frame_keys=["frame"],context_keys=["context1"])]
        z=[event("c",frame_keys=["frame"],context_keys=["context2"]),
           event("d",frame_keys=["other"],context_keys=["context2"])]
        r=compare(a,z,same_scope=True)
        frames=[x for x in r["associations"] if x["association_kind"]=="frame"]
        self.assertEqual({x["observed_event_count_change"] for x in frames},{-1,1})
        contexts=[x for x in r["associations"] if x["association_kind"]=="context"]
        self.assertEqual({x["observed_event_count_change"] for x in contexts},{-2,2})

    def test_partial_association_unknown_not_zero(self)->None:
        r=compare([event("a")],[event("b",frame_keys=["frame"])],same_scope=True)
        row=r["associations"][0]
        self.assertIsNone(row["base_event_observations"])
        self.assertEqual(row["base_records_supplied"],0)
        self.assertNotIn("observed_event_count_change",row)

    def test_empty_record_is_explicit_membership_evidence(self)->None:
        r=compare([event("a",frame_keys=[])],[event("b",frame_keys=["frame"])],same_scope=True)
        row=r["associations"][0]
        self.assertEqual(row["base_event_observations"],0)
        self.assertEqual(row["observed_event_count_change"],1)

    def test_selection_narrows_family_details_not_totals(self)->None:
        r=compare([event("a","x"),event("b","y")],[event("c","x"),event("d","z")],
                  same_scope=True,selected=("fingerprint","x"))
        self.assertEqual(len(r["families"]),1)
        self.assertEqual(r["base"]["observed_events"],2)
        self.assertEqual(r["candidate"]["observed_events"],2)
        self.assertTrue(r["selection_applied"])

    def test_omission_counts_bounded(self)->None:
        r=cw.inspect(snapshot([event(f"id{i}",f"group{i}") for i in range(300)]))
        self.assertEqual(r["capture"]["observed_families"],300)
        self.assertEqual(len(r["families"]),250)
        self.assertEqual(r["omitted_family_rows"],50)


class PopulationTests(unittest.TestCase):
    def test_exact_fraction_denominator_shift_does_not_imply_extra_people(self)->None:
        a=snapshot([],population=population(100,5))
        b=snapshot([],population=population(50,5))
        r=cw.compare(a,b,same_scope=True,same_population_definition=True)["population"]["sessions"]
        self.assertEqual(r["recorded_affected_count_change"],0)
        self.assertEqual(r["recorded_denominator_change"],-50)
        self.assertEqual(r["affected_fraction_change"],{"numerator":"1","denominator":"20"})
        self.assertTrue(r["fraction_moved_with_same_affected_count"])

    def test_population_definition_attestation_required_separately(self)->None:
        a=snapshot([],population=population(100,5))
        b=snapshot([],population=population(50,5))
        r=cw.compare(a,b,same_scope=True)["population"]["sessions"]
        self.assertEqual(r["comparison_status"],"population_definition_or_capture_unverified")
        self.assertNotIn("affected_fraction_change",r)
        self.assertEqual(r["base"]["affected_fraction"],{"numerator":"1","denominator":"20"})

    def test_population_unattested_or_missing_not_interpreted(self)->None:
        a=snapshot([],population=population(100,5,attested=False))
        b=snapshot([],population=population(50,5))
        r=cw.compare(a,b,same_scope=True,same_population_definition=True)["population"]["sessions"]
        self.assertEqual(r["base"],{"status":"caller_aggregate_attestation_missing"})
        self.assertEqual(r["comparison_status"],"attested_aggregate_missing")

    def test_zero_denominator_unknown(self)->None:
        a=snapshot([],population=population(0,0))
        b=snapshot([],population=population(10,0))
        r=cw.compare(a,b,same_scope=True,same_population_definition=True)["population"]["sessions"]
        self.assertIsNone(r["base"]["affected_fraction"])
        self.assertNotIn("affected_fraction_change",r)
        self.assertEqual(r["comparison_status"],"zero_denominator_fraction_unknown")

    def test_users_sessions_are_independent(self)->None:
        a=snapshot([],population={"attested_by_caller":True,"sessions":{"affected":3,"total":100},
                                 "users":{"affected":2,"total":10}})
        b=snapshot([],population={"attested_by_caller":True,"sessions":{"affected":4,"total":100},
                                 "users":{"affected":2,"total":20}})
        r=cw.compare(a,b,same_scope=True,same_population_definition=True)["population"]
        self.assertEqual(r["sessions"]["affected_fraction_change"],{"numerator":"1","denominator":"100"})
        self.assertEqual(r["users"]["affected_fraction_change"],{"numerator":"-1","denominator":"10"})

    def test_no_population_inferred_from_events(self)->None:
        row=cw.inspect(snapshot([event("a"),event("b")]))["population"]["sessions"]
        self.assertEqual(row["candidate"],{"status":"not_provided"})

    def test_fraction_exact_large_safe_integers(self)->None:
        n=(1<<53)-1
        a=snapshot([],population=population(n,n-1))
        b=snapshot([],population=population(n,n))
        r=cw.compare(a,b,same_scope=True,same_population_definition=True)["population"]["sessions"]
        self.assertEqual(r["affected_fraction_change"],{"numerator":"1","denominator":str(n)})


class CliTests(unittest.TestCase):
    def invoke(self,*args:str)->subprocess.CompletedProcess:
        return subprocess.run([sys.executable,"-m","coverwhy_crash_changes",*args],cwd=ROOT,
                              text=True,capture_output=True,timeout=10)

    def test_generator_and_standalone(self)->None:
        subprocess.run([sys.executable,str(EXAMPLE/"generate.py"),"--check"],cwd=ROOT,check=True)
        base=str(EXAMPLE/"base.json");head=str(EXAMPLE/"candidate.json")
        for case in (["inspect",base],["compare",base,head,"--same-scope","--same-population-definition"]):
            for flags in ([],["--json"]):
                r=self.invoke(*case,*flags)
                self.assertEqual(r.returncode,0,r.stderr)
                if flags:
                    self.assertTrue(json.loads(r.stdout)["advisory_only"])
                else:
                    self.assertIn("advisory only",r.stdout)

    def test_private_tokens_not_printed_and_invalid_args(self)->None:
        with tempfile.TemporaryDirectory() as tmp:
            a=Path(tmp)/(CANARY+"-a.json")
            b=Path(tmp)/(CANARY+"-b.json")
            first=event(CANARY+"a",CANARY+"id",environment=CANARY+"env",frame_keys=[CANARY+"frame"],
                        context_keys=[CANARY+"ctx"])
            second=event(CANARY+"b",CANARY+"id",environment=CANARY+"env",frame_keys=[CANARY+"frame"],
                         context_keys=[CANARY+"ctx"])
            a.write_text(json.dumps(document([first],scope=CANARY,release=CANARY+"r",
                                            environments=[CANARY+"env"])),encoding="utf-8")
            b.write_text(json.dumps(document([second],scope=CANARY,release=CANARY+"r2",
                                            environments=[CANARY+"env"])),encoding="utf-8")
            for args in (["inspect",str(a)],["compare",str(a),str(b),"--same-scope"]):
                for flag in ([],["--json"]):
                    r=self.invoke(*args,*flag)
                    self.assertEqual(r.returncode,0,r.stderr)
                    self.assertNotIn(CANARY,r.stdout+r.stderr)
            r=self.invoke("inspect",str(a),CANARY)
            self.assertEqual(r.returncode,2)
            self.assertNotIn(CANARY,r.stderr)
            a.write_text('{"'+CANARY+'":',encoding="utf-8")
            r=self.invoke("inspect",str(a))
            self.assertEqual(r.returncode,2)
            self.assertNotIn(CANARY,r.stderr)
            self.assertNotIn("Traceback",r.stderr)

    def test_nonregular_and_url_refused(self)->None:
        for path in (str(EXAMPLE),"https://invalid.example/"+CANARY):
            r=self.invoke("inspect",path)
            self.assertEqual(r.returncode,2)
            self.assertNotIn(CANARY,r.stderr)

    def test_closed_pipe_real_subprocess(self)->None:
        proc=subprocess.Popen([sys.executable,"-m","coverwhy_crash_changes","inspect",
                               str(EXAMPLE/"base.json"),"--json"],cwd=ROOT,
                              stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        assert proc.stdout is not None
        proc.stdout.close()
        proc.stdout=None
        _,err=proc.communicate(timeout=10)
        self.assertEqual(proc.returncode,0,err)
        self.assertEqual(err,b"")

    def test_nonpipe_output_error_not_success(self)->None:
        stream=Mock(spec=io.TextIOBase)
        stream.fileno.return_value=1
        stream.isatty.return_value=False
        stream.encoding="utf-8"
        stream.write.side_effect=OSError(errno.ENOSPC,CANARY)
        with patch.object(cw.sys,"stdout",stream),patch.object(cw.sys,"stderr",io.StringIO()) as err, \
                patch.object(cw,"_stdout_is_pipe",return_value=False),patch.object(cw,"_discard_failed_stdout"):
            result=cw.main(["inspect",str(EXAMPLE/"base.json")])
            self.assertEqual(result,2)
            self.assertNotIn(CANARY,err.getvalue())


if __name__=="__main__":
    unittest.main()
