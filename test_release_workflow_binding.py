"""Nonpublishing release workflow context and actual inline guard controls."""
from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

import release_upload_verify as upload
import release_workflow_binding as binding
from release_preflight import REPOSITORY, PreflightError

ROOT = Path(__file__).parent
WORKFLOW = ROOT / ".github/workflows/publish-pypi.yml"
COMMIT = "1" * 40
TREE = "2" * 40
MANIFEST = "3" * 64
VERSION = "0.8.0rc1"
BRANCH = "refs/heads/reviewed-candidate"
TAG = f"refs/tags/v{VERSION}"
WHEEL, SDIST = upload.artifact_names(VERSION)


def source_env(ref=BRANCH, target="testpypi"):
    return {
        "GITHUB_JOB": "build", "GITHUB_REPOSITORY": REPOSITORY,
        "GITHUB_SHA": COMMIT, "GITHUB_REF": ref,
        "GITHUB_WORKFLOW_REF": f"{REPOSITORY}/{binding.WORKFLOW_PATH}@{ref}",
        "GITHUB_WORKFLOW_SHA": COMMIT, "GITHUB_RUN_ID": "123456789",
        "GITHUB_RUN_ATTEMPT": "2", "GITHUB_EVENT_NAME": "workflow_dispatch",
        "COVERWHY_DISPATCH_TARGET": target,
        "COVERWHY_REVIEWED_COMMIT": COMMIT, "COVERWHY_REVIEWED_TREE": TREE,
        "COVERWHY_REVIEWED_VERSION": VERSION, "COVERWHY_UPLOADED_ARTIFACT_ID": "123456",
    }


def fake_checkout(root, commit, tree, version, ref, target):
    upload._ref_identity(commit, tree, version, ref, target)
    if (commit, tree, version) != (COMMIT, TREE, VERSION):
        raise PreflightError("checkout differs")
    return {"candidate_commit": commit, "candidate_tree": tree, "version": version,
            "ref": ref, "target": target, "tracked_blobs_verified": 2034,
            "manifest_sha256": MANIFEST}


def valid_identity(env):
    with patch.object(binding, "verified_checkout", side_effect=fake_checkout), patch.object(
            binding, "_git", return_value=TREE):
        return binding.build_identity(ROOT, env)


def receipt_for(identity, dist):
    return {**{key: identity[key] for key in binding.CHECKOUT_FIELDS},
            "schema": upload.RECEIPT_SCHEMA, "release_authorized": False,
            "offline_installed_smoke": True, "verified_sdist_sources": 535,
            "artifacts": upload.fingerprints(upload.read_dist(dist, VERSION))}


def write_dist(directory):
    directory.mkdir()
    (directory / WHEEL).write_bytes(b"controlled wheel bytes")
    (directory / SDIST).write_bytes(b"controlled sdist bytes")


def inline_guard():
    # The test executes the exact inline stdlib code from the reviewed
    # workflow, not a second implementation. Both OIDC jobs use one alias.
    text = WORKFLOW.read_text(encoding="utf-8")
    marker = "          python3 -I -S - <<'PY'\n"
    if text.count(marker) != 1:
        raise AssertionError("expected single reviewed inline guard")
    content = text.split(marker, 1)[1].split("\n          PY\n", 1)[0]
    return textwrap.dedent(content)


def selector_guard():
    text = WORKFLOW.read_text(encoding="utf-8")
    body = text.split("      - &require_artifact_selector\n", 1)[1]
    body = body.split("        run: |\n", 1)[1].split("      - uses:", 1)[0]
    return textwrap.dedent(body)


class BuildBindingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.top = Path(temp.name)
        self.dist = self.top / "dist"
        write_dist(self.dist)
        self.env = source_env()

    def test_exact_dispatch_expected_identity_and_receipt(self):
        identity = valid_identity(self.env)
        self.assertEqual(identity["identity_source"], "dispatch_expected_identity")
        self.assertEqual(identity["candidate_tree"], TREE)
        self.assertFalse(identity["human_review_verified"])
        receipt = receipt_for(identity, self.dist)
        with patch.object(binding, "verified_checkout", side_effect=fake_checkout), patch.object(
                binding, "verify_upload", return_value=receipt) as verify:
            actual = binding.verify_build(ROOT, self.dist, identity, self.env)
            verify.assert_called_once_with(ROOT, self.dist, COMMIT, TREE, VERSION, BRANCH, "testpypi")
            handoff = binding.bind_handoff(ROOT, self.dist, identity, actual, self.env)
        self.assertEqual(handoff["artifact_id"], "123456")
        self.assertEqual(handoff["identity"]["artifact_name"], "python-package-distributions-123456789-2")
        self.assertFalse(handoff["release_authorized"])
        self.assertFalse(handoff["human_review_verified"])

    def test_dispatch_missing_wrong_review_fields_block_before_verification(self):
        for field, value in (
                ("COVERWHY_REVIEWED_COMMIT", ""),
                ("COVERWHY_REVIEWED_COMMIT", "4" * 40),
                ("COVERWHY_REVIEWED_TREE", ""),
                ("COVERWHY_REVIEWED_TREE", "4" * 40),
                ("COVERWHY_REVIEWED_VERSION", ""),
                ("COVERWHY_REVIEWED_VERSION", "0.8.0"),
                ("COVERWHY_DISPATCH_TARGET", ""),
                ("COVERWHY_DISPATCH_TARGET", "other"),
                ("GITHUB_RUN_ATTEMPT", "0"),
                ("GITHUB_RUN_ID", ""),
                ("GITHUB_REPOSITORY", "wrong/repo"),
                ("GITHUB_JOB", "publish-pypi"),
                ("GITHUB_WORKFLOW_REF", "wrong/path"),
                ("GITHUB_WORKFLOW_SHA", "4" * 40)):
            with self.subTest(field=field, value=value), self.assertRaises(PreflightError):
                valid_identity(dict(self.env, **{field: value}))

    def test_production_branch_ref_never_accepted_in_dispatch(self):
        with self.assertRaises(PreflightError):
            valid_identity(source_env(BRANCH, "pypi"))

    def test_release_event_tag_binding_never_human_review(self):
        event = self.top / "event.json"
        event.write_text(json.dumps({"action": "published", "release": {
            "tag_name": "v" + VERSION, "draft": False, "prerelease": False}}))
        env = source_env(TAG, "pypi")
        env.update(GITHUB_EVENT_NAME="release", GITHUB_EVENT_PATH=str(event))
        for key in ("COVERWHY_REVIEWED_COMMIT", "COVERWHY_REVIEWED_TREE", "COVERWHY_REVIEWED_VERSION",
                    "COVERWHY_DISPATCH_TARGET"):
            env.pop(key)
        identity = valid_identity(env)
        self.assertEqual(identity["identity_source"], "release_event_tag_identity")
        self.assertEqual(identity["version"], VERSION)
        self.assertTrue(identity["release_publish_eligible"])
        self.assertFalse(identity["human_review_verified"])
        event.write_text(json.dumps({"action": "published", "release": {
            "tag_name": "v" + VERSION, "draft": False, "prerelease": True}}))
        self.assertFalse(valid_identity(env)["release_publish_eligible"])
        for payload in (
            {"action": "published", "release": {"tag_name": "wrong", "draft": False, "prerelease": False}},
            {"action": "published", "release": {"tag_name": "v" + VERSION, "draft": True, "prerelease": False}},
            {"action": "created", "release": {"tag_name": "v" + VERSION, "draft": False, "prerelease": False}},
        ):
            event.write_text(json.dumps(payload))
            with self.assertRaises(PreflightError):
                valid_identity(env)

    def test_modified_prebuild_identity_and_attempt_do_not_call_verifier(self):
        identity = valid_identity(self.env)
        for changed_env, old in (
            (dict(self.env, GITHUB_RUN_ATTEMPT="3"), identity),
            (self.env, dict(identity, candidate_tree="4" * 40)),
        ):
            with patch.object(binding, "verified_checkout", side_effect=fake_checkout), patch.object(
                    binding, "verify_upload", side_effect=AssertionError("called verifier unexpectedly")):
                with self.assertRaises(PreflightError):
                    binding.verify_build(ROOT, self.dist, old, changed_env)

    def test_handoff_requires_full_verified_identity_and_exact_artifact_id(self):
        identity = valid_identity(self.env)
        receipt = receipt_for(identity, self.dist)
        with patch.object(binding, "verified_checkout", side_effect=fake_checkout):
            for old in (
                    {}, dict(receipt, candidate_tree="4" * 40),
                    dict(receipt, release_authorized=True),
                    dict(receipt, offline_installed_smoke=False),
                    dict(receipt, ref=TAG), dict(receipt, version="0.8.0")):
                with self.assertRaises(PreflightError):
                    binding.bind_handoff(ROOT, self.dist, identity, old, self.env)
            for artifact_id in ("", "123,456", "0", "123abc", str(2**53)):
                with self.assertRaises(PreflightError):
                    binding.bind_handoff(ROOT, self.dist, identity, receipt,
                                         dict(self.env, COVERWHY_UPLOADED_ARTIFACT_ID=artifact_id))
            (self.dist / WHEEL).write_bytes(b"changed")
            with self.assertRaises(PreflightError):
                binding.bind_handoff(ROOT, self.dist, identity, receipt, self.env)

    def test_workflow_keeps_existing_triggers_and_uses_one_inline_guard(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("  release:\n    types: [published]\n  workflow_dispatch:", text)
        self.assertIn("    if: github.event_name == 'workflow_dispatch' && inputs.repository == 'testpypi'", text)
        self.assertIn("(github.event_name == 'release' && !github.event.release.draft && !github.event.release.prerelease)", text)
        self.assertIn("(github.event_name == 'workflow_dispatch' && inputs.repository == 'pypi')", text)
        test_job, prod_job = text.split("  publish-testpypi:", 1)[1].split("  publish-pypi:", 1)
        for job in (test_job, prod_job):
            self.assertIn("id-token: write", job)
            self.assertNotIn("actions/checkout@", job)
            self.assertNotIn("pip install", job)
            self.assertIn("artifact-ids: ${{ needs.build.outputs.artifact_id }}", job)
            self.assertIn("digest-mismatch: error", job)
            self.assertIn("pypa/gh-action-pypi-publish@7245906fb61fa33a13554f9d5fb856fe61758086", job)
        self.assertIn("name: testpypi\n      url: https://test.pypi.org/p/coverwhy", test_job)
        self.assertIn("name: pypi\n      url: https://pypi.org/p/coverwhy", prod_job)
        self.assertIn("- &verify_downloaded_distributions", test_job)
        self.assertIn("- *verify_downloaded_distributions", prod_job)
        self.assertLess(test_job.index("actions/download-artifact@"), test_job.index("- &verify_downloaded_distributions"))
        self.assertLess(prod_job.index("- *verify_downloaded_distributions"), prod_job.index("pypa/gh-action-pypi-publish@"))
        self.assertIn('python -B release_workflow_binding.py verify --dist dist', text)
        self.assertLess(text.index("release_workflow_binding.py verify --dist dist"),
                        text.index("uses: actions/upload-artifact@"))
        self.assertEqual(text.count("id-token: write"), 2)
        self.assertEqual(text.count("permissions:\n      contents: read"), 1)


@unittest.skipUnless(sys.platform.startswith("linux"), "inline guard runs only in existing Ubuntu publication jobs")
class InlineGuardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.top = Path(temp.name)
        self.dist = self.top / "dist"
        write_dist(self.dist)
        build_env = source_env()
        self.identity = valid_identity(build_env)
        self.receipt = receipt_for(self.identity, self.dist)
        with patch.object(binding, "verified_checkout", side_effect=fake_checkout):
            self.handoff = binding.bind_handoff(ROOT, self.dist, self.identity, self.receipt, build_env)
        self.env = dict(build_env, GITHUB_JOB="publish-testpypi", COVERWHY_RELEASE_TARGET="testpypi",
                        VERIFIED_ARTIFACT_ID=self.handoff["artifact_id"])

    def invoke(self, handoff=None, env=None, raw=None, *, ok=True):
        chosen = dict(self.env if env is None else env)
        chosen["VERIFIED_HANDOFF"] = raw if raw is not None else json.dumps(
            self.handoff if handoff is None else handoff, separators=(",", ":"))
        result = subprocess.run([sys.executable, "-I", "-S", "-"], input=inline_guard(),
                                cwd=self.top, env=chosen, capture_output=True, text=True,
                                check=False, timeout=10)
        if ok:
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("human approval remains separate", result.stdout)
        else:
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(result.stdout)
            self.assertIn("publication blocked", result.stderr)
        return result

    def test_actual_inline_guard_exact_files_success(self):
        self.invoke()

    def test_missing_duplicate_and_malformed_receipts(self):
        for raw in ("", "{}", "[]", "{", '{"schema":"a","schema":"b"}', " "*16385):
            self.invoke(raw=raw, ok=False)
        for key in ("artifact_id", "verification", "identity", "release_authorized"):
            handoff = dict(self.handoff)
            del handoff[key]
            self.invoke(handoff, ok=False)

    def test_wrong_run_attempt_ref_tree_version_and_targets(self):
        for key, value in (
            ("GITHUB_RUN_ID", "222"), ("GITHUB_RUN_ATTEMPT", "3"),
            ("GITHUB_REF", TAG), ("GITHUB_SHA", "4" * 40),
            ("GITHUB_WORKFLOW_SHA", "4" * 40), ("GITHUB_WORKFLOW_REF", "wrong"),
            ("COVERWHY_REVIEWED_TREE", "4" * 40),
            ("COVERWHY_REVIEWED_VERSION", "0.8.0"),
            ("COVERWHY_REVIEWED_COMMIT", "4" * 40),
            ("COVERWHY_DISPATCH_TARGET", "pypi"),
            ("COVERWHY_RELEASE_TARGET", "pypi"),
            ("GITHUB_JOB", "publish-pypi"),
            ("VERIFIED_ARTIFACT_ID", "987654"),
            ("VERIFIED_ARTIFACT_ID", str(2**53)),
            ("GITHUB_REPOSITORY", "wrong/repo")):
            with self.subTest(key=key, value=value):
                self.invoke(env=dict(self.env, **{key: value}), ok=False)

    def test_forged_receipt_fields_and_approval_not_accepted(self):
        for group, key, value in (
            ("identity", "candidate_tree", "4" * 40), ("verification", "candidate_tree", "4" * 40),
            ("identity", "version", "0.8.0"), ("identity", "human_review_verified", True),
            ("verification", "offline_installed_smoke", False),
            ("verification", "release_authorized", True),
            ("identity", "run_attempt", "3"), ("identity", "artifact_name", "wrong"),
            ("verification", "tracked_blobs_verified", True),
        ):
            item = copy.deepcopy(self.handoff)
            item[group][key] = value
            self.invoke(item, ok=False)
        for key in ("human_review_verified", "release_authorized"):
            self.invoke(dict(self.handoff, **{key: True}), ok=False)

    def test_substitution_extra_missing_and_symlinked_files(self):
        original = (self.dist / WHEEL).read_bytes()
        (self.dist / WHEEL).write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
        self.invoke(ok=False)
        (self.dist / WHEEL).write_bytes(original)
        extra = self.dist / "extra.whl"
        extra.write_bytes(b"extra")
        self.invoke(ok=False)
        extra.unlink()
        (self.dist / WHEEL).unlink()
        self.invoke(ok=False)
        outside = self.top / "outside.whl"
        outside.write_bytes(original)
        (self.dist / WHEEL).symlink_to(outside)
        self.invoke(ok=False)
        (self.dist / WHEEL).unlink()
        os.link(outside, self.dist / WHEEL)
        self.invoke(ok=False)
        (self.dist / WHEEL).unlink()
        (self.dist / WHEEL).write_bytes(original)
        self.invoke()

    def test_artifact_manifest_missing_wrong_hash_and_size_types(self):
        for replacement in (
            {}, {"unexpected.file": {"sha256": "0"*64, "size": 1}},
            {WHEEL: {"sha256": "0"*64, "size": 1}, SDIST: self.receipt["artifacts"][SDIST]},
        ):
            item = copy.deepcopy(self.handoff)
            item["verification"]["artifacts"] = replacement
            self.invoke(item, ok=False)
        for name, value in (("size", True), ("size", -1), ("sha256", "wrong"),
                            ("size", 32 * 1024 * 1024 + 1)):
            item = copy.deepcopy(self.handoff)
            item["verification"]["artifacts"][WHEEL][name] = value
            self.invoke(item, ok=False)

    def test_production_release_event_exact_tag_only_simulation(self):
        event_file = self.top / "event.json"
        event_file.write_text(json.dumps({"action": "published", "release": {
            "tag_name": "v" + VERSION, "draft": False, "prerelease": False}}))
        env = source_env(TAG, "pypi")
        env.update(GITHUB_EVENT_NAME="release", GITHUB_EVENT_PATH=str(event_file))
        identity = valid_identity(env)
        receipt = receipt_for(identity, self.dist)
        with patch.object(binding, "verified_checkout", side_effect=fake_checkout), patch.object(
                binding, "_git", return_value=TREE):
            handoff = binding.bind_handoff(ROOT, self.dist, identity, receipt, env)
        env.update(GITHUB_JOB="publish-pypi", COVERWHY_RELEASE_TARGET="pypi",
                   VERIFIED_ARTIFACT_ID=handoff["artifact_id"])
        self.invoke(handoff, env)
        event_file.write_text(json.dumps({"action": "published", "release": {
            "tag_name": "v" + VERSION, "draft": False, "prerelease": True}}))
        self.invoke(handoff, env, ok=False)

    def test_wrong_production_manual_branch_ref_refused(self):
        item = copy.deepcopy(self.handoff)
        for group in ("identity", "verification"):
            item[group]["target"] = "pypi"
        self.invoke(item, dict(self.env, COVERWHY_RELEASE_TARGET="pypi",
                               COVERWHY_DISPATCH_TARGET="pypi", GITHUB_JOB="publish-pypi"), ok=False)

    def test_consistently_altered_identity_and_receipt_still_require_manual_review_values(self):
        for field, value in (("candidate_tree", "4" * 40), ("version", "0.8.0"),
                             ("candidate_commit", "4" * 40)):
            item = copy.deepcopy(self.handoff)
            for group in ("identity", "verification"):
                item[group][field] = value
            self.invoke(item, ok=False)

    @unittest.skipUnless(shutil.which("bash"), "Bash selector guard")
    def test_pre_download_selector_guard_rejects_missing_invalid_or_unsafe_js_id(self):
        for artifact_id, handoff, okay in (
                ("1", "{}", True), (str(2**53 - 1), "{}", True),
                ("", "{}", False), ("1", "", False), ("123,456", "{}", False),
                (str(2**53), "{}", False), ("99999999999999999999", "{}", False),
                ("0001", "{}", False), ("1; echo bad", "{}", False)):
            result = subprocess.run(["bash", "-c", selector_guard()], cwd=self.top,
                                    env={"VERIFIED_ARTIFACT_ID": artifact_id, "VERIFIED_HANDOFF": handoff},
                                    capture_output=True, text=True, check=False, timeout=5)
            self.assertEqual(result.returncode == 0, okay, (artifact_id, result.stderr))


if __name__ == "__main__":
    unittest.main()
