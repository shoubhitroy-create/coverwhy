"""Compare legitimate local historical queries with portable aggregate exchange."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CONTEXT = ("--project", "shipping", "--branch", "main", "--scope", "parcel-linux")
TIMES = {n: f"2026-01-{n:02}T00:00:00Z" for n in range(1, 12)}
COMMITS = {n: f"{n:040x}" for n in TIMES}


class IndependentFamilyExchangeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        cls.low = cls.write("low.info", "SF:src/parcel.py\nDA:1,1\nDA:2,0\nLF:2\nLH:1\nend_of_record\n")
        cls.high = cls.write("high.info", "SF:src/parcel.py\nDA:1,1\nDA:2,1\nLF:2\nLH:2\nend_of_record\n")
        # Model an ordinary interrupted collection: the report retains the
        # intended summary but lacks one measured line's detail.
        cls.partial = cls.write("partial.info", "SF:src/parcel.py\nDA:1,1\nLF:2\nLH:1\nend_of_record\n")
        cls.go = cls.write("parcel.out", "mode: set\nparcel.go:2.1,4.1 2 1\n")
        cls.passing = cls.write("passed.xml", '<testsuite name="parcel" tests="1" failures="0"><testcase classname="quote" name="standard"/></testsuite>')
        cls.failing = cls.write("failed.xml", '<testsuite name="parcel" tests="1" failures="1"><testcase classname="quote" name="standard"><failure/></testcase></testsuite>')
        # Empty native test selection is incomplete, not one passing test.
        cls.empty = cls.write("empty.xml", '<testsuite name="parcel" tests="0" failures="0" errors="0" skipped="0"/>')
        cls.a, cls.b, cls.complete = [cls.root / f"{name}.sqlite" for name in ("a", "b", "union")]
        for db in (cls.a, cls.b, cls.complete):
            cls.history("init", "--db", db)
        rows = [
            (1, cls.low, cls.passing, True, "passed", None),
            (2, cls.partial, cls.failing, True, "failed", None),
            (3, cls.low, cls.passing, True, "passed", None),
            (4, cls.high, cls.empty, True, "passed", None),
            (5, cls.go, cls.passing, True, "passed", None),
            (6, None, None, False, "unknown", None),
            (7, cls.go, cls.passing, True, "passed", None),
            (8, cls.go, cls.failing, True, "failed", None),
            (9, cls.go, cls.passing, True, "passed", 8),
            (10, cls.go, cls.passing, True, "passed", None),
            (11, cls.go, cls.passing, False, "unknown", None),
        ]
        for values in rows:
            n = values[0]
            cls.record(cls.complete, *values)
            if n in {1, 2, 4, 6, 8, 10}:
                cls.record(cls.a, *values)
            if n in {2, 3, 5, 6, 7, 9, 11}:
                cls.record(cls.b, *values)
        cls.a_export = cls.export(cls.a, "a.json")
        cls.b_export = cls.export(cls.b, "b.json")
        cls.oracle = {row["run_id"]: row for row in cls.query(cls.complete)["rows"]}

    @classmethod
    def write(cls, name, text):
        path = cls.root / name
        path.write_text(text, encoding="utf-8")
        return path

    @staticmethod
    def invoke(module, *args):
        return subprocess.run([sys.executable, "-B", "-m", module, *map(str, args)],
                              capture_output=True, check=False)

    @classmethod
    def history(cls, *args):
        result = cls.invoke("coverwhy_history", *args)
        if result.returncode != 0:
            raise AssertionError(result.stderr)
        return json.loads(result.stdout)

    @classmethod
    def record(cls, db, n, cov, tests, complete, ci, timestamp):
        args = ["record", "--db", db, *CONTEXT, "--run-id", f"r{n}", "--commit",
                COMMITS[n], "--observed-at", TIMES[timestamp or n], "--ci-state", ci]
        if complete:
            args.append("--complete")
        if cov is None and tests is None:
            args.append("--no-reports")
        if cov is not None:
            args.extend(("--coverage", cov))
        if tests is not None:
            args.extend(("--tests", tests))
        cls.history(*args)

    @classmethod
    def query(cls, db):
        return cls.history("trend", "--db", db, *CONTEXT)

    @classmethod
    def export(cls, db, filename):
        result = cls.invoke("coverwhy_history", "trend", "--db", db, *CONTEXT)
        if result.returncode != 0:
            raise AssertionError(result.stderr)
        path = cls.root / filename
        path.write_bytes(result.stdout)
        return path

    def exchange(self, *flags, files=None):
        result = self.invoke("coverwhy_history_exchange", *CONTEXT, *flags,
                             *(files or (self.a_export, self.b_export)))
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout), result.stdout

    def test_legacy_exchange_remains_conservative_and_preserves_metadata(self):
        old, raw = self.exchange()
        self.assertEqual(old["schema"], "coverwhy-history-exchange-v1")
        rows = {r["run_id"]: r for r in old["runs"]}
        self.assertEqual(rows["r2"]["state"], "inconclusive")
        self.assertEqual(rows["r2"]["deltas"]["tests"], {"status": "missing_or_inconclusive_run"})
        self.assertEqual(self.oracle["r2"]["deltas"]["tests"]["failure"], 1)
        self.assertEqual(rows["r4"]["state"], "inconclusive")
        self.assertEqual(rows["r4"]["deltas"]["coverage"], {"status": "missing_or_inconclusive_run"})
        self.assertEqual(self.oracle["r4"]["deltas"]["coverage"]["covered"], 1)
        # Exchange never changes or rebases any actual observed producer count.
        for run, row in rows.items():
            self.assertEqual(row["observation"],
                             {k: v for k, v in self.oracle[run].items() if k != "deltas"})
        _, repeated = self.exchange(files=(self.b_export, self.a_export, self.a_export))
        self.assertEqual(repeated, raw)

    def test_independent_family_export_matches_local_trend_without_global_upgrade(self):
        new, raw = self.exchange("--family-deltas")
        self.assertEqual(new["schema"], "coverwhy-history-exchange-v2")
        rows = {r["run_id"]: r for r in new["runs"]}
        for run in ("r2", "r3", "r4", "r5"):
            self.assertEqual(rows[run]["deltas"], self.oracle[run]["deltas"])
        self.assertEqual(rows["r2"]["state"], "inconclusive")
        self.assertEqual(rows["r4"]["state"], "inconclusive")
        self.assertEqual(rows["r2"]["deltas"]["coverage"]["status"], "no_comparable_observation")
        self.assertEqual(rows["r4"]["deltas"]["tests"]["status"], "no_comparable_observation")
        self.assertEqual(rows["r5"]["deltas"]["coverage"]["status"], "incompatible_coverage_format")
        _, repeated = self.exchange("--family-deltas", files=(self.b_export, self.a_export, self.a_export))
        self.assertEqual(raw, repeated)

    def test_divergent_legitimate_exports_still_block_both_families(self):
        other = self.root / "another-observer.sqlite"
        self.history("init", "--db", other)
        self.record(other, 2, self.high, self.passing, True, "passed", None)
        other_export = self.export(other, "another-observer.json")
        report, _ = self.exchange("--family-deltas",
                                  files=(self.a_export, self.b_export, other_export))
        rows = {row["run_id"]: row for row in report["runs"]}
        self.assertEqual(rows["r2"]["reason"], "conflicting_aggregate_observations")
        self.assertIsNone(rows["r2"]["observation"])
        self.assertEqual(rows["r2"]["state"], "inconclusive")
        for run in ("r2", "r3"):
            self.assertEqual(rows[run]["deltas"],
                             {family: {"status": "missing_or_inconclusive_run"}
                              for family in ("coverage", "tests")})

    def test_no_gap_time_or_unattested_bridge(self):
        before = [p.read_bytes() for p in (self.a, self.b, self.complete)]
        new, _ = self.exchange("--family-deltas")
        rows = {r["run_id"]: r for r in new["runs"]}
        for run in ("r6", "r7", "r8", "r9", "r10", "r11"):
            expected = ("ambiguous_time" if run in ("r8", "r9", "r10")
                        else "missing_or_inconclusive_run")
            self.assertEqual(rows[run]["deltas"], {f: {"status": expected} for f in ("coverage", "tests")})
        self.assertEqual([p.read_bytes() for p in (self.a, self.b, self.complete)], before)
        self.assertEqual(rows["r6"]["state"], "missing")
        self.assertEqual(rows["r11"]["state"], "inconclusive")


if __name__ == "__main__":
    unittest.main()
