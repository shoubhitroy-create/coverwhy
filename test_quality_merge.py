"""Genuine Ruff/Pyflakes report unions and conservative scope controls."""
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import unittest

from coverwhy_quality import QualityError
from coverwhy_quality_merge import QualityShard, merge_changed_quality

FIX = Path(__file__).parent / "examples/quality-union"
ROOT = "/tmp/cw-quality-union-native"
ALL = ("app.py", "clean.py")


def fixture(name="both.json", fmt="ruff", scope=ALL):
    raw = (FIX/name).read_bytes()
    tool = "3.2.0" if fmt == "pyflakes" else "0.17.8"
    return QualityShard(raw, sha256(raw).hexdigest(), fmt, tool,
                        sha256((tool + ("default" if fmt == "pyflakes" else "isolated F rules")).encode()).hexdigest(),
                        "0"*40, scope, True, ROOT if fmt != "pyflakes" else None)


def mutate(shard, object_):
    raw = json.dumps(object_).encode()
    return replace(shard, data=raw, report_sha256=sha256(raw).hexdigest())


class QualityMergeTests(unittest.TestCase):
    def compare(self, shards, **kw):
        return merge_changed_quality(shards, (FIX/"patch.diff").read_bytes(), source_root=FIX, **kw)

    def test_native_shards_union_and_duplicate_findings(self):
        a = fixture("app-only.json", scope=("app.py",))
        b = fixture("clean-only.json", scope=("clean.py",))
        full = fixture()
        result = self.compare([a,b,full], max_changed_findings=2, min_clean_changed_percent="60")
        self.assertEqual(result["status"], "complete_attested")
        self.assertEqual(result["counts"]["changed"], 2)
        self.assertEqual(result["observed_input_findings"], 4)
        self.assertEqual(result["duplicate_observations"], 2)
        self.assertEqual(result["attested_clean_changed_line_fraction"], [3,5])
        self.assertEqual(result["changed_quality_gate"]["status"], "pass")
        self.assertEqual(len(result["checkers"]), 1)
        self.assertEqual(len(result["rows"][0]["report_refs"]), 2)
        self.assertEqual(self.compare([a,b], min_clean_changed_percent="60.0000001")["changed_quality_gate"]["status"], "fail")
        self.assertNotIn("missing_name", json.dumps(result))
        self.assertNotIn(ROOT, json.dumps(result))

    def test_native_distinct_checkers_separate_findings_same_affected_lines(self):
        result = self.compare([fixture(), fixture("both.pyflakes","pyflakes")], max_changed_findings=4)
        self.assertEqual(result["status"], "complete_attested")
        self.assertEqual(result["counts"]["changed"], 4)
        self.assertEqual(result["attested_clean_changed_line_fraction"], [3,5])
        self.assertEqual(len(result["checkers"]), 2)
        self.assertEqual(result["duplicate_observations"], 0)
        self.assertEqual(result["changed_quality_gate"]["status"], "pass")

    def test_same_producer_different_formats_withhold_gate(self):
        result = self.compare([fixture(), fixture("both.sarif","sarif")], max_changed_findings=100)
        self.assertEqual(result["status"], "inconclusive")
        self.assertIn("incompatible_checker_report_semantics", result["incomplete_reasons"])
        self.assertIsNone(result["attested_clean_changed_line_fraction"])
        self.assertEqual(result["changed_quality_gate"]["status"], "fail")

    def test_scope_missing_for_one_checker_not_hidden_by_another(self):
        a = fixture()
        b = fixture("both.pyflakes","pyflakes",("app.py",))
        result = self.compare([a,b], max_changed_findings=100)
        self.assertEqual(result["status"], "inconclusive")
        self.assertEqual(result["changed_files_without_scope_evidence"], 1)
        self.assertIsNone(result["attested_clean_changed_line_fraction"])

    def test_receipt_scope_and_hash_controls(self):
        a = fixture()
        for b in (replace(a, analyzed_files=None), replace(a, scope_complete=False),
                  replace(a, analyzed_files=("clean.py",)), replace(a, source_revision="1"*40),
                  replace(a, configuration_sha256="2"*64)):
            with self.subTest(b=b):
                result = self.compare([a,b], max_changed_findings=100)
                self.assertEqual(result["status"], "inconclusive")
                self.assertEqual(result["changed_quality_gate"]["status"], "fail")
        with self.assertRaises(QualityError):
            self.compare([a, replace(a, report_sha256="2"*64)])

    def test_message_conflicts_and_aliases_withheld(self):
        a = fixture()
        raw = json.loads(a.data)
        raw[0]["message"] += " DIFFERENT"
        result = self.compare([a, mutate(a,raw)])
        self.assertIn("conflicting_finding_identity_details", result["incomplete_reasons"])
        self.assertEqual(result["distinct_observed_findings"], 3)
        self.assertIsNone(result["attested_clean_changed_lines"])
        raw = json.loads(a.data)
        for finding in raw:
            finding["filename"] = "app.py"
        result = self.compare([a, mutate(a,raw)])
        self.assertIn("conflicting_report_path_aliases", result["incomplete_reasons"])
        self.assertEqual(result["counts"]["unresolved"], 2)

    def test_output_never_echos_messages_or_paths_unless_opted_in(self):
        result = self.compare([fixture(),fixture()], show_identifiers=True)
        self.assertIn("path_text", result["rows"][0])
        self.assertNotIn("missing_name", json.dumps(result))
        self.assertEqual(result["duplicate_observations"], 2)
