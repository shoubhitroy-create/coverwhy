"""Offline receipt projection controls using genuine local create-body output."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
HEAD = "a" * 40
NAME = "CoverWhy / native tests and coverage policy"


def run(module, *args):
    return subprocess.run([sys.executable, "-B", "-m", module, *map(str, args)], cwd=ROOT,
                          capture_output=True, check=False, timeout=20)


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.receipt = self.root/"policy-result.json"
        self.request_path = self.root/"check-body.json"
        self.response_path = self.root/"response.json"
        (self.root/"app.py").write_text("x = 1\n", encoding="utf-8")
        (self.root/"unit.info").write_text("SF:app.py\nDA:1,1\nend_of_record\n", encoding="utf-8")
        self.assertEqual(self.produce_policy(), 0)
        self.request = self.create_body()
        self.response = self.saved_response(self.request)
        self.write_pair()

    def produce_policy(self, gate="100", reports=None):
        config = self.root/"coverwhy.json"
        body = {"schema_version": 1, "flags": {"unit": {
            "format": "lcov", "reports": ["unit.info"] if reports is None else reports}}}
        if gate is not None:
            body["project"] = {"min": gate}
        config.write_text(json.dumps(body), encoding="utf-8")
        actual = run("coverwhy_policy", "--config", config, "--commit", HEAD, "--json")
        self.assertIn(actual.returncode, (0, 1), actual.stderr)
        self.receipt.write_bytes(actual.stdout)
        return actual.returncode

    def create_body(self, native=0, policy=0, expected=None):
        args = ["--head", HEAD, "--native-exit", native, "--policy-exit", policy, "--format", "github-check-run"]
        if policy <= 1:
            args += ["--report", self.receipt, "--report-sha256", hashlib.sha256(self.receipt.read_bytes()).hexdigest()]
        result = run("coverwhy_pr_check_preview", *args)
        self.assertEqual(result.returncode, (native or policy) if expected is None else expected, result.stderr)
        return json.loads(result.stdout)

    def saved_response(self, request):
        # Controlled fixture in the documented single Check Run API shape.
        # No actual GitHub response is claimed or retrieved.
        return {
            "id": 91234, "node_id": "fixture_node", "head_sha": request["head_sha"],
            "external_id": None, "url": "https://api.example.invalid/repos/owner/repo/check-runs/91234",
            "html_url": "https://example.invalid/run/91234", "details_url": None,
            "name": request["name"], "status": request["status"], "conclusion": request["conclusion"],
            "started_at": "2026-11-01T00:00:00Z", "completed_at": "2026-11-01T00:00:01Z",
            "output": {**request["output"], "text": None, "annotations_count": 0,
                       "annotations_url": "https://api.example.invalid/check-runs/91234/annotations"},
            "check_suite": {"id": 123}, "app": {"id": 456, "slug": "fixture"},
            "pull_requests": [],
        }

    def write_pair(self, request=None, response=None):
        self.request_path.write_text(json.dumps(self.request if request is None else request), encoding="utf-8")
        self.response_path.write_text(json.dumps(self.response if response is None else response), encoding="utf-8")

    def compare(self, *args, head=HEAD, request=None, response=None):
        return run("coverwhy_pr_check_receipt", "--head", head,
                   "--request", self.request_path if request is None else request,
                   "--response", self.response_path if response is None else response, *args)

    def matched(self, proc, conclusion="success", native=0, policy=0, id_bound=False):
        self.assertEqual(proc.returncode, int(conclusion != "success"), proc.stderr)
        self.assertEqual(proc.stderr, b"")
        result = json.loads(proc.stdout)
        self.assertEqual(result, {
            "schema_version": 1, "kind": "coverwhy-pr-check-receipt",
            "consistency": "match", "head_sha": HEAD, "check_run_id": 91234,
            "expected_id_bound": id_bound, "name": NAME, "status": "completed", "conclusion": conclusion,
            "request_native_exit": native, "request_policy_exit": policy,
            "authenticity_verified": False, "network_verified": False, "exit_code": int(conclusion != "success"),
        })
        return result

    def rejected(self, proc):
        self.assertEqual((proc.returncode, proc.stdout), (2, b""), proc.stderr)
        self.assertTrue(proc.stderr)
        self.assertNotIn(b"Traceback", proc.stderr)

    def test_real_create_body_matching_completed_saved_response(self):
        args = ("--expect-id", "91234", "--expect-name", NAME, "--expect-status", "completed",
                "--expect-conclusion", "success")
        first = self.compare(*args)
        self.matched(first, id_bound=True)
        self.assertEqual(first.stdout, self.compare(*args).stdout)
        self.matched(self.compare())

    def test_failure_bodies_match_but_never_pass(self):
        for native, policy in ((17, 0), (0, 7), (17, 7)):
            with self.subTest(native=native, policy=policy):
                request = self.create_body(native, policy)
                response = self.saved_response(request)
                self.write_pair(request, response)
                self.matched(self.compare("--expect-conclusion", "failure"), "failure", native, policy)
                response["conclusion"] = "success"
                self.write_pair(request, response)
                self.rejected(self.compare())
        # All other legitimate failure categories in the actual emitter:
        # a strict gate fails; evidence is missing; or no gate applies.
        (self.root/"unit.info").write_text("SF:app.py\nDA:1,0\nend_of_record\n", encoding="utf-8")
        for gate, reports, policy in (("100", None, 1), ("100", ["missing.info"], 1), (None, None, 0)):
            with self.subTest(gate=gate, reports=reports):
                self.assertEqual(self.produce_policy(gate, reports), policy)
                request = self.create_body(policy=policy, expected=1)
                self.write_pair(request, self.saved_response(request))
                self.matched(self.compare(), "failure", 0, policy)

    def test_head_must_match_independent_full_expected_head(self):
        for bad in ("b"*40, "abc", HEAD.upper()):
            self.rejected(self.compare(head=bad))
        response = {**self.response, "head_sha": "b"*40}
        self.write_pair(response=response)
        self.rejected(self.compare())
        request = {**self.request, "head_sha": "b"*40}
        self.write_pair(request, response)
        self.rejected(self.compare())

    def test_check_run_id_must_be_valid_and_independently_bound_if_supplied(self):
        self.rejected(self.compare("--expect-id", "91235"))
        for value in (True, 0, -1, "91234", 2**63):
            self.write_pair(response={**self.response, "id": value})
            self.rejected(self.compare())
        self.write_pair()
        for args in (("--expect-id", "0"), ("--expect-id", "091234"), ("--expect-id", "91234.0")):
            self.rejected(self.compare(*args))

    def test_mismatched_name_status_conclusion_and_expectations(self):
        for key, value in (("name", "PRIVATE_ANOTHER_CHECK"), ("status", "queued"), ("conclusion", "failure"),
                           ("conclusion", "neutral"), ("conclusion", None)):
            with self.subTest(key=key, value=value):
                self.write_pair(response={**self.response, key: value})
                self.rejected(self.compare())
        self.write_pair()
        for args in (("--expect-name", "PRIVATE_BAD_NAME"), ("--expect-status", "queued"),
                     ("--expect-conclusion", "failure"), ("--expect-conclusion", "success", "--expect-conclusion", "failure")):
            proc = self.compare(*args)
            self.rejected(proc)
            self.assertNotIn(b"PRIVATE", proc.stderr)

    def test_queued_or_in_progress_and_incomplete_timestamps_not_completed(self):
        for status in ("queued", "in_progress", "pending"):
            response = {**self.response, "status": status, "conclusion": None, "completed_at": None}
            self.write_pair(response=response)
            self.rejected(self.compare())
        for changes in ({"completed_at": None}, {"completed_at": "2026-02-31T00:00:00Z"},
                        {"started_at": "2026-11-02T00:00:00Z"}, {"started_at": "PRIVATE_INVALID"}):
            self.write_pair(response={**self.response, **changes})
            self.rejected(self.compare())
        self.write_pair(response={**self.response, "started_at": None})
        self.matched(self.compare())

    def test_exact_title_summary_match_no_arbitrary_projection(self):
        for key in ("title", "summary"):
            response = copy.deepcopy(self.response)
            response["output"][key] += "\nPRIVATE_DIFFERENT"
            self.write_pair(response=response)
            proc = self.compare()
            self.rejected(proc)
            self.assertNotIn(b"PRIVATE", proc.stderr)
        # Even if both files claim the same forged prose, it is not the
        # formatter's fixed projection of a valid outcome.
        request = copy.deepcopy(self.request)
        request["output"]["summary"] += "\nPRIVATE_FORGED"
        self.write_pair(request, self.saved_response(request))
        self.rejected(self.compare())
        request = copy.deepcopy(self.request)
        request["output"]["summary"] = request["output"]["summary"].replace("Native test exit code: 0", "Native test exit code: 17")
        self.write_pair(request, self.saved_response(request))
        self.rejected(self.compare())

    def test_direct_single_response_core_fields_required(self):
        for key in ("id", "head_sha", "name", "status", "conclusion", "started_at", "completed_at", "output"):
            response = {k: v for k, v in self.response.items() if k != key}
            self.write_pair(response=response)
            self.rejected(self.compare())
        for response in ({"check_run": self.response}, {"check_runs": [self.response]}, [self.response],
                         {**self.response, "output": None}):
            self.write_pair(response=response)
            self.rejected(self.compare())

    def test_malformed_duplicate_and_nonfinite_json_fail_closed(self):
        for target in (self.request_path, self.response_path):
            for raw in ('{"PRIVATE":', '{"id":1,"id":2}', '{"other":{"SECRET":1,"SECRET":2}}', '{"n":NaN}', '[]'):
                self.write_pair()
                target.write_text(raw, encoding="utf-8")
                proc = self.compare()
                self.rejected(proc)
                self.assertNotIn(b"PRIVATE", proc.stderr)
                self.assertNotIn(b"SECRET", proc.stderr)
        self.write_pair()
        # An otherwise valid server object with a duplicate core field is
        # still ambiguous, even where both values happen to be identical.
        raw = json.dumps(self.response).replace('{"id": 91234,', '{"id": 91234, "id": 91234,', 1)
        self.response_path.write_text(raw, encoding="utf-8")
        self.rejected(self.compare())

    def test_unknown_server_metadata_ignored_not_echoed_request_extras_rejected(self):
        response = copy.deepcopy(self.response)
        response["future_server_extension"] = {"token": "PRIVATE_NOT_A_REAL_TOKEN"}
        response["output"]["text"] = "PRIVATE_SECRET_TEXT"
        response["output"]["annotations_count"] = 2
        response["details_url"] = "https://private.example.invalid/PRIVATE"
        self.write_pair(response=response)
        proc = self.compare()
        self.matched(proc)
        for marker in (b"PRIVATE", b"example.invalid", b"annotations_url", b"fixture_node", b"PRIVATE_SECRET_TEXT"):
            self.assertNotIn(marker, proc.stdout + proc.stderr)
        request = {**self.request, "details_url": "https://private.example.invalid/PRIVATE"}
        self.write_pair(request, response)
        self.rejected(self.compare())

    def test_explicit_bounded_and_nonlinked_input_files(self):
        self.rejected(self.compare(request=self.root/"PRIVATE_MISSING"))
        self.rejected(self.compare(response=self.root/"PRIVATE_MISSING"))
        self.request_path.write_bytes(b" "*4097)
        self.rejected(self.compare())
        self.write_pair()
        linked = self.root/"linked-response.json"
        try:
            linked.symlink_to(self.response_path)
        except (OSError, NotImplementedError):
            return  # Linux link control; unavailable on some test platforms.
        self.rejected(self.compare(response=linked))

    def test_duplicate_metadata_cannot_override_trusted_head_or_id(self):
        for args in (("--head", HEAD), ("--expect-id", "999", "--expect-id", "91234"),
                     ("--response", self.response_path), ("--request", self.request_path)):
            self.rejected(self.compare(*args))
