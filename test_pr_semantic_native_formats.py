"""Actual native coverage producers through pinned policy and local receipt guard."""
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
import xml.etree.ElementTree as xml

import coverwhy_pr_semantic_replay as replay
import coverwhy_provider_handoff as handoff
import test_pr_service_preflight as fixture

SOURCE = Path(__file__).resolve().parent
GO = shutil.which("go")


@unittest.skipUnless(fixture.GIT and fixture.WHEEL_BIN, "requires native Git and trusted published wheel")
class NativeSemanticFormats(unittest.TestCase):
    def exercise(self, fmt):
        folder = tempfile.TemporaryDirectory(prefix="cw-native-semantic.")
        self.addCleanup(folder.cleanup)
        root = Path(folder.name).resolve()
        env = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
               "PYTHONPATH": str(SOURCE), "PYTHONDONTWRITEBYTECODE": "1", "GOPROXY": "off", "GOSUMDB": "off",
               "GOTOOLCHAIN": "local", "GIT_AUTHOR_NAME": "Controlled fixture", "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
               "GIT_COMMITTER_NAME": "Controlled fixture", "GIT_COMMITTER_EMAIL": "fixture@example.invalid"}

        def run(args, expected=0, env_=env):
            result = subprocess.run(list(map(str, args)), cwd=root, env=env_, capture_output=True, timeout=90, check=False)
            self.assertEqual(result.returncode, expected, (args, result.stdout[-2000:], result.stderr[-2000:]))
            return result.stdout

        def py(module, *args, expected=0):
            return run([sys.executable, "-B", "-m", module, *args], expected)

        def git(*args):
            return run([fixture.GIT, *args]).decode().strip()

        def native(low=False):
            if fmt == "go":
                names = ["TestA"] if low else ["TestA", "TestB"]
                args = [GO, "test", "-json", "-count=1", "-covermode=count", "-coverprofile=head.report", "./..."]
                if low:
                    args[2:2] = ["-run=TestA"]
                events = [json.loads(line) for line in run(args).splitlines()]
                self.assertEqual({e["Test"] for e in events if e.get("Test") and e["Action"] == "pass"}, set(names))
            else:
                names = ["tests.Example.test_a"] if low else ["tests.Example.test_a", "tests.Example.test_b"]
                run([sys.executable, "-m", "coverage", "run", "--branch", "--source=py", "-m", "unittest", *names])
                run([sys.executable, "-m", "coverage", "json", "-o", "head.report"])
            # Controlled JUnit adapter for the genuinely executed passing test
            # identities, not a claim either producer emitted native JUnit.
            suite = xml.Element("testsuite", tests=str(len(names)), failures="0")
            for name in names:
                xml.SubElement(suite, "testcase", classname="native", name=name)
            (root / "head.xml").write_bytes(xml.tostring(suite))

        git("init", "-q")
        if fmt == "go":
            (root / "go.mod").write_text("module example.invalid/replay\n\ngo 1.23\n")
            for name, number in (("a", 1), ("b", 2)):
                (root / f"{name}.go").write_text(f"package replay\nfunc {name.upper()}(x bool) int {{\n    if x {{ return {number} }}\n    return 0\n}}\n")
            (root / "cover_test.go").write_text('package replay\nimport "testing"\nfunc TestA(t *testing.T) { if A(true) != 1 { t.Fail() } }\nfunc TestB(t *testing.T) { if B(true) <= 0 { t.Fail() } }\n')
            changed, minimum, expected_counts = root / "b.go", "60", ((4, 6), (2, 6))
        else:
            (root / "py").mkdir()
            (root / "py/__init__.py").touch()
            for name, number in (("a", 1), ("b", 2)):
                (root / f"py/{name}.py").write_text(f"def choose(x):\n    if x:\n        return {number}\n    return 0\n")
            (root / "tests.py").write_text("import unittest\nfrom py.a import choose as a\nfrom py.b import choose as b\nclass Example(unittest.TestCase):\n def test_a(self): self.assertEqual(a(True),1)\n def test_b(self): self.assertGreater(b(True),0)\n")
            changed, minimum, expected_counts = root / "py/b.py", "75", ((6, 8), (4, 8))
        config = {"schema_version": 1, "flags": {"unit": {"format": fmt, "reports": ["head.report"], "project": {"min": minimum}}},
                  "project": {"min": minimum}}
        cfg = fixture.put(root / "coverwhy.json", config).read_bytes()
        git("add", "--all")
        git("-c", "commit.gpgsign=false", "commit", "-qm", "base fixture")
        base = git("rev-parse", "HEAD")
        native()
        for stem in ("report", "xml"):
            shutil.copyfile(root / ("head." + stem), root / ("base." + stem))
        cfg_sha = handoff.policy_sha256(cfg)
        common = ["--config", "coverwhy.json", "--expect-policy-sha256", cfg_sha, "--json"]
        py("coverwhy_policy", *common, "--expect-tested-commit", base, "--save-snapshot", "base-snapshot.json")
        changed.write_text(changed.read_text().replace("return 2", "return 3"))
        git("add", "-u")
        git("-c", "commit.gpgsign=false", "commit", "-qm", "head fixture")
        head = git("rev-parse", "HEAD")
        base_spool = root / "base-spool"
        base_spool.mkdir()
        shutil.copyfile(root / "base.report", base_spool / "head.report")

        def manifest(spool, commit, run_id):
            return {"schema": handoff.inventory.MANIFEST_SCHEMA, "project": fixture.PROJECT, "repository": fixture.REPO,
                    "branch": fixture.BRANCH, "commit": commit, "run_id": run_id, "scope": "local", "expected_flags": 1,
                    "flags": {"unit": {"format": fmt, "expected_reports": 1, "reports": {"native": fixture.member(spool, "head.report")}}}}
        bm = manifest(base_spool, base, "baseline")
        raw_unit = "statements" if fmt == "go" else "lines"

        for label, rc, counts in (("pass", 0, expected_counts[0]), ("low", 1, expected_counts[1])):
            native(bool(rc))
            raw = py("coverwhy_policy", *common, "--expect-tested-commit", head, "--policy-commit", base,
                     "--baseline", "base-snapshot.json", "--expect-baseline-commit", base, "--git-base", base, expected=rc)
            report = json.loads(raw)
            total = report["scopes"]["total"]
            self.assertEqual((total["covered"], total["measured"], total["unit"]), (*counts, raw_unit))
            spool = root / label
            spool.mkdir()
            for name in ("head.report", "head.xml", "coverwhy.json"):
                shutil.copyfile(root / name, spool / name)
            raw_manifest = manifest(spool, head, f"gh-{fixture.WORKFLOW}-{fixture.RUN}-1")
            self.assertEqual(replay.replay_policy(root, base, head, cfg, bm, base_spool, raw_manifest, spool, report, "merge-base"), report)
            provider = root / f"wrapper-{label}"
            wrapper_env = {**env, "CW_REPORT_KIND": "both", "CW_MODE": "advisory", "CW_FORMAT": fmt,
                           "CW_BASE_REPORT": str(root / "base.report"), "CW_HEAD_REPORT": str(root / "head.report"),
                           "CW_JUNIT_BASE": str(root / "base.xml"), "CW_JUNIT_HEAD": str(root / "head.xml"),
                           "CW_BASELINE_REF": base, "CW_OUT_DIR": str(provider), "NATIVE_EXIT_CODE": "0",
                           "COVERWHY_BIN": fixture.WHEEL_BIN, "COVERWHY_TESTS_BIN": str(Path(fixture.WHEEL_BIN).with_name("coverwhy-tests")),
                           "COVERWHY_PYTHON": sys.executable}
            run(["bash", SOURCE / "integrations/gitlab/scripts/run-coverwhy.sh"], env_=wrapper_env)
            shutil.copyfile(provider / "status.json", spool / "status.json")
            fixture.put(spool / "policy.json", report)
            doc = {"schema": handoff.SCHEMA, "inventory": raw_manifest, "provider": "gitlab-ci", "status": fixture.member(spool, "status.json"),
                   "policy": fixture.member(spool, "policy.json"), "config": fixture.member(spool, "coverwhy.json"), "policy_exit": rc,
                   "baseline_commit": base, "native_exit": 0, "observed_at": "2026-01-01T00:00:00Z",
                   "junit": {"expected": 1, "reports": {"native": fixture.member(spool, "head.xml")}}}
            hp = fixture.put(spool / "handoff.json", doc)
            received = json.loads(py("coverwhy_provider_handoff", hp, "--root", spool, "--expect-sha256", fixture.sha(hp.read_bytes())))
            ev = fixture.put(spool / "evidence.json", received["evidence"])
            db = spool / "db.sqlite"
            py("coverwhy_service", "init", "--db", db)
            py("coverwhy_service", "ingest", "--db", db, ev)
            q = spool / "query.json"
            q.write_bytes(py("coverwhy_service", "query", "run", "--db", db, "--project", fixture.PROJECT, "--repository", fixture.REPO,
                             "--run-id", raw_manifest["run_id"]))
            check = spool / "check.json"
            check.write_bytes(py("coverwhy_pr_check_preview", "--head", head, "--native-exit", 0, "--policy-exit", rc,
                                 "--report", spool / "policy.json", "--report-sha256", doc["policy"]["sha256"], "--format", "github-check-run", expected=rc))
            intent = fixture.put(spool / "intent.json", {"schema": "coverwhy-pr-service-preflight-v1", "project": fixture.PROJECT,
                    "repository": fixture.REPO, "branch": fixture.BRANCH, "head": head, "base": base, "pull_request": fixture.PR,
                    "workflow_id": fixture.WORKFLOW, "run_number": fixture.RUN, "run_attempt": 1, "author_id": fixture.AUTHOR,
                    "native_exit": 0, "handoff_sha256": fixture.sha(hp.read_bytes()), "query_sha256": fixture.sha(q.read_bytes()),
                    "evidence_sha256": received["service_evidence_sha256"], "check_sha256": fixture.sha(check.read_bytes()), "comment_sha256": None})
            pin = fixture.put(spool / "replay.json", {"schema": replay.SCHEMA, "intent_sha256": fixture.sha(intent.read_bytes()),
                    "baseline_inventory": bm, "diff_mode": "merge-base"})
            pins = ["--native-exit", 0, "--intent", intent, "--root", spool, "--handoff", hp, "--query", q, "--check", check]
            receipt = spool / "semantic.json"
            receipt.write_bytes(py("coverwhy_pr_semantic_replay", pin, "--expect-sha256", fixture.sha(pin.read_bytes()), *pins,
                                   "--source-repo", root, "--baseline-root", base_spool, expected=rc))
            verified = json.loads(receipt.read_bytes())
            self.assertEqual(verified["native_raw_facts_reconciled"], {"format": fmt, "unit": raw_unit})
            guarded = json.loads(py("coverwhy_pr_semantic_intent", pin, "--expect-replay-sha256", fixture.sha(pin.read_bytes()), *pins,
                                    "--semantic-receipt", receipt, "--expect-semantic-receipt-sha256", fixture.sha(receipt.read_bytes()), expected=rc))
            self.assertEqual(guarded["eligible_success_intent"], rc == 0)
            self.assertFalse(guarded["native_execution_verified"])
            self.assertFalse(guarded["publisher_authorized"])
            forged_receipt = copy.deepcopy(verified)
            forged_receipt["native_raw_facts_reconciled"]["unit"] = "lines" if fmt == "go" else "statements"
            forged_pin = fixture.put(spool / "forged-unit-receipt.json", forged_receipt)
            self.assertFalse(py("coverwhy_pr_semantic_intent", pin, "--expect-replay-sha256", fixture.sha(pin.read_bytes()),
                                *pins, "--semantic-receipt", forged_pin, "--expect-semantic-receipt-sha256", fixture.sha(forged_pin.read_bytes()), expected=2))
            # Changed native unit or omitted scope or changed threshold or
            # repinned claim at identical raw digest must fail exact replay.
            for mutation in ("counts", "threshold", "digest", "scope", "unit"):
                changed_report = copy.deepcopy(report)
                if mutation == "counts": changed_report["scopes"]["total"]["covered"] += 1
                if mutation == "threshold": changed_report["checks"][0]["threshold"] = "99"
                if mutation == "digest": changed_report["flags"]["unit"]["reports"][0]["sha256"] = "a" * 64
                if mutation == "scope": changed_report["scopes"].pop("flag:unit")
                if mutation == "unit": changed_report["scopes"]["total"]["unit"] = "lines" if fmt == "go" else "statements"
                with self.assertRaises(ValueError):
                    replay.replay_policy(root, base, head, cfg, bm, base_spool, raw_manifest, spool, changed_report, "merge-base")
            bad = copy.deepcopy(bm)
            bad["flags"]["unit"]["reports"]["native"]["sha256"] = "a" * 64
            with self.assertRaises(ValueError):
                replay.replay_policy(root, base, head, cfg, bad, base_spool, raw_manifest, spool, report, "merge-base")
            # Actual native artifact bytes are preserved; these controlled
            # alternate spools model repinned missing files or path aliases.
            for variant in ("alias", "omitted-file"):
                altered_spool = root / f"{label}-{variant}"
                altered_spool.mkdir()
                data = (spool / "head.report").read_bytes()
                if fmt == "go":
                    if variant == "alias": data = data.replace(b"example.invalid/replay/a.go:", b"a.go:")
                    else: data = b"\n".join(line for line in data.splitlines() if b"/b.go:" not in line) + b"\n"
                else:
                    decoded = json.loads(data)
                    if variant == "alias": decoded["files"]["./py/a.py"] = decoded["files"].pop("py/a.py")
                    else: decoded["files"].pop("py/b.py")
                    data = json.dumps(decoded).encode()
                (altered_spool / "head.report").write_bytes(data)
                altered_manifest = manifest(altered_spool, head, raw_manifest["run_id"])
                altered_report = copy.deepcopy(report)
                raw = altered_report["flags"]["unit"]["reports"][0]
                raw.update(bytes=len(data), sha256=fixture.sha(data))
                with self.assertRaises(ValueError):
                    replay.replay_policy(root, base, head, cfg, bm, base_spool, altered_manifest, altered_spool, altered_report, "merge-base")

    @unittest.skipUnless(GO, "native Go unavailable")
    def test_go_statement_replay_and_guard(self):
        self.exercise("go")

    @unittest.skipUnless(importlib.util.find_spec("coverage"), "native coverage.py unavailable")
    def test_coverage_py_json_line_replay_and_guard(self):
        self.exercise("coverage-py")

    def test_new_format_scope_validation_is_narrow(self):
        config = {"schema_version": 1, "flags": {"unit": {"format": "go", "reports": ["head.report"], "project": {"min": "1"}}}}
        for edit in (lambda c: c["flags"].update(second=copy.deepcopy(c["flags"]["unit"])),
                     lambda c: c["flags"]["unit"].update(reports=["a", "b"]),
                     lambda c: c["flags"]["unit"].update(carryforward=True),
                     lambda c: c.update(path_fixes=[{"from": "x", "to": "y"}]),
                     lambda c: c.update(patch={"min": "1"}), lambda c: c.update(source_root="go")):
            altered = copy.deepcopy(config)
            edit(altered)
            with self.assertRaises(ValueError): replay._validate_scope(replay.policy.parse_config(altered))
