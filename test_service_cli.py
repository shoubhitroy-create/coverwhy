"""Real-subprocess tests for ``python -m coverwhy_service``; expected output is written by hand here."""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
A, B = "a" * 40, "b" * 40
CANARY = "PrivateServiceFixture_90417"
LIMITS = [
    "Identity, observation time, native status and shard completeness are caller assertions, not authenticated facts.",
    "Digests show equality of bytes only; they do not authenticate execution.",
    "Missing, incomplete and carried evidence is never zero and never current.",
    'Only the gate value "passed" is a pass; the gate is derived when queried and is not stored.',
    "The first evidence stored for a run is kept; later contradictory evidence is rejected and only its identity and "
    "digest are recorded.",
    "shared_sources marks runs of one repository with identical source digests, which can be copied evidence.",
]


def command(*args):
    return [sys.executable, "-m", "coverwhy_service", *map(str, args)]


def environment(**extra):
    env = {**os.environ, "PYTHONPATH": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"}
    return {**env, **extra}


def run(*args, cwd=None):
    return subprocess.run(command(*args), cwd=cwd, env=environment(), capture_output=True, timeout=60)


def compact(value):
    """Independent statement of the documented byte form."""
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("ascii")


def digest(evidence):
    return hashlib.sha256(compact(evidence)).hexdigest()


def missing(name="total"):
    return {"name": name, "unit": None, "state": "missing", "covered": None, "measured": None, "carried_from": None}


def evidence(run_id="1", *, project="shop", repository="org/web", branch="main", commit=A, day=1, covered=3, measured=4,
             native="passed", partial=False):
    """One hand-written envelope with a strict, passing policy (or a skipped job)."""
    code = {"passed": 0, "failed": 7, "skipped": None, "unknown": None}[native]
    result = {
        "kind": "coverwhy-aggregate-evidence", "schema_version": 1,
        "identity": {"project": project, "repository": repository, "branch": branch, "commit": commit, "run_id": run_id},
        "observed_at": f"2026-01-{day:02d}T00:00:00Z", "native": {"status": native, "exit_code": code},
        "shards": {"state": "unknown", "expected": None, "received": 0}, "scopes": [missing()],
        "policy": None, "tests": None, "sources": [],
    }
    if native != "skipped":
        result["scopes"] = [{"name": "total", "unit": "lines", "state": "observed", "covered": covered,
                             "measured": measured, "carried_from": None}]
        result["policy"] = {"mode": "strict", "verdict": "pass", "exit_code": 0,
                            "checks": {"pass": 1, "fail": 0, "inconclusive": 0, "not_applicable": 0}, "problems": 0,
                            "baseline_commit": None, "tool_version": "0.8.0"}
        seed = f"{project}/{repository}/{run_id}/{covered}/{measured}".encode()
        result["sources"] = [{"role": "policy-report", "sha256": hashlib.sha256(seed).hexdigest(), "bytes": 100}]
    if partial:
        result["shards"] = {"state": "partial", "expected": 2, "received": 1}
        result["scopes"][0].update(state="incomplete", covered=None, measured=None)
    return result


def run_row(item, *, gate="passed", conflicts=0):
    """The ``query runs`` row expected for a hand-written envelope."""
    return {**item["identity"], "observed_at": item["observed_at"], "digest": digest(item), "gate": gate,
            "conflicts": conflicts, "shared_sources": False, "native": item["native"], "shards": item["shards"],
            "policy": item["policy"]}


def document(query, items, cursor=None):
    return {"kind": "coverwhy-service-" + query, "schema_version": 1, "items": items, "next_cursor": cursor,
            "limits": LIMITS}


class ServiceCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="cw-service-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.db = self.root / "evidence.db"

    def ok(self, *args, code=0):
        result = run(*args, cwd=self.root)
        self.assertEqual((result.returncode, result.stderr), (code, b""), result.stdout)
        self.assertTrue(result.stdout.endswith(b"\n"))
        return json.loads(result.stdout)

    def refused(self, *args, code=2):
        result = run(*args, cwd=self.root)
        self.assertEqual(result.returncode, code, result.stdout)
        self.assertEqual(result.stderr.count(b"\n"), 1)
        for private in (CANARY.encode(), str(self.root).encode(), b"Traceback"):
            self.assertNotIn(private, result.stdout + result.stderr)
        return result.stderr.decode("ascii").strip()

    def put(self, name, value):
        path = self.root / name
        path.write_bytes(value if isinstance(value, bytes) else json.dumps(value, indent=1).encode())
        return path

    def store(self, *items):
        """A new store holding these envelopes, filled by the real command."""
        self.ok("init", "--db", self.db)
        if items:
            files = [self.put(f"e{index}.json", item) for index, item in enumerate(items)]
            self.assertEqual(self.ok("ingest", "--db", self.db, *files)["counts"]["stored"], len(items))

    def query(self, name, *args):
        return self.ok("query", name, "--db", self.db, *args)

    def ids(self, *args):
        return [item["run_id"] for item in self.query("runs", "--project", "shop", *args)["items"]]


class StoreCommandTests(ServiceCase):
    def test_init_migrate_and_no_overwrite(self):
        self.assertEqual(self.ok("init", "--db", self.db),
                         {"kind": "coverwhy-service-init", "schema_version": 1, "result": "created"})
        before = self.db.read_bytes()
        self.refused("init", "--db", self.db)
        self.assertEqual(self.db.read_bytes(), before)
        migrated = self.ok("migrate", "--db", self.db)
        version = migrated["to_version"]
        self.assertGreaterEqual(version, 2)
        self.assertEqual(migrated, {"kind": "coverwhy-service-migrate", "schema_version": 1, "result": "unchanged",
                                    "from_version": version, "to_version": version})

    def test_missing_foreign_and_corrupt_store(self):
        foreign = self.put(CANARY + ".db", b"not a database " * 100)
        for path in (self.root / (CANARY + "-absent.db"), foreign, self.root):
            self.refused("query", "projects", "--db", path)
            self.refused("migrate", "--db", path)
        self.assertEqual(foreign.read_bytes(), b"not a database " * 100)

    def test_store_failure_during_ingest_is_reported_per_file(self):
        files = [self.put(name, evidence(name[0])) for name in ("1.json", "2.json")]
        result = run("ingest", "--db", self.root / "absent.db", *files)
        self.assertEqual((result.returncode, result.stderr), (2, b"store is missing or inaccessible\n"))
        self.assertEqual(json.loads(result.stdout)["counts"],
                         {"stored": 0, "duplicate": 0, "conflict": 0, "error": 1, "not_attempted": 1})

    def test_empty_store(self):
        self.store()
        self.assertEqual(self.query("projects"), document("projects", []))
        self.assertEqual(self.query("runs", "--project", "shop"), document("runs", []))


class IngestTests(ServiceCase):
    def test_store_then_duplicate_is_idempotent(self):
        self.store()
        item = evidence()
        path = self.put("one.json", item)
        row = {"index": 0, "result": "stored", "digest": digest(item), "gate": "passed"}
        counts = {"stored": 1, "duplicate": 0, "conflict": 0, "error": 0, "not_attempted": 0}
        base = {"kind": "coverwhy-service-ingest", "schema_version": 1}
        self.assertEqual(self.ok("ingest", "--db", self.db, path), {**base, "items": [row], "counts": counts})
        # Other whitespace and key order are the same evidence.
        again = self.put("two.json", compact(item))
        self.assertEqual(self.ok("ingest", "--db", self.db, again), {
            **base, "items": [{**row, "result": "duplicate"}], "counts": {**counts, "stored": 0, "duplicate": 1}})
        self.assertEqual(self.query("runs", "--project", "shop"), document("runs", [run_row(item)]))

    def test_conflicts_exit_3_and_first_stays(self):
        first, content, moved = evidence(), evidence(covered=4), evidence(commit=B, day=2)
        self.store(first)
        for index, item in enumerate((content, moved)):
            result = self.ok("ingest", "--db", self.db, self.put(f"c{index}.json", item), code=3)
            self.assertEqual([row["result"] for row in result["items"]], ["conflict"])
        self.assertEqual(self.query("runs", "--project", "shop"),
                         document("runs", [run_row(first, conflicts=2)]))

        def side(item):
            return {"branch": "main", "commit": item["identity"]["commit"], "observed_at": item["observed_at"],
                    "digest": digest(item)}
        rows = [{"project": "shop", "repository": "org/web", "run_id": "1", "reason": reason, "stored": side(first),
                 "rejected": side(item)}
                for reason, item in (("identity_mismatch", moved), ("content_mismatch", content))]
        self.assertEqual(self.query("conflicts", "--project", "shop"), document("conflicts", rows))
        self.assertEqual(self.query("conflicts", "--project", "other"), document("conflicts", []))

    def test_several_files_are_separate_transactions(self):
        self.store(evidence())
        files = [self.put(name, item) for name, item in (
            ("a.json", evidence("2")), ("b.json", evidence(covered=1)), ("c.json", evidence("3")),
            ("d.json", evidence("3")))]
        result = self.ok("ingest", "--db", self.db, *files, code=3)
        self.assertEqual([(row["index"], row["result"]) for row in result["items"]],
                         [(0, "stored"), (1, "conflict"), (2, "stored"), (3, "duplicate")])
        self.assertEqual(result["counts"], {"stored": 2, "duplicate": 1, "conflict": 1, "error": 0, "not_attempted": 0})
        self.assertEqual(sorted(self.ids()), ["1", "2", "3"])

    def test_one_invalid_file_stores_nothing(self):
        self.store()
        good = self.put("good.json", evidence())
        self.refused("ingest", "--db", self.db, good, self.put(CANARY + ".json", b"{"))
        self.refused("ingest", "--db", self.db, good, self.root / (CANARY + "-absent.json"))
        self.assertEqual(self.ids(), [])

    def test_malformed_evidence(self):
        self.store()
        extra, zero_missing, digest_case, true_count = (copy.deepcopy(evidence()) for _ in range(4))
        extra[CANARY] = 1
        zero_missing["scopes"] = [{**missing(), "covered": 0, "measured": 0}]
        digest_case["identity"]["commit"] = "A" * 40
        true_count["scopes"][0]["covered"] = True
        duplicate_key = compact(evidence()).replace(b'{"identity"', b'{"schema_version":1,"identity"', 1)
        for value in (extra, zero_missing, digest_case, true_count, duplicate_key, b"", b"[]", b"\xff\xfe", b"NaN",
                      b"[" * 5000, b" " * (1024 * 1024 + 1)):
            with self.subTest(value=repr(value)[:60]):
                self.refused("ingest", "--db", self.db, self.put("bad.json", value))
        self.assertEqual(self.ids(), [])

    @unittest.skipUnless(os.name == "posix", "POSIX links")
    def test_linked_input_is_refused(self):
        self.store()
        os.symlink(self.put("real.json", evidence()), self.root / "link.json")
        self.refused("ingest", "--db", self.db, self.root / "link.json")

    def test_failed_skipped_unknown_and_partial_runs_are_stored(self):
        items = [evidence(gate, native=native) for gate, native in (
            ("native_failed", "failed"), ("skipped", "skipped"), ("native_unverified", "unknown"), ("passed", "passed"))]
        items.append(evidence("policy_inconclusive", partial=True))
        self.store(*items)  # exit 0
        for gate in (item["identity"]["run_id"] for item in items):
            with self.subTest(gate=gate):
                args = ("query", "run", "--db", self.db, "--project", "shop", "--repository", "org/web", "--run-id", gate)
                plain = run(*args)
                self.assertEqual(json.loads(plain.stdout)["items"][0]["gate"], gate)
                required = run(*args, "--require-gate")
                # The document does not change; only the exit code and stderr do.
                self.assertEqual((plain.returncode, required.stdout), (0, plain.stdout))
                self.assertEqual((required.returncode, required.stderr), (0, b"") if gate == "passed" else (
                    1, f"Required gate is not passed: {gate}\n".encode()))

    def test_native_failure_precedes_policy_failure(self):
        item = evidence(native="failed")
        item["policy"].update(verdict="fail", exit_code=1)
        item["policy"]["checks"].update({"pass": 0, "fail": 1})
        self.store(item)
        message = self.refused_gate("1")
        self.assertEqual(message, "Required gate is not passed: native_failed")

    def refused_gate(self, run_id):
        result = run("query", "run", "--db", self.db, "--project", "shop", "--repository", "org/web",
                     "--run-id", run_id, "--require-gate")
        self.assertEqual(result.returncode, 1)
        return result.stderr.decode().strip()

    def test_contradictions_never_meet_a_required_gate(self):
        red = evidence("red")
        red["tests"] = {"state": "observed", "records": 2, "passed": 1, "failed": 0, "error": 1, "skipped": 0, "unknown": 0}
        red["sources"].insert(0, {"role": "junit-report", "sha256": "0" * 64, "bytes": 9})
        self.store(red, evidence("twice"))
        self.assertEqual(self.refused_gate("red"), "Required gate is not passed: tests_contradict_native")
        run_twice = ("query", "run", "--db", self.db, "--project", "shop", "--repository", "org/web", "--run-id", "twice",
                     "--require-gate")
        self.assertEqual(run(*run_twice).returncode, 0)
        other = self.root / "other.json"
        other.write_text(json.dumps(evidence("twice", covered=4)), encoding="utf-8")
        self.assertEqual(run("ingest", "--db", self.db, other).returncode, 3)
        self.assertEqual(self.refused_gate("twice"), "Required gate is not passed: run_has_conflicts")

    def test_absent_run_never_meets_a_required_gate(self):
        self.store()
        self.assertEqual(self.query("run", "--project", "shop", "--repository", "org/web", "--run-id", "9"),
                         document("run", []))
        self.assertEqual(self.refused_gate("9"), "Required gate is not passed: run_not_found")


class QueryTests(ServiceCase):
    def test_filters(self):
        self.store(evidence("1", day=1), evidence("2", day=2, branch="dev"), evidence("3", day=3, commit=B),
                   evidence("4", day=4, native="failed"), evidence("5", day=5, repository="org/api"))
        for args, expected in (
                ((), "54321"), (("--order", "asc"), "12345"), (("--branch", "dev"), "2"), (("--commit", B), "3"),
                (("--repository", "org/api"), "5"), (("--run-id", "4"), "4"),
                (("--since", "2026-01-02T00:00:00Z", "--until", "2026-01-04T00:00:00Z"), "32"),
                (("--branch", "absent"), "")):
            with self.subTest(args=args):
                self.assertEqual("".join(self.ids(*args)), expected)

    def test_gate_filter(self):
        self.store(evidence("1", day=1), evidence("2", day=2, native="failed"), evidence("3", day=3, partial=True))
        for gate, expected in (("passed", ["1"]), ("native_failed", ["2"]), ("policy_inconclusive", ["3"]),
                               ("skipped", [])):
            with self.subTest(gate=gate):
                self.assertEqual(self.ids("--gate", gate), expected)

    def test_pagination_visits_every_run_once(self):
        self.store(*(evidence(str(day), day=day) for day in range(1, 6)))
        seen, cursor, issued, pages = [], None, None, 0
        while pages == 0 or cursor:
            page = self.query("runs", "--project", "shop", "--limit", "2", *(("--cursor", cursor) if cursor else ()))
            seen += [row["run_id"] for row in page["items"]]
            cursor, pages = page["next_cursor"], pages + 1
            issued = issued or cursor
        self.assertEqual((seen, pages), (["5", "4", "3", "2", "1"], 3))
        # A cursor belongs to one query.
        self.refused("query", "runs", "--db", self.db, "--project", "other", "--cursor", issued)
        self.refused("query", "runs", "--db", self.db, "--project", "shop", "--cursor", CANARY)

    def test_projects_and_repositories_are_isolated(self):
        self.store(evidence(covered=1), evidence(project="bank", covered=2), evidence(repository="org/api", covered=4))
        rows = [{"project": project, "repository": repository, "runs": 1, "branches": 1, "conflicts": 0,
                 "first_observed_at": "2026-01-01T00:00:00Z", "last_observed_at": "2026-01-01T00:00:00Z"}
                for project, repository in (("bank", "org/web"), ("shop", "org/api"), ("shop", "org/web"))]
        self.assertEqual(self.query("projects"), document("projects", rows))
        for project, repository, covered in (("bank", "org/web", 2), ("shop", "org/api", 4), ("shop", "org/web", 1)):
            history = self.query("history", "--project", project, "--repository", repository, "--branch", "main",
                                 "--scope", "total")
            self.assertEqual([row["covered"] for row in history["items"]], [covered])

    def test_history_keeps_gaps_and_zero_denominator(self):
        self.store(evidence("1", day=1), evidence("2", day=2, covered=0, measured=0),
                   evidence("3", day=3, native="skipped"))
        args = ("--project", "shop", "--repository", "org/web", "--branch", "main", "--scope")
        rows = self.query("history", *args, "total")["items"]
        self.assertEqual([(r["run_id"], r["state"], r["covered"], r["measured"], r["percent"]) for r in rows], [
            ("3", "missing", None, None, None), ("2", "observed", 0, 0, None), ("1", "observed", 3, 4, "75.00")])
        # A scope that no run mentions is a visible gap in every run.
        rows = self.query("history", *args, "flag:unit")["items"]
        self.assertEqual([(r["state"], r["recorded"], r["percent"]) for r in rows], [("missing", False, None)] * 3)

    def test_tests_query(self):
        item = evidence()
        item["tests"] = {"state": "observed", "records": 5, "passed": 2, "failed": 1, "error": 1, "skipped": 1,
                         "unknown": 0}
        item["sources"].insert(0, {"role": "junit-report", "sha256": "1" * 64, "bytes": 9})
        self.store(item, evidence("2", day=2))
        rows = self.query("tests", "--project", "shop", "--repository", "org/web", "--branch", "main")["items"]
        names = ("run_id", "state", "records", "passed", "failed", "error", "skipped", "unknown")
        self.assertEqual([tuple(row[name] for name in names) for row in rows], [
            ("2", "missing", None, None, None, None, None, None), ("1", "observed", 5, 2, 1, 1, 1, 0)])

    def test_invalid_arguments_do_not_echo(self):
        self.store()
        base = ("--db", self.db, "--project", "shop")
        for args in (
                ("query", "runs", "--db", self.db), ("query", "runs", *base, "--project", "x"),
                ("query", "runs", *base, "--proj", CANARY), ("query", "runs", *base, "--branch", CANARY + " x"),
                ("query", "runs", *base, "--limit", "0"), ("query", "runs", *base, "--limit", "201"),
                ("query", "runs", *base, "--gate", CANARY), ("query", "runs", *base, "--order", "up"),
                ("query", "runs", *base, "--since", "2026-02-30T00:00:00Z"),
                ("query", "runs", *base, "--since", "2026-01-02T00:00:00Z", "--until", "2026-01-02T00:00:00Z"),
                ("query", CANARY, "--db", self.db), ("query",), (), (CANARY,), ("ingest", "--db", self.db),
                ("serve", "--db", self.db, "--host", "0.0.0.0"), ("serve", "--db", self.db, "--port", "65536")):
            with self.subTest(args=args[:2] + args[4:]):
                self.refused(*args)

    @unittest.skipUnless(os.name == "posix", "POSIX pipe")
    def test_closed_stdout_pipe_has_no_traceback(self):
        self.store(evidence())
        read, write = os.pipe()
        os.close(read)
        try:
            result = subprocess.run(command("query", "projects", "--db", self.db), env=environment(), stdout=write,
                                    stderr=subprocess.PIPE, timeout=60)
        finally:
            os.close(write)
        self.assertEqual((result.returncode, result.stderr), (0, b""))


class BuildTests(ServiceCase):
    """Policy reports here come from the real coverwhy-check process."""

    def setUp(self):
        super().setUp()
        (self.root / "src").mkdir()
        self.put("src/app.py", b"def f(x):\n    return x\n\ndef g():\n    return 2\n")
        self.put("unit.info", b"TN:\nSF:src/app.py\nDA:1,1\nDA:2,1\nDA:4,1\nDA:5,0\nLF:4\nLH:3\nend_of_record\n")
        self.identity = ("--project", "shop", "--repository", "org/web", "--branch", "main", "--commit", A,
                         "--run-id", "1", "--observed-at", "2026-01-01T00:00:00Z")
        self.passed = ("--native-status", "passed", "--native-exit", "0")

    def policy(self, minimum="70", *extra):
        self.put("coverwhy.json", {"schema_version": 1, "project": {"min": minimum},
                                   "flags": {"unit": {"format": "lcov", "reports": ["unit.info"]}}})
        result = subprocess.run([sys.executable, "-m", "coverwhy_policy", "--json", "--commit", A, *extra],
                                cwd=self.root, env=environment(), capture_output=True, timeout=60)
        self.put("policy.json", result.stdout)
        return ("--policy-report", "policy.json", "--policy-exit", str(result.returncode), "--policy-mode",
                "advisory" if extra else "strict")

    def build(self, *args):
        return self.ok("build", *self.identity, *args)

    def test_strict_pass_with_junit(self):
        policy = self.policy()
        self.put("junit.xml", b'<testsuite tests="3"><testcase classname="c" name="a"/><testcase classname="c" name="b">'
                              b'<failure/></testcase><testcase classname="c" name="d"><skipped/></testcase></testsuite>')
        got = self.build(*policy, *self.passed, "--junit", "junit.xml", "--shards-expected", "1", "--shards-received", "1")

        def scope(name):
            return {"name": name, "unit": "lines", "state": "observed", "covered": 3, "measured": 4, "carried_from": None}

        def source(role, name):
            data = (self.root / name).read_bytes()
            return {"role": role, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
        expected = evidence()
        expected.update(
            shards={"state": "complete", "expected": 1, "received": 1}, scopes=[scope("flag:unit"), scope("total")],
            tests={"state": "observed", "records": 3, "passed": 1, "failed": 1, "error": 0, "skipped": 1, "unknown": 0},
            sources=[source("junit-report", "junit.xml"), source("policy-report", "policy.json")])
        expected["policy"]["tool_version"] = json.loads((self.root / "policy.json").read_bytes())["version"]
        self.assertEqual(got, expected)

    def test_failing_and_advisory_policy(self):
        for extra, gate in (((), "policy_failed"), (("--advisory",), "advisory_only")):
            name = gate + ".json"
            receipt = self.build(*self.policy("90", *extra), *self.passed, "--out", name)
            saved = json.loads((self.root / name).read_bytes())
            self.assertEqual(receipt, {"kind": "coverwhy-service-build", "schema_version": 1, "gate": gate,
                                       "digest": digest(saved)})
            self.assertEqual(saved["policy"]["verdict"], "fail")
        # An advisory exit code cannot be declared as a strict run.
        self.refused("build", *self.identity, *self.passed, "--policy-report", "policy.json", "--policy-exit", "0",
                     "--policy-mode", "strict")

    def test_out_is_exclusive(self):
        self.build(*self.policy(), *self.passed, "--out", "evidence.json")
        before = (self.root / "evidence.json").read_bytes()
        self.refused("build", *self.identity, *self.passed, "--out", "evidence.json")
        self.assertEqual((self.root / "evidence.json").read_bytes(), before)

    def test_partial_shards_withhold_counts(self):
        got = self.build(*self.policy(), *self.passed, "--shards-expected", "2", "--shards-received", "1")
        self.assertEqual({(s["name"], s["state"], s["covered"]) for s in got["scopes"]},
                         {("total", "incomplete", None), ("flag:unit", "incomplete", None)})

    def test_skipped_job_and_missing_reports(self):
        expected = evidence(native="skipped")
        self.assertEqual(self.build("--native-status", "skipped"), expected)
        self.refused("build", *self.identity, *self.policy(), "--native-status", "skipped")
        # Passed tests without any policy: coverage is missing, not zero.
        expected["native"] = {"status": "passed", "exit_code": 0}
        self.assertEqual(self.build(*self.passed), expected)

    def test_contradictions_are_refused(self):
        policy = self.policy()
        self.put("bad.xml", b"<testsuite>" + CANARY.encode())
        for args in (
                ("--native-status", "passed"), ("--native-status", "passed", "--native-exit", "1"),
                ("--native-status", "failed", "--native-exit", "0"), (*self.passed, *policy[:2]),
                (*self.passed, *policy[:2], "--policy-exit", "1", "--policy-mode", "strict"),
                (*self.passed, "--policy-exit", "0"), (*self.passed, "--shards-expected", "2"),
                (*self.passed, "--shards-expected", "1", "--shards-received", "2"),
                (*self.passed, "--junit", "bad.xml"), (*self.passed, "--junit", CANARY)):
            with self.subTest(args=args):
                self.refused("build", *self.identity, *args)

    def test_built_evidence_round_trips(self):
        self.build(*self.policy(), *self.passed, "--out", "evidence.json")
        self.ok("init", "--db", self.db)
        self.assertEqual(self.ok("ingest", "--db", self.db, "evidence.json")["items"][0]["result"], "stored")
        self.assertEqual(self.ids(), ["1"])


if __name__ == "__main__":
    unittest.main()
