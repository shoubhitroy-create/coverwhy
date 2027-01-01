"""Actual clean Git source -> fixed reviewed native runner -> guarded local intent."""
from __future__ import annotations

import copy
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import coverwhy_local_run_proof as proof
import coverwhy_pr_semantic_replay as semantic
import coverwhy_provider_handoff as handoff
import test_pr_service_preflight as fixture

SOURCE = Path(__file__).resolve().parent


@unittest.skipUnless(os.name == "posix" and fixture.GIT and fixture.WHEEL_BIN and importlib.util.find_spec("coverage"),
                     "requires POSIX, Git, coverage.py and published local wheel")
class NativeLocalProof(unittest.TestCase):
    def test_real_native_pass_failure_and_proof_boundaries(self):
        temp = tempfile.TemporaryDirectory(prefix="cw-local-run-test.")
        self.addCleanup(temp.cleanup)
        work = Path(temp.name).resolve()
        repo = work / "repo"
        repo.mkdir()
        output = work / "output"
        output.mkdir()
        env = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")}, "PYTHONPATH": str(SOURCE),
               "PYTHONDONTWRITEBYTECODE": "1", "GIT_AUTHOR_NAME": "Controlled fixture", "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
               "GIT_COMMITTER_NAME": "Controlled fixture", "GIT_COMMITTER_EMAIL": "fixture@example.invalid"}

        def run(args, expected=0, env_=env):
            result = subprocess.run(list(map(str, args)), cwd=repo, env=env_, capture_output=True, timeout=120, check=False)
            self.assertEqual(result.returncode, expected, (args, result.stderr[-2000:], result.stdout[-2000:]))
            return result.stdout

        def py(module, *args, expected=0):
            return run([sys.executable, "-B", "-m", module, *args], expected)

        def git(*args):
            return run([fixture.GIT, *args]).decode().strip()

        def request(base, head, nonce, attempt=1):
            return {"schema": proof.SCHEMA, "nonce": nonce, "reviewed_config_sha256": fixture.sha(cfg), "producer": producer,
                    "project": fixture.PROJECT, "repository": fixture.REPO, "branch": fixture.BRANCH, "head": head, "base": base,
                    "pull_request": fixture.PR, "workflow_id": fixture.WORKFLOW, "run_number": fixture.RUN, "run_attempt": attempt,
                    "author_id": fixture.AUTHOR}

        def run_proof(req, path, rc=0, nonce=None):
            fixture.put(path, req)
            return py("coverwhy_local_run_proof", "run", "--request", path, "--expect-request-sha256", fixture.sha(path.read_bytes()),
                      "--expect-nonce", nonce or req["nonce"], "--source-repo", repo, "--output-parent", output, expected=rc)

        (repo / "src").mkdir()
        (repo / "tests").mkdir()
        (repo / "src/__init__.py").touch()
        source = repo / "src/main.py"
        source.write_text("def plus(x):\n    return x+1\n")
        test_source = repo / "tests/test_main.py"
        test_source.write_text("import unittest\nfrom src.main import plus\nclass Example(unittest.TestCase):\n def test_plus(self): self.assertEqual(plus(1),2)\n")
        config = {"schema_version": 1, "flags": {"unit": {"format": "coverage-py", "reports": ["head.report"]}}, "project": {"min": "100"}}
        cfg = fixture.put(repo / "coverwhy.json", config).read_bytes()
        producer = json.loads(py("coverwhy_local_run_proof", "identify"))
        git("init", "-q")
        git("add", "--all")
        git("-c", "commit.gpgsign=false", "commit", "-qm", "ancestor")
        ancestor = git("rev-parse", "HEAD")
        source.write_text(source.read_text() + "# base\n")
        git("add", "-u")
        git("-c", "commit.gpgsign=false", "commit", "-qm", "base")
        base = git("rev-parse", "HEAD")
        base_nonce = "1" * 64
        baseline = json.loads(run_proof(request(ancestor, base, base_nonce), work / "baseline-request.json"))
        self.assertEqual(baseline["native_exit"], 0)
        base_out = output / ("run-" + base_nonce)
        base_spool = work / "baseline-spool"
        base_spool.mkdir()
        shutil.copyfile(base_out / "head.report", base_spool / "head.report")
        base_snapshot = work / "baseline.json"
        shutil.copyfile(base_out / "head.report", repo / "head.report")
        common = ["--config", "coverwhy.json", "--expect-policy-sha256", handoff.policy_sha256(cfg), "--json"]
        py("coverwhy_policy", *common, "--expect-tested-commit", base, "--save-snapshot", base_snapshot)
        (repo / "head.report").unlink()

        def inventory(spool, commit, run_id):
            return {"schema": handoff.inventory.MANIFEST_SCHEMA, "project": fixture.PROJECT, "repository": fixture.REPO,
                    "branch": fixture.BRANCH, "commit": commit, "run_id": run_id, "scope": "local", "expected_flags": 1,
                    "flags": {"unit": {"format": "coverage-py", "expected_reports": 1,
                                       "reports": {"native": fixture.member(spool, "head.report")}}}}
        bm = inventory(base_spool, base, "baseline")

        for native, nonce in ((0, "2" * 64), (1, "3" * 64)):
            if native:
                test_source.write_text(test_source.read_text().replace("plus(1),2", "plus(1),3"))
            else:
                source.write_text(source.read_text() + "# head\n")
            git("add", "-u")
            git("-c", "commit.gpgsign=false", "commit", "-qm", f"head-{native}")
            head = git("rev-parse", "HEAD")
            req = request(base, head, nonce)
            req_path = work / f"request-{native}.json"
            native_receipt = work / f"proof-{native}.json"
            native_receipt.write_bytes(run_proof(req, req_path, native))
            observed = json.loads(native_receipt.read_bytes())
            self.assertEqual(observed["native_exit"], native)
            produced = output / ("run-" + nonce)
            self.assertEqual(observed["artifacts"], {"coverage": fixture.member(produced, "head.report"), "junit": fixture.member(produced, "head.xml")})
            self.assertEqual(set(os.listdir(produced)), {"head.report", "head.xml"})
            self.assertFalse(py("coverwhy_local_run_proof", "run", "--request", req_path, "--expect-request-sha256", fixture.sha(req_path.read_bytes()),
                                "--expect-nonce", nonce, "--source-repo", repo, "--output-parent", output, expected=2))
            # An existing directory with copied old evidence cannot be relabelled.
            if not native:
                stale = output / ("run-" + "4" * 64)
                stale.mkdir()
                shutil.copyfile(produced / "head.report", stale / "head.report")
                bad = request(base, head, "4" * 64)
                before = (stale / "head.report").read_bytes()
                self.assertFalse(run_proof(bad, work / "stale-request.json", 2))
                self.assertEqual((stale / "head.report").read_bytes(), before)
                wrong = request(ancestor, base, "5" * 64)
                self.assertFalse(run_proof(wrong, work / "wrong-head.json", 2))
                wrong = request(base, head, "6" * 64)
                self.assertFalse(run_proof(wrong, work / "wrong-nonce.json", 2, "7" * 64))
                wrong = request(base, head, "8" * 64)
                wrong["producer"] = {**producer, "python_sha256": "a" * 64}
                self.assertFalse(run_proof(wrong, work / "wrong-producer.json", 2))
                wrong = request(base, head, "9" * 64)
                wrong["reviewed_config_sha256"] = "b" * 64
                self.assertFalse(run_proof(wrong, work / "wrong-config.json", 2))
                wrong = request(base, head, "a" * 64)
                wrong["command"] = ["arbitrary-command"]
                self.assertFalse(run_proof(wrong, work / "command.json", 2))
                old = source.read_bytes()
                source.write_bytes(old + b"# dirty\n")
                self.assertFalse(run_proof(request(base, head, "b" * 64), work / "dirty.json", 2))
                source.write_bytes(old)
                (repo / "untracked").touch()
                self.assertFalse(run_proof(request(base, head, "c" * 64), work / "untracked.json", 2))
                (repo / "untracked").unlink()
            # Real policy run on same reviewed commit & actually emitted bytes.
            shutil.copyfile(produced / "head.report", repo / "head.report")
            report = json.loads(py("coverwhy_policy", *common, "--expect-tested-commit", head, "--policy-commit", base,
                                   "--baseline", base_snapshot, "--expect-baseline-commit", base))
            (repo / "head.report").unlink()
            spool = work / f"spool-{native}"
            spool.mkdir()
            for name in ("head.report", "head.xml"):
                shutil.copyfile(produced / name, spool / name)
            (spool / "coverwhy.json").write_bytes(cfg)
            policy_path = fixture.put(spool / "policy.json", report)
            provider = work / f"wrapper-{native}"
            e = {**env, "CW_REPORT_KIND": "both", "CW_MODE": "advisory", "CW_FORMAT": "coverage-py", "CW_BASE_REPORT": str(base_out / "head.report"),
                 "CW_HEAD_REPORT": str(spool / "head.report"), "CW_JUNIT_BASE": str(base_out / "head.xml"), "CW_JUNIT_HEAD": str(spool / "head.xml"),
                 "CW_BASELINE_REF": base, "CW_OUT_DIR": str(provider), "NATIVE_EXIT_CODE": str(native), "COVERWHY_BIN": fixture.WHEEL_BIN,
                 "COVERWHY_TESTS_BIN": str(Path(fixture.WHEEL_BIN).with_name("coverwhy-tests")), "COVERWHY_PYTHON": sys.executable}
            run(["bash", SOURCE / "integrations/gitlab/scripts/run-coverwhy.sh"], native, e)
            shutil.copyfile(provider / "status.json", spool / "status.json")
            hm = inventory(spool, head, f"gh-{fixture.WORKFLOW}-{fixture.RUN}-1")
            hp = fixture.put(spool / "handoff.json", {"schema": handoff.SCHEMA, "inventory": hm, "provider": "gitlab-ci", "status": fixture.member(spool, "status.json"),
                   "policy": fixture.member(spool, "policy.json"), "config": fixture.member(spool, "coverwhy.json"), "policy_exit": 0,
                   "baseline_commit": base, "native_exit": native, "observed_at": "2026-01-01T00:00:00Z", "junit": {"expected": 1, "reports": {"native": fixture.member(spool, "head.xml")}}})
            received = json.loads(py("coverwhy_provider_handoff", hp, "--root", spool, "--expect-sha256", fixture.sha(hp.read_bytes())))
            ev = fixture.put(spool / "evidence.json", received["evidence"])
            db = spool / "db.sqlite"
            py("coverwhy_service", "init", "--db", db)
            py("coverwhy_service", "ingest", "--db", db, ev)
            q = spool / "query.json"
            q.write_bytes(py("coverwhy_service", "query", "run", "--db", db, "--project", fixture.PROJECT, "--repository", fixture.REPO, "--run-id", hm["run_id"]))
            check = spool / "check.json"
            check.write_bytes(py("coverwhy_pr_check_preview", "--head", head, "--native-exit", native, "--policy-exit", 0, "--report", policy_path,
                                 "--report-sha256", fixture.sha(policy_path.read_bytes()), "--format", "github-check-run", expected=native))
            intent = fixture.put(spool / "intent.json", {"schema": "coverwhy-pr-service-preflight-v1", **{key: req[key] for key in proof.IDENTITY.split()},
                     "native_exit": native, "handoff_sha256": fixture.sha(hp.read_bytes()), "query_sha256": fixture.sha(q.read_bytes()),
                     "evidence_sha256": received["service_evidence_sha256"], "check_sha256": fixture.sha(check.read_bytes()), "comment_sha256": None})
            replay = fixture.put(spool / "replay.json", {"schema": semantic.SCHEMA, "intent_sha256": fixture.sha(intent.read_bytes()),
                     "baseline_inventory": bm, "diff_mode": "none"})
            pins = ["--native-exit", native, "--intent", intent, "--root", spool, "--handoff", hp, "--query", q, "--check", check]
            sem_receipt = spool / "semantic.json"
            sem_receipt.write_bytes(py("coverwhy_pr_semantic_replay", replay, "--expect-sha256", fixture.sha(replay.read_bytes()), *pins,
                                 "--source-repo", repo, "--baseline-root", base_spool, expected=native))

            def verify(path=native_receipt, sha=None, rc=native, expected_nonce=nonce, req_path=req_path,
                       replay=replay, sem_receipt=sem_receipt, pins=pins):
                return py("coverwhy_local_run_proof", "verify", "--request", req_path, "--expect-request-sha256", fixture.sha(req_path.read_bytes()),
                          "--expect-nonce", expected_nonce, "--proof", path, "--expect-proof-sha256", sha or fixture.sha(path.read_bytes()),
                          "--replay-manifest", replay, "--expect-replay-sha256", fixture.sha(replay.read_bytes()), "--semantic-receipt", sem_receipt,
                          "--expect-semantic-sha256", fixture.sha(sem_receipt.read_bytes()), *pins, expected=rc)
            stronger = json.loads(verify())
            self.assertEqual(stronger["eligible_success_intent"], native == 0)
            self.assertTrue(stronger["trusted_local_receipt_pin_matched"])
            self.assertTrue(stronger["trusted_local_process_observed"])
            self.assertFalse(stronger["local_process_reexecuted_by_verifier"])
            self.assertFalse(stronger["remote_freshness_verified"])
            self.assertFalse(stronger["publisher_authorized"])
            if not native:
                for key, value in (("nonce", "d" * 64), ("native_exit", False), ("head", "a" * 40), ("run_attempt", 2), ("artifacts", {})):
                    changed = copy.deepcopy(observed)
                    changed[key] = value
                    altered = fixture.put(work / f"altered-{key}.json", changed)
                    self.assertFalse(verify(altered, rc=2))
                self.assertFalse(verify(sha="e" * 64, rc=2))
                self.assertFalse(verify(work / "absent.json", sha="f" * 64, rc=2))
                self.assertFalse(verify(rc=2, expected_nonce="e" * 64))
                artifact = spool / "head.xml"
                original = artifact.read_bytes()
                artifact.unlink()
                self.assertFalse(verify(rc=2))
                artifact.write_bytes(original + b"\n")
                self.assertFalse(verify(rc=2))
                artifact.write_bytes(original)
                self.assertTrue(json.loads(verify())["trusted_local_receipt_pin_matched"])
                coverage_artifact = spool / "head.report"
                original_coverage = coverage_artifact.read_bytes()
                coverage_artifact.unlink()
                self.assertFalse(verify(rc=2))
                coverage_artifact.write_bytes(original_coverage)
                self.assertTrue(json.loads(verify())["trusted_local_receipt_pin_matched"])
            else:
                # A broken proof cannot turn an observed native failure green.
                self.assertFalse(verify(sha="e" * 64, rc=1))
