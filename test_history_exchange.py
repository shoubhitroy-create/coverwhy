"""Portable aggregate exchange acceptance using actual local history CLI exports."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import coverwhy_history_exchange as exchange

HERE = Path(__file__).resolve().parent
CONTEXT = ["--project", "demo", "--branch", "main", "--scope", "unit-linux"]
COMMITS = {n: format(n, "x")*40 for n in range(1, 9)}
TIMES = {n: f"2026-01-{n:02}T00:00:00Z" for n in range(1, 9)}


def cli(module, cwd, *args):
    # Explicit matching source checkout in an isolated process; no network,
    # installed package entry point, external DB, or repository mutation.
    code = f"import sys;sys.path.insert(0,{str(HERE)!r});import {module};sys.exit({module}.main())"
    return subprocess.run([sys.executable, "-B", "-I", "-c", code, *map(str, args)],
                          cwd=cwd, capture_output=True, timeout=30)


class ExchangeCLI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.root = Path(cls._tmp.name)
        cls.low = cls.root/"source-low.info"
        cls.high = cls.root/"source-high.info"
        cls.low.write_text("SF:src/a.py\nDA:1,1\nDA:2,0\nLF:2\nLH:1\nend_of_record\n")
        cls.high.write_text("SF:src/a.py\nDA:1,1\nDA:2,1\nLF:2\nLH:2\nend_of_record\n")
        cls.passed = cls.root/"raw-observation.xml"
        cls.failed = cls.root/"raw-failed.xml"
        cls.passed.write_text('<testsuite name="s" tests="1" failures="0" errors="0" skipped="0">'
                              '<testcase classname="C" name="sensitive_identity_NEVER_COPY"/></testsuite>')
        cls.failed.write_text('<testsuite name="s" tests="1" failures="1" errors="0" skipped="0">'
                              '<testcase classname="C" name="sensitive_identity_NEVER_COPY">'
                              '<failure message="private-diagnostic"/></testcase></testsuite>')
        cls.a = cls.db("a")
        cls.b = cls.db("b")
        cls.c = cls.db("c")
        cls.identity = cls.db("identity")
        cls.gaps = cls.db("gaps")
        cls.flagged = cls.db("flagged", flags=True)
        cls.record(cls.a, 1, cls.low, cls.passed)
        cls.record(cls.a, 3, cls.high, cls.passed)
        cls.record(cls.b, 2, cls.low, cls.failed, ci="failed")
        cls.record(cls.b, 3, cls.high, cls.passed)
        cls.record(cls.c, 3, cls.low, cls.passed)
        cls.record(cls.identity, 3, cls.high, cls.passed, commit=COMMITS[6], when=TIMES[6])
        cls.record(cls.gaps, 4, None, None, ci="failed")
        cls.record(cls.gaps, 5, cls.high, cls.passed, when=TIMES[5])
        cls.record(cls.gaps, 6, cls.low, cls.passed, when=TIMES[5])
        cls.record(cls.flagged, 1, cls.low, cls.passed, flag="unit")
        cls.record(cls.flagged, 1, cls.high, cls.passed, flag="integration")
        cls.ta = cls.export("a-trend.json", "trend", cls.a)
        cls.tb = cls.export("b-trend.json", "trend", cls.b)
        cls.tc = cls.export("c-trend.json", "trend", cls.c)
        cls.tidentity = cls.export("identity-trend.json", "trend", cls.identity)
        cls.tgaps = cls.export("gaps-trend.json", "trend", cls.gaps)
        cls.tflag = cls.export("unit-flag.json", "trend", cls.flagged, "--flag", "unit")
        cls.totherflag = cls.export("integration-flag.json", "trend", cls.flagged, "--flag", "integration")
        cls.truncated = cls.export("truncated.json", "trend", cls.a, "--limit", 1)
        cls.audita = cls.export("audit-a.json", "audit-trend", cls.a, *cls.expect(1,2,3))
        cls.auditb = cls.export("audit-b.json", "audit-trend", cls.b, *cls.expect(1,3))
        cls.audit_mismatch = cls.export("audit-mismatch.json", "audit-trend", cls.a,
                                      "--expect", "r1", COMMITS[1], TIMES[1],
                                      "--expect", "r3", COMMITS[8], TIMES[3])

    @classmethod
    def history(cls, *args):
        result = cli("coverwhy_history", cls.root, *args)
        if result.returncode:
            raise AssertionError((args, result.stdout, result.stderr))
        return result.stdout

    @classmethod
    def db(cls, name, flags=False):
        path = cls.root/(name+".sqlite")
        cls.history("init", "--db", path, *(["--flags"] if flags else []))
        return path

    @classmethod
    def record(cls, db, n, coverage, tests, *, ci="passed", commit=None, when=None, flag=None):
        args = ["record", "--db", db, *CONTEXT, "--run-id", f"r{n}", "--commit", commit or COMMITS[n],
                "--observed-at", when or TIMES[n], "--ci-state", ci]
        if coverage is None and tests is None:
            args.append("--no-reports")
        else:
            args.append("--complete")
            if coverage is not None:
                args.extend(["--coverage", coverage])
            if tests is not None:
                args.extend(["--tests", tests])
        if flag is not None:
            args.extend(["--flag", flag])
        cls.history(*args)

    @staticmethod
    def expect(*numbers):
        return [item for n in numbers for item in ("--expect", f"r{n}", COMMITS[n], TIMES[n])]

    @classmethod
    def export(cls, name, command, db, *extra):
        path = cls.root/name
        path.write_bytes(cls.history(command, "--db", db, *CONTEXT, *extra))
        return path

    def run_exchange(self, *files, extra=(), expected=0):
        result = cli("coverwhy_history_exchange", self.root, *CONTEXT, *extra, *files)
        self.assertEqual(result.returncode, expected, (result.stdout, result.stderr))
        if expected == 0:
            self.assertFalse(result.stderr)
            return json.loads(result.stdout), result.stdout
        self.assertFalse(result.stdout)
        self.assertNotIn(str(self.root).encode(), result.stderr)
        self.assertIn(b"coverwhy-history-exchange:", result.stderr)
        return None, result.stderr

    @staticmethod
    def indexed(result):
        return {row["run_id"]: row for row in result["runs"]}

    def test_real_exports_reconcile_same_observation_across_distinct_inputs(self):
        got, raw = self.run_exchange(self.ta, self.tb)
        self.assertEqual(got["schema"], exchange.SCHEMA)
        self.assertEqual(got["distinct_exports"], 2)
        self.assertEqual([r["run_id"] for r in got["runs"]], ["r1","r2","r3"])
        runs = self.indexed(got)
        self.assertEqual(runs["r3"]["claims"][0]["export_count"], 2)
        self.assertEqual(len(runs["r3"]["claims"]), 1)
        self.assertEqual(runs["r3"]["observation"]["coverage"]["covered"], 2) # never sums duplicates
        self.assertEqual(runs["r2"]["observation"]["ci_state"], "failed")
        self.assertEqual(runs["r3"]["deltas"]["coverage"]["covered"], 1)
        self.assertNotIn(b"sensitive_identity_NEVER_COPY", raw)
        self.assertNotIn(b"raw-observation.xml", raw)
        self.assertNotIn(b"private-diagnostic", raw)
        self.assertNotIn(str(self.root).encode(), raw)

    def test_duplicate_and_reordered_exports_byte_identical(self):
        _, expected = self.run_exchange(self.ta, self.tb)
        reordered = self.root/"reformatted.json"
        reordered.write_text(json.dumps(json.loads(self.ta.read_bytes()), sort_keys=False, separators=(",",":")))
        _, actual = self.run_exchange(self.tb, reordered, self.ta, self.ta)
        self.assertEqual(actual, expected)

    def test_conflicting_aggregate_not_or_merged(self):
        got, _ = self.run_exchange(self.ta, self.tc)
        row = self.indexed(got)["r3"]
        self.assertEqual((row["state"], row["reason"], row["observation"]),
                         ("inconclusive", "conflicting_aggregate_observations", None))
        self.assertEqual(len({c["evidence_sha256"] for c in row["claims"]}), 2)
        self.assertEqual(row["deltas"]["coverage"]["status"], "missing_or_inconclusive_run")

    def test_conflicting_run_commit_or_time_not_guessed(self):
        got, _ = self.run_exchange(self.ta, self.tidentity)
        row = self.indexed(got)["r3"]
        self.assertEqual((row["state"], row["commit_sha"], row["observed_at"], row["observation"]),
                         ("inconclusive", None, None, None))
        self.assertEqual(row["reason"], "conflicting_run_identity")
        self.assertEqual(row["deltas"]["coverage"]["status"], "conflicting_run_order")

    def test_audit_gap_is_not_zero_and_blocks_adjacent_deltas(self):
        got, _ = self.run_exchange(self.audita)
        runs = self.indexed(got)
        self.assertEqual((runs["r2"]["state"], runs["r2"]["observation"]), ("missing", None))
        self.assertEqual(runs["r2"]["reason"], "expected_run_not_recorded")
        self.assertEqual(runs["r3"]["deltas"]["coverage"]["status"], "missing_or_inconclusive_run")
        self.assertTrue(got["inventory_truncated_or_inconclusive"])

    def test_audit_gap_only_reconciled_by_matching_actual_run(self):
        got, _ = self.run_exchange(self.audita,self.tb)
        row = self.indexed(got)["r2"]
        self.assertEqual(row["state"], "observed")
        self.assertEqual(row["reason"], "observed_export_reconciles_gap")
        self.assertEqual({claim["kind"] for claim in row["claims"]}, {"missing","observation"})
        self.assertEqual(row["observation"]["coverage"]["covered"], 1)
        self.assertTrue(got["inventory_truncated_or_inconclusive"])

    def test_unlisted_inventory_record_not_fabricated(self):
        got, _ = self.run_exchange(self.auditb)
        rows = self.indexed(got)
        self.assertEqual((rows["r2"]["state"], rows["r2"]["reason"], rows["r2"]["observation"]),
                         ("inconclusive","unlisted_run_without_observation",None))

    def test_mismatched_inventory_identity_cannot_be_reinterpreted(self):
        got, _ = self.run_exchange(self.audit_mismatch,self.ta)
        row = self.indexed(got)["r3"]
        self.assertEqual(row["state"],"inconclusive")
        self.assertIsNone(row["observation"])
        self.assertIn("mismatch", {c["kind"] for c in row["claims"]})

    def test_explicit_run_gap_and_tied_times(self):
        got, _ = self.run_exchange(self.tgaps)
        rows=self.indexed(got)
        self.assertEqual(rows["r4"]["state"],"missing")
        self.assertEqual(rows["r4"]["reason"],"recorded_no_reports")
        self.assertEqual(rows["r4"]["observation"]["coverage"]["state"],"not_collected")
        self.assertEqual(rows["r5"]["deltas"]["coverage"]["status"],"ambiguous_time")
        self.assertEqual(rows["r6"]["deltas"]["tests"]["status"],"ambiguous_time")

    def test_truncation_does_not_invent_missing_run(self):
        got,_ = self.run_exchange(self.truncated)
        self.assertTrue(got["inventory_truncated_or_inconclusive"])
        self.assertEqual(got["limited_exports"],1)
        self.assertEqual([r["run_id"] for r in got["runs"]],["r3"])

    def test_named_flag_must_be_explicit_and_not_mixed(self):
        got,_ = self.run_exchange(self.tflag,extra=("--flag","unit"))
        self.assertEqual(got["series"]["flag"],"unit")
        self.assertEqual(self.indexed(got)["r1"]["observation"]["flag"],"unit")
        self.run_exchange(self.tflag, expected=2)
        self.run_exchange(self.tflag, self.totherflag, extra=("--flag","unit"), expected=2)
        self.run_exchange(self.ta,self.tflag,extra=("--flag","unit"),expected=2)

    def test_wrong_series_rejected(self):
        changed=self.root/"wrong-series.json"
        obj=json.loads(self.ta.read_bytes())
        obj["rows"][0]["project"]="elsewhere"
        changed.write_text(json.dumps(obj))
        self.run_exchange(changed,expected=2)

    def test_duplicate_key_invalid_json_raw_report_and_bad_display_are_refused(self):
        duplicate=self.root/"duplicate-key.json"
        duplicate.write_text('{"schema":"x","schema":"y"}')
        malformed=self.root/"invalid-json.json"
        malformed.write_text('{"schema":NaN}')
        forged=self.root/"forged-display.json"
        obj=json.loads(self.ta.read_bytes())
        obj["rows"][0]["coverage"]["percentage_display"]="100.000000"
        forged.write_text(json.dumps(obj))
        for path in (duplicate,malformed,self.passed,forged):
            with self.subTest(path=path.name):
                self.run_exchange(path,expected=2)

    def test_input_deltas_are_not_copied_or_trusted(self):
        changed=self.root/"untrusted-deltas.json"
        obj=json.loads(self.ta.read_bytes())
        obj["rows"][1]["deltas"]["coverage"]={"claimed":"private-message-not-exported","covered":999}
        changed.write_text(json.dumps(obj))
        _,clean=self.run_exchange(self.ta)
        _,new=self.run_exchange(changed)
        self.assertEqual(clean,new)
        self.assertNotIn(b"private-message-not-exported",new)

    def test_limits_reject_instead_of_truncating_aggregate_exchange(self):
        self.run_exchange(*([self.ta]*(exchange.MAX_EXPORTS+1)),expected=2)
        with patch.object(exchange,"MAX_RUNS",2):
            with self.assertRaises(exchange.ExchangeError):
                exchange.merge_exports([self.ta.read_bytes(),self.tb.read_bytes()],project="demo",
                                       branch="main",scope="unit-linux")
        with patch.object(exchange,"MAX_EXPORT_BYTES",len(self.ta.read_bytes())-1):
            with self.assertRaises(exchange.ExchangeError):
                exchange.merge_exports([self.ta.read_bytes()],project="demo",branch="main",scope="unit-linux")

    def test_linked_local_input_is_not_followed(self):
        alias=self.root/"other-export.json"
        try:
            alias.symlink_to(self.ta)
        except (OSError,NotImplementedError):
            self.skipTest("symlinks unavailable")
        self.run_exchange(alias,expected=2)


if __name__=="__main__":
    unittest.main()
