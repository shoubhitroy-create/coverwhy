"""Actual native Node/Git, provider wrapper, policy, service and PR preflight."""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import coverwhy_provider_handoff as handoff
import coverwhy_service_contract as service

SOURCE = Path(__file__).resolve().parent
NODE, GIT = shutil.which("node"), shutil.which("git")
WHEEL_BIN = os.environ.get("COVERWHY_NATIVE_TEST_BIN")
REPO = "example/fixture"
PROJECT = "fixture"
BRANCH = "main"
WORKFLOW, RUN, AUTHOR, PR = 11, 7, 99, 5


def encode(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True).encode("ascii")


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def put(path, value):
    path.write_bytes(encode(value))
    return path


def member(root, name):
    raw = (root / name).read_bytes()
    return {"path": name, "sha256": sha(raw), "size": len(raw)}


@unittest.skipUnless(NODE and GIT and WHEEL_BIN, "requires Node/Git and trusted published wheel")
class NativePRPreflight(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory(prefix="cw-pr-service-preflight.")
        cls.addClassCleanup(directory.cleanup)
        cls.root = Path(directory.name).resolve()
        root = cls.root
        cls.env = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
                   "PYTHONPATH": str(SOURCE), "PYTHONDONTWRITEBYTECODE": "1",
                   "GIT_AUTHOR_NAME": "Controlled fixture", "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
                   "GIT_COMMITTER_NAME": "Controlled fixture", "GIT_COMMITTER_EMAIL": "fixture@example.invalid"}
        def run(args, expected=0, cwd=root, env=cls.env):
            done = subprocess.run(list(map(str, args)), cwd=cwd, env=env, capture_output=True, timeout=45)
            if expected is not None and done.returncode != expected:
                raise AssertionError((args, done.returncode, expected, done.stdout, done.stderr))
            return done
        cls.run_tool = staticmethod(run)
        def py(module, *args, expected=0, cwd=root):
            return run([sys.executable, "-B", "-m", module, *args], expected, cwd)
        cls.py = staticmethod(py)
        def git(*args):
            return run([GIT, *args]).stdout.decode().strip()
        git("init", "-q")
        (root / "src.mjs").write_text("export function add(x) {\n return x + 1;\n}\n", encoding="utf-8")
        (root / "test.mjs").write_text("import test from 'node:test';\nimport assert from 'node:assert/strict';\n"
                                       "import {add} from './src.mjs';\ntest('add',()=>assert.equal(add(1),2));\n",
                                       encoding="utf-8")
        put(root / "coverwhy.json", {"schema_version": 1, "flags": {"unit": {
            "format": "lcov", "reports": ["head.info"], "expected_reports": 1}}, "project": {"min": "1"}})
        git("add", "src.mjs", "test.mjs", "coverwhy.json")
        git("-c", "commit.gpgsign=false", "commit", "-qm", "base fixture")
        cls.base = git("rev-parse", "HEAD")
        def node_run(expected=0):
            return run([NODE, "--test", "--experimental-test-coverage", "--test-coverage-include=src.mjs",
                        "--test-reporter=lcov", "--test-reporter-destination=head.info",
                        "--test-reporter=junit", "--test-reporter-destination=head.xml", "test.mjs"], expected)
        node_run()
        shutil.copyfile(root / "head.info", root / "base.info")
        shutil.copyfile(root / "head.xml", root / "base.xml")
        cfg_sha = handoff.policy_sha256((root / "coverwhy.json").read_bytes())
        py("coverwhy_policy", "--config", "coverwhy.json", "--expect-tested-commit", cls.base,
           "--expect-policy-sha256", cfg_sha, "--json", "--save-snapshot", "base-snapshot.json")
        cls.fixtures = {}
        for label, attempt, expected in (("pass", 1, 0), ("fail", 2, 1)):
            (root / "src.mjs").write_text(f"export function add(x) {{\n return x + {1 + expected};\n}}\n// {label}\n",
                                          encoding="utf-8")
            git("add", "src.mjs")
            git("-c", "commit.gpgsign=false", "commit", "-qm", label + " fixture")
            head = git("rev-parse", "HEAD")
            native = node_run(expected).returncode
            policy = py("coverwhy_policy", "--config", "coverwhy.json", "--policy-commit", cls.base,
                        "--expect-tested-commit", head, "--expect-policy-sha256", cfg_sha, "--baseline",
                        "base-snapshot.json", "--expect-baseline-commit", cls.base, "--json").stdout
            (root / "policy.json").write_bytes(policy)
            e = {**cls.env, "CW_REPORT_KIND": "both", "CW_MODE": "advisory", "CW_FORMAT": "lcov",
                 "CW_BASE_REPORT": str(root / "base.info"), "CW_HEAD_REPORT": str(root / "head.info"),
                 "CW_JUNIT_BASE": str(root / "base.xml"), "CW_JUNIT_HEAD": str(root / "head.xml"),
                 "CW_BASELINE_REF": cls.base, "CW_OUT_DIR": str(root / f"wrapper-{label}"),
                 "NATIVE_EXIT_CODE": str(native), "COVERWHY_BIN": WHEEL_BIN,
                 "COVERWHY_TESTS_BIN": str(Path(WHEEL_BIN).with_name("coverwhy-tests")),
                 "COVERWHY_PYTHON": sys.executable}
            run(["bash", SOURCE / "integrations/gitlab/scripts/run-coverwhy.sh"], native, env=e)
            spool = root / f"attempt-{label}"
            spool.mkdir()
            for name in ("head.info", "head.xml", "policy.json", "coverwhy.json"):
                shutil.copyfile(root / name, spool / name)
            shutil.copyfile(root / f"wrapper-{label}" / "status.json", spool / "status.json")
            inventory = {"schema": handoff.inventory.MANIFEST_SCHEMA, "project": PROJECT, "repository": REPO,
                         "branch": BRANCH, "commit": head, "run_id": f"gh-{WORKFLOW}-{RUN}-{attempt}",
                         "scope": "local", "expected_flags": 1, "flags": {"unit": {"format": "lcov",
                         "expected_reports": 1, "reports": {"node-1": member(spool, "head.info")}}}}
            doc = {"schema": handoff.SCHEMA, "inventory": inventory, "provider": "gitlab-ci",
                   "status": member(spool, "status.json"), "policy": member(spool, "policy.json"),
                   "config": member(spool, "coverwhy.json"), "policy_exit": 0, "baseline_commit": cls.base,
                   "native_exit": native, "observed_at": "2026-01-01T00:00:00Z",
                   "junit": {"expected": 1, "reports": {"node-1": member(spool, "head.xml")}}}
            cls.fixtures[label] = (spool, doc, attempt)

    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="cw-pr-preflight-case.")
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name).resolve()

    def prepare(self, label="pass", change=None, with_comment=True):
        old, original, attempt = self.fixtures[label]
        self.spool = self.work / "spool"
        shutil.copytree(old, self.spool)
        self.doc = copy.deepcopy(original)
        if change:
            change(self.spool, self.doc)
        self.native = self.doc["native_exit"]
        self.handoff = put(self.work / "handoff.json", self.doc)
        self.receipt = json.loads(self.py("coverwhy_provider_handoff", self.handoff, "--root", self.spool,
                                         "--expect-sha256", sha(self.handoff.read_bytes())).stdout)
        ev = self.receipt["evidence"]
        self.evidence = put(self.work / "evidence.json", ev)
        self.db = self.work / "db.sqlite"
        self.py("coverwhy_service", "init", "--db", self.db)
        self.py("coverwhy_service", "ingest", "--db", self.db, self.evidence)
        self.query = self.work / "query.json"
        self.query.write_bytes(self.py("coverwhy_service", "query", "run", "--db", self.db,
                                      "--project", PROJECT, "--repository", REPO, "--run-id",
                                      ev["identity"]["run_id"]).stdout)
        self.check = self.work / "check.json"
        head = self.doc["inventory"]["commit"]
        self.check.write_bytes(self.py("coverwhy_pr_check_preview", "--head", head,
                                       "--native-exit", self.native, "--policy-exit", 0, "--report",
                                       self.spool / "policy.json", "--report-sha256", self.doc["policy"]["sha256"],
                                       "--format", "github-check-run", expected=self.native).stdout)
        self.comment = self.work / "comment.json"
        if with_comment:
            status = put(self.work / "check-status.json", {"schema_version": 1, "kind": "coverwhy-offline-check-handoff",
                         "tested_commit": head, "policy_commit": self.base, "native_exit": self.native, "policy_exit": 0,
                         "exit_code": self.native, "result": "native_failed" if self.native else "passed",
                         "check_ready": True, "check_payload_sha256": sha(self.check.read_bytes()), "policy_result": "passed"})
            event = put(self.work / "event.json", {"action": "synchronize", "number": PR, "repository": {"full_name": REPO},
                        "pull_request": {"number": PR, "state": "open", "head": {"sha": head},
                                         "base": {"sha": self.base, "repo": {"full_name": REPO}}}})
            inventory = put(self.work / "comments.json", {"schema": "coverwhy-saved-pr-comment-inventory-v1",
                            "repository": REPO, "pull_request": PR, "current_head_sha": head,
                            "complete": True, "comments": []})
            self.comment.write_bytes(self.run_tool([sys.executable, "-B", SOURCE / "integrations/github-pr-comment/plan_comment.py",
                            "--repository", REPO, "--pr", PR, "--head", head, "--policy-commit", self.base,
                            "--workflow-id", WORKFLOW, "--run-number", RUN, "--run-attempt", attempt, "--author-id", AUTHOR,
                            "--native-exit", self.native, "--expect-body-sha256", sha(self.check.read_bytes()),
                            "--event", event, "--inventory", inventory, "--status", status, "--check-body", self.check,
                            "--confirm-trusted-inputs"], expected=self.native).stdout)
        self.manifest = {"schema": "coverwhy-pr-service-preflight-v1", "project": PROJECT, "repository": REPO,
                         "branch": BRANCH, "head": head, "base": self.base, "pull_request": PR,
                         "workflow_id": WORKFLOW, "run_number": RUN, "run_attempt": attempt, "author_id": AUTHOR,
                         "native_exit": self.native, "handoff_sha256": sha(self.handoff.read_bytes()),
                         "query_sha256": sha(self.query.read_bytes()), "evidence_sha256": self.receipt["service_evidence_sha256"],
                         "check_sha256": sha(self.check.read_bytes()),
                         "comment_sha256": sha(self.comment.read_bytes()) if with_comment else None}

    def invoke(self, expected=0, *, pin=None, omit=(), native=None, manifest=None):
        selected = self.manifest if manifest is None else manifest
        path = put(self.work / "manifest.json", selected)
        args = [path, "--expect-sha256", pin or sha(path.read_bytes()), "--native-exit",
                self.native if native is None else native, "--root", self.spool]
        for key in ("handoff", "query", "check", "comment"):
            if key not in omit and (key != "comment" or selected["comment_sha256"] is not None):
                args += ["--" + key, getattr(self, key)]
        p = self.py("coverwhy_pr_service_preflight", *args, expected=expected)
        if p.stdout:
            data = json.loads(p.stdout)
            self.assertIs(data["publisher_authorized"], False)
            self.assertIs(data["identity_authenticated"], False)
            self.assertEqual(data["exit_code"], expected)
            return data
        self.assertNotEqual(expected, 0)
        self.assertNotIn(b"Traceback", p.stderr)
        return None

    def test_real_pass_with_comment_and_check(self):
        self.prepare()
        first = self.invoke()
        self.assertTrue(first["eligible_success_intent"])
        self.assertEqual(first["status"], "matched_success")
        self.assertEqual(first, self.invoke())

    def test_check_only_allowed_and_comment_cannot_be_implicitly_added(self):
        self.prepare(with_comment=False)
        self.assertTrue(self.invoke()["eligible_success_intent"])
        # Supplying an additional comment path requires an explicit trusted pin.
        self.comment.write_text("{}", encoding="utf-8")
        manifest = put(self.work / "manifest.json", self.manifest)
        p = self.py("coverwhy_pr_service_preflight", manifest, "--expect-sha256", sha(manifest.read_bytes()),
                    "--native-exit", 0, "--root", self.spool, "--handoff", self.handoff,
                    "--query", self.query, "--check", self.check, "--comment", self.comment,
                    expected=2)
        self.assertEqual(p.stdout, b"")

    def test_real_native_failure_preserves_exit_and_valid_failure_receipt(self):
        self.prepare("fail")
        failure = self.invoke(1)
        self.assertEqual((failure["status"], failure["service_gate"]), ("matched_failure", "native_failed"))
        self.assertIs(failure["eligible_success_intent"], False)
        self.assertIsNone(self.invoke(1, pin="0" * 64))
        self.query.unlink()
        self.assertIsNone(self.invoke(1))

    def test_stale_or_wrong_bound_metadata(self):
        self.prepare()
        self.assertIsNone(self.invoke(2, pin="0" * 64))
        for key, value in (("head", "f" * 40), ("base", "f" * 40), ("run_attempt", 2),
                           ("workflow_id", 33), ("run_number", 8), ("branch", "other"),
                           ("project", "other"), ("repository", "other/fixture"),
                           ("native_exit", False), ("author_id", 98), ("pull_request", 6)):
            with self.subTest(key=key):
                self.assertIsNone(self.invoke(2, manifest={**self.manifest, key: value}))

    def test_missing_or_tampered_selected_files(self):
        self.prepare()
        raw = self.query.read_bytes()
        self.query.write_bytes(raw + b"\n")
        self.assertIsNone(self.invoke(2))
        self.query.write_bytes(raw)
        self.assertIsNone(self.invoke(2, omit=("comment",)))
        (self.spool / "head.info").unlink()
        self.assertIsNone(self.invoke(2))

    def test_same_count_but_rebound_evidence_refused(self):
        self.prepare()
        # A separately repinned query with altered policy-report digest has
        # identical counts, but reconstructs a different canonical evidence.
        q = json.loads(self.query.read_bytes())
        q["items"][0]["sources"][0]["sha256"] = "a" * 64
        item = q["items"][0]
        same_counts = copy.deepcopy(self.receipt["evidence"])
        same_counts["sources"][0]["sha256"] = "a" * 64
        new_digest = service.evidence_digest(same_counts)
        item["digest"] = new_digest
        put(self.query, q)
        self.manifest["query_sha256"] = sha(self.query.read_bytes())
        self.assertIsNone(self.invoke(2))
        self.manifest["evidence_sha256"] = new_digest
        self.assertIsNone(self.invoke(2))

    def test_repin_comment_request_cannot_change_managed_body(self):
        self.prepare()
        plan = json.loads(self.comment.read_bytes())
        plan["request_body"]["body"] += "\nEXTRA"
        put(self.comment, plan)
        self.manifest["comment_sha256"] = sha(self.comment.read_bytes())
        self.assertIsNone(self.invoke(2))

    def test_repin_check_body_cannot_lie_about_summary(self):
        self.prepare()
        check = json.loads(self.check.read_bytes())
        check["output"]["summary"] += "\nEXTRA"
        put(self.check, check)
        self.manifest["check_sha256"] = sha(self.check.read_bytes())
        self.manifest["comment_sha256"] = None
        self.assertIsNone(self.invoke(2))

    def test_service_query_repinned_conflict_or_shared_source_veto(self):
        self.prepare()
        original = json.loads(self.query.read_bytes())
        for update in ({"shared_sources": True}, {"conflicts": 1, "rejected": [{
                "reason": "content_mismatch", "branch": BRANCH, "commit": self.doc["inventory"]["commit"],
                "observed_at": "2026-01-02T00:00:00Z", "digest": "e" * 64}]}):
            q = copy.deepcopy(original)
            q["items"][0].update(update)
            put(self.query, q)
            self.manifest["query_sha256"] = sha(self.query.read_bytes())
            self.assertIsNone(self.invoke(2))

    def test_incomplete_required_junit_or_coverage_cannot_be_replaced(self):
        self.prepare()
        for key in ("junit", "coverage"):
            doc = copy.deepcopy(self.doc)
            if key == "junit":
                doc["junit"]["expected"] = 2
            else:
                doc["inventory"]["flags"]["unit"]["expected_reports"] = 2
            put(self.handoff, doc)
            self.manifest["handoff_sha256"] = sha(self.handoff.read_bytes())
            self.assertIsNone(self.invoke(2))

    def test_real_service_partial_shard_snapshot_cannot_certify_success(self):
        self.prepare()
        # Build genuine alternate aggregate from exactly the same raw policy
        # and JUnit with an independently incomplete shard declaration.
        partial = service.build_evidence(policy_report=(self.spool / "policy.json").read_bytes(),
                  policy_exit=0, mode="strict", junit_reports=[(self.spool / "head.xml").read_bytes()],
                  identity=self.receipt["evidence"]["identity"], observed_at=self.doc["observed_at"],
                  native={"status": "passed", "exit_code": 0},
                  shards={"state": "partial", "expected": 2, "received": 1})
        database = self.work / "partial.db"
        self.py("coverwhy_service", "init", "--db", database)
        self.py("coverwhy_service", "ingest", "--db", database, put(self.work / "partial.json", partial))
        self.query.write_bytes(self.py("coverwhy_service", "query", "run", "--db", database,
                                      "--project", PROJECT, "--repository", REPO,
                                      "--run-id", partial["identity"]["run_id"]).stdout)
        self.assertEqual(json.loads(self.check.read_bytes())["conclusion"], "success")
        self.assertEqual(json.loads(self.query.read_bytes())["items"][0]["gate"], "policy_inconclusive")
        self.manifest["query_sha256"] = sha(self.query.read_bytes())
        self.manifest["evidence_sha256"] = service.evidence_digest(partial)
        self.assertIsNone(self.invoke(2))

    def test_missing_reviewed_policy_lock_refused_even_if_generic_bridge_passes(self):
        def change(root, doc):
            raw = json.loads((root / "policy.json").read_bytes())
            raw["trust"]["policy_commit"] = None
            put(root / "policy.json", raw)
            doc["policy"] = member(root, "policy.json")
        self.prepare(change=change)
        self.assertEqual(self.receipt["service_gate"], "passed")
        self.assertIsNone(self.invoke(2))

    def test_junit_native_contradiction_vetoes_green_preview(self):
        def change(root, doc):
            old, _ = self.fixtures["fail"][:2]
            shutil.copyfile(old / "head.xml", root / "head.xml")
            doc["junit"]["reports"]["node-1"] = member(root, "head.xml")
        self.prepare(change=change)
        self.assertEqual(json.loads(self.check.read_bytes())["conclusion"], "success")
        self.assertEqual(self.receipt["service_gate"], "tests_contradict_native")
        self.assertIsNone(self.invoke(2))

    def test_no_executed_pass_vetoes_generic_service_green(self):
        def change(root, doc):
            (root / "head.xml").write_bytes(b'<testsuite tests="1" skipped="1" errors="0" failures="0"><testcase classname="c" name="skip"><skipped/></testcase></testsuite>')
            doc["junit"]["reports"]["node-1"] = member(root, "head.xml")
        self.prepare(change=change)
        self.assertEqual(self.receipt["service_gate"], "passed")
        self.assertIsNone(self.invoke(2))



class PortableGuard(unittest.TestCase):
    def test_bad_manifest_or_missing_paths_preserve_actual_native_failure(self):
        with tempfile.TemporaryDirectory(prefix="cw-pr-service-portable.") as folder:
            root = Path(folder).resolve()
            manifest = put(root / "invalid.json", {"schema": "wrong"})
            for native in (0, 17):
                p = subprocess.run([sys.executable, "-B", "-m", "coverwhy_pr_service_preflight",
                    str(manifest), "--expect-sha256", sha(manifest.read_bytes()), "--native-exit", str(native),
                    "--root", str(root), "--handoff", str(root / "missing-handoff.json"),
                    "--query", str(root / "missing-query.json"), "--check", str(root / "missing-check.json")],
                    cwd=SOURCE, capture_output=True, timeout=15)
                self.assertEqual((p.returncode, p.stdout), (native or 2, b""), p.stderr)
                self.assertNotIn(str(root).encode(), p.stderr)


if __name__ == "__main__":
    unittest.main()
