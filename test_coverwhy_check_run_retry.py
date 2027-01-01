"""Actual CLI next-action preflights against controlled saved PR/run/list receipts."""
from __future__ import annotations

import copy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import test_coverwhy_check_annotation_receipt as fixture_builder

ROOT = Path(__file__).resolve().parent
HEAD = fixture_builder.HEAD
NAME = "CoverWhy / native tests and coverage policy"
REPO = "example/fixture"
REPO_ID = 123
PR = 7
APP = 456
RUN_ID = 789


def raw(obj):
    return (json.dumps(obj, sort_keys=True) + "\n").encode()


def digest(data):
    return sha256(data).hexdigest()


def run(module, *args):
    return subprocess.run([sys.executable, "-B", "-m", module, *map(str, args)], cwd=ROOT,
                          capture_output=True, check=False, timeout=25)


class CheckRunRetryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name).resolve()
        # Reuse the actual local strict-policy / candidate-diff / projection /
        # preview / assembly fixture generator, not an invented body shape.
        cls.fixtures = {key: fixture_builder.AnnotationReceiptTests.assemble.__func__(cls, *key)
                        for key in ((0, 0), (1, 0), (51, 0), (100, 0), (51, 17))}
        report_root = cls.root/"project-51-0"
        # Same saved fixture, strict project threshold intentionally fails.
        config = report_root/"failing-policy-config.json"
        config.write_bytes(raw({"schema_version": 1, "flags": {"unit": {"format": "lcov",
                           "reports": ["head.info"]}}, "project": {"min": "100"}}))
        policy = run("coverwhy_policy", "--config", config, "--commit", HEAD, "--json")
        if policy.returncode != 1:
            raise AssertionError(policy.stdout, policy.stderr)
        receipt = report_root/"failing-policy.json"
        receipt.write_bytes(policy.stdout)
        create = run("coverwhy_pr_check_preview", "--head", HEAD, "--native-exit", 0, "--policy-exit", 1,
                     "--report", receipt, "--report-sha256", digest(policy.stdout), "--format", "github-check-run")
        if create.returncode != 1:
            raise AssertionError(create.stdout, create.stderr)
        body = report_root/"failing-check.json"
        body.write_bytes(create.stdout)
        plan = report_root/"annotations.json"
        assembled = run("coverwhy_check_annotation_plan", body, plan, "--expected-head", HEAD,
                        "--expected-patch-sha256", digest((report_root/"new.patch").read_bytes()),
                        "--expected-body-sha256", digest(create.stdout),
                        "--expected-annotation-sha256", digest(plan.read_bytes()))
        if assembled.returncode != 0:
            raise AssertionError(assembled.stdout, assembled.stderr)
        cls.policy_failed = assembled.stdout

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name).resolve()
        self.event = self.dir/"event.json"
        self.assembly = self.dir/"assembly.json"
        self.run_page = self.dir/"runs.json"
        self.repository = {"id": REPO_ID, "full_name": REPO}
        self.saved_event = {"action": "synchronize", "number": PR, "repository": self.repository,
                            "pull_request": {"number": PR, "state": "open",
                               "base": {"repo": self.repository},
                               "head": {"repo": self.repository, "sha": HEAD}}}
        self.event.write_bytes(raw(self.saved_event))

    def expected_rows(self, assembly):
        result = list(assembly["create_body"]["output"].get("annotations", []))
        for update in assembly["update_bodies"]:
            result.extend(update["output"]["annotations"])
        return result

    def listing(self, assembly):
        return [{**row, "start_column": None, "end_column": None, "title": None, "raw_details": None,
                 "blob_href": "https://private.example.invalid/PRIVATE_BLOB"}
                for row in self.expected_rows(assembly)]

    def old_run(self, assembly, count):
        body = assembly["create_body"]
        return {"id": RUN_ID, "head_sha": HEAD, "name": NAME, "status": "completed",
                "conclusion": body["conclusion"], "started_at": "2026-11-03T00:00:00Z",
                "completed_at": "2026-11-03T00:00:01Z", "app": {"id": APP},
                "pull_requests": [{"number": PR, "head": {"sha": HEAD, "repo": {"id": REPO_ID}},
                                   "base": {"repo": {"id": REPO_ID}}}],
                "output": {"title": body["output"]["title"], "summary": body["output"]["summary"],
                           "annotations_count": count, "text": None,
                           "annotations_url": "https://private.example.invalid/PRIVATE_LIST"}}

    def save(self, desired=None, previous=None, count=None, *, per_page=30, listing=None, runs=None):
        if desired is None:
            desired = self.fixtures[(51, 0)]
        self.assembly.write_bytes(desired)
        self.current = json.loads(desired)
        self.assembly_sha = digest(desired)
        self.annotation_pages = []
        self.annotation_per_page = per_page
        self.expect_id = None if previous is None else RUN_ID
        if previous is None:
            run_rows = []
        else:
            prior = json.loads(previous)
            rows = self.listing(prior)
            if count is None:
                count = len(rows)
            rows = rows[:count] if listing is None else listing
            run_rows = [self.old_run(prior, count)]
            for i in range(0, max(1, len(rows)), per_page):
                path = self.dir/f"annotations-{i//per_page+1}.json"
                path.write_bytes(raw(rows[i:i+per_page]))
                self.annotation_pages.append(path)
        if runs is not None:
            run_rows = runs
        self.run_page.write_bytes(raw({"total_count": len(run_rows), "check_runs": run_rows}))
        self.saved_runs = run_rows

    def compare(self, *extra, head=HEAD, expect_id="default", filter_all=True, complete=True,
                annotation_complete=True, annotation_pages=None, run_pages=None, run_per_page=30,
                patch_sha=None, assembly_sha=None, annotation_per_page=None):
        args = ["--event", self.event, "--repository", REPO, "--expected-repository-id", REPO_ID,
                "--expected-pr-number", PR, "--head", head, "--expected-check-name", NAME,
                "--expected-app-id", APP, "--assembly", self.assembly,
                "--expected-assembly-sha256", self.assembly_sha if assembly_sha is None else assembly_sha,
                "--expected-patch-sha256", self.current["expected_patch_sha256"] if patch_sha is None else patch_sha,
                "--run-per-page", run_per_page]
        if expect_id == "default":
            expect_id = self.expect_id
        if expect_id is not None:
            args += ["--expect-id", expect_id]
        if filter_all:
            args += ["--runs-filter-all"]
        if complete:
            args += ["--runs-complete"]
        for page in [self.run_page] if run_pages is None else run_pages:
            args += ["--run-page", page]
        pages = self.annotation_pages if annotation_pages is None else annotation_pages
        if pages:
            args += ["--annotation-per-page", self.annotation_per_page if annotation_per_page is None else annotation_per_page]
            if annotation_complete:
                args += ["--annotations-complete"]
            for page in pages:
                args += ["--annotation-page", page]
        return run("coverwhy_check_run_retry", *args, *extra)

    def planned(self, result, action, *, exit_code=0):
        self.assertEqual((result.returncode, result.stderr), (exit_code, b""), result.stderr)
        q = json.loads(result.stdout)
        self.assertEqual((q["kind"], q["action"], q["head_sha"], q["repository"], q["repository_id"],
                          q["pr_number"], q["expected_app_id"], q["check_name"], q["exit_code"]),
                         ("coverwhy-check-run-retry-preflight", action, HEAD, REPO, REPO_ID,
                          PR, APP, NAME, exit_code))
        self.assertEqual(q["conclusion"], self.current["create_body"]["conclusion"])
        self.assertEqual(q["check_run_id"], None if action == "create" else RUN_ID)
        for key in ("authenticity_verified", "network_verified", "current_server_verified", "posted"):
            self.assertIs(q[key], False)
        self.assertNotIn(b"PRIVATE", result.stdout)
        return q

    def rejected(self, result):
        self.assertEqual((result.returncode, result.stdout), (2, b""), result.stderr)
        self.assertTrue(result.stderr)
        self.assertNotIn(b"PRIVATE", result.stderr)
        self.assertNotIn(b"Traceback", result.stderr)

    def test_complete_empty_exact_run_inventory_creates_first_batch_only(self):
        self.save()
        r = self.compare()
        q = self.planned(r, "create")
        self.assertEqual(q["request_body"], self.current["create_body"])
        self.assertIsNone(q["saved_annotation_count"])
        self.assertEqual(q["expected_annotation_count_after_request"], 50)
        self.assertEqual(q["next_batch_index"], 0)
        self.assertEqual(r.stdout, self.compare().stdout)

    def test_completed_exact_full_list_is_noop_not_append(self):
        self.save(previous=self.fixtures[(51, 0)])
        q = self.planned(self.compare(), "noop")
        self.assertIsNone(q["request_body"])
        self.assertEqual(q["saved_annotation_count"], 51)
        self.assertEqual(q["expected_annotation_count_after_request"], 51)
        self.assertIsNone(q["next_batch_index"])

    def test_exact_prefix_appends_only_missing_next_batch_then_noop(self):
        fixture = self.fixtures[(51, 0)]
        self.save(previous=fixture, count=50)
        q = self.planned(self.compare(), "update")
        self.assertEqual(q["next_batch_index"], 1)
        self.assertEqual(q["request_body"]["output"]["annotations"],
                         self.current["update_bodies"][0]["output"]["annotations"])
        self.assertEqual(q["expected_annotation_count_after_request"], 51)
        self.save(previous=fixture, count=51)  # simulated new saved final list
        self.planned(self.compare(), "noop")

    def test_known_empty_existing_run_updates_first_batch_not_create(self):
        fixture = self.fixtures[(51, 0)]
        self.save(previous=fixture, count=0)
        q = self.planned(self.compare(), "update")
        self.assertEqual(q["next_batch_index"], 0)
        self.assertEqual(q["request_body"]["output"]["annotations"], self.current["create_body"]["output"]["annotations"])
        self.assertNotIn("head_sha", q["request_body"])
        self.assertEqual(q["expected_annotation_count_after_request"], 50)

    def test_native_rerun_failure_overrides_old_success_without_duplicate_annotations(self):
        success, failure = self.fixtures[(51, 0)], self.fixtures[(51, 17)]
        self.save(desired=failure, previous=success)
        q = self.planned(self.compare(), "update", exit_code=17)
        self.assertEqual(q["request_body"]["conclusion"], "failure")
        self.assertEqual(q["request_body"]["status"], "completed")
        self.assertEqual(q["request_native_exit"], 17)
        self.assertNotIn("annotations", q["request_body"]["output"])
        self.save(desired=failure, previous=success, count=50)
        q = self.planned(self.compare(), "update", exit_code=17)
        self.assertEqual(q["request_body"]["conclusion"], "failure")
        self.assertEqual(q["request_body"]["output"]["annotations"],
                         self.current["update_bodies"][0]["output"]["annotations"])
        self.assertEqual(q["expected_annotation_count_after_request"], 51)
        self.save(desired=success, previous=failure)
        q = self.planned(self.compare(), "update")
        self.assertEqual(q["request_body"]["conclusion"], "success")
        self.assertNotIn("annotations", q["request_body"]["output"])

    def test_native_failure_noop_and_strict_policy_failed_create_stay_nonzero(self):
        failure = self.fixtures[(51, 17)]
        self.save(desired=failure, previous=failure)
        q = self.planned(self.compare(), "noop", exit_code=17)
        self.assertIsNone(q["request_body"])
        self.save(desired=self.policy_failed)
        q = self.planned(self.compare(), "create", exit_code=1)
        self.assertEqual(q["request_policy_exit"], 1)
        self.assertEqual(q["request_body"]["conclusion"], "failure")

    def test_exact_event_context_stale_head_wrong_repo_pr_fork_closed(self):
        self.save()
        for change in (
            lambda x:x.update(number=8),
            lambda x:x["pull_request"].update(number=8),
            lambda x:x["repository"].update(full_name="other/repo"),
            lambda x:x["pull_request"]["base"].update(repo={"id": 99, "full_name": REPO}),
            lambda x:x["pull_request"]["head"].update(sha="b"*40),
            lambda x:x["pull_request"]["head"].update(repo={"id": 99, "full_name": "fork/fixture"}),
            lambda x:x["pull_request"].update(state="closed"),
        ):
            event = copy.deepcopy(self.saved_event)
            change(event)
            self.event.write_bytes(raw(event))
            self.rejected(self.compare())
        self.event.write_bytes(raw(self.saved_event))
        self.rejected(self.compare(head="b"*40))

    def test_unique_existing_run_requires_independent_id_and_expected_app(self):
        self.save(previous=self.fixtures[(51, 0)])
        for expected in (None, RUN_ID+1):
            self.rejected(self.compare(expect_id=expected))
        for changes in ({"id": True}, {"head_sha": "b"*40}, {"name": "PRIVATE_OTHER_CHECK"},
                        {"app": {"id": APP+1}}, {"app": None}):
            row = {**self.saved_runs[0], **changes}
            self.run_page.write_bytes(raw({"total_count": 1, "check_runs": [row]}))
            self.rejected(self.compare())
        self.save()
        self.rejected(self.compare(expect_id=RUN_ID))

    def test_multiple_or_incomplete_all_run_inventory_refused(self):
        self.save(previous=self.fixtures[(51, 0)])
        for obj in ({"total_count": 2, "check_runs": [*self.saved_runs, {**self.saved_runs[0], "id": RUN_ID+1}]},
                    {"total_count": 2, "check_runs": self.saved_runs}, {"total_count": 1, "check_runs": []},
                    {"total_count": True, "check_runs": self.saved_runs}):
            self.run_page.write_bytes(raw(obj))
            self.rejected(self.compare())
        self.save()
        self.rejected(self.compare(filter_all=False))
        self.rejected(self.compare(complete=False))
        self.rejected(self.compare(run_pages=[self.run_page, self.run_page]))
        self.rejected(self.compare(run_per_page=0))
        self.rejected(self.compare(run_per_page=101))

    def test_active_incomplete_or_contradictory_existing_check_refused(self):
        self.save(previous=self.fixtures[(51, 0)])
        for changes in ({"status": "queued", "conclusion": None}, {"status": "in_progress", "conclusion": None},
                        {"completed_at": None}, {"pull_requests": [{"number": PR+1}]}):
            row = {**self.saved_runs[0], **changes}
            self.run_page.write_bytes(raw({"total_count": 1, "check_runs": [row]}))
            self.rejected(self.compare())
        for changes in ({"title": "PRIVATE"}, {"summary": "PRIVATE"}, {"text": "PRIVATE"},
                        {"annotations_count": True}):
            row = copy.deepcopy(self.saved_runs[0])
            row["output"].update(changes)
            self.run_page.write_bytes(raw({"total_count": 1, "check_runs": [row]}))
            self.rejected(self.compare())

    def test_only_exact_whole_batch_prefix_is_eligible(self):
        fixture = self.fixtures[(51, 0)]
        self.save(previous=fixture, count=1)
        self.rejected(self.compare())
        # Existing count exactly first batch, but content not exact prefix.
        rows = self.listing(json.loads(fixture))[:50]
        rows[0] = copy.deepcopy(rows[1])
        self.save(previous=fixture, count=50, listing=rows)
        self.rejected(self.compare())
        # Existing larger list cannot be replaced by appending to a smaller one.
        self.save(desired=self.fixtures[(1, 0)], previous=fixture)
        self.rejected(self.compare())

    def test_existing_requires_complete_actual_annotation_pages_not_counts(self):
        self.save(previous=self.fixtures[(51, 0)])
        self.rejected(self.compare(annotation_pages=[]))
        self.rejected(self.compare(annotation_complete=False))
        self.rejected(self.compare(annotation_pages=self.annotation_pages[:1]))
        self.rejected(self.compare(annotation_pages=[self.annotation_pages[0], self.annotation_pages[0]]))
        self.rejected(self.compare(annotation_per_page=100))
        prior_page = self.annotation_pages[0]
        self.save()
        self.rejected(self.compare(annotation_pages=[prior_page]))

    def test_trusted_assembly_exact_byte_digest_and_patch_sha_required(self):
        self.save()
        self.rejected(self.compare(assembly_sha="0"*64))
        self.rejected(self.compare(patch_sha="0"*64))
        self.assembly.write_bytes(self.assembly.read_bytes()+b" ")
        self.rejected(self.compare())
        self.save()
        self.rejected(self.compare("--head", HEAD))
        self.rejected(self.compare("--expected-app-id", APP+1))
        altered = copy.deepcopy(self.current)
        altered["create_body"]["output"]["summary"] = "PRIVATE"
        self.assembly.write_bytes(raw(altered))
        self.rejected(self.compare(assembly_sha=digest(self.assembly.read_bytes())))

    def test_bounded_maximum_per_page_and_private_metadata(self):
        fixture = self.fixtures[(100, 0)]
        self.save(desired=fixture, previous=fixture, per_page=100)
        q = self.planned(self.compare(run_per_page=100), "noop")
        self.assertEqual(q["target_annotation_count"], 100)
        self.rejected(self.compare(annotation_per_page=101))
        event = {**self.saved_event, "secret_extension": "PRIVATE"}
        self.event.write_bytes(raw(event))
        rows = self.saved_runs
        rows[0]["future_server_field"] = "PRIVATE"
        self.run_page.write_bytes(raw({"total_count": 1, "check_runs": rows, "future": "PRIVATE"}))
        self.planned(self.compare(run_per_page=100), "noop")

    def test_malformed_duplicate_and_explicit_missing_inputs_refused(self):
        self.save()
        for malformed in ('{"total_count":0,"total_count":0,"check_runs":[]}',
                          '{"total_count":0,"check_runs":[],"future":{"PRIVATE":1,"PRIVATE":1}}',
                          '{"total_count":NaN,"check_runs":[]}', '[]', '{"PRIVATE":'):
            self.run_page.write_text(malformed, encoding="utf-8")
            self.rejected(self.compare())
        self.save()
        self.rejected(self.compare(run_pages=[self.dir/"PRIVATE_MISSING"]))
        self.event.write_text('{"PRIVATE":', encoding="utf-8")
        self.rejected(self.compare())
