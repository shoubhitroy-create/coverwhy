"""Actual local assembly + controlled documented Check Run/list response reconciliation."""
from __future__ import annotations

import copy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
HEAD = "a"*40
CHECK_ID = 192837


def raw(obj):
    return (json.dumps(obj, sort_keys=True) + "\n").encode()


def digest(data):
    return sha256(data).hexdigest()


def run(module, *args):
    return subprocess.run([sys.executable, "-B", "-m", module, *map(str, args)], cwd=ROOT,
                          capture_output=True, check=False, timeout=25)


class AnnotationReceiptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name).resolve()
        cls.fixtures = {}
        # Actual candidate-diff, annotation projector, strict policy, preview
        # and assembler CLI results from controlled saved LCOV/source/patch.
        for count, native in ((0, 0), (1, 0), (51, 0), (100, 0), (1, 17)):
            cls.fixtures[(count, native)] = cls.assemble(count, native)

    @classmethod
    def assemble(cls, count, native):
        r = cls.root/f"project-{count}-{native}"
        r.mkdir()
        name = "code%,file.py"
        lines = ["x = 1"]*101
        (r/name).write_text("\n".join(lines)+"\n", encoding="utf-8")
        patch = (f"diff --git a/{name} b/{name}\nnew file mode 100644\n--- /dev/null\n"
                 f"+++ b/{name}\n@@ -0,0 +1,101 @@\n" + "".join("+"+line+"\n" for line in lines)).encode()
        patch_path = r/"new.patch"
        patch_path.write_bytes(patch)
        report = r/"head.info"
        report.write_text(f"SF:{name}\n" +
                          "".join(f"DA:{i},{int(i>count)}\n" for i in range(1, 102)) +
                          "end_of_record\n", encoding="utf-8")
        config = r/"coverwhy.json"
        config.write_text(json.dumps({"schema_version": 1, "flags": {"unit": {
            "format": "lcov", "reports": ["head.info"]}}, "project": {"min": "0"}}), encoding="utf-8")

        def produce(module, *args, code=0):
            result = run(module, *args)
            if result.returncode != code:
                raise AssertionError((module, result.returncode, result.stdout, result.stderr))
            return result.stdout

        policy_data = produce("coverwhy_policy", "--config", config, "--commit", HEAD, "--json")
        policy = r/"policy.json"
        policy.write_bytes(policy_data)
        body_data = produce("coverwhy_pr_check_preview", "--head", HEAD, "--native-exit", native,
                            "--policy-exit", 0, "--report", policy, "--report-sha256", digest(policy_data),
                            "--format", "github-check-run", code=native)
        body = r/"check-body.json"
        body.write_bytes(body_data)
        review_data = produce("coverwhy_candidate_diff", report, "--format", "lcov", "--diff", patch_path,
                              "--source-root", r, "--json")
        review = r/"review.json"
        review.write_bytes(review_data)
        annotation_data = produce("coverwhy_annotations", review, patch_path, "--source-root", r,
                                  "--output-format", "github-checks")
        annotations = r/"annotations.json"
        annotations.write_bytes(annotation_data)
        assembled = produce("coverwhy_check_annotation_plan", body, annotations,
                            "--expected-head", HEAD, "--expected-patch-sha256", digest(patch),
                            "--expected-body-sha256", digest(body_data),
                            "--expected-annotation-sha256", digest(annotation_data))
        if json.loads(assembled)["annotation_count"] != count:
            raise AssertionError(assembled)
        return assembled

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name).resolve()
        self.assembly = self.dir/"assembly.json"
        self.response = self.dir/"final-check.json"

    def listed_rows(self, assembly):
        rows = list(assembly["create_body"]["output"].get("annotations", []))
        for update in assembly["update_bodies"]:
            rows.extend(update["output"]["annotations"])
        # Actual REST List check run annotations shape, synthetic response.
        return [{**row, "start_column": None, "end_column": None, "title": None, "raw_details": None,
                 "blob_href": "https://private.example.invalid/PRIVATE_BLOB"} for row in rows]

    def final_response(self, assembly):
        body = assembly["create_body"]
        return {
            "id": CHECK_ID, "name": body["name"], "head_sha": body["head_sha"], "status": body["status"],
            "conclusion": body["conclusion"], "started_at": "2026-11-02T00:00:00Z",
            "completed_at": "2026-11-02T00:00:01Z",
            "output": {"title": body["output"]["title"], "summary": body["output"]["summary"],
                       "annotations_count": assembly["annotation_count"], "text": None,
                       "annotations_url": "https://private.example.invalid/PRIVATE_ANNOTATIONS"},
            "app": {"id": 123, "slug": "fixture"}, "pull_requests": [],
        }

    def save(self, data=None, *, per_page=30, listing=None, response=None):
        if data is None:
            data = self.fixtures[(51, 0)]
        if isinstance(data, dict):
            data = raw(data)
        self.assembly.write_bytes(data)
        assembly = json.loads(data)
        self.saved = assembly
        self.assembly_digest = digest(data)
        self.page_size = per_page
        rows = self.listed_rows(assembly) if listing is None else listing
        self.page_paths = []
        for i in range(0, max(1, len(rows)), per_page):
            path = self.dir/f"page-{i//per_page+1}.json"
            path.write_bytes(raw(rows[i:i+per_page]))
            self.page_paths.append(path)
        self.response.write_bytes(raw(self.final_response(assembly) if response is None else response))
        return assembly

    def compare(self, *extra, pages=None, per_page=None, complete=True, head=HEAD, check_id=CHECK_ID,
                assembly_digest=None, patch_digest=None):
        args = [
            "--assembly", self.assembly, "--expected-assembly-sha256",
            self.assembly_digest if assembly_digest is None else assembly_digest,
            "--head", head, "--expected-patch-sha256",
            self.saved["expected_patch_sha256"] if patch_digest is None else patch_digest,
            "--expect-id", check_id, "--response", self.response,
            "--per-page", self.page_size if per_page is None else per_page,
        ]
        if complete:
            args += ["--pages-complete"]
        for path in self.page_paths if pages is None else pages:
            args += ["--page", path]
        return run("coverwhy_check_annotation_receipt", *args, *extra)

    def matched(self, result, *, failure=False):
        self.assertEqual(result.returncode, int(failure), result.stderr)
        self.assertEqual(result.stderr, b"")
        value = json.loads(result.stdout)
        self.assertEqual(value, {
            "schema_version": 1, "kind": "coverwhy-check-annotation-receipt", "consistency": "match",
            "head_sha": HEAD, "check_run_id": CHECK_ID, "assembly_sha256": self.assembly_digest,
            "patch_sha256": self.saved["expected_patch_sha256"], "status": "completed",
            "conclusion": "failure" if failure else "success", "annotation_count": self.saved["annotation_count"],
            "planned_update_count": len(self.saved["update_bodies"]), "page_count": len(self.page_paths),
            "per_page": self.page_size, "pagination_completeness_declared": True,
            "individual_batches_verified": False, "report_provenance_verified": False,
            "authenticity_verified": False, "network_verified": False, "exit_code": int(failure),
        })
        self.assertNotIn(b"PRIVATE", result.stdout)
        self.assertNotIn(b"code%,file.py", result.stdout)
        return value

    def rejected(self, result):
        self.assertEqual((result.returncode, result.stdout), (2, b""), result.stderr)
        self.assertTrue(result.stderr)
        self.assertNotIn(b"Traceback", result.stderr)
        self.assertNotIn(b"PRIVATE", result.stderr)

    def test_actual_single_and_two_batch_assemblies_and_unordered_list_inventory(self):
        for count, per_page in ((1, 30), (51, 30), (100, 100), (100, 25)):
            with self.subTest(count=count, per_page=per_page):
                assembled = self.fixtures[(count, 0)]
                rows = list(reversed(self.listed_rows(json.loads(assembled))))
                self.save(assembled, per_page=per_page, listing=rows)
                result = self.compare()
                self.matched(result)
                self.assertEqual(result.stdout, self.compare().stdout)

    def test_zero_annotations_still_needs_explicit_empty_page(self):
        self.save(self.fixtures[(0, 0)])
        self.matched(self.compare())
        self.rejected(self.compare(pages=[]))
        self.page_paths[0].write_bytes(raw(self.listed_rows(json.loads(self.fixtures[(1, 0)]))))
        self.rejected(self.compare())

    def test_native_failed_body_matching_annotations_never_returns_success(self):
        self.save(self.fixtures[(1, 17)])
        self.matched(self.compare(), failure=True)
        response = self.final_response(self.saved)
        response["conclusion"] = "success"
        self.response.write_bytes(raw(response))
        self.rejected(self.compare())

    def test_trusted_exact_head_id_assembly_and_patch_digest_required(self):
        self.save()
        for kw in ({"head": "b"*40}, {"head": "abc"}, {"check_id": CHECK_ID+1},
                   {"assembly_digest": "0"*64}, {"patch_digest": "0"*64}):
            self.rejected(self.compare(**kw))
        self.assembly.write_bytes(self.assembly.read_bytes()+b" ")
        self.rejected(self.compare())
        self.save()
        response = self.final_response(self.saved)
        response["id"] = CHECK_ID+1
        self.response.write_bytes(raw(response))
        self.rejected(self.compare())

    def test_final_count_alone_insufficient_and_wrong_final_status_rejected(self):
        assembled = self.save()
        for value in (None, True, 50, 52):
            response = self.final_response(assembled)
            response["output"]["annotations_count"] = value
            self.response.write_bytes(raw(response))
            self.rejected(self.compare())
        response = self.final_response(assembled)
        del response["output"]["annotations_count"]
        self.response.write_bytes(raw(response))
        self.rejected(self.compare())
        response = self.final_response(assembled)
        response["status"] = "in_progress"
        response["conclusion"] = None
        self.response.write_bytes(raw(response))
        self.rejected(self.compare())
        response = self.final_response(assembled)
        response["output"]["summary"] += "PRIVATE"
        self.response.write_bytes(raw(response))
        self.rejected(self.compare())
        self.save()
        # Correct final count with wrong actual list still must fail.
        rows = self.listed_rows(self.saved)
        rows[0]["start_line"] = rows[0]["end_line"] = 101
        self.save(listing=rows)
        self.rejected(self.compare())

    def test_declared_complete_pagination_mandatory_exact_cardinality(self):
        self.save(per_page=30)
        self.rejected(self.compare(complete=False))
        self.rejected(self.compare(pages=self.page_paths[:1]))
        self.rejected(self.compare(pages=[self.page_paths[0], self.page_paths[0]]))
        self.rejected(self.compare(per_page=50))
        self.rejected(self.compare(per_page=0))
        self.rejected(self.compare(per_page=101))
        self.page_paths[-1].write_bytes(raw([]))
        self.rejected(self.compare())

    def test_exact_listed_annotation_fields_and_duplicate_missing_extra_inventory(self):
        assembly = self.save(self.fixtures[(1, 0)])
        for changes in ({"path": "PRIVATE_other.py"}, {"start_line": 2}, {"end_line": True},
                        {"annotation_level": "failure"}, {"message": "PRIVATE"},
                        {"start_column": 1}, {"end_column": 2}, {"title": "PRIVATE"},
                        {"raw_details": "PRIVATE"}):
            rows = self.listed_rows(assembly)
            rows[0].update(changes)
            self.save(self.fixtures[(1, 0)], listing=rows)
            self.rejected(self.compare())
        rows = self.listed_rows(assembly)
        for listing in ([], rows+rows):
            self.save(self.fixtures[(1, 0)], listing=listing)
            self.rejected(self.compare())
        assembly = self.save()
        rows = self.listed_rows(assembly)
        rows[1] = copy.deepcopy(rows[0])  # same count, duplicate silently omits another row
        self.save(listing=rows)
        self.rejected(self.compare())

    def test_assembly_structural_tampering_rejected_even_with_rehashed_digest(self):
        self.save()
        original = self.saved
        for mutate in (
            lambda q:q.update(annotation_count=50),
            lambda q:q.update(update_bodies=[]),
            lambda q:q["update_bodies"][0].update(conclusion="success"),
            lambda q:q["update_bodies"][0]["output"].update(title="PRIVATE"),
            lambda q:q["update_bodies"][0]["output"]["annotations"].append(
                copy.deepcopy(q["create_body"]["output"]["annotations"][0])),
            lambda q:q["update_bodies"][0]["output"]["annotations"].__setitem__(
                0, copy.deepcopy(q["create_body"]["output"]["annotations"][0])),
            lambda q:q.update(posted=True),
            lambda q:q["create_body"]["output"].update(summary="PRIVATE"),
        ):
            changed = copy.deepcopy(original)
            mutate(changed)
            self.save(changed, listing=self.listed_rows(original), response=self.final_response(original))
            self.rejected(self.compare())

    def test_malformed_wrapped_duplicate_json_and_extra_server_metadata_redacted(self):
        self.save()
        for value in ('{"annotations":[]}', '[{"path":"PRIVATE","path":"PRIVATE"}]', '[NaN]', '{"PRIVATE":'):
            self.page_paths[0].write_text(value, encoding="utf-8")
            self.rejected(self.compare())
        self.save()
        self.response.write_bytes(raw({"check_run": self.final_response(self.saved)}))
        self.rejected(self.compare())
        assembly = self.save(self.fixtures[(1, 0)])
        rows = self.listed_rows(assembly)
        rows[0].update(title="", raw_details="", future_server_field="PRIVATE")
        response = self.final_response(assembly)
        response["future_server_field"] = "PRIVATE"
        self.save(self.fixtures[(1, 0)], listing=rows, response=response)
        self.matched(self.compare())

    def test_explicit_linked_missing_page_and_duplicate_metadata_refused(self):
        self.save(self.fixtures[(1, 0)])
        self.rejected(self.compare(pages=[self.dir/"PRIVATE_MISSING"]))
        self.rejected(self.compare("--expect-id", CHECK_ID))
        self.rejected(self.compare("--expected-assembly-sha256", self.assembly_digest))
        linked = self.dir/"linked-page.json"
        try:
            linked.symlink_to(self.page_paths[0])
        except (OSError, NotImplementedError):
            return
        self.rejected(self.compare(pages=[linked]))
