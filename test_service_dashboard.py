"""CLI/loopback-to-offline dashboard receipts; no external endpoint."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import unittest

import test_service_cli as cli
import test_service_http as http
import test_service_native_fixtures as native

ROOT = Path(__file__).resolve().parent


def pin(data):
    return hashlib.sha256(data).hexdigest()


def run_dashboard(root, *args):
    return subprocess.run([sys.executable, "-m", "coverwhy_team_dashboard", *map(str, args)],
                          cwd=root, env=cli.environment(), capture_output=True, timeout=60)


class ServiceDashboardTests(http.HttpCase):
    def setUp(self):
        super().setUp()
        self.project = "private-project"
        self.current = cli.evidence("private-run", project=self.project, repository="private/repo",
                                    branch="private-branch", commit=cli.A, covered=2, measured=3)
        self.current["shards"] = {"state": "complete", "expected": 1, "received": 1}
        self.evidence_pin = cli.digest(self.current)
        self.store(self.current)
        self.raw_query = self.query_body()
        self.file = self.put("response.json", self.raw_query)
        self.argv = ["--service-run", self.project, "private/repo", "private-branch", cli.A,
                     "private-run", "total", self.evidence_pin, pin(self.raw_query), str(self.file)]
        self.count = 0

    def query_body(self, run_id="private-run", project=None, repository="private/repo"):
        result = cli.run("query", "run", "--db", self.db, "--project", project or self.project,
                         "--repository", repository, "--run-id", run_id, cwd=self.root)
        self.assertEqual((result.returncode, result.stderr), (0, b""))
        return result.stdout

    def invoke(self, argv=None, *, labels=False, extra=(), expect=0):
        self.count += 1
        output = self.root / f"dashboard-{self.count}.html"
        result = run_dashboard(self.root, *(self.argv if argv is None else argv),
                               *(("--show-labels",) if labels else ()), *extra, "--output", output)
        self.assertEqual(result.returncode, expect, result.stdout + result.stderr)
        if expect:
            self.assertFalse(output.exists())
            for hidden in (b"private-project", b"private-run", b"private/repo", b"Traceback"):
                self.assertNotIn(hidden, result.stdout + result.stderr)
            return result.stderr.decode()
        self.assertEqual(result.stderr, b"")
        return output.read_text()

    def changed(self, doc, *, preserve_query_pin=False):
        raw = cli.compact(doc) + b"\n"
        path = self.put("modified.json", raw)
        args = self.argv[:]
        args[-1] = str(path)
        if not preserve_query_pin:
            args[-2] = pin(raw)
        return args

    def test_cli_scope_and_privacy(self):
        page = self.invoke()
        for visible in ("2 / 3 lines", "66.66%", "Caller-declared passed; exit 0",
                        "complete; 1 received / 1", "complete JUnit evidence not established",
                        "not a CI recommendation", "not a live service", 'href="#service-runs"'):
            self.assertIn(visible, page)
        for hidden in (self.project, "private/repo", "private-branch", "private-run", cli.A,
                       self.evidence_pin, pin(self.raw_query), str(self.file), "<script", "fetch("):
            self.assertNotIn(hidden, page)
        visible = self.invoke(labels=True, extra=("--title", "<script>alert(1)</script>"))
        self.assertIn("private/repo", visible)
        self.assertIn(self.evidence_pin, visible)
        self.assertIn(pin(self.raw_query), visible)
        self.assertIn("&lt;script&gt;", visible)
        self.assertNotIn("<script>", visible)

    def test_exact_real_http_body_matches_cli_render(self):
        _, port = self.serve()
        status, headers, body = self.request(
            port, "/v1/run?project=private-project&repository=private%2Frepo&run_id=private-run")
        self.assertEqual((status, body), (200, self.raw_query))
        self.assertNotIn("access-control-allow-origin", headers)
        args = self.argv[:]
        args[-1] = str(self.put("http-response.json", body))
        self.assertEqual(self.invoke(), self.invoke(args))

    def test_every_selected_identity_field_rechecked(self):
        for i, replacement in ((1, "wrong"), (2, "other/repo"), (3, "wrong"),
                               (4, cli.B), (5, "other-run")):
            with self.subTest(field=i):
                args = self.argv[:]
                args[i] = replacement
                self.assertIn("identity does not match", self.invoke(args, expect=2))

    def test_scope_absent_is_gap_not_zero(self):
        args = self.argv[:]
        args[6] = "flag:unknown"
        page = self.invoke(args)
        self.assertIn("Requested scope not recorded", page)
        self.assertNotIn("2 / 3 lines", page)
        self.assertNotIn("flag:unknown", page)

    def test_evidence_pin_and_raw_query_pin_are_distinct(self):
        args = self.argv[:]
        args[7] = pin(self.raw_query)
        self.assertIn("evidence pin", self.invoke(args, expect=2))
        args = self.argv[:]
        args[8] = self.evidence_pin
        self.assertIn("query SHA-256", self.invoke(args, expect=2))

    def test_structurally_valid_tampering_rejected_even_with_new_query_pin(self):
        doc = json.loads(self.raw_query)
        doc["items"][0]["scopes"][0].update(covered=3, percent="100.00")
        self.assertIn("Reconstructed aggregate", self.invoke(self.changed(doc), expect=2))
        doc = json.loads(self.raw_query)
        doc["items"][0]["native"].update(status="failed", exit_code=7)
        doc["items"][0]["gate"] = "native_failed"
        self.assertIn("Reconstructed aggregate", self.invoke(self.changed(doc), expect=2))

    def test_derived_gate_or_percentage_contradiction(self):
        for key, value in (("gate", "native_failed"), ("percent", "66.67")):
            doc = json.loads(self.raw_query)
            target = doc["items"][0] if key == "gate" else doc["items"][0]["scopes"][0]
            target[key] = value
            self.assertIn("disagrees", self.invoke(self.changed(doc), expect=2))

    def test_saved_conflict_snapshot_is_pinned_and_visible(self):
        changed = copy.deepcopy(self.current)
        changed["scopes"][0]["covered"] = 3
        self.ok("ingest", "--db", self.db, self.put("later.json", changed), code=3)
        new = self.query_body()
        args = self.argv[:]
        args[-1] = str(self.put("later-query.json", new))
        self.assertIn("query SHA-256", self.invoke(args, expect=2))
        args[-2] = pin(new)
        page = self.invoke(args)
        self.assertIn("counts withheld because saved run has rejected conflicts", page)
        self.assertIn("withheld as a current verdict", page)
        self.assertNotIn("2 / 3 lines", page)
        forged = json.loads(new)
        forged["items"][0]["conflicts"] = 0
        self.assertIn("conflict metadata", self.invoke(self.changed(forged), expect=2))
        forged = json.loads(new)
        forged["items"][0]["rejected"][0]["reason"] = "identity_mismatch"
        self.assertIn("reason disagrees", self.invoke(self.changed(forged), expect=2))
        # Removing both metadata facts recreates the earlier snapshot. Its
        # original pin remains valid, but cannot prove the current store state.
        # The independently pinned later response must reject the older bytes.
        forged = json.loads(new)
        forged["items"][0].update(conflicts=0, rejected=[])
        forged_args = self.changed(forged, preserve_query_pin=True)
        self.assertEqual(Path(forged_args[-1]).read_bytes(), self.raw_query)
        self.assertIn("2 / 3 lines", self.invoke(forged_args))
        forged_args[-2] = pin(new)
        self.assertIn("query SHA-256", self.invoke(forged_args, expect=2))

    def test_two_scopes_same_snapshot_ok_duplicate_or_mixed_snapshot_refused(self):
        second = self.argv[:]
        second[6] = "flag:missing"
        page = self.invoke(self.argv + second)
        self.assertIn("Service run 2", page)
        self.assertIn("Requested scope not recorded", page)
        self.assertIn("duplicate or conflicting", self.invoke(self.argv + self.argv, expect=2))
        doc = json.loads(self.raw_query)
        doc["items"][0]["shared_sources"] = True
        mixed = self.changed(doc)
        mixed[6] = "flag:missing"
        self.assertIn("duplicate or conflicting", self.invoke(self.argv + mixed, expect=2))

    def test_schema_and_metadata_types_refused(self):
        for mutate in (
            lambda x: x.update(kind="coverwhy-service-runs"),
            lambda x: x.update(items=[]),
            lambda x: x.update(items=x["items"] * 2),
            lambda x: x.update(schema_version=True),
            lambda x: x.update(next_cursor="not-allowed"),
            lambda x: x["items"][0].update(shared_sources=0),
            lambda x: x["items"][0].update(conflicts=False),
            lambda x: x["items"][0].update(other="unknown"),
            lambda x: x["items"][0]["scopes"][0].update(percent=66.66),
        ):
            doc = json.loads(self.raw_query)
            mutate(doc)
            self.invoke(self.changed(doc), expect=2)
        raw = self.raw_query.replace(b'"schema_version":1', b'"schema_version":1,"schema_version":1')
        self.assertNotEqual(raw, self.raw_query)
        args = self.argv[:-2] + [pin(raw), str(self.put("duplicate.json", raw))]
        self.invoke(args, expect=2)

    def test_native_failure_unknown_and_partial_not_current(self):
        for run, options in (("failed", {"native": "failed"}), ("partial", {"partial": True}),
                             ("unknown", {"native": "unknown"}), ("skipped", {"native": "skipped"})):
            envelope = cli.evidence(run, project=self.project, repository="private/repo",
                                    branch="private-branch", **options)
            self.ok("ingest", "--db", self.db, self.put(run + ".json", envelope))
            raw = self.query_body(run)
            args = self.argv[:]
            args[5] = run
            args[-3:] = [cli.digest(envelope), pin(raw), str(self.put(run + "-query.json", raw))]
            page = self.invoke(args)
            if run == "failed":
                self.assertIn("native_failed", page)
            elif run == "partial":
                self.assertIn("partial; 1 received / 2", page)
                self.assertIn("incomplete; no current measured counts", page)
            elif run == "unknown":
                self.assertIn("native_unverified", page)
            else:
                self.assertIn("missing; no current measured counts", page)
            self.assertIn("full shard capture not asserted", page)

    def test_zero_denominator_no_percentage_and_unknown_shards(self):
        envelope = cli.evidence("zero", project=self.project, repository="private/repo",
                                branch="private-branch", measured=0, covered=0)
        self.ok("ingest", "--db", self.db, self.put("zero.json", envelope))
        raw = self.query_body("zero")
        args = self.argv[:]
        args[5] = "zero"
        args[-3:] = [cli.digest(envelope), pin(raw), str(self.put("zero-query.json", raw))]
        page = self.invoke(args)
        self.assertIn("0 / 0 lines; percentage undefined", page)
        self.assertIn("full shard capture not asserted", page)

    def test_no_overwrite(self):
        target = self.put("existing.html", b"untouched")
        result = run_dashboard(self.root, *self.argv, "--output", target)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(target.read_bytes(), b"untouched")


class NativeReportDashboard(native.Case):
    def test_actual_native_python_report_policy_to_saved_query_to_dashboard(self):
        report = native.POLICY_REPORTS["python", "coverage-py"]
        policy = self.check("head", {"unit": ("coverage-py", ["head/" + report])},
                            project={"min": "0"})
        fixture = native.SERVICE_JUNIT["python"]
        # JUnit receipt fixture names are relative to each revision.
        junit = ["head/" + name for name in fixture]
        evidence, summary = self.build("native-run", native.COMMITS["head"], policy=policy,
                                       junit=junit, native=("failed", 1))
        self.store(evidence)
        result = native.python("-m", "coverwhy_service", "query", "run", "--db", self.dir / "evidence.db",
                               "--project", "native", "--repository", "fixtures", "--run-id", "native-run",
                               cwd=self.dir)
        self.assertEqual(result.returncode, 0, result.stderr)
        query = self.dir / "native-query.json"
        raw = result.stdout.encode("ascii")
        query.write_bytes(raw)
        # Pin from the independent build summary, not from the returned query.
        self.assertEqual(cli.digest(json.loads(evidence.read_bytes())), summary["digest"])
        target = self.dir / "native-dashboard.html"
        done = run_dashboard(self.dir, "--service-run", "native", "fixtures", "main", native.COMMITS["head"],
                             "native-run", "total", summary["digest"], pin(raw), query, "--output", target)
        self.assertEqual(done.returncode, 0, done.stderr)
        page = target.read_text()
        self.assertIn("24 / 27 lines", page)
        self.assertIn("88.88%", page)
        self.assertIn("native_failed", page)
        self.assertIn("Caller-declared failed; exit 1", page)


if __name__ == "__main__":
    unittest.main()
