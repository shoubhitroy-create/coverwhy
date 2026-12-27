"""Offline Actions artifact receipt controls using a documented synthetic fixture."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import coverwhy_actions_artifact as artifact

HERE = Path(__file__).parent
EXAMPLE = HERE / "examples/actions-artifact"
CANARY = "PRIVATE_ACTIONS_RECEIPT_763491"


def dump(value):
    return json.dumps(value).encode("utf-8")


def example(name):
    return json.loads((EXAMPLE / name).read_bytes())


class ArtifactReviewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.artifact = example("artifact.json")
        self.artifact["name"] = CANARY
        self.artifact["url"] = "https://example.invalid/" + CANARY
        self.artifact["archive_download_url"] = "https://example.invalid/" + CANARY + "/zip"
        self.expected = example("expectation.json")
        self.expected["artifact_name"] = CANARY
        self.run_doc = example("run.json")
        self.run_doc["actor"] = {"login": CANARY}
        self.run_doc["head_commit"] = {"message": CANARY}
        self.binary = self.root / "download.zip"
        self.binary.write_bytes((EXAMPLE / "example-download.zip").read_bytes())

    def listing(self, rows=None, count=None):
        data = rows if rows is not None else [self.artifact]
        return {"total_count": len(data) if count is None else count, "artifacts": data}

    def review(self, *, listing=None, expected=None, run=True, archive=None, confirm=True):
        return artifact.review(
            artifact.parse_listing(dump(self.listing() if listing is None else listing)),
            artifact.parse_expectation(dump(self.expected if expected is None else expected)),
            artifact.parse_run(dump(self.run_doc)) if run else None,
            archive=archive, confirm_digest=confirm)

    def assert_private(self, result):
        raw = json.dumps(result)
        for value in (CANARY, self.expected["head_sha"], self.expected["download_digest"]["sha256"],
                      str(self.root), str(self.expected["run_id"]), str(self.expected["artifact_id"])):
            self.assertNotIn(value, raw)
        self.assertTrue(result["advisory_only"])
        self.assertEqual(result["receipt_authenticity"], "unverified")
        self.assertEqual(result["artifact_provenance"], "unverified")
        self.assertEqual(result["whole_run_completeness"], "unverified")
        self.assertEqual(result["artifact_attempt_binding"], "not_established_by_native_receipt")
        self.assertEqual(result["live_availability"], "unverified")

    def cli(self, listing, expected, *extras, expected_rc=0, structured=True):
        ap, ep, rp = (self.root / n for n in ("artifacts.json", "expectation.json", "run.json"))
        ap.write_bytes(listing if isinstance(listing, bytes) else dump(listing))
        ep.write_bytes(expected if isinstance(expected, bytes) else dump(expected))
        rp.write_bytes(dump(self.run_doc))
        cmd = [sys.executable, "-B", "-m", "coverwhy_actions_artifact",
               str(ap), str(ep), "--run", str(rp), *map(str, extras)]
        if structured:
            cmd.append("--json")
        proc = subprocess.run(cmd, cwd=HERE, capture_output=True, check=False, timeout=20)
        self.assertEqual(proc.returncode, expected_rc, proc.stderr + proc.stdout[:500])
        self.assertNotIn(CANARY.encode(), proc.stdout + proc.stderr)
        self.assertNotIn(str(self.root).encode(), proc.stdout + proc.stderr)
        return proc

    def test_native_shape_and_exact_local_checksum(self):
        result, rc = self.review(archive=self.binary)
        self.assertEqual(rc, 0)
        self.assertEqual(result["status"], "inconclusive")  # artifact attempt unbound
        self.assertEqual(set(result["metadata_checks"].values()), {"matches"})
        self.assertEqual(result["artifact_selection"], "selected_by_id")
        self.assertEqual(result["downloaded_file_sha256"], "matches_independent_expected_sha256")
        self.assertEqual(result["native_digest_relation_to_independent_expected_sha256"],
                         "matches_independent_expected_sha256")
        self.assertEqual(result["downloaded_file_bytes_checked"], self.binary.stat().st_size)
        self.assert_private(result)
        cli = json.loads(self.cli(self.listing(), self.expected, "--archive", self.binary,
                                  "--confirm-independent-digest").stdout)
        self.assertEqual(result, cli)
        text = self.cli(self.artifact, self.expected, "--archive", self.binary,
                        "--confirm-independent-digest", structured=False).stdout.decode()
        self.assertIn("Run attempt is not linked", text)
        self.assertIn("matches independent expected sha256", text)

    def _native_checksum(self, path):
        # GNU sha256sum escapes output containing backslashes in a filename,
        # prefixing the entire line with a backslash (ordinary Windows paths).
        # Use the trusted fixed basename from its actual parent directory;
        # keep binary mode and require a real, unescaped SHA-256 token.
        result = subprocess.run(["sha256sum", "-b", "--", path.name], cwd=path.parent,
                                capture_output=True, text=True, check=True)
        digest = result.stdout.split()[0]
        self.assertRegex(digest, r"\A[0-9a-f]{64}\Z")
        return digest

    @unittest.skipUnless(shutil.which("sha256sum"), "native GNU checksum oracle unavailable")
    def test_native_checksum_oracle_and_altered_copy(self):
        expected = self.expected["download_digest"]["sha256"]
        self.assertEqual(self._native_checksum(self.binary), expected)
        altered = self.root / "altered.zip"
        raw = self.binary.read_bytes()
        altered.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
        native = self._native_checksum(altered)
        self.assertNotEqual(native, expected)
        self.assertEqual(native, hashlib.sha256(altered.read_bytes()).hexdigest())
        parent_names = ["parent with spaces"]
        if os.name != "nt":
            # POSIX permits a literal backslash in a directory component, so
            # exercise the same filename-escaping regression on Linux too.
            parent_names.append("parent\\backslash with spaces")
        for name in parent_names:
            with self.subTest(parent=name):
                parent = self.root / name
                parent.mkdir()
                copied = parent / "download with spaces.zip"
                copied.write_bytes(raw)
                self.assertEqual(self._native_checksum(copied), expected)
        out, code = self.review(archive=altered)
        self.assertEqual(code, 0)
        self.assertEqual(out["downloaded_file_sha256"], "differs_from_independent_expected_sha256")
        self.assertEqual(out["status"], "review_needed")
        self.assertEqual(out["native_digest_relation_to_independent_expected_sha256"],
                         "matches_independent_expected_sha256")
        self.assertEqual(altered.stat().st_size, self.binary.stat().st_size)
        self.assert_private(out)

    def test_run_attempt_not_established_even_if_undocumented_nested_attempt_present(self):
        self.artifact["workflow_run"]["run_attempt"] = self.expected["run_attempt"]
        out, _ = self.review(archive=self.binary)
        self.assertEqual(out["metadata_checks"]["saved_run_attempt"], "matches")
        self.assertEqual(out["artifact_attempt_binding"], "not_established_by_native_receipt")
        self.assertEqual(out["status"], "inconclusive")
        del self.run_doc["run_attempt"]
        out, _ = self.review(archive=self.binary)
        self.assertEqual(out["metadata_checks"]["saved_run_attempt"], "not_recorded")
        self.assertEqual(out["status"], "inconclusive")

    def test_no_attempt_requested_can_show_only_recorded_checks_match(self):
        del self.expected["run_attempt"]
        out, _ = self.review(archive=self.binary)
        self.assertEqual(out["status"], "recorded_checks_match")
        self.assertEqual(out["metadata_checks"]["saved_run_attempt"], "not_requested")
        self.assert_private(out)

    def test_wrong_single_id_and_missing_from_saved_page_distinctions(self):
        self.artifact["id"] += 1
        for listing, expected in (
            (self.artifact, "wrong_single_artifact_receipt"),
            (self.listing(), "not_observed_in_saved_list"),
            (self.listing(count=3), "not_observed_in_saved_page"),
        ):
            with patch.object(artifact, "read_selected_bytes", side_effect=AssertionError("unmatched file opened")):
                out, rc = self.review(listing=listing, archive=self.binary)
            self.assertEqual(rc, 0)
            self.assertEqual(out["artifact_selection"], expected)
            self.assertEqual(out["downloaded_file_sha256"], "selected_artifact_identity_unresolved")
            self.assert_private(out)

    def test_name_only_partial_and_duplicate_vs_explicit_id(self):
        other = dict(self.artifact, id=self.artifact["id"] + 10)
        named = dict(self.expected)
        del named["artifact_id"]
        for listing, state in (
            (self.listing(count=2), "name_uniqueness_unverified_partial_page"),
            (self.listing([self.artifact, other]), "ambiguous_artifact_name"),
            (self.listing([self.artifact, self.artifact]), "duplicate_artifact_ids"),
        ):
            with patch.object(artifact, "read_selected_bytes", side_effect=AssertionError("ambiguous file opened")):
                out, _ = self.review(listing=listing, expected=named, archive=self.binary)
            self.assertEqual(out["artifact_selection"], state)
        unambiguous, _ = self.review(listing=self.listing([self.artifact, other]), archive=self.binary)
        self.assertEqual(unambiguous["artifact_selection"], "selected_by_id")
        self.assertEqual(unambiguous["downloaded_file_sha256"], "matches_independent_expected_sha256")
        unique, _ = self.review(expected=named, archive=self.binary)
        self.assertEqual(unique["artifact_selection"], "selected_by_name_only")
        self.assertEqual(unique["status"], "inconclusive")

    def test_same_name_replacement_is_not_expected_id(self):
        replacement = dict(self.artifact, id=self.artifact["id"] + 1)
        out, _ = self.review(listing=self.listing([replacement]), archive=self.binary)
        self.assertEqual(out["artifact_selection"], "not_observed_in_saved_list")
        self.assertEqual(out["saved_same_name_other_id_records"], 1)
        self.assertEqual(out["downloaded_file_sha256"], "selected_artifact_identity_unresolved")

    def test_list_and_byte_budgets(self):
        with patch.object(artifact, "MAX_ROWS", 1), self.assertRaises(ValueError):
            artifact.parse_listing(dump(self.listing([self.artifact, self.artifact])))
        with patch.object(artifact, "MAX_RECEIPT", 32), self.assertRaises(ValueError):
            artifact.parse_listing(dump(self.artifact))
        with patch.object(artifact, "MAX_EXPECTATION", 32), self.assertRaises(ValueError):
            artifact.parse_expectation(dump(self.expected))

    def test_duplicate_unrelated_artifact_id_not_silent(self):
        other = dict(self.artifact, id=self.artifact["id"] + 1, name="other")
        with patch.object(artifact, "read_selected_bytes", side_effect=AssertionError("duplicate receipt opened archive")):
            out, _ = self.review(listing=self.listing([self.artifact, other, other]), archive=self.binary)
        self.assertEqual(out["artifact_selection"], "duplicate_artifact_ids")
        self.assertEqual(out["status"], "review_needed")

    def test_partial_page_exact_id_still_observed_but_inconclusive(self):
        out, _ = self.review(listing=self.listing(count=17), archive=self.binary)
        self.assertFalse(out["recorded_total_matches_page_count"])
        self.assertEqual(out["artifact_selection"], "selected_by_id")
        self.assertEqual(out["status"], "inconclusive")
        self.assertEqual(out["downloaded_file_sha256"], "matches_independent_expected_sha256")

    def test_wrong_expected_name_run_revision_repository_and_attempt(self):
        self.artifact["name"] = "other"
        self.artifact["workflow_run"]["id"] += 1
        self.artifact["workflow_run"]["head_sha"] = "a" * 40
        self.artifact["workflow_run"]["repository_id"] += 1
        self.run_doc["run_attempt"] += 1
        with patch.object(artifact, "read_selected_bytes", side_effect=AssertionError("wrong artifact opened")):
            out, _ = self.review(archive=self.binary)
        for key in ("artifact_name", "artifact_run_id", "artifact_head_sha",
                    "artifact_repository_id", "saved_run_attempt", "artifact_and_saved_run_id",
                    "artifact_and_saved_run_head_sha", "artifact_and_saved_run_repository_id"):
            self.assertEqual(out["metadata_checks"][key], "differs")
        self.assertEqual(out["status"], "review_needed")
        self.assertEqual(out["native_digest_relation_to_independent_expected_sha256"],
                         "selected_artifact_identity_unresolved")
        self.assert_private(out)

    def test_missing_link_not_inferred_from_matching_run_receipt(self):
        self.artifact["workflow_run"] = None
        with patch.object(artifact, "read_selected_bytes", side_effect=AssertionError("unbound archive opened")):
            out, _ = self.review(archive=self.binary)
        self.assertEqual(out["metadata_checks"]["artifact_run_id"], "not_recorded")
        self.assertEqual(out["metadata_checks"]["saved_run_id"], "matches")
        self.assertEqual(out["metadata_checks"]["artifact_and_saved_run_id"], "not_recorded")
        self.assertEqual(out["downloaded_file_sha256"], "selected_artifact_identity_unresolved")
        self.assertEqual(out["status"], "inconclusive")

    def test_wrong_run_receipt_blocks_archive_even_matching_link(self):
        self.run_doc["id"] += 1
        with patch.object(artifact, "read_selected_bytes", side_effect=AssertionError("wrong run opened archive")):
            out, _ = self.review(archive=self.binary)
        self.assertEqual(out["metadata_checks"]["artifact_run_id"], "matches")
        self.assertEqual(out["metadata_checks"]["saved_run_id"], "differs")
        self.assertEqual(out["metadata_checks"]["artifact_and_saved_run_id"], "differs")
        self.assertEqual(out["status"], "review_needed")

    def test_recorded_expired_does_not_assert_live_availability(self):
        self.artifact["expired"] = True
        out, _ = self.review(archive=self.binary)
        self.assertEqual(out["artifact_expiry"], "receipt_reports_expired")
        self.assertEqual(out["live_availability"], "unverified")
        self.assertEqual(out["status"], "review_needed")
        self.assertEqual(out["downloaded_file_sha256"], "matches_independent_expected_sha256")
        self.artifact["expired"] = False
        self.artifact["expires_at"] = "2000-01-01T00:00:00Z"
        out, _ = self.review(archive=self.binary)
        self.assertEqual(out["artifact_expiry"], "receipt_reports_not_expired")
        self.assertEqual(out["live_availability"], "unverified")
        del self.artifact["expired"]
        out, _ = self.review(archive=self.binary)
        self.assertEqual(out["artifact_expiry"], "not_recorded")

    def test_no_digest_comparison_without_independent_scope(self):
        missing = dict(self.expected)
        del missing["download_digest"]
        with patch.object(artifact, "read_selected_bytes", side_effect=AssertionError("unconfirmed file opened")):
            out, _ = self.review(expected=missing, archive="https://example.invalid/private", confirm=True)
            self.assertEqual(out["downloaded_file_sha256"], "independent_expected_digest_not_supplied")
            out, _ = self.review(archive="https://example.invalid/private", confirm=False)
            self.assertEqual(out["downloaded_file_sha256"], "independent_exact_byte_scope_confirmation_required")
            self.assertEqual(out["native_digest_relation_to_independent_expected_sha256"],
                             "not_compared_unestablished_byte_scope")
        self.artifact["digest"] = "sha256:" + "0" * 64
        self.expected["download_digest"]["receipt_same_scope"] = False
        out, _ = self.review(archive=self.binary)
        self.assertEqual(out["downloaded_file_sha256"], "matches_independent_expected_sha256")
        self.assertEqual(out["native_digest_relation_to_independent_expected_sha256"],
                         "not_compared_unestablished_byte_scope")

    def test_independent_digest_scope_reports_disagreement_even_local_match(self):
        self.artifact["digest"] = "sha256:" + "0" * 64
        out, _ = self.review(archive=self.binary)
        self.assertEqual(out["downloaded_file_sha256"], "matches_independent_expected_sha256")
        self.assertEqual(out["native_digest_relation_to_independent_expected_sha256"],
                         "differs_from_independent_expected_sha256")
        self.assertEqual(out["status"], "review_needed")

    def test_missing_or_unknown_native_digest(self):
        for original, state in ((None, "not_recorded"), ("sha512:" + "1"*128, "unsupported_digest")):
            self.artifact["digest"] = original
            out, _ = self.review(archive=self.binary)
            self.assertEqual(out["native_artifact_digest"], state)
            self.assertEqual(out["native_digest_relation_to_independent_expected_sha256"], "native_sha256_not_recorded")
            self.assertEqual(out["downloaded_file_sha256"], "matches_independent_expected_sha256")
            self.assertEqual(out["status"], "inconclusive")

    def test_missing_archive_run_and_independent_revision_distinct(self):
        del self.expected["head_sha"]
        out, _ = self.review(run=False)
        self.assertEqual(out["saved_run_receipt"], "not_supplied")
        self.assertEqual(out["metadata_checks"]["artifact_head_sha"], "not_requested")
        self.assertEqual(out["downloaded_file_sha256"], "downloaded_file_not_supplied")
        self.assertEqual(out["status"], "inconclusive")

    def test_receipt_size_is_not_assumed_archive_byte_length(self):
        self.artifact["size_in_bytes"] = 2**53 + 1
        out, _ = self.review(archive=self.binary)
        self.assertEqual(out["receipt_reported_size_bytes"], str(2**53 + 1))
        self.assertEqual(out["receipt_size_scope"], "not_compared_to_downloaded_bytes")
        self.assertEqual(out["downloaded_file_sha256"], "matches_independent_expected_sha256")

    def test_malformed_listing_native_fields_and_expectations(self):
        bad = [
            {"total_count": 0, "artifacts": [self.artifact]},
            {"total_count": True, "artifacts": []},
            {"total_count": 1, "artifacts": "not array"},
            {"total_count": 1, "artifacts": [dict(self.artifact, id=True)]},
            {"total_count": 1, "artifacts": [dict(self.artifact, id=-1)]},
            {"total_count": 1, "artifacts": [dict(self.artifact, expired="false")]},
            {"total_count": 1, "artifacts": [dict(self.artifact, workflow_run="wrong shape")]},
            {"total_count": 1, "artifacts": [dict(self.artifact, digest="sha256:abc")]},
            {"total_count": 1, "artifacts": [dict(self.artifact, size_in_bytes=1.0)]},
            {"total_count": 1, "artifacts": [dict(self.artifact, id=10**100)]},
            dict(self.artifact, undocumented=CANARY),
        ]
        for item in bad:
            with self.subTest(item=item), self.assertRaises(ValueError):
                artifact.parse_listing(dump(item))
        for item in (dict(self.expected, unknown=CANARY), dict(self.expected, run_id=0),
                     dict(self.expected, artifact_id=None, artifact_name=None),
                     dict(self.expected, head_sha="abc"),
                     dict(self.expected, download_digest={"sha256": "0"*64, "scope": "folder", "receipt_same_scope": True})):
            with self.assertRaises(ValueError):
                artifact.parse_expectation(dump(item))
        proc = self.cli(dump({"total_count": 0, "artifacts": [self.artifact]}), self.expected, expected_rc=2)
        self.assertFalse(proc.stdout)
        self.assertIn(b"Select valid", proc.stderr)

    def test_duplicate_keys_depth_float_nan_and_invalid_run_shape(self):
        for raw in (b'{"id":1,"id":2}', b'{"id":1,"nested":{"id":1,"id":2}}',
                    b'{"id":1,"unknown":NaN}', b'{"id":1,"unknown":1.5}',
                    b'{"id":1,"nested":' + b"["*40 + b"0" + b"]"*40 + b"}"):
            with self.assertRaises(ValueError):
                artifact.parse_listing(raw)
        with self.assertRaises(ValueError):
            artifact.parse_run(dump(self.artifact))
        with self.assertRaises(ValueError):
            artifact.parse_run(dump({"id": self.run_doc["id"]}))
        with self.assertRaises(ValueError):
            artifact.parse_run(dump({"id": self.run_doc["id"], "run_attempt": None}))
        with self.assertRaises(ValueError):
            artifact.parse_run(dump(dict(self.run_doc, run_attempt=True)))

    def test_linked_or_missing_download_and_size_bound(self):
        missing = self.root / "missing.zip"
        out, rc = self.review(archive=missing)
        self.assertEqual(rc, 2)
        self.assertEqual(out["downloaded_file_sha256"], "selected_downloaded_file_unavailable")
        if hasattr(os, "link"):
            linked = self.root / "hard.zip"
            try:
                os.link(self.binary, linked)
            except OSError:
                pass
            else:
                out, rc = self.review(archive=linked)
                self.assertEqual(rc, 2)
                self.assertEqual(out["downloaded_file_sha256"], "selected_downloaded_file_unavailable")
                linked.unlink()
        alias = self.root / "link.zip"
        try:
            alias.symlink_to(self.binary)
        except OSError:
            pass
        else:
            out, rc = self.review(archive=alias)
            self.assertEqual(rc, 2)
            self.assertEqual(out["downloaded_file_sha256"], "selected_downloaded_file_unavailable")
        with patch.object(artifact, "MAX_ARCHIVE", 5):
            out, rc = self.review(archive=self.binary)
        self.assertEqual(rc, 2)
        self.assertEqual(out["downloaded_file_sha256"], "selected_downloaded_file_unavailable")

    def test_url_and_control_argument_diagnostics_fixed(self):
        proc = self.cli(self.listing(), self.expected, "--archive",
                        "https://example.invalid/" + CANARY, "--confirm-independent-digest", expected_rc=2)
        self.assertEqual(json.loads(proc.stdout)["downloaded_file_sha256"],
                         "selected_downloaded_file_unavailable")
        proc = self.cli(self.listing(), self.expected, "--" + CANARY, expected_rc=2)
        self.assertFalse(proc.stdout)

    def test_native_fixture_binary_sha_matches_expected_not_computed_from_changed_candidate(self):
        # In the checked-in synthetic example the expectation is a fixed
        # independent reference to the original generated fixture, not made
        # from the file the test then mutates.
        expected = example("expectation.json")["download_digest"]["sha256"]
        self.assertEqual(hashlib.sha256((EXAMPLE / "example-download.zip").read_bytes()).hexdigest(), expected)
        before = self.binary.read_bytes()
        self.binary.write_bytes(before + b"tampered")
        out, _ = self.review(archive=self.binary)
        self.assertEqual(out["downloaded_file_sha256"], "differs_from_independent_expected_sha256")
        self.assertEqual((EXAMPLE / "example-download.zip").read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
