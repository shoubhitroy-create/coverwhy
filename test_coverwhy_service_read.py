"""Ordinary read-only local CLI replay over the controlled service examples."""
import copy
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import coverwhy_service_contract as contract
import coverwhy_service_store as store

ROOT = Path(__file__).resolve().parent
FIXTURES = ROOT / "examples/aggregate-service"


class LocalServiceReadTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cw-service-read-")
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name).resolve()
        self.db = self.work / "owned.db"
        store.init_store(self.db)
        for name in ("passed", "carried", "skipped"):
            evidence = contract.parse_evidence((FIXTURES / (name + ".json")).read_bytes())
            self.assertEqual(store.ingest(self.db, evidence)["result"], "stored")
        first = contract.parse_evidence((FIXTURES / "passed.json").read_bytes())
        other = copy.deepcopy(first)
        other["identity"]["repository"] = "example/other"
        self.assertEqual(store.ingest(self.db, other)["result"], "stored")
        self.before = self.db.read_bytes()

    def command(self, query, *args, repository="example/calc"):
        env = {**os.environ, "PYTHONPATH": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1"}
        proc = subprocess.run([sys.executable, "-B", "-m", "coverwhy_service_read",
                               query, "--db", str(self.db), "--project", "calc",
                               "--repository", repository, *args],
                              cwd=self.work, env=env, capture_output=True, timeout=20)
        self.assertEqual((proc.returncode, proc.stderr), (0, b""), proc.stdout)
        self.assertEqual(self.db.read_bytes(), self.before)
        self.assertEqual(sorted(p.name for p in self.work.iterdir()), ["owned.db"])
        return json.loads(proc.stdout)

    def test_exact_repository_and_run_preserve_native_evidence(self):
        data = self.command("run", "--run-id", "run-1")
        self.assertEqual(len(data["items"]), 1)
        row = data["items"][0]
        self.assertEqual((row["repository"], row["run_id"], row["gate"]),
                         ("example/calc", "run-1", "passed"))
        self.assertEqual(row["tests"]["records"], 3)
        self.assertEqual((row["tests"]["passed"], row["tests"]["skipped"]), (2, 1))
        scopes = {s["name"]: s for s in row["scopes"]}
        self.assertEqual((scopes["total"]["covered"], scopes["total"]["measured"]), (4, 4))
        self.assertEqual((scopes["flag:unit"]["covered"], scopes["flag:unit"]["measured"]), (3, 4))
        self.assertEqual((scopes["flag:integration"]["covered"], scopes["flag:integration"]["measured"]), (3, 4))
        # Same declared run ID in a different selected repository stays distinct.
        other = self.command("run", "--run-id", "run-1", repository="example/other")
        self.assertEqual(other["items"][0]["repository"], "example/other")
        self.assertEqual(self.command("run", "--run-id", "absent")["items"], [])
        with store.open_reader(self.db, recover_journal=False) as reader:
            self.assertEqual(reader.run("calc", "example/calc", "run-1"), data)

    def test_history_pagination_never_bridges_carried_or_missing_evidence(self):
        args = ("--branch", "main", "--scope", "flag:integration")
        first = self.command("history", *args, "--limit", "1")
        second = self.command("history", *args, "--limit", "1", "--cursor", first["next_cursor"])
        third = self.command("history", *args, "--limit", "1", "--cursor", second["next_cursor"])
        self.assertIsNone(third["next_cursor"])
        rows = [doc["items"][0] for doc in (first, second, third)]
        self.assertEqual([(r["run_id"], r["state"], r["covered"], r["measured"]) for r in rows],
                         [("run-3", "missing", None, None),
                          ("run-2", "carried", None, None),
                          ("run-1", "observed", 3, 4)])
        self.assertEqual(rows[1]["carried_from"], "1" * 40)
        self.assertEqual([r["delta"]["status"] for r in rows], ["withheld"] * 3)
        self.assertEqual(self.command("history", *args)["items"], rows)

    def test_test_series_keeps_absent_test_results_as_missing(self):
        document = self.command("tests", "--branch", "main")
        rows = document["items"]
        self.assertEqual([(r["run_id"], r["state"], r["records"]) for r in rows],
                         [("run-3", "missing", None), ("run-2", "missing", None),
                          ("run-1", "observed", 3)])
        self.assertEqual(rows[-1]["passed"], 2)
        self.assertEqual(rows[-1]["skipped"], 1)
        self.assertIsNone(rows[0]["passed"])
        self.assertIsNone(rows[1]["passed"])
        skipped = self.command("run", "--run-id", "run-3")["items"][0]
        self.assertEqual(skipped["gate"], "skipped")
        self.assertIsNone(skipped["tests"])

    def test_strict_reader_uses_no_write_for_normal_queries(self):
        with patch.object(store, "_write", side_effect=AssertionError("unexpected recovery write")) as writer:
            with store.open_reader(self.db, recover_journal=False) as reader:
                self.assertEqual(reader.run("calc", "example/calc", "run-1")["items"][0]["gate"], "passed")
                self.assertEqual(len(reader.history("calc", "example/calc", "main")["items"]), 3)
            writer.assert_not_called()
        self.assertEqual(self.db.read_bytes(), self.before)

    def test_strict_reader_reports_ordinary_sqlite_read_failure_without_recovery(self):
        # Emulate an operational read-only SQLite failure, not a malformed
        # database or an actual interrupted write. The strict reader must
        # propagate the problem rather than invoke its normal recovery hook.
        with (patch.object(store.Reader, "_begin",
                           side_effect=sqlite3.OperationalError("attempt to write a readonly database")),
              patch.object(store, "_write", side_effect=AssertionError("unexpected recovery write")) as writer):
            with self.assertRaises(store.StoreError):
                with store.open_reader(self.db, recover_journal=False):
                    pass
            writer.assert_not_called()
        self.assertEqual(self.db.read_bytes(), self.before)


if __name__ == "__main__":
    unittest.main()
