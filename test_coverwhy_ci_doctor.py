"""Integration tests for the one-shot saved CI evidence explainer."""
import errno
import gzip
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock,patch
import zipfile

from coverwhy_ci_doctor import (
    DoctorError, MAX_TOTAL_BYTES, MAX_TOTAL_LINES, MAX_UNITS,
    _text, compare_runs, diagnose_file, diagnose_manifest, support_report,
)
from log_input import LogInputError,MAX_BYTES

SCRIPT=Path(__file__).with_name("coverwhy_ci_doctor.py")


def ts(s):
    return f"2026-01-01T00:{s//60:02d}:{s%60:02d}Z"


def step(number=1,name="PRIVATE-Step",state="failure",start=10,end=20):
    return {"number":number,"name":name,"status":"completed","conclusion":state,
            "started_at":ts(start),"completed_at":ts(end)}


def gh(id_=1,name="PRIVATE-Job",state="failure",steps=None,attempt=1,run=99,
       workflow="PRIVATE-Workflow",status="completed"):
    return {"id":id_,"name":name,"run_id":run,"run_attempt":attempt,
            "workflow_name":workflow,"status":status,"conclusion":state,
            "created_at":ts(0),"started_at":ts(10),"completed_at":ts(30),
            "steps":steps if steps is not None else []}


def gl(id_=1,name="PRIVATE-GitLabJob",state="failed",pipeline=9):
    return {"id":id_,"name":name,"stage":"PRIVATE-Stage","status":state,
            "created_at":ts(0),"started_at":ts(10),"finished_at":ts(30),
            "pipeline":{"id":pipeline},"allow_failure":False}


LOG=("2026-01-01T00:00:00Z ##[group]PRIVATE-Step\n"
     "PRIVATE.go:12:3: undefined: PRIVATE\n"
     "2026-01-01T00:00:02Z ##[endgroup]\n"
     "ModuleNotFoundError: No module named 'PRIVATE-MODULE'\n"
     "##[error]Process completed with exit code 1.\n"
     "Authorization: Bearer PRIVATE-SECRET\n")


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)

    def write(self,name,text):
        path=self.root/name
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(text,encoding="utf-8")
        return path

    def metadata(self,name,rows,*,kind="github",total=None):
        data={"total_count":len(rows) if total is None else total,"jobs":rows} if kind=="github" else rows
        return self.write(name,json.dumps(data))

    def manifest(self,name,logs,meta=None):
        data={"version":1,"logs":logs}
        if meta is not None: data["metadata"]=meta
        return self.write(name,json.dumps(data))

    def cli(self,*args,**kwargs):
        return subprocess.run([sys.executable,str(SCRIPT),*map(str,args)],capture_output=True,text=True,**kwargs)


class SingleTests(Fixture):
    def test_single_joins_existing_location_marker_exit_and_timing(self):
        path=self.write("PRIVATE-path.txt",LOG)
        result=diagnose_file(str(path)).report
        self.assertEqual(result["overview"]["verdict"],"inconclusive")
        unit=result["logs"][0]
        self.assertIn("go.compiler",[m["signature"] for m in unit["markers"]["clusters"]])
        self.assertEqual(unit["termination"]["outcome_counts"],{"nonzero_exit":1})
        self.assertEqual(unit["locations"]["diagnostics"][0]["source_line"],12)
        self.assertEqual(unit["locations"]["diagnostics"][0]["log_refs"][0]["location_line"],2)
        self.assertEqual(unit["timing"]["observations"][0]["elapsed_us"],2_000_000)
        self.assertNotIn("PRIVATE",json.dumps(result))
        for flag in ("--json","--support"):
            cli=self.cli(path,flag,check=True)
            self.assertNotIn("PRIVATE",cli.stdout+cli.stderr)
        text=self.cli(path,check=True).stdout
        self.assertIn("Where to look first",text)
        self.assertIn("Source references",text)
        self.assertIn("not job verdict",text)
        self.assertNotIn("PRIVATE",text)

    def test_real_unittest_producer_output(self):
        path=self.write("local_producer.py","import unittest\nclass F(unittest.TestCase):\n def test_bad(self): self.assertEqual(1,2)\nunittest.main()\n")
        producer=subprocess.run([sys.executable,str(path)],capture_output=True,text=True)
        self.assertNotEqual(producer.returncode,0)
        output=self.write("producer.txt",producer.stderr)
        result=diagnose_file(str(output)).report
        self.assertIn("python.unittest_failure",[r["signature"] for r in result["diagnostic_groups"]])
        self.assertTrue(result["logs"][0]["locations"]["tracebacks"])
        self.assertEqual(result["overview"]["verdict"],"inconclusive")

    def test_printed_cancellation_and_success_not_job_status(self):
        path=self.write("a.txt","##[error]The operation was canceled.\nJob succeeded\n")
        r=diagnose_file(str(path)).report
        self.assertEqual(r["overview"]["verdict"],"inconclusive")
        self.assertIn("cancellation",r["logs"][0]["termination"]["outcome_counts"])
        self.assertTrue(any("cancellation context" in x for x in r["next_checks"]))

    def test_gzip_bom_and_partial_tail(self):
        path=self.root/"a.gz"
        path.write_bytes(gzip.compress(LOG.encode("utf-16")))
        self.assertEqual(diagnose_file(str(path)).report["logs"][0]["input"]["format"],"gzip")
        txt=self.write("tail.txt","prefix old marker\n"*60+LOG)
        r=diagnose_file(str(txt),tail_bytes=len(LOG.encode())).report
        self.assertEqual(r["overview"]["partial_log_units"],1)
        self.assertEqual(r["logs"][0]["input"]["line_reference"],"retained_window")
        self.assertIn("relative to the retained window",self.cli(txt,"--tail-bytes",len(LOG.encode()),check=True).stdout)
        with self.assertRaises(DoctorError):
            diagnose_file(str(txt),tail_bytes=len(LOG.encode()),show_paths=True)

    def test_closed_pipe_for_large_report_and_ordinary_failure(self):
        path=self.write("a.txt","\n".join(f"PRIVATE.go:{i}:3: undefined: PRIVATE" for i in range(1,257)))
        proc=subprocess.Popen([sys.executable,str(SCRIPT),str(path),"--json"],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        assert proc.stdout is not None
        proc.stdout.close()
        proc.stdout=None
        _,stderr=proc.communicate(timeout=15)
        self.assertEqual(proc.returncode,0,stderr)
        self.assertNotIn(b"Traceback",stderr)
        from coverwhy_ci_doctor import main
        fake=Mock(spec=io.TextIOBase)
        fake.fileno.return_value=1
        fake.isatty.return_value=False
        fake.encoding="utf-8"
        fake.write.side_effect=OSError(errno.ENOSPC,"PRIVATE")
        err=io.StringIO()
        with patch("coverwhy_ci_doctor.sys.stdout",fake),patch("coverwhy_ci_doctor.sys.stderr",err),patch(
            "coverwhy_ci_doctor._discard_failed_stdout"
        ):
            self.assertEqual(main([str(path)]),2)
        self.assertNotIn("PRIVATE",err.getvalue())

    def test_cp1252_terminal_and_piped_input(self):
        result=self.cli("-",input=LOG,env={**__import__("os").environ,"PYTHONIOENCODING":"cp1252"},check=True)
        self.assertIn("Outcome:",result.stdout)
        self.assertNotIn("PRIVATE",result.stdout+result.stderr)


class ArchiveTests(Fixture):
    def archive(self,name,members):
        path=self.root/name
        with zipfile.ZipFile(path,"w",compression=zipfile.ZIP_DEFLATED) as file:
            for key,value in members:
                file.writestr(key,value)
        return path

    def test_one_shot_zip_does_not_guess_jobs_or_repeat_identity(self):
        path=self.archive("PRIVATE-archive.zip",[("PRIVATE-job/step.txt",LOG),
                          ("PRIVATE-combined.log",LOG),("PRIVATE-binary.bin",b"\x00\xff")])
        r=diagnose_file(str(path)).report
        self.assertEqual(r["overview"]["log_units"],2)
        self.assertEqual(r["overview"]["archive_members_not_selected"],1)
        self.assertEqual(r["log_unit_scope"]["explicit_job_groups"],0)
        self.assertEqual(r["log_unit_scope"]["unpaired_log_units"],2)
        self.assertFalse(r["log_unit_scope"]["markers_in_multiple_explicit_jobs"])
        self.assertIn("go.compiler",r["log_unit_scope"]["markers_in_multiple_log_units"])
        self.assertNotIn("PRIVATE",json.dumps(r))
        self.assertIn("not necessarily distinct jobs",self.cli(path,check=True).stdout)
        selected=diagnose_file(str(path),member="PRIVATE-job/step.txt").report
        self.assertEqual(selected["overview"]["log_units"],1)

    def test_unsafe_corrupt_or_excessive_archive_rejected(self):
        bad=self.archive("bad.zip",[("../PRIVATE.txt",LOG)])
        with self.assertRaises(LogInputError): diagnose_file(str(bad))
        bad=self.archive("wide.zip",[(f"{i}.txt",LOG) for i in range(MAX_UNITS+1)])
        with self.assertRaises(DoctorError): diagnose_file(str(bad))
        bad=self.archive("huge.zip",[("PRIVATE.txt","x"*(MAX_BYTES+1))])
        with self.assertRaises(LogInputError): diagnose_file(str(bad))
        malformed=self.root/"bad2.zip"
        malformed.write_bytes(b"PK\x03\x04invalid")
        with self.assertRaises(LogInputError): diagnose_file(str(malformed))
        good=self.archive("good.zip",[("a.txt",LOG)])
        with self.assertRaises(DoctorError): diagnose_file(str(good),member="PRIVATE-missing.txt")
        cmd=self.cli(bad)
        self.assertEqual(cmd.returncode,2)
        self.assertNotIn("PRIVATE",cmd.stderr)

    def test_zip_combined_quota_and_manifest_exact_members(self):
        path=self.archive("a.zip",[("a.txt",LOG),("b.txt",LOG)])
        with patch("coverwhy_ci_doctor.MAX_TOTAL_BYTES",len(LOG.encode())+2):
            with self.assertRaises(DoctorError): diagnose_file(str(path))
        manifest=self.manifest("m.json",[{"label":"a","path":"a.zip","member":"a.txt"},
                                         {"label":"b","path":"a.zip","member":"b.txt"}])
        self.assertEqual(diagnose_manifest(str(manifest)).report["overview"]["log_units"],2)
        no_member=self.manifest("m2.json",[{"label":"a","path":"a.zip"}])
        with self.assertRaises(DoctorError): diagnose_manifest(str(no_member))


class MetaTests(Fixture):
    def test_failure_step_link_unpaired_failure_cancel_and_queue_timing(self):
        self.write("PRIVATE-path.txt",LOG)
        self.write("same.txt",LOG)
        self.metadata("jobs.json",[
            gh(1,steps=[step(1)]),
            gh(2,name="PRIVATE-Windows",state="cancelled"),
            gh(3,name="PRIVATE-Other",state="success",steps=[step(1,state="failure")]),
            gh(4,name="PRIVATE-Queue",state=None,status="queued"),
        ])
        meta={"format":"github","path":"jobs.json","job_labels":{"PRIVATE-linux":1,"PRIVATE-windows":2,"PRIVATE-other":3}}
        m=self.manifest("run.json",[{"label":"PRIVATE-unit","path":"PRIVATE-path.txt","job":"PRIVATE-linux","step":1},
                                    {"label":"PRIVATE-extra","path":"same.txt","job":"PRIVATE-linux"}],meta)
        run=diagnose_manifest(str(m))
        r=run.report; o=r["overview"]
        self.assertEqual(o["verdict"],"metadata_failure_observed")
        self.assertEqual(o["metadata_status_counts"]["cancelled"],1)
        self.assertEqual(o["metadata_status_counts"]["queued"],1)
        self.assertEqual(o["metadata_failure_jobs"],2)
        self.assertEqual((o["paired_failure_jobs_with_logs"],o["failed_jobs_without_logs"]),(1,1))
        self.assertEqual(r["metadata"]["failing_steps_without_exact_step_log"]["count"],1)
        link=r["logs"][0]["link"]
        self.assertEqual((link["metadata_job_position"],link["metadata_step_position"],link["metadata_job_state"]),(1,1,"failure"))
        self.assertEqual(link["metadata_creation_to_start_ms"],10_000)
        self.assertEqual(link["metadata_job_wall_ms"],20_000)
        self.assertEqual(r["diagnostic_groups"][0]["explicit_jobs"],1)
        self.assertEqual(r["diagnostic_groups"][0]["observed_in_log_units"],2)
        self.assertFalse(r["log_unit_scope"]["markers_in_multiple_explicit_jobs"])
        self.assertNotIn("PRIVATE",json.dumps(r))
        local=diagnose_manifest(str(m),show_labels=True,show_paths=True).report
        self.assertIn("PRIVATE-linux",json.dumps(local))
        self.assertNotIn("PRIVATE",json.dumps(support_report(local)))
        support=support_report(r)
        self.assertEqual(sum(support["metadata_status_counts"].values()),support["metadata_listed_jobs"])
        self.assertEqual(support["paired_failure_jobs_with_logs"]+support["failed_jobs_without_logs"],support["metadata_failure_jobs"])
        self.assertIn("Recorded failing steps",self.cli("--manifest",m,check=True).stdout)

    def test_common_patterns_count_distinct_explicit_jobs_not_copies(self):
        for name in ("a.txt","b.txt","c.txt"):
            self.write(name,LOG)
        m=self.manifest("run.json",[{"label":"a","path":"a.txt","job":"one"},
                                    {"label":"b","path":"b.txt","job":"one"},
                                    {"label":"c","path":"c.txt","job":"two"}])
        r=diagnose_manifest(str(m)).report
        item=next(row for row in r["diagnostic_groups"] if row["signature"]=="go.compiler")
        self.assertEqual((item["observed_in_log_units"],item["explicit_jobs"]),(3,2))
        self.assertIn("go.compiler",r["log_unit_scope"]["markers_in_multiple_explicit_jobs"])
        self.assertEqual(r["overview"]["verdict"],"inconclusive")

    def test_metadata_only_partial_success_unknown_and_cancellation(self):
        meta={"format":"github","path":"jobs.json","job_labels":{}}
        m=self.manifest("run.json",[],meta)
        self.metadata("jobs.json",[gh(state="success")],total=2)
        self.assertEqual(diagnose_manifest(str(m)).report["overview"]["verdict"],"inconclusive")
        self.metadata("jobs.json",[gh(state="success")])
        self.assertEqual(diagnose_manifest(str(m)).report["overview"]["verdict"],"metadata_all_listed_success")
        self.metadata("jobs.json",[gh(state="cancelled")])
        self.assertEqual(diagnose_manifest(str(m)).report["overview"]["verdict"],"metadata_noncompletion_observed")
        self.metadata("jobs.json",[gh(state="success",steps=[step(state="failure")])])
        self.assertEqual(diagnose_manifest(str(m)).report["overview"]["verdict"],"metadata_step_failure_observed")
        self.metadata("jobs.json",[gh(state="UNRECOGNIZED")])
        self.assertEqual(diagnose_manifest(str(m)).report["overview"]["verdict"],"inconclusive")

    def test_blank_link_is_not_usable_evidence(self):
        self.write("blank.txt","\n")
        self.metadata("jobs.json",[gh()])
        m=self.manifest("run.json",[{"label":"a","path":"blank.txt","job":"test"}],
                        {"format":"github","path":"jobs.json","job_labels":{"test":1}})
        r=diagnose_manifest(str(m)).report["overview"]
        self.assertEqual(r["partial_log_units"],1)
        self.assertEqual((r["paired_failure_jobs_with_logs"],r["failed_jobs_without_logs"]),(0,1))

    def test_gitlab_status_not_guaranteed_complete_and_no_steps_guessed(self):
        self.write("a.txt",LOG)
        self.metadata("jobs.json",[gl(state="success")],kind="gitlab")
        meta={"format":"gitlab","path":"jobs.json","job_labels":{"one":1}}
        m=self.manifest("run.json",[{"label":"a","path":"a.txt","job":"one"}],meta)
        r=diagnose_manifest(str(m)).report
        self.assertEqual(r["overview"]["verdict"],"inconclusive")
        self.assertFalse(r["metadata"]["scope"]["pagination_complete"])
        bad=self.manifest("bad.json",[{"label":"a","path":"a.txt","job":"one","step":1}],meta)
        with self.assertRaises(DoctorError): diagnose_manifest(str(bad))

    def test_no_automatic_metadata_match_from_filename(self):
        self.write("PRIVATE-Job.txt",LOG)
        self.metadata("jobs.json",[gh()])
        m=self.manifest("run.json",[{"label":"PRIVATE-Job","path":"PRIVATE-Job.txt"}],
                        {"format":"github","path":"jobs.json","job_labels":{"PRIVATE-Job":1}})
        r=diagnose_manifest(str(m)).report
        self.assertIsNone(r["logs"][0]["link"]["metadata_job_position"])
        self.assertEqual(r["overview"]["failed_jobs_without_logs"],1)


class CompareTests(Fixture):
    def paired(self,name,jobs,logs,labels=None):
        self.metadata(name+"/jobs.json",jobs)
        for i,data in enumerate(logs,1):
            self.write(f"{name}/unit-{i}.txt",data)
        specs=[{"label":f"unit-{i}","path":f"unit-{i}.txt","job":"same","step":i}
               for i in range(1,len(logs)+1)]
        return self.manifest(name+"/run.json",specs,
                             {"format":"github","path":"jobs.json","job_labels":labels or {"same":1}})

    def test_explicit_attempt_step_status_and_marker_changes(self):
        a=self.paired("before",[gh(steps=[step(1,"PRIVATE-one","failure"),step(2,"PRIVATE-two","success")])],[LOG,"ok\n"])
        b=self.paired("after",[gh(state="success",attempt=2,steps=[step(1,"PRIVATE-one","success"),step(2,"PRIVATE-two","success")])],
                      ["ok\n","ModuleNotFoundError: No module named 'PRIVATE-LATE'\n"])
        comp=compare_runs(diagnose_manifest(str(a)),diagnose_manifest(str(b)))
        c=comp["comparison"]
        self.assertEqual(c["attempt_relation"],"same_saved_run_later_attempt")
        self.assertEqual((c["comparable_metadata_jobs"],c["reported_failure_to_success"],c["paired_log_units"]),(1,1,2))
        step_changes=c["metadata_job_pairs"][0]["step_evidence"]["observed_failure_or_status_changes"]
        self.assertEqual((step_changes[0]["before_position"],step_changes[0]["before_state"],step_changes[0]["after_state"]),(1,"failure","success"))
        self.assertIn("only_in_base",[r["status"] for r in c["log_unit_pairs"][0]["marker_comparison"]["changes"]])
        self.assertIn("only_in_candidate",[r["status"] for r in c["log_unit_pairs"][1]["marker_comparison"]["changes"]])
        support=support_report(comp)
        self.assertEqual(support["comparison"]["reported_failure_to_success"],1)
        self.assertEqual(support["comparison"]["attempt_relation"],"same_saved_run_later_attempt")
        self.assertNotIn("PRIVATE",json.dumps(comp))
        cli=self.cli("--before",a,"--manifest",b,"--support",check=True)
        self.assertEqual(json.loads(cli.stdout),support)

    def test_recorded_job_or_step_conflict_abstains(self):
        a=self.paired("before",[gh(steps=[step(1,"PRIVATE-one")])],[LOG])
        b=self.paired("after",[gh(state="success",name="PRIVATE-renamed-job",steps=[step(1,"PRIVATE-one","success")])],["ok\n"])
        c=compare_runs(diagnose_manifest(str(a)),diagnose_manifest(str(b)))["comparison"]
        self.assertEqual(c["reported_failure_to_success"],0)
        self.assertEqual(c["paired_log_units"],0)
        self.assertEqual(c["metadata_job_pairs"][0]["relation"],"recorded_identity_conflict")
        b=self.paired("after",[gh(state="success",steps=[step(1,"PRIVATE-renamed-step","success")])],["ok\n"])
        c=compare_runs(diagnose_manifest(str(a)),diagnose_manifest(str(b)))["comparison"]
        self.assertEqual(c["metadata_job_pairs"][0]["step_evidence"]["matched_steps"],0)
        self.assertEqual(c["metadata_job_pairs"][0]["step_evidence"]["before_failure_positions_unmatched"],[1])
        self.assertEqual(c["paired_log_units"],0)

    def test_duplicate_step_names_never_comparable_and_reverse_attempt(self):
        a=self.paired("before",[gh(attempt=2,steps=[step(1,"PRIVATE-same"),step(2,"PRIVATE-same")])],[LOG])
        b=self.paired("after",[gh(attempt=1,steps=[step(1,"PRIVATE-same","success"),step(2,"PRIVATE-same","success")])],["ok\n"])
        c=compare_runs(diagnose_manifest(str(a)),diagnose_manifest(str(b)))["comparison"]
        self.assertEqual(c["attempt_relation"],"same_saved_run_earlier_attempt")
        self.assertEqual(c["metadata_job_pairs"][0]["step_evidence"]["matched_steps"],0)
        self.assertEqual(c["paired_log_units"],0)

    def test_missing_counterpart_does_not_become_deleted_or_fixed(self):
        self.write("one.txt",LOG); self.write("two.txt",LOG)
        a=self.manifest("before.json",[{"label":"one","path":"one.txt"}])
        b=self.manifest("after.json",[{"label":"two","path":"two.txt"}])
        c=compare_runs(diagnose_manifest(str(a)),diagnose_manifest(str(b)))["comparison"]
        self.assertEqual(c["paired_log_units"],0)
        self.assertTrue(all(row["relation"]=="not_supplied_on_both_sides" for row in c["log_unit_pairs"]))


class LimitsTests(Fixture):
    def test_manifest_traversal_duplicate_links_and_bad_shapes(self):
        self.write("a.txt",LOG)
        for rows in ([{"label":"a","path":"../PRIVATE.txt"}],[{"label":"a","path":"/PRIVATE.txt"}],
                     [{"label":"a","path":"a.txt"},{"label":"b","path":"a.txt"}],
                     [{"label":"a","path":"a.txt"},{"label":"a","path":"a.txt"}],
                     [{"label":"PRIVATE bad","path":"a.txt"}],[{"label":"a","path":"a.txt","step":1}]):
            m=self.manifest("bad.json",rows)
            cmd=self.cli("--manifest",m)
            self.assertEqual(cmd.returncode,2,cmd.stdout+cmd.stderr)
            self.assertNotIn("PRIVATE",cmd.stderr)
        m=self.write("bad.json",'{"version":1,"version":1,"logs":[]}')
        self.assertEqual(self.cli("--manifest",m).returncode,2)
        target=self.root/"sub"; target.mkdir()
        (target/"a.txt").write_text(LOG)
        link=self.root/"link"
        try: link.symlink_to(target,target_is_directory=True)
        except OSError: return
        m=self.manifest("bad.json",[{"label":"a","path":"link/a.txt"}])
        self.assertEqual(self.cli("--manifest",m).returncode,2)

    def test_oversize_plain_and_combined_limits(self):
        huge=self.root/"huge.txt"
        with huge.open("wb") as stream: stream.truncate(MAX_BYTES+1)
        cmd=self.cli(huge)
        self.assertEqual(cmd.returncode,2)
        self.write("a.txt",LOG); self.write("b.txt",LOG)
        m=self.manifest("m.json",[{"label":"a","path":"a.txt"},{"label":"b","path":"b.txt"}])
        with patch("coverwhy_ci_doctor.MAX_TOTAL_BYTES",len(LOG.encode())+2):
            with self.assertRaises(DoctorError): diagnose_manifest(str(m))
        with patch("coverwhy_ci_doctor.MAX_TOTAL_LINES",len(LOG.splitlines())):
            with self.assertRaises(DoctorError): diagnose_manifest(str(m))
        self.assertEqual(MAX_TOTAL_BYTES,32*1024*1024)
        self.assertEqual(MAX_TOTAL_LINES,250_000)


class CounterpartTests(Fixture):
    def compared(self,old,new,old_labels,new_labels):
        self.write("old.json",json.dumps({"total_count":len(old),"jobs":old}))
        self.write("new.json",json.dumps({"total_count":len(new),"jobs":new}))
        runs=[]
        for name,labels in (("old",old_labels),("new",new_labels)):
            path=self.write(name+"-m.json",json.dumps({"version":1,"logs":[],"metadata":{
                "format":"github","path":name+".json","job_labels":labels}}))
            runs.append(diagnose_manifest(str(path)))
        report=compare_runs(*runs)
        return report["comparison"],support_report(report)["comparison"],_text(report)

    def test_vanished_failing_job_is_visible(self):
        old=[gh(1,"linux","success"),gh(2,"windows","failure"),gh(3,"unlabelled","timed_out")]
        full,support,text=self.compared(old,[gh(4,"linux","success",run=100)],{"l":1,"w":2},{"l":1})
        for row in (full,support):
            self.assertEqual((row["unmatched_before_jobs"],row["unmatched_before_failure_jobs"],row["unmatched_after_jobs"]),(2,2,0))
            self.assertEqual(row["reported_failure_to_success"],0)
        self.assertIn("2 earlier job(s), 2 with failure evidence",text)

    def test_complete_pairing_adds_no_gap_line(self):
        old=[gh(1,"linux","failure")]
        full,_,text=self.compared(old,[gh(2,"linux","success",attempt=2)],{"l":1},{"l":1})
        self.assertEqual((full["unmatched_before_jobs"],full["unmatched_after_jobs"],full["reported_failure_to_success"]),(0,0,1))
        self.assertNotIn("Unmatched between",text)


class BoundedTextTests(Fixture):
    def shown(self,log):
        return _text(diagnose_file(str(self.write("log.txt",log))).report)

    def test_adverse_outcomes_lead_and_omissions_are_counted(self):
        text=self.shown("Exit status: 0\n"*4+"Command terminated by signal 9\n")
        self.assertIn("(not job verdict): unit 1 line 5: signal_termination;",text)
        self.assertIn("2 more record(s) not shown (1 of 5 not zero/success)",text)

    def test_exhausted_retry_leads(self):
        ok=("##[group]Attempt 1\nCommand completed after 1 attempt(s).\n##[endgroup]\n")
        bad="##[group]Attempt 1\nboom\n##[endgroup]\nFinal attempt failed. PRIVATE\n"
        text=self.shown(ok*3+bad)
        self.assertIn("flakiness claim): unit 1 line 10: initial failure_marker, final failure_marker;",text)
        self.assertIn("1 more record(s) not shown",text)
        self.assertNotIn("PRIVATE",text)

    def test_each_unit_keeps_its_worst_record(self):
        retry="##[group]Attempt 1\nboom\n##[endgroup]\nFinal attempt failed. PRIVATE\n"
        first=("Command terminated by signal 9\n"*3+"MemoryError\n"*3+retry*3)
        second="ERROR: Job failed: execution took longer than 1h0m0s\nOOMKilled\n"+retry
        self.write("a.txt",first); self.write("b.txt",second)
        path=self.manifest("two.json",[{"label":"a","path":"a.txt"},{"label":"b","path":"b.txt"}])
        text=_text(diagnose_manifest(str(path)).report)
        self.assertIn("unit 2 line 1: timeout;",text)
        self.assertIn("unit 2 line 2: oom_kill_marker;",text)
        self.assertIn("unit 2 line 3: initial failure_marker, final failure_marker;",text)
        self.assertEqual(text.count("; 1 more record(s) not shown"),3)

    def test_late_failure_is_not_displaced_by_other_units(self):
        # Unit 2 fails only after a zero exit; units 3-4 fail immediately.
        bad="Command terminated by signal 9\n"
        for name,log in (("a",bad*2),("b","Exit status: 0\n"+bad),("c",bad),("d",bad)):
            self.write(name+".txt",log)
        path=self.manifest("four.json",[{"label":n,"path":n+".txt"} for n in "abcd"])
        text=_text(diagnose_manifest(str(path)).report)
        self.assertIn("unit 1 line 1: signal_termination; unit 2 line 2: signal_termination; unit 3 line 1: signal_termination; "
                      "3 more record(s) not shown (5 of 6 not zero/success)",text)

    def test_short_lists_keep_log_order_without_notice(self):
        text=self.shown("Exit status: 0\nExit status: 0\n")
        self.assertIn("unit 1 line 1: zero_exit code 0; unit 1 line 2: zero_exit code 0.",text)
        self.assertNotIn("not shown",text)


if __name__=="__main__":
    unittest.main()
