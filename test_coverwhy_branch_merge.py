"""Native complementary branch shards and refusal of nonidentical universes."""
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import unittest

from coverwhy_branch_diff import compare_changed_branches, evaluate_changed_branch_threshold
from coverwhy_branch_merge import BranchShard, merge_changed_branches

FIX = Path(__file__).parent / "examples/branch-line-adapters/shards"


def shard(data):
    return BranchShard(data, sha256(data).hexdigest(), "0a3342cb63d34d81ff69f3856da4f179ac8c36ee",
                       sha256(b"coverage.py 7.18.1 branch-enabled controlled experiment").hexdigest(),
                       "coverage.py 7.18.1")


class MergeTests(unittest.TestCase):
    def setUp(self):
        self.patch = (FIX / "patch.diff").read_text()

    def sources(self, fmt):
        suffix = ".json" if fmt == "coverage-py" else ".lcov"
        a, b, combined = [(FIX / (name + suffix)).read_bytes() for name in ("shard-a", "shard-b", "combined")]
        return shard(a), shard(b), combined

    def merge(self, pair, fmt):
        return merge_changed_branches(pair, fmt, self.patch, source_root=FIX)

    def test_native_branch_merge_matches_native_combine(self):
        for fmt in ("coverage-py", "lcov"):
            with self.subTest(fmt=fmt):
                a, b, combined = self.sources(fmt)
                for source in (a, b):
                    single = compare_changed_branches(source.data, fmt, self.patch, source_root=FIX)
                    self.assertEqual(single["coverage_percent"], "50.00")
                native = compare_changed_branches(combined, fmt, self.patch, source_root=FIX)
                merged = self.merge([a, b], fmt)
                self.assertEqual(merged["coverage_percent"], "100.00")
                self.assertEqual(merged["counts"], native["counts"])
                self.assertEqual(merged["files"], native["files"])
                self.assertEqual(evaluate_changed_branch_threshold(merged, "100"), "passed")
                self.assertEqual(merged, self.merge([b, a], fmt))
                self.assertTrue(merged["merge_attestation"]["caller_attested"])
                self.assertFalse(merged["merge_attestation"]["independently_verified"])

    def test_attestation_checksum_mismatch_and_duplicate_report_rejected(self):
        a, b, _ = self.sources("coverage-py")
        for bad in (replace(b, report_sha256="0"*64), replace(b, source_revision="0"*40),
                    replace(b, configuration_sha256="0"*64), replace(b, producer="another producer"), a):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.merge([a, bad], "coverage-py")
        with self.assertRaises(ValueError):
            self.merge([a], "coverage-py")

    def test_aggregate_only_formats_rejected(self):
        a, b, _ = self.sources("coverage-py")
        for fmt in ("cobertura", "jacoco", "clover", "go"):
            with self.subTest(fmt=fmt), self.assertRaisesRegex(ValueError, "exact LCOV BRDA"):
                self.merge([a, b], fmt)

    def test_same_count_different_arc_identity_rejected(self):
        a, b, _ = self.sources("coverage-py")
        raw = json.loads(b.data)
        raw["files"]["app.py"]["missing_branches"] = [[3, -1]]
        with self.assertRaisesRegex(ValueError, "identity universe differs"):
            self.merge([a, shard(json.dumps(raw).encode())], "coverage-py")
        a, b, _ = self.sources("lcov")
        with self.assertRaisesRegex(ValueError, "identity universe differs"):
            self.merge([a, shard(b.data.replace(b"jump to line 4", b"another branch"))], "lcov")

    def test_line_scope_and_path_mismatch_rejected(self):
        a, b, _ = self.sources("lcov")
        for data in (b.data.replace(b"SF:app.py", b"SF:src/app.py"),
                     b.data.replace(b"DA:4,0\n", b"").replace(b"LF:6", b"LF:5")):
            with self.assertRaisesRegex(ValueError, "scope|universe"):
                self.merge([a, shard(data)], "lcov")

    def test_incomplete_or_duplicate_branch_evidence_rejected(self):
        a, b, _ = self.sources("lcov")
        for data in (b.data.replace(b"BRH:1\n", b""),
                     b.data.replace(b"BRF:2", b"BRF:3"),
                     b.data.replace(b"BRF:2", b"BRDA:3,0,jump to line 6,1\nBRF:3"),
                     b.data+b.data):
            with self.assertRaises(ValueError):
                self.merge([a, shard(data)], "lcov")
        a, b, _ = self.sources("coverage-py")
        for key in ("executed_branches", "missing_branches"):
            raw = json.loads(b.data)
            del raw["files"]["app.py"][key]
            with self.assertRaisesRegex(ValueError, "complete nonambiguous"):
                self.merge([a, shard(json.dumps(raw).encode())], "coverage-py")

    def test_reported_source_version_or_checksum_mismatch_rejected(self):
        a, b, _ = self.sources("lcov")
        for data in (b.data.replace(b"DA:4,0", b"DA:4,0,AAAAAAAAAAAAAAAAAAAAAA"),
                     b.data.replace(b"SF:app.py", b"SF:app.py\nVER:another-version")):
            with self.assertRaisesRegex(ValueError, "scope or producer metadata differs"):
                self.merge([a, shard(data)], "lcov")
        a, b, _ = self.sources("coverage-py")
        raw = json.loads(b.data)
        raw["meta"]["version"] = "7.18.0"
        with self.assertRaisesRegex(ValueError, "scope or producer metadata differs"):
            self.merge([a, shard(json.dumps(raw).encode())], "coverage-py")

    def test_no_source_cannot_pass_threshold(self):
        a, b, _ = self.sources("lcov")
        report = merge_changed_branches([a, b], "lcov", self.patch)
        self.assertEqual(report["status"], "inconclusive")
        self.assertIsNone(report["coverage_percent"])
        self.assertEqual(evaluate_changed_branch_threshold(report, "0"), "inconclusive")
