"""Controlled actual CSV ETL receipts and explicit lineage counterexamples."""
import copy
import csv
import errno
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import coverwhy_lineage_changes as lineage

ROOT = Path(__file__).resolve().parent
CANARY = "PRIVATE_PIPELINE_IDENTIFIER_44918"
PARTITIONS = ["partition-a", "partition-b"]
COLS = ["id", "partition", "active", "value"]


def stage(name, outputs=(), required=True):
    return {"id": name, "required": required,
            "expected_outputs": [{"artifact": artifact, "required_partitions": partitions} for artifact, partitions in outputs]}


def edge(source, target, artifact, same_run=True):
    return {"producer": source, "consumer": target, "artifact": artifact, "same_run": same_run}


def meta(digest="a"*64, schema="b"*64, rows=1, partitions=None):
    return {"digest": digest, "schema_digest": schema, "rows": rows, "partitions": list(PARTITIONS) if partitions is None else partitions}


def output(artifact, value=None):
    return {"artifact": artifact, **(meta() if value is None else value)}


def inp(producer, artifact, run_id, value=None, extent="whole"):
    return {"producer": producer, "artifact": artifact, "producer_run": run_id, "extent": extent,
            **(meta() if value is None else value)}


def execution(name, status="succeeded", inputs=(), outputs=()):
    return {"stage": name, "status": status, "inputs": list(inputs), "outputs": list(outputs)}


def receipt(run="run-old", stages=(), edges=(), records=(), scope="same-pipeline", complete=True):
    return {"schema": lineage.RECEIPT, "scope": {"id": scope, "complete": complete}, "run_id": run,
            "stages": list(stages), "edges": list(edges), "executions": list(records)}


def small_graph(run="run-a", *, same_run=True, producer_status="succeeded", consumer_status="succeeded", consumed=None):
    source = meta()
    return receipt(run, (stage("extract", [("raw", PARTITIONS)]), stage("load", [("clean", PARTITIONS)])),
                   (edge("extract", "load", "raw", same_run),),
                   (execution("extract", producer_status, outputs=[output("raw", source)]),
                    execution("load", consumer_status, [inp("extract", "raw", run, source) if consumed is None else consumed], [output("clean", source)])))


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(COLS)
        writer.writerows(rows)


def read_metadata(path):
    # Only explicitly generated synthetic fixture files; never used by the
    # production analyzer. Digests and row/partition evidence are really read.
    raw = path.read_bytes()
    with path.open(newline="", encoding="utf-8") as stream:
        parsed = list(csv.DictReader(stream))
    return meta(hashlib.sha256(raw).hexdigest(), hashlib.sha256(json.dumps(COLS).encode()).hexdigest(),
                len(parsed), sorted({row["partition"] for row in parsed}))


def controlled_etl(root, run, *, add_inactive=False, remove_b=False, skip_publish=False):
    root.mkdir()
    raw, clean, published = (root / x for x in ("raw.csv", "clean.csv", "published.csv"))
    rows = [["1", "partition-a", "yes", "5"], ["2", "partition-b", "yes", "7"], ["3", "partition-a", "no", "9"]]
    if remove_b:
        rows = [r for r in rows if r[1] != "partition-b"]
    if add_inactive:
        rows.append(["4", "partition-a", "no", "100"])
    write_csv(raw, rows)
    # Real deterministic transformation: inactive records are filtered.
    with raw.open(newline="", encoding="utf-8") as stream:
        selected = [list(row) for row in list(csv.reader(stream))[1:] if row[2] == "yes"]
    write_csv(clean, selected)
    raw_metadata, clean_metadata = read_metadata(raw), read_metadata(clean)
    records = [execution("extract", outputs=[output("raw", raw_metadata)]),
               execution("transform", inputs=[inp("extract", "raw", run, raw_metadata)], outputs=[output("clean", clean_metadata)])]
    if skip_publish:
        records.append(execution("publish", "skipped"))
    else:
        write_csv(published, selected)
        records.append(execution("publish", inputs=[inp("transform", "clean", run, clean_metadata)], outputs=[output("report", read_metadata(published))]))
    return receipt(run,
                   [stage("extract", [("raw", PARTITIONS)]), stage("transform", [("clean", PARTITIONS)]), stage("publish", [("report", PARTITIONS)])],
                   [edge("extract", "transform", "raw"), edge("transform", "publish", "clean")], records,
                   scope="synthetic-etl-same-contract")


class LineageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="cw-lineage-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()

    def write(self, name, data):
        path = self.root / name
        path.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode())
        return path

    def cli(self, *args, expected=0):
        p = subprocess.run([sys.executable, "-B", "-m", "coverwhy_lineage_changes", *map(str, args), "--json"],
                           cwd=ROOT, capture_output=True, text=True, timeout=20)
        self.assertEqual(p.returncode, expected, p.stderr + p.stdout)
        self.assertNotIn(CANARY, p.stdout + p.stderr)
        self.assertEqual(p.stderr, "")
        result = json.loads(p.stdout)
        self.assertEqual(result["schema"], lineage.REPORT)
        self.assertTrue(result["advisory_only"])
        return result

    def test_actual_etl_changed_whole_input_equal_output_digests(self):
        a = controlled_etl(self.root / "before", "run-old")
        b = controlled_etl(self.root / "after", "run-new", add_inactive=True)
        self.assertNotEqual(a["executions"][0]["outputs"][0]["digest"], b["executions"][0]["outputs"][0]["digest"])
        self.assertEqual(a["executions"][1]["outputs"][0]["digest"], b["executions"][1]["outputs"][0]["digest"])
        result = self.cli("compare", self.write("before.json", a), self.write("after.json", b))
        self.assertEqual(result["status"], "observed-comparison")
        self.assertFalse(result["scope"]["scope_proven"])
        self.assertEqual(result["lineage"]["candidate"]["recorded_status_counts"], {"recorded-metadata-match": 2})
        data = result["metadata_changes"]
        self.assertEqual(data["changed_known_input_digests"], 1)
        self.assertEqual(data["changed_known_output_digests"], 1)
        obs = data["changed_input_equal_output_digest_observations"]
        self.assertEqual(obs["count"], 1)
        self.assertEqual(obs["rows"][0]["equal_recorded_output_digests"], 1)
        self.assertEqual(data["inputs"]["rows"][0]["rows"]["delta"], 1)
        text = json.dumps(result)
        for sensitive in ("extract", "transform", "publish", "partition-a", "partition-b", "synthetic-etl-same-contract", "run-new", a["executions"][0]["outputs"][0]["digest"]):
            self.assertNotIn('"'+sensitive+'"', text)
        self.assertTrue(any("does not establish stale output" in reason for reason in result["review_reasons"]))

    def test_real_etl_missing_publish_and_required_partitions(self):
        a = controlled_etl(self.root / "before", "run-old")
        b = controlled_etl(self.root / "after", "run-new", remove_b=True, skip_publish=True)
        self.assertFalse((self.root / "after/published.csv").exists())
        result = self.cli("compare", self.write("before.json", a), self.write("after.json", b))
        self.assertEqual(result["required_previously_succeeded_now_not_succeeded"]["count"], 1)
        self.assertEqual(result["required_previously_succeeded_now_not_succeeded"]["rows"][0]["candidate"], "skipped")
        self.assertEqual(result["candidate_outputs"]["expected_output_not_recorded"]["count"], 1)
        drift = result["expected_output_drift"]
        self.assertEqual(drift["previously_recorded_common_expected_output_now_missing"]["count"], 1)
        # Raw and clean each actually lost required partition B; the missing
        # published artifact is separate, not counted as confirmed partitions.
        self.assertEqual(drift["newly_missing_common_required_partition_count"], 2)
        self.assertEqual(result["candidate_outputs"]["required_partition_observations_missing"], 2)
        self.assertIn("consumer-input-reference-missing", result["lineage"]["candidate"]["recorded_status_counts"])

    def test_within_run_whole_artifact_metadata_contradictions(self):
        a = small_graph("run-a")
        b = small_graph("run-b")
        # Synthetic tampering of receipt metadata only, no actual artifact claim.
        b["executions"][1]["inputs"][0].update(digest="c"*64, schema_digest="d"*64, rows=99, partitions=["partition-c"])
        result = self.cli("compare", self.write("base.json", a), self.write("head.json", b))
        self.assertEqual(result["lineage"]["candidate"]["recorded_status_counts"], {"contradictory-metadata": 1})
        row = result["lineage"]["new_or_changed_issue_observations"]["rows"][0]
        self.assertEqual(set(row["candidate_contradictory_fields"]), {"digest", "schema_digest", "rows", "partitions"})
        self.assertNotIn("c"*64, json.dumps(result))
        self.assertNotIn("d"*64, json.dumps(result))
        self.assertTrue(any("actual artifact" in limit for limit in result["limitations"]))

    def test_different_run_required_vs_prior_allowed(self):
        value = inp("extract", "raw", "older-run", meta("c"*64))
        for obligation, expected in ((True, "different-run-reference"), (False, "prior-or-external-run-unverified")):
            with self.subTest(obligation=obligation):
                result = lineage.inspect(lineage.parse_receipt(small_graph(same_run=obligation, consumed=value)))
                row = result["lineage"]["observations"]["rows"][0]
                self.assertEqual(row["status"], expected)
                self.assertNotIn("contradictory_fields", row)

    def test_unknown_run_and_subset_never_false_contradiction_or_match(self):
        for value, expected in ((inp("extract", "raw", None), "producer-run-reference-unknown"),
                                (inp("extract", "raw", "run-a", meta("c"*64, rows=0), "subset"), "nonwhole-consumption-unverified"),
                                (inp("extract", "raw", "run-a", meta("c"*64), "unknown"), "nonwhole-consumption-unverified")):
            result = lineage.inspect(lineage.parse_receipt(small_graph(consumed=value)))
            row = result["lineage"]["observations"]["rows"][0]
            self.assertEqual(row["status"], expected)
            self.assertNotIn("contradictory_fields", row)

    def test_known_fields_only_partial_match_or_unknown(self):
        a = small_graph()
        a["executions"][1]["inputs"][0].update(digest=None, schema_digest=None, rows=None, partitions=None)
        result = lineage.inspect(lineage.parse_receipt(a))
        self.assertEqual(result["lineage"]["recorded_status_counts"], {"metadata-unknown": 1})
        a["executions"][1]["inputs"][0]["rows"] = 1
        result = lineage.inspect(lineage.parse_receipt(a))
        self.assertEqual(result["lineage"]["recorded_status_counts"], {"partial-metadata-match": 1})
        row = result["lineage"]["observations"]["rows"][0]
        self.assertEqual(row["matching_fields"], ["rows"])
        self.assertEqual(len(row["unknown_fields"]), 3)

    def test_missing_stage_record_unknown_not_skipped_or_missing_partitions(self):
        a = small_graph("old-run")
        b = small_graph("new-run")
        b["executions"] = b["executions"][:1]
        result = lineage.compare(lineage.parse_receipt(a), lineage.parse_receipt(b))
        self.assertEqual(result["status"], "limited-receipt-comparison")
        self.assertEqual(result["candidate"]["required_stage_outcome_counts"], {"record-missing": 1, "succeeded": 1})
        self.assertEqual(result["candidate_outputs"]["expected_output_stage_record_missing"]["count"], 1)
        self.assertEqual(result["candidate_outputs"]["expected_output_not_recorded"]["count"], 0)
        self.assertEqual(result["expected_output_drift"]["newly_missing_common_required_partition_count"], 0)
        self.assertEqual(result["required_previously_succeeded_now_not_succeeded"]["rows"][0]["candidate"], "record-missing")
        self.assertEqual(result["lineage"]["candidate"]["recorded_status_counts"], {"consumer-stage-record-missing": 1})

    def test_explicit_stage_statuses_and_optional_not_required(self):
        raw = receipt(stages=[stage("required-a"), stage("required-b"), stage("required-c"), stage("required-d"), stage("optional", required=False)],
                      records=[execution("required-a", "failed"), execution("required-b", "unknown"), execution("required-c", "not-run"), execution("optional", "skipped")])
        result = lineage.inspect(lineage.parse_receipt(raw))
        self.assertEqual(result["current"]["required_stage_outcome_counts"], {"failed": 1, "unknown": 1, "not-run": 1, "record-missing": 1})
        self.assertEqual(result["current"]["required_stage_records_not_reported_succeeded"], 4)
        self.assertEqual(result["current"]["all_stage_outcome_counts"]["skipped"], 1)

    def test_contract_drift_and_same_run_do_not_establish_comparable_scope(self):
        a, b = small_graph("same-run"), small_graph("same-run")
        b["stages"][0]["expected_outputs"][0]["required_partitions"] = ["new-requirement"]
        result = lineage.compare(lineage.parse_receipt(a), lineage.parse_receipt(b))
        self.assertEqual(result["status"], "limited-receipt-comparison")
        self.assertFalse(result["scope"]["distinct_recorded_run_ids"])
        self.assertFalse(result["scope"]["same_declared_contract"])
        self.assertEqual(result["contract_drift"]["required_partition_contract_changed"]["count"], 1)
        self.assertEqual(result["candidate_outputs"]["required_partition_observations_missing"], 1)
        self.assertEqual(result["expected_output_drift"]["newly_missing_common_required_partition_count"], 0)

    def test_unknown_partitions_not_inferred_missing(self):
        a = small_graph()
        a["executions"][0]["outputs"][0]["partitions"] = None
        result = lineage.inspect(lineage.parse_receipt(a))
        self.assertEqual(result["outputs"]["required_partition_coverage_unknown"]["count"], 1)
        self.assertEqual(result["outputs"]["required_partition_observations_missing"], 0)

    def test_declared_edges_vs_unlisted_actual_producers_and_external_input(self):
        a = small_graph()
        a["executions"][1]["inputs"].extend([inp("unlisted", "extra", "run-a"), inp(None, "source-artifact", None), inp("extract", "unexpected", "run-a")])
        result = lineage.inspect(lineage.parse_receipt(a))
        self.assertEqual(result["lineage"]["recorded_status_counts"], {"recorded-metadata-match": 1, "undeclared-input-reference": 1, "unlisted-producer-reference": 1})
        self.assertEqual(result["lineage"]["external_inputs_unverified"], 1)
        self.assertNotIn("source-artifact", json.dumps(result))

    def test_metadata_match_does_not_upgrade_failed_status(self):
        result = lineage.inspect(lineage.parse_receipt(small_graph(producer_status="failed")))
        row = result["lineage"]["observations"]["rows"][0]
        self.assertEqual(row["status"], "recorded-metadata-match")
        self.assertEqual(row["producer_status"], "failed")
        self.assertEqual(result["current"]["required_stage_outcome_counts"]["failed"], 1)

    def test_input_changed_equal_output_not_inferred_with_unknown_or_subset(self):
        for unknown_output, subset in ((True, False), (False, True)):
            a, b = small_graph("run-a"), small_graph("run-b")
            b["executions"][1]["inputs"][0]["digest"] = "c"*64
            if unknown_output:
                a["executions"][1]["outputs"][0]["digest"] = None
                b["executions"][1]["outputs"][0]["digest"] = None
            if subset:
                a["executions"][1]["inputs"][0]["extent"] = "subset"
                b["executions"][1]["inputs"][0]["extent"] = "subset"
            result = lineage.compare(lineage.parse_receipt(a), lineage.parse_receipt(b))
            self.assertEqual(result["metadata_changes"]["changed_input_equal_output_digest_observations"]["count"], 0)

    def test_artifact_specific_transitive_impact_scope_and_cycles(self):
        stages = [stage("begin", [("raw-a", None), ("raw-b", None)]), stage("middle", [("clean", None)]),
                  stage("publish", [("done", None)]), stage("other")]
        edges = [edge("begin", "middle", "raw-a"), edge("begin", "other", "raw-b"), edge("middle", "publish", "clean"), edge("publish", "begin", "done", False)]
        raw = receipt(stages=stages, edges=edges, complete=False)
        result = self.cli("impact", self.write("receipt.json", raw), "begin", "--artifact", "raw-a")
        self.assertEqual(result["downstream_stage_count_excluding_root"], 2)
        self.assertEqual(result["direct_stage_count"], 1)
        self.assertEqual(result["transitive_only_stage_count"], 1)
        self.assertEqual(result["traversed_edge_count"], 3)
        self.assertEqual(result["traversed_edges_not_full_metadata_match"], 3)
        self.assertTrue(result["reachable_declared_cycle"])
        self.assertEqual(result["root_recorded_status"], "record-missing")
        self.assertEqual(result["status"], "possible-declared-impact-only")

    def test_long_iterative_impact_and_omissions(self):
        names = [f"stage-{n}" for n in range(3000)]
        raw = receipt(stages=[stage(n, [("artifact", None)]) for n in names],
                      edges=[edge(a, b, "artifact") for a, b in zip(names, names[1:])], complete=False)
        result = lineage.impact(lineage.parse_receipt(raw), names[0])
        self.assertEqual(result["downstream_stage_count_excluding_root"], 2999)
        self.assertEqual(result["downstream"]["omitted"], 2999-lineage.DETAILS)
        self.assertFalse(result["reachable_declared_cycle"])

    def test_deterministic_exact_counts_under_detail_cap(self):
        a, b = small_graph("a"), small_graph("b")
        b["executions"][1]["inputs"][0]["digest"] = "c"*64
        shuffled = copy.deepcopy(b)
        for key in ("stages", "edges", "executions"):
            shuffled[key].reverse()
        with patch.object(lineage, "DETAILS", 1):
            first = lineage.compare(lineage.parse_receipt(a), lineage.parse_receipt(b))
            second = lineage.compare(lineage.parse_receipt(a), lineage.parse_receipt(shuffled))
            self.assertEqual(first, second)
            rows = first["lineage"]["candidate"]["observations"]
            self.assertEqual(rows["count"], 1)
        with patch.object(lineage, "DETAILS", 0):
            result = lineage.inspect(lineage.parse_receipt(a))
            self.assertEqual(result["stages"]["count"], 2)
            self.assertEqual(result["stages"]["omitted"], 2)

    def test_graph_validation_duplicate_and_invalid_references(self):
        good = small_graph()
        bads = []
        for key in ("stages", "edges", "executions"):
            a = copy.deepcopy(good); a[key].append(copy.deepcopy(a[key][0])); bads.append(a)
        for key in ("inputs", "outputs"):
            a = copy.deepcopy(good); a["executions"][1][key].append(copy.deepcopy(a["executions"][1][key][0])); bads.append(a)
        a = copy.deepcopy(good); a["edges"][0]["artifact"] = "not-declared"; bads.append(a)
        a = copy.deepcopy(good); a["edges"][0]["producer"] = "undeclared"; bads.append(a)
        a = copy.deepcopy(good); a["executions"][0]["status"] = "pass"; bads.append(a)
        a = copy.deepcopy(good); a["stages"][0]["id"] = "../a"; bads.append(a)
        for rows in (True, -1, 10**15+1, 1.0):
            a = copy.deepcopy(good); a["executions"][0]["outputs"][0]["rows"] = rows; bads.append(a)
        a = copy.deepcopy(good); a["executions"][0]["outputs"][0]["partitions"] = ["a", "a"]; bads.append(a)
        for value in bads:
            with self.assertRaises(lineage.LineageInputError):
                lineage.parse_receipt(value)

    def test_bounds_abort_with_no_silent_drops(self):
        raw = small_graph()
        with patch.object(lineage, "MAX_ITEMS", 2):
            with self.assertRaisesRegex(lineage.LineageInputError, "aggregate"):
                lineage.parse_receipt(raw)
        with patch.object(lineage, "MAX_PARTITIONS", 4):
            with self.assertRaises(lineage.LineageInputError):
                lineage.parse_receipt(raw)

    def test_private_ids_never_echoed_even_on_error(self):
        raw = receipt(run=CANARY, stages=[stage(CANARY, [("artifact-private", ["private-partition"])])])
        path = self.write("receipt.json", raw)
        result = self.cli("inspect", path)
        self.assertNotIn("artifact-private", json.dumps(result))
        self.assertNotIn("private-partition", json.dumps(result))
        bad = self.cli("impact", path, "other-"+CANARY, expected=2)
        self.assertEqual(bad["status"], "invalid-input")
        proc = subprocess.run([sys.executable, "-B", "-m", "coverwhy_lineage_changes", "inspect", str(path), "--bad", CANARY],
                              cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        self.assertNotIn(CANARY, proc.stdout + proc.stderr)

    def test_duplicate_nested_nonfinite_and_oversized_json(self):
        for data in (b'{"schema":1,"schema":2}', b'{"count":NaN}',b'{"count":'+b"9"*5000+b"}", b"["*2000+b"]"*2000, b" "*(lineage.MAX_BYTES+1)):
            result = self.cli("inspect", self.write("bad.json", data), expected=2)
            self.assertEqual(result["status"], "invalid-input")
            self.assertNotIn("Traceback", json.dumps(result))

    def test_no_reads_of_linked_and_private_files(self):
        self.assertEqual(self.cli("inspect", self.write(".env", small_graph()), expected=2)["status"], "invalid-input")
        raw = self.write("receipt.json", small_graph()); linked = self.root / "linked.json"
        try:
            os.link(raw, linked)
        except OSError:
            self.skipTest("hardlinks unavailable")
        self.assertEqual(self.cli("inspect", linked, expected=2)["status"], "invalid-input")

    def test_symlink_not_followed(self):
        raw = self.write("receipt.json", small_graph()); linked = self.root / "linked.json"
        try:
            linked.symlink_to(raw)
        except OSError:
            self.skipTest("symlinks unavailable")
        self.assertEqual(self.cli("inspect", linked, expected=2)["status"], "invalid-input")

    @unittest.skipUnless(hasattr(os, "mkfifo"), "FIFO unsupported")
    def test_fifo_never_read(self):
        path = self.root / "stream.json"; os.mkfifo(path)
        self.assertEqual(self.cli("inspect", path, expected=2)["status"], "invalid-input")

    def test_closed_pipe_and_ordinary_output_failure(self):
        path = self.write("receipt.json", small_graph())
        child = subprocess.Popen([sys.executable, "-B", "-m", "coverwhy_lineage_changes", "inspect", str(path), "--json"],
                                 cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        assert child.stdout is not None and child.stderr is not None
        child.stdout.close(); err = child.stderr.read(); child.stderr.close()
        self.assertEqual(child.wait(timeout=20), 0, err)
        self.assertNotIn("BrokenPipeError", err)
        mock = Mock(spec=io.TextIOBase)
        mock.fileno.side_effect = OSError(errno.EBADF, CANARY)
        mock.write.side_effect = OSError(errno.ENOSPC, CANARY)
        with patch("coverwhy_lineage_changes.sys.stdout", mock), patch("coverwhy_lineage_changes._quarantine_stdout") as quarantine:
            with patch("coverwhy_lineage_changes.sys.stderr", io.StringIO()) as err_stream:
                self.assertEqual(lineage._emit("report", 0), 2)
                self.assertNotIn(CANARY, err_stream.getvalue())
            quarantine.assert_called_once()


class MetadataTextTests(unittest.TestCase):
    def text(self, before, after):
        docs = []
        for run, value in (("run-a", before), ("run-b", after)):
            docs.append(lineage.parse_receipt(receipt(run, (stage("extract", [("raw", PARTITIONS)]),),
                                                      records=(execution("extract", outputs=[output("raw", value)]),))))
        return lineage._render(lineage.compare(*docs))

    def test_row_count_drop_without_digests_is_visible(self):
        text = self.text(meta(None, None, 1000), meta(None, None, 0))
        self.assertIn("Changed known output digests: 0;", text)
        self.assertIn("extent or presence): 1 outputs, 0 inputs.", text)
        self.assertNotIn("extract", text)

    def test_equal_metadata_counts_zero(self):
        self.assertIn("extent or presence): 0 outputs, 0 inputs.", self.text(meta(None, None, 5), meta(None, None, 5)))


if __name__ == "__main__":
    unittest.main()
