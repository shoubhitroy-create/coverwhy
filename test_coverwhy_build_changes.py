"""Ninja v5 saved-log, graph and explicit cache evidence regressions."""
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

from coverwhy_build_changes import (
    InputError,MAX_BYTES,MAX_ROWS,MAX_MS,MAX_TIMESTAMP,
    compare,parse_metadata,parse_ninja,
)
from job_health import InputError as JsonInputError,parse_json

SCRIPT=Path(__file__).with_name("coverwhy_build_changes.py")


def row(output="PRIVATE-output",start=0,end=10,stamp=0,hash_="abcd"):
    return f"{start}\t{end}\t{stamp}\t{output}\t{hash_}\n"


def log(*rows):
    return parse_ninja(("# ninja log v5\n"+"".join(rows)).encode("utf-8"))


def meta(scope="PRIVATE-scope",complete=True,single=False,lineage=None,hash_=None,graph=None,cache=None):
    data={"version":1,"scope_id":scope,"log_complete":complete,"single_invocation":single}
    if lineage is not None: data["lineage_id"]=lineage
    if hash_ is not None: data["hash_context_id"]=hash_
    if graph is not None: data["graph"]=graph
    if cache is not None: data["cache"]=cache
    return data


def m(**kwargs):
    return parse_metadata(meta(**kwargs))


def graph(targets,inputs=(),complete=True):
    return {"complete":complete,"targets":[{"output":name,"dependencies":[{"input":dep,"kind":kind} for dep,kind in deps]}
                                         for name,deps in targets],"inputs":[{"input":name,"present":present} for name,present in inputs]}


def cache(*rows,complete=True,source="PRIVATE-source",schema="PRIVATE-schema"):
    return {"complete":complete,"source_id":source,"schema_id":schema,"records":list(rows)}


def event(id_="PRIVATE-event",target="PRIVATE-output",outcome="hit",key="PRIVATE-key"):
    data={"id":id_,"target":target,"outcome":outcome}
    if key is not None: data["key_id"]=key
    return data


class ParserTests(unittest.TestCase):
    def test_official_v5_layout_utf8_crlf_and_uint64_hash(self):
        a=log(row("a b/α.o",start=0,end=0,stamp=-1,hash_="ffffffffffffffff"))
        self.assertEqual(a.records[0].command_hash,(1<<64)-1)
        self.assertEqual(a.records[0].duration_ms,0)
        self.assertEqual(a.records[0].restat,-1)
        self.assertEqual(parse_ninja(b"# ninja log v5\r\n0\t1\t0\tx\t10\r\n").records[0].end_ms,1)
        self.assertEqual(len(log().records),0)

    def test_strict_malformed_unsupported_and_no_truncation(self):
        candidates=[b"",b"# ninja log v4\n",b"# ninja log v7\n",b"# ninja log v5",
                    b"# ninja log v5\n0\t1\t0\tPRIVATE\t1",b"# ninja log v5\n\n",
                    b"# ninja log v5\n1\t0\t0\tPRIVATE\t1\n",
                    b"# ninja log v5\n0\t1\t0\tPRIVATE\t12345678901234567\n",
                    b"# ninja log v5\n0\t1\t0\tPRIVATE\tzz\n",b"# ninja log v5\n0\t1\t0\t\t0\n",
                    b"# ninja log v5\n0\t1\t0\tPRIVATE\t0\t1\n",b"# ninja log v5\n0\t1\t0\t\x00\t1\n",
                    b"# ninja log v5\n0\t1\t0\t\xff\t1\n"]
        for bad in candidates:
            with self.subTest(bad=bad),self.assertRaises(InputError) as cm:
                parse_ninja(bad)
            self.assertNotIn("PRIVATE",str(cm.exception))
        for bad in (row(end=MAX_MS+1),row(stamp=MAX_TIMESTAMP+1),row(start=-1),row(output="a\tprivate")):
            with self.assertRaises(InputError): log(bad)

    def test_bounds_and_repeated_records_are_not_rejected_or_deduplicated(self):
        r=log(row(),row())
        self.assertEqual(len(r.records),2)
        self.assertEqual(len(r.outputs["PRIVATE-output"]),2)
        with self.assertRaises(InputError): parse_ninja(b"x"*(MAX_BYTES+1))
        with self.assertRaises(InputError): parse_ninja(b"# ninja log v5\n"+b"\n"*(MAX_ROWS+1))
        with patch("coverwhy_build_changes.MAX_OUTPUTS",1):
            with self.assertRaises(InputError): log(row("a"),row("b"))
        with self.assertRaises(InputError): log(row(output="x"*2050))

    def test_metadata_duplicate_graph_cache_and_unknown_fields(self):
        candidates=(
            {**meta(),"version":True},{**meta(),"log_complete":"yes"},{**meta(),"execute":"PRIVATE"},
            meta(graph=graph([("a",[]),("a",[])])),
            meta(graph=graph([("a",[("b","explicit"),("b","order_only")])])),
            meta(graph=graph([("a",[("b","validation")])])),
            meta(graph=graph([("a",[])],[("a",True)])),
            meta(graph=graph([], [("b","unknown")])),
            meta(cache=cache(event(),event())),
            meta(cache=cache(event(outcome="guess"))),
            meta(cache=cache(event(key=1))),
        )
        for value in candidates:
            with self.subTest(value=value),self.assertRaises(InputError) as cm: parse_metadata(value)
            self.assertNotIn("PRIVATE",str(cm.exception))
        with self.assertRaises(JsonInputError): parse_json(b'{"version":1,"version":1}')
        with patch("coverwhy_build_changes.MAX_EDGES",1):
            with self.assertRaises(InputError): m(graph=graph([("a",[("b","explicit"),("c","implicit")])]))


class InventoryTests(unittest.TestCase):
    def test_exact_output_inventory_latest_not_all_records_and_hash_context(self):
        a=log(row("a",end=10,hash_="1"),row("a",end=20,hash_="2"),row("b",end=2),row("gone",end=4))
        b=log(row("a",end=30,hash_="1"),row("b",end=1),row("new",end=8))
        r=compare(a,b)
        c=r["output_comparison"]["counts"]
        self.assertEqual((c["present_in_both"],c["only_before_records"],c["only_after_records"]),(2,1,1))
        self.assertEqual(c["latest_record_hash_value_changed"],1)
        self.assertEqual(c["compatible_hash_value_changed"],0)
        self.assertEqual(r["before"]["outputs_with_repeated_records"],1)
        slow=r["output_comparison"]["longest_latest_output_slowdowns"]["rows"][0]
        self.assertEqual((slow["before_latest_line"],slow["before_latest_duration_ms"],slow["after_latest_duration_ms"]),(3,20,30))
        r=compare(a,b,m(hash_="same"),m(hash_="same"))
        self.assertEqual(r["output_comparison"]["counts"]["compatible_hash_value_changed"],1)
        conflict=compare(a,b,m(scope="a",hash_="same"),m(scope="b",hash_="same"))
        self.assertEqual(conflict["output_comparison"]["counts"]["scope_conflict_pairs"],2)
        self.assertEqual(conflict["output_comparison"]["counts"]["latest_duration_increased"],0)
        self.assertEqual(conflict["output_comparison"]["counts"]["compatible_hash_value_changed"],0)

    def test_exact_prefix_append_only_with_declared_lineage(self):
        a=log(row("a",end=10),row("b",end=20))
        b=log(row("a",end=10),row("b",end=20),row("a",end=30),row("new",end=8),row("a",end=2))
        self.assertIsNone(compare(a,b)["append_evidence"]["appended_records"])
        r=compare(a,b,m(lineage="same"),m(lineage="same"))["append_evidence"]
        self.assertEqual(r["appended_records"],3)
        self.assertEqual(r["previously_observed_output_slots"]["count"],1)
        self.assertEqual(r["newly_observed_output_slots"]["count"],1)
        self.assertEqual(r["outputs_repeated_within_suffix"],1)
        self.assertEqual(r["longest_appended_records"]["rows"][0]["elapsed_ms"],30)
        rewritten=log(row("a",end=5),row("b",end=20))
        r=compare(a,rewritten,m(lineage="same"),m(lineage="same"))["append_evidence"]
        self.assertFalse(r["exact_record_prefix"])
        self.assertIsNone(r["appended_records"])
        self.assertIn("prefix_conflict",r["status"])

    def test_repeated_identical_rows_not_unique_build_count(self):
        a=log(row("a"),row("a"))
        r=compare(a,a,m(single=True),m(single=True))
        self.assertEqual(r["before"]["indistinguishable_repeated_rows"],1)
        self.assertIsNone(r["before"]["timeline"]["span_ms"])
        self.assertIn("conflicts",r["before"]["timeline"]["status"])

    def test_single_invocation_overlap_and_coincident_multioutput_not_command_concurrency(self):
        a=log(row("a",start=0,end=10,hash_="1"),row("b",start=0,end=10,hash_="1"),
              row("c",start=8,end=20,hash_="2"),row("zero",start=25,end=25))
        raw=compare(a,a)["before"]
        self.assertIsNone(raw["timeline"]["span_ms"])
        r=compare(a,a,m(single=True),m(single=True))["before"]
        t=r["timeline"]
        self.assertEqual((t["span_ms"],t["covered_interval_ms"],t["overlapping_output_interval_ms"],
                          t["peak_overlapping_output_records"]),(25,20,10,3))
        self.assertEqual(r["coincident_distinct_output_record_groups"],1)
        self.assertNotIn("work_ms",json.dumps(r))
        backwards=log(row("a",end=20),row("b",end=10))
        self.assertIsNone(compare(backwards,backwards,m(single=True),m(single=True))["before"]["timeline"]["span_ms"])

    def test_random_interval_union_by_independent_integer_grid(self):
        rng=random.Random(55)
        for _ in range(100):
            intervals=[(rng.randrange(20),rng.randrange(20,40)) for _ in range(rng.randrange(1,15))]
            intervals.sort(key=lambda pair:pair[1])
            a=log(*(row(str(i),start=s,end=e) for i,(s,e) in enumerate(intervals)))
            t=compare(a,a,m(single=True),m(single=True))["before"]["timeline"]
            grid=[sum(s<=tick<e for s,e in intervals) for tick in range(40)]
            self.assertEqual(t["covered_interval_ms"],sum(i>0 for i in grid))
            self.assertEqual(t["overlapping_output_interval_ms"],sum(i>=2 for i in grid))
            self.assertEqual(t["peak_overlapping_output_records"],max(grid))

    def test_appended_output_coobservations_never_assume_cause_or_missing_metadata(self):
        a=log(row("a",hash_="1"))
        b=log(row("a",hash_="1"),row("a",hash_="2"),row("new"))
        ga=graph([("a",[("x","explicit")])])
        gb=graph([("a",[("x","implicit")]),("unused",[("z","explicit")])])
        ca=cache(event("a","a","hit"))
        cb=cache(event("a","a","miss"),event("b","unused","invalidated"))
        r=compare(a,b,m(lineage="same",hash_="same",graph=ga,cache=ca),
                  m(lineage="same",hash_="same",graph=gb,cache=cb))["appended_output_coobservations"]
        self.assertEqual(r["appended_distinct_outputs"],2)
        self.assertEqual(r["compatible_latest_hash_value_change"]["count"],1)
        self.assertEqual(r["declared_dependency_edge_change"]["count"],1)
        self.assertEqual(r["explicit_after_cache_miss_or_invalidation"]["count"],1)
        self.assertIn("no causal link",r["basis"])
        self.assertIsNone(compare(a,b)["appended_output_coobservations"])
        r=compare(a,b,m(lineage="same"),m(lineage="same"))["appended_output_coobservations"]
        self.assertIsNone(r["explicit_after_cache_miss_or_invalidation"])
        self.assertIsNone(r["declared_dependency_edge_change"])

    def test_zero_appended_records_not_a_cache_hit(self):
        a=log(row())
        r=compare(a,a,m(lineage="same"),m(lineage="same"))
        self.assertEqual(r["append_evidence"]["appended_records"],0)
        self.assertIsNone(r["cache_evidence"]["comparison"])


class GraphTests(unittest.TestCase):
    def test_cycles_exact_scc_not_downstream_and_missing_unresolved_distinction(self):
        g=graph([("a",[("b","explicit")]),("b",[("a","order_only")]),
                 ("downstream",[("a","explicit"),("absent","implicit")]),
                 ("missing",[("external","explicit"),("unknown","implicit")]),
                 ("self",[("self","explicit")])],[("external",False),("unknown",None)])
        r=compare(log(),log(),m(graph=g),m(graph=g))["graph_evidence"]["after"]
        self.assertEqual((r["cyclic_target_groups"],r["targets_in_cycles"]),(2,3))
        self.assertEqual(sorted(group["target_count"] for group in r["cycle_groups"]),[1,2])
        self.assertEqual(r["explicitly_missing_referenced_inputs"],1)
        self.assertEqual(r["referenced_inputs_presence_unknown"],1)
        self.assertEqual(r["unresolved_dependency_identities"],1)
        self.assertEqual(r["targets_referencing_explicitly_missing_inputs"],1)
        self.assertEqual(r["declared_targets_with_no_saved_log_record"],5)

    def test_graph_changes_kind_change_not_double_count_and_scope_caveat(self):
        a=graph([("a",[("b","explicit"),("x","implicit")]),("b",[])],[("x",True)])
        b=graph([("a",[("b","order_only"),("y","implicit")]),("b",[]),("new",[])],[("x",False),("y",None)],False)
        r=compare(log(),log(),m(graph=a),m(graph=b))["graph_evidence"]
        self.assertEqual(r["status"],"partial_declared_graph_observations")
        c=r["comparison"]
        self.assertEqual((c["newly_observed_edges"]["count"],c["edges_only_in_before_graph"]["count"],c["edge_kind_changes"]["count"]),(1,1,1))
        self.assertEqual(c["edge_kind_changes"]["rows"][0]["before_positions"],[1,1])
        self.assertEqual(c["present_to_explicitly_missing_inputs"],1)
        self.assertIsNone(compare(log(),log(),m(graph=a),m(graph=b,scope="different"))["graph_evidence"]["comparison"])

    def test_long_dag_iterative_cycle_detection(self):
        n=5_000
        g=graph([(str(i),[(str(i+1),"explicit")] if i+1<n else []) for i in range(n)])
        r=compare(log(),log(),m(graph=g),m(graph=g))["graph_evidence"]["after"]
        self.assertEqual(r["cyclic_target_groups"],0)
        self.assertEqual(r["declared_edges"],n-1)


class CacheTests(unittest.TestCase):
    def test_explicit_counts_key_changes_hit_rate_exact_and_absence_not_hit(self):
        a=cache(event("a","a","hit","old"),event("b","b","miss"),event("c","c","invalidated"))
        b=cache(event("a","a","miss","new"),event("b","b","hit"),event("d","d","unknown"),event("e","e","miss"))
        r=compare(log(row("a")),log(row("a")),m(cache=a),m(cache=b))["cache_evidence"]
        c=r["comparison"]
        self.assertEqual(c["explicit_hit_to_miss"],1)
        self.assertEqual(c["explicit_miss_to_hit"],1)
        self.assertEqual(c["explicit_key_id_changed"],1)
        self.assertEqual(c["observations_only_in_before"],1)
        self.assertEqual(c["observations_only_in_after"],2)
        self.assertEqual(c["outcome_count_deltas"],{"hit":0,"miss":1,"invalidated":-1,"bypassed":0,"unknown":1})
        self.assertEqual(c["hit_fraction_delta_of_observed_hit_and_miss"],{"numerator":-1,"denominator":6})
        self.assertEqual(r["after"]["records_for_outputs_not_in_saved_log"],3)
        self.assertNotIn("PRIVATE",json.dumps(r))

    def test_partial_or_source_schema_mismatch_withheld_deltas(self):
        a=cache(event(outcome="hit"),complete=True)
        b=cache(event(outcome="miss"),complete=False)
        r=compare(log(),log(),m(cache=a),m(cache=b))["cache_evidence"]
        self.assertEqual(r["status"],"partial_compatible_cache_observations")
        self.assertIsNone(r["comparison"]["outcome_count_deltas"])
        self.assertEqual(r["comparison"]["explicit_hit_to_miss"],1)
        different=cache(event(outcome="miss"),source="OTHER")
        self.assertIsNone(compare(log(),log(),m(cache=a),m(cache=different))["cache_evidence"]["comparison"])
        different=cache(event(outcome="miss"),schema="OTHER")
        self.assertIsNone(compare(log(),log(),m(cache=a),m(cache=different))["cache_evidence"]["comparison"])

    def test_target_conflict_key_missing_and_unknown_no_lookup_rate(self):
        a=cache(event("a","target-a","unknown",None))
        b=cache(event("a","target-b","hit","new"))
        r=compare(log(),log(),m(cache=a),m(cache=b))["cache_evidence"]
        self.assertEqual(r["comparison"]["target_conflict_pairs"],1)
        self.assertEqual(r["comparison"]["matched_explicit_cache_observations"],0)
        self.assertEqual(r["comparison"]["explicit_key_id_changed"],0)
        self.assertIsNone(r["before"]["observed_hit_fraction_of_hit_and_miss"])
        self.assertIsNone(r["comparison"]["hit_fraction_delta_of_observed_hit_and_miss"])


class CliTests(unittest.TestCase):
    def test_cli_examples_inputs_unchanged_privacy_and_stdin(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); a=root/"PRIVATE-a.log"; b=root/"PRIVATE-b.log"
            a.write_text("# ninja log v5\n"+row(hash_="fedcba9876543210"),encoding="utf-8")
            b.write_text("# ninja log v5\n"+row(end=30,hash_="123456789abcdef0"),encoding="utf-8")
            am=root/"PRIVATE-a.json"; bm=root/"PRIVATE-b.json"
            g=graph([("PRIVATE-output",[("PRIVATE-input","explicit")])],[("PRIVATE-input",False)])
            am.write_text(json.dumps(meta(hash_="PRIVATE-hash-context",graph=g,cache=cache(event(outcome="hit")))),encoding="utf-8")
            bm.write_text(json.dumps(meta(hash_="PRIVATE-hash-context",graph=g,cache=cache(event(outcome="miss")))),encoding="utf-8")
            saved={p.name:p.read_bytes() for p in (a,b,am,bm)}
            cmd=[sys.executable,str(SCRIPT),str(a),str(b),"--before-meta",str(am),"--after-meta",str(bm)]
            for flag in ([],["--json"]):
                proc=subprocess.run(cmd+flag,capture_output=True,text=True,check=True)
                self.assertNotIn("PRIVATE",proc.stdout+proc.stderr)
                self.assertNotIn("fedcba9876543210",proc.stdout)
                self.assertNotIn("123456789abcdef0",proc.stdout)
                if flag:
                    self.assertEqual(json.loads(proc.stdout)["output_comparison"]["counts"]["compatible_hash_value_changed"],1)
                else:
                    self.assertIn("Declared after graph",proc.stdout)
            self.assertEqual({p.name:p.read_bytes() for p in (a,b,am,bm)},saved)
            proc=subprocess.run([sys.executable,str(SCRIPT),"-",str(b),"--json"],input=a.read_text(),capture_output=True,text=True,check=True)
            self.assertEqual(json.loads(proc.stdout)["before"]["records"],1)
            b.write_text("# ninja log v7\nPRIVATE",encoding="utf-8")
            proc=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(proc.returncode,2)
            self.assertNotIn("PRIVATE",proc.stdout+proc.stderr)

    def test_closed_pipe_and_ordinary_output_error(self):
        from coverwhy_build_changes import main
        with tempfile.TemporaryDirectory() as temp:
            a=Path(temp)/"a.log"
            a.write_text("# ninja log v5\n"+"".join(row(str(i),end=i) for i in range(1000)),encoding="utf-8")
            proc=subprocess.Popen([sys.executable,str(SCRIPT),str(a),str(a),"--json"],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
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
            with patch("coverwhy_build_changes.sys.stdout",fake),patch("coverwhy_build_changes.sys.stderr",err),patch(
                "coverwhy_build_changes._discard_failed_stdout"
            ):
                self.assertEqual(main([str(a),str(a)]),2)
            self.assertNotIn("PRIVATE",err.getvalue())


if __name__=="__main__":
    unittest.main()
