"""Confirmed two-ZIP comparison: real saved producer parity and stale/safe controls."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from coverwhy_doctor import _comparison
from coverwhy_report_archive.__main__ import render_pair
from coverwhy_report_archive import ReportArchiveError, inspect_archive
from coverwhy_report_archive.pair import (
    ArchivePlanError, CONFIRMATION_REQUIRED, PLAN_CHANGED, PAIR_LIMIT_ERROR,
    compare_archives, plan_archives, _comparison as _trusted_comparison,
)
from test_coverwhy_report_archive import make_zip, GO, JUNIT, CANARY, FIXTURES, ROOT


class ArchivePairTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="report-zip-pair-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.base = self.root / f"{CANARY}-base.zip"
        self.head = self.root / f"{CANARY}-head.zip"

    def save(self, before, after, *, method=zipfile.ZIP_DEFLATED):
        self.base.write_bytes(make_zip(before, method=method))
        self.head.write_bytes(make_zip(after, method=method))

    def plan(self, *, scope=True, local=True):
        return plan_archives(str(self.base), str(self.head), scope_confirmed=scope, local_view=local)

    def compare(self, token, *, scope=True):
        return compare_archives(str(self.base), str(self.head), token, scope_confirmed=scope)

    def cli(self, *args):
        env = dict(os.environ, PYTHONIOENCODING="cp1252:strict", PYTHONDONTWRITEBYTECODE="1")
        return subprocess.run([sys.executable, "-B", "-m", "coverwhy_report_archive", *args],
                              cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)

    def test_actual_native_producer_pairs_direct_engine_parity_and_reordered_slots(self):
        # Checked-in native producer fixtures: same captured Go report on both
        # sides (no fresh Go toolchain needed); real coverage.py examples;
        # native LCOV 2.0 vs 2.3.1 captured from same GCC data; actual pytest-cov
        # before/after Cobertura and pytest before/after JUnit. No producer
        # processes or untrusted code are executed by the diagnostic.
        reports = [
            ("go", FIXTURES / "cobertura/producers/gocover-input.out", FIXTURES / "cobertura/producers/gocover-input.out"),
            ("coverage-py", ROOT / "examples/python-base.json", ROOT / "examples/python-head.json"),
            ("lcov", FIXTURES / "lcov/gcc-lcov-2.0.info", FIXTURES / "lcov/gcc-lcov-2.3.1.info"),
            ("cobertura", FIXTURES / "v071/pytest-cov-7.1.0-two-roots-base.xml", FIXTURES / "v071/pytest-cov-7.1.0-two-roots-head.xml"),
            ("junit", FIXTURES / "junit/pytest.base.junit", FIXTURES / "junit/pytest.head.junit"),
        ]
        before = [(f"{CANARY}/{i}.data", a.read_bytes()) for i, (_, a, _) in enumerate(reports)]
        after = [(f"{CANARY}/{i}.data", b.read_bytes()) for i, (_, _, b) in enumerate(reports)]
        self.save(before + [("note.txt", b"a note")], list(reversed(after)) + [("note.txt", b"a new note")])
        original = (self.base.read_bytes(), self.head.read_bytes())
        no_token = self.plan(scope=False, local=True)
        self.assertIsNone(no_token["plan_digest"])
        self.assertEqual(no_token["status"], "scope_confirmation_required")
        self.assertIsNone(self.plan(local=False)["plan_digest"])
        plan = self.plan()
        self.assertEqual(plan["status"], "plan_ready")
        self.assertEqual(plan["counts"]["eligible_pairs"], 5)
        token = plan["plan_digest"]
        self.assertRegex(token, r"^[0-9a-f]{64}$")
        self.assertFalse(plan["exact_archive_bytes_revalidated"])
        self.assertTrue(plan["scope_confirmed_by_user"])
        self.assertFalse(plan["scope_verified"])
        self.assertEqual([(row["baseline"]["slot"], row["candidate"]["slot"]) for row in plan["rows"][:5]],
                         [(1, 5), (2, 4), (3, 3), (4, 2), (5, 1)])
        self.assertTrue(all(r["same_relative_member_name"] for r in plan["rows"]))
        with patch("coverwhy_report_archive.pair._comparison", wraps=_trusted_comparison) as compare:
            result = self.compare(token)
        self.assertEqual(compare.call_count, 5)
        self.assertTrue(result["exact_archive_bytes_revalidated"])
        self.assertFalse(result["aggregated_across_members"])
        self.assertFalse(result["scope_verified"])
        self.assertIsNone(result["plan_digest"])
        self.assertEqual(result["counts"]["compared_pairs"], 5)
        for (fmt, first, second), row in zip(reports, result["rows"]):
            with self.subTest(fmt=fmt):
                self.assertEqual(row["diagnostic"]["format"], fmt)
                metrics = row["diagnostic"]["metrics"]
                expected = _comparison(first.read_bytes(), second.read_bytes())["metrics"]
                self.assertEqual(metrics["baseline"], {**expected["baseline"], "summary_mismatches": 0} if fmt == "junit" else expected["baseline"])
                self.assertEqual(metrics["candidate"], {**expected["candidate"], "summary_mismatches": 0} if fmt == "junit" else expected["candidate"])
                if fmt == "junit":
                    self.assertEqual(metrics["change_counts"], expected["change_counts"])
                    self.assertEqual(metrics["presence"], expected["presence"])
                    self.assertEqual(metrics["matched_identities"], expected["matched_identities"])
                else:
                    self.assertEqual(metrics["diagnosis_code"], expected["diagnosis_code"])
                    self.assertEqual(metrics["scope_changed"], expected["scope_changed"])
        self.assertEqual(result["rows"][1]["diagnostic"]["metrics"]["diagnosis_code"], "pct_up_no_more_covered")
        self.assertEqual(result["rows"][3]["diagnostic"]["metrics"]["baseline"], [16, 19])
        self.assertEqual(result["rows"][3]["diagnostic"]["metrics"]["candidate"], [17, 23])
        self.assertGreater(result["rows"][4]["diagnostic"]["metrics"]["change_counts"]["newly_skipped"], 0)
        self.assertNotIn(CANARY, json.dumps(result))
        self.assertNotIn(token, json.dumps(result))
        self.assertNotIn("test_shop", json.dumps(result))
        self.assertEqual((self.base.read_bytes(), self.head.read_bytes()), original)
        self.assertEqual(set(p.name for p in self.root.iterdir()), {self.base.name, self.head.name})

    def test_actual_cli_plan_confirm_and_inspect_compatibility(self):
        self.save([("coverage.out", GO), ("test.xml", JUNIT)], [("test.xml", JUNIT), ("coverage.out", GO)])
        expected_view = inspect_archive(str(self.base))
        single = self.cli("inspect", str(self.base), "--json")
        self.assertEqual(single.returncode, 0, single.stderr)
        self.assertEqual(json.loads(single.stdout), expected_view)
        default = self.cli("plan", str(self.base), str(self.head), "--json")
        self.assertEqual(default.returncode, 0, default.stderr)
        self.assertIsNone(json.loads(default.stdout)["plan_digest"])
        private = self.cli("plan", str(self.base), str(self.head), "--confirm-scope", "--local-view", "--json")
        self.assertEqual(private.returncode, 0, private.stderr)
        token = json.loads(private.stdout)["plan_digest"]
        text = self.cli("plan", str(self.base), str(self.head), "--confirm-scope", "--local-view")
        self.assertEqual(text.returncode, 0, text.stderr)
        self.assertIn(token.encode(), text.stdout)
        for flag in ([], ["--json"]):
            compared = self.cli("compare", str(self.base), str(self.head), "--confirm-scope", "--confirm-plan", token, *flag)
            self.assertEqual(compared.returncode, 0, compared.stderr)
            self.assertNotIn(CANARY.encode(), compared.stdout + compared.stderr)
            self.assertNotIn(token.encode(), compared.stdout + compared.stderr)
            if flag:
                self.assertEqual(json.loads(compared.stdout), self.compare(token))
            else:
                self.assertIn(b"no full-run or safe-merge inference", compared.stdout)
                self.assertIn(b"Matched exact relative member names only", compared.stdout)

    def test_stale_scope_wrong_digest_swapped_and_changed_unrelated_bytes_never_compare(self):
        self.save([("coverage.out", GO), ("note.txt", b"a")], [("coverage.out", GO), ("note.txt", b"b")])
        token = self.plan()["plan_digest"]
        with patch("coverwhy_report_archive.pair._comparison", side_effect=AssertionError("premature comparison")):
            for invalid in ("", "x" * 64, CANARY, "0" * 64):
                with self.subTest(invalid=bool(invalid)), self.assertRaises(ArchivePlanError):
                    self.compare(invalid)
            with self.assertRaisesRegex(ArchivePlanError, "explicit comparable scope"):
                self.compare(token, scope=False)
            with self.assertRaisesRegex(ArchivePlanError, "changed"):
                compare_archives(str(self.head), str(self.base), token, scope_confirmed=True)
            # Change only a nonreport member: the whole archive is bound too.
            self.head.write_bytes(make_zip([("coverage.out", GO), ("note.txt", b"different")]))
            with self.assertRaises(ArchivePlanError) as caught:
                self.compare(token)
            self.assertEqual(str(caught.exception), PLAN_CHANGED)
            fresh = self.plan()["plan_digest"]
            self.assertNotEqual(fresh, token)
        self.assertEqual(self.compare(fresh)["counts"]["compared_pairs"], 1)

    def test_exact_archive_bytes_bind_layout_and_scope(self):
        self.save([("coverage.out", GO), ("test.xml", JUNIT)], [("coverage.out", GO), ("test.xml", JUNIT)])
        a = self.plan()
        self.assertTrue(a["archive_bytes_identical"])
        token = a["plan_digest"]
        # Same report bytes and logical names, different physical ZIP ordering.
        self.head.write_bytes(make_zip([("test.xml", JUNIT), ("coverage.out", GO)]))
        with self.assertRaisesRegex(ArchivePlanError, "changed"):
            self.compare(token)
        self.assertNotEqual(token, self.plan()["plan_digest"])

    def test_repacked_identical_report_retains_distinct_execution_warning(self):
        report = (ROOT / "examples/workspace-kits/python/head/reports/junit.xml").read_bytes()
        updated = (ROOT / "examples/workspace-kits/python/base/reports/junit.xml").read_bytes()
        self.save([("test.xml", report), ("note.txt", b"old")],
                  [("note.txt", b"new"), ("test.xml", report)])
        plan = self.plan()
        self.assertFalse(plan["archive_bytes_identical"])
        self.assertEqual(plan["counts"]["eligible_pairs"], 1)
        comparison = self.compare(plan["plan_digest"])
        self.assertEqual(comparison["status"], "compared_selected_pairs_with_notes")
        self.assertTrue(plan["rows"][0]["same_report_bytes"])
        self.assertIn("distinct execution", render_pair(plan))
        row = comparison["rows"][0]
        self.assertTrue(row["same_report_bytes"])
        self.assertEqual(row["state"], "compared_with_notes")
        self.assertTrue(any("distinct execution" in note for note in row["diagnostic"]["review_reasons"]))
        self.assertEqual(comparison["counts"]["compared_pairs"], 1)
        self.assertEqual(row["diagnostic"]["metrics"]["baseline"], row["diagnostic"]["metrics"]["candidate"])
        self.assertNotIn("test.xml", json.dumps(comparison))
        self.assertNotIn(hashlib.sha256(report).hexdigest(), json.dumps(comparison))
        self.save([("test.xml", report)], [("test.xml", updated)])
        plan = self.plan()
        self.assertFalse(plan["rows"][0]["same_report_bytes"])
        row = self.compare(plan["plan_digest"])["rows"][0]
        self.assertFalse(row["same_report_bytes"])
        self.assertFalse(any("distinct execution" in note for note in row["diagnostic"]["review_reasons"]))

    def test_unavailable_conventional_reports_do_not_hide_among_two_good_pairs(self):
        # Real saved native Go and Python JUnit observations, with independently
        # controlled missing/corrupt report candidates in the same ZIPs.
        kits = ROOT / "examples/workspace-kits"
        before = [("go.out", (kits / "go/base/coverage.out").read_bytes()),
                  ("junit.xml", (kits / "python/base/reports/junit.xml").read_bytes())]
        after = [("go.out", (kits / "go/head/coverage.out").read_bytes()),
                 ("junit.xml", (kits / "python/head/reports/junit.xml").read_bytes())]
        unknown = [("lost.coverprofile", b""), ("coverprofile", b"job aborted"),
                   ("coverage.txt", b"")]
        self.save(before + unknown + [("note.txt", b"old"), ("NOTES", b"meta")],
                  after + unknown + [("note.txt", b"new"), ("NOTES", b"meta")])
        plan = self.plan()
        self.assertEqual(plan["status"], "plan_ready_with_unknown")
        self.assertEqual(plan["counts"]["eligible_pairs"], 2)
        self.assertEqual(plan["counts"]["unresolved_rows"], 3)
        comparison = self.compare(plan["plan_digest"])
        self.assertEqual(comparison["status"], "evidence_incomplete")
        self.assertEqual(comparison["counts"]["compared_pairs"], 2)
        self.assertEqual(comparison["counts"]["by_state"]["unusable_or_partial"], 3)
        self.assertEqual(comparison["counts"]["by_state"]["unrecognized_members"], 2)
        self.assertFalse(comparison["processing_error"])
        self.assertTrue(all(row["diagnostic"] is None for row in comparison["rows"][2:]))
        self.assertNotIn("lost.coverprofile", render_pair(comparison))
        # Unrelated nonreport text still does not manufacture missing evidence.
        self.save(before + [("note.txt", b"old"), ("NOTES", b"meta")],
                  after + [("note.txt", b"new"), ("NOTES", b"meta")])
        plan = self.plan()
        self.assertEqual(plan["status"], "plan_ready")
        self.assertEqual(self.compare(plan["plan_digest"])["counts"]["compared_pairs"], 2)

    def test_opaque_ordinal_report_names_cannot_establish_automatic_pair_identity(self):
        # Separately generated pytest 9.2 reports from two independent
        # controlled projects had the same classname/name, despite different
        # test source. Keep that native identity/outcome shape here without
        # environment timestamps/hostnames or a runtime pytest dependency.
        failure = (b'<testsuites name="pytest tests"><testsuite name="pytest" '
                   b'tests="1" failures="1" errors="0" skipped="0">'
                   b'<testcase classname="test_shared" name="test_check" time="0.002">'
                   b'<failure message="assert 1 == 2"/></testcase></testsuite></testsuites>')
        passing = (b'<testsuites name="pytest tests"><testsuite name="pytest" '
                   b'tests="1" failures="0" errors="0" skipped="0">'
                   b'<testcase classname="test_shared" name="test_check" time="0.008"/>'
                   b'</testsuite></testsuites>')
        go_base = (ROOT / "examples/workspace-kits/go/base/coverage.out").read_bytes()
        go_head = (ROOT / "examples/workspace-kits/go/head/coverage.out").read_bytes()
        for name in ("reports/report-001.xml", "snapshot/REPORT_024.XML"):
            with self.subTest(name=name):
                self.save([(name, failure), ("unit/coverage.out", go_base)],
                          [(name, passing), ("unit/coverage.out", go_head)])
                plan = self.plan()
                self.assertEqual(plan["status"], "plan_ready_with_unknown")
                self.assertEqual(plan["counts"]["eligible_pairs"], 1)
                self.assertEqual(plan["rows"][0]["state"], "opaque_ordinal_identity_unverified")
                result = self.compare(plan["plan_digest"])
                self.assertEqual(result["status"], "evidence_incomplete")
                self.assertEqual(result["counts"]["compared_pairs"], 1)
                self.assertIsNone(result["rows"][0]["diagnostic"])
                self.assertEqual(result["rows"][1]["diagnostic"]["metrics"]["baseline"], [2, 3])
                self.assertEqual(result["rows"][1]["diagnostic"]["metrics"]["candidate"], [3, 3])
                self.assertIn("ordinal", render_pair(result))
                self.assertNotIn(name, render_pair(result))
        # When explicitly comparing a pair with a logical filename under the
        # existing caller-scope assertion, ordinary numeric job suffixes are
        # still allowed. The CLI makes no independent provenance assertion.
        self.save([("report-001.xml", failure)], [("report-001.xml", passing)])
        plan = self.plan()
        self.assertEqual(plan["status"], "nothing_to_compare")
        self.assertIsNone(plan["plan_digest"])
        self.save([("unit-report-001.xml", failure)], [("unit-report-001.xml", passing)])
        plan = self.plan()
        self.assertEqual(plan["status"], "plan_ready")
        result = self.compare(plan["plan_digest"])
        self.assertEqual(result["counts"]["compared_pairs"], 1)
        self.assertEqual(result["rows"][0]["diagnostic"]["metrics"]["change_counts"]["recovered"], 1)
        self.assertFalse(result["scope_verified"])

    def test_unmatched_case_alias_incompatible_partial_and_repeated_content_are_unknown(self):
        go_count = GO.replace(b"mode: set", b"mode: count")
        partial = JUNIT.replace(b'tests="2"', b'tests="3"')
        other_go = GO.replace(b"3 1", b"3 0")
        self.save([
            ("ok.out", GO), ("repeat-a.out", other_go), ("repeat-b.out", other_go),
            ("mode.out", go_count), ("partial.xml", JUNIT), ("old.txt", b"older only"),
            ("Caps/case.out", other_go), ("type-change.data", JUNIT),
            ("bad.json", b"{}"),
        ], [
            ("ok.out", GO), ("repeat-a.out", other_go), ("repeat-b.out", other_go),
            ("mode.out", GO.replace(b"2 0", b"2 1")), ("partial.xml", partial), ("new.txt", b"newer only"),
            ("caps/case.out", other_go), ("type-change.data", GO.replace(b"3 1", b"3 2")),
            ("bad.json", b"{}"),
        ])
        plan = self.plan()
        states = plan["counts"]["by_state"]
        self.assertEqual(plan["status"], "plan_ready_with_unknown")
        self.assertGreaterEqual(states["repeated_report_bytes"], 2)
        self.assertEqual(states["ambiguous_name_unmatched"], 2)
        self.assertEqual(states["incompatible_formats"], 2)
        self.assertEqual(states["unusable_or_partial"], 2)
        self.assertEqual(states["baseline_only"], 1)
        self.assertEqual(states["candidate_only"], 1)
        self.assertEqual(states["eligible"], 1)
        with patch("coverwhy_report_archive.pair._comparison", wraps=_trusted_comparison) as compare:
            result = self.compare(plan["plan_digest"])
        self.assertEqual(compare.call_count, 1)
        self.assertEqual(result["status"], "evidence_incomplete")
        for row in result["rows"]:
            if row["state"] not in {"compared", "compared_with_notes"}:
                self.assertIsNone(row["diagnostic"])
            if row["state"] == "ambiguous_name_unmatched":
                self.assertFalse(row["same_relative_member_name"])
                self.assertTrue((row["baseline"] is None) != (row["candidate"] is None))

    def test_copied_report_under_unknown_suffix_cannot_evade_duplicate_block(self):
        # Content sniffing is intentionally bounded: an LCOV report whose
        # significant first line is after 64KiB may only be recognized by its
        # conventional suffix. Identical bytes elsewhere still make the
        # current report's uniqueness uncertain.
        data = b"\n" * 65537 + b"TN:\nSF:app.py\nDA:1,1\nend_of_record\n"
        self.save([("same.info", data), ("copy.opaque", data), ("ok.out", GO)],
                  [("same.info", data), ("copy.opaque", data), ("ok.out", GO)])
        report = self.plan()
        self.assertEqual(report["counts"]["by_state"].get("repeated_report_bytes"), 1)
        self.assertEqual(report["counts"]["by_state"].get("unrecognized_members"), 1)
        self.assertEqual(report["counts"]["eligible_pairs"], 1)
        result = self.compare(report["plan_digest"])
        self.assertEqual(result["counts"]["compared_pairs"], 1)
        self.assertEqual(result["counts"]["eligible_pairs"], 1)

    def test_junit_ambiguous_internal_identity_notes_without_invented_transition(self):
        old = b'<testsuite tests="2"><testcase name="dupe" classname="C"/><testcase name="dupe" classname="C"/></testsuite>'
        new = b'<testsuite tests="1"><testcase name="dupe" classname="C"><failure/></testcase></testsuite>'
        self.save([("test.xml", old)], [("test.xml", new)])
        result = self.compare(self.plan()["plan_digest"])
        row = result["rows"][0]
        self.assertEqual(row["state"], "compared_with_notes")
        self.assertEqual(row["diagnostic"]["metrics"]["change_counts"]["ambiguous_identity"], 1)
        self.assertEqual(row["diagnostic"]["metrics"]["change_counts"]["regression"], 0)
        self.assertEqual(row["diagnostic"]["metrics"]["matched_identities"], 0)
        self.assertTrue(any("unambiguously" in reason for reason in row["diagnostic"]["review_reasons"]))

    def test_scope_missing_no_candidates_and_same_name_is_mandatory(self):
        self.save([("base-only.out", GO)], [("candidate-only.out", GO)])
        plan = self.plan()
        self.assertEqual(plan["status"], "nothing_to_compare")
        self.assertEqual(plan["counts"]["eligible_pairs"], 0)
        self.assertIsNone(plan["plan_digest"])
        with patch("coverwhy_report_archive.pair._comparison", side_effect=AssertionError("premature comparison")):
            with self.assertRaises(ArchivePlanError):
                self.compare("0" * 64)
            with self.assertRaises(ArchivePlanError) as caught:
                self.compare("0" * 64, scope=False)
            self.assertEqual(str(caught.exception), CONFIRMATION_REQUIRED)

    def test_go_denominator_example_and_disjoint_reported_source_names(self):
        # The repository's illustrative Go denominator example is synthetic,
        # not an independent producer run or adoption record.
        old = (ROOT / "examples/base.out").read_bytes()
        new = (ROOT / "examples/head.out").read_bytes()
        self.save([("go.out", old)], [("go.out", new)])
        row = self.compare(self.plan()["plan_digest"])["rows"][0]
        metrics = row["diagnostic"]["metrics"]
        self.assertEqual((metrics["baseline"], metrics["candidate"]), ([8, 20], [8, 10]))
        self.assertEqual(metrics["diagnosis_code"], "pct_up_no_more_covered")
        self.assertTrue(metrics["scope_changed"])
        self.assertEqual(row["state"], "compared_with_notes")
        self.save([("go.out", GO)], [("go.out", GO.replace(b"private_code.go", b"another.go"))])
        row = self.compare(self.plan()["plan_digest"])["rows"][0]
        self.assertEqual(row["state"], "compared_with_notes")
        self.assertEqual(row["diagnostic"]["metrics"]["files_only_baseline"], 1)
        self.assertEqual(row["diagnostic"]["metrics"]["files_only_candidate"], 1)
        self.assertTrue(any("scope" in reason for reason in row["diagnostic"]["review_reasons"]))

    def test_equal_totals_disclose_offsetting_file_changes(self):
        def report(first, second):
            return (f"mode: set\nm/a.go:1.1,2.1 8 {first}\nm/a.go:3.1,4.1 2 0\n"
                    f"m/b.go:1.1,2.1 8 {second}\nm/b.go:3.1,4.1 2 0\n").encode()

        self.save([("go.out", report(1, 0))], [("go.out", report(0, 1))])
        result = self.compare(self.plan()["plan_digest"])
        row = result["rows"][0]
        self.assertEqual(row["diagnostic"]["metrics"]["baseline"], row["diagnostic"]["metrics"]["candidate"])
        self.assertEqual((row["state"], result["status"]),
                         ("compared_with_notes", "compared_selected_pairs_with_notes"))
        self.assertTrue(any(reason.startswith("2 file(s) in both reports") for reason in row["diagnostic"]["review_reasons"]))
        self.assertIn("a gain in one file can hide a loss", render_pair(result))
        # Different bytes with equal per-file counts stay free of notes.
        self.save([("go.out", report(1, 0))], [("go.out", report(5, 0))])
        result = self.compare(self.plan()["plan_digest"])
        self.assertEqual((result["rows"][0]["state"], result["rows"][0]["diagnostic"]["review_reasons"]), ("compared", []))

    def test_large_go_pair_counts_exact_without_forwarded_percentage_rounding(self):
        old = b"mode: set\nmodule/a.go:1.1,2.1 9007199254740992 1\nmodule/a.go:3.1,4.1 1 0\n"
        new = b"mode: set\nmodule/a.go:1.1,2.1 9007199254740992 1\n"
        self.save([("coverage.out", old)], [("coverage.out", new)])
        result = self.compare(self.plan()["plan_digest"])
        diag = result["rows"][0]["diagnostic"]
        self.assertEqual(diag["metrics"]["baseline"], ["9007199254740992", "9007199254740993"])
        self.assertEqual(diag["metrics"]["candidate"], ["9007199254740992", "9007199254740992"])
        self.assertEqual(diag["metrics"]["diagnosis_code"], "pct_up_no_more_covered")
        self.assertIn("9007199254740992/9007199254740993", diag["headline"])
        self.assertNotIn("100%", diag["headline"])

    def test_unsafe_second_archive_crc_links_duplicate_traversal_and_private_refuse_before_pair(self):
        self.save([("report.xml", JUNIT)], [("report.xml", JUNIT)])
        token = self.plan()["plan_digest"]
        marker = b"INNOCUOUS-NONREPORT"
        bad_crc = make_zip([("report.xml", JUNIT), ("doc.txt", marker)], method=zipfile.ZIP_STORED).replace(marker, b"X" + marker[1:])
        for unsafe in (bad_crc, make_zip([("../" + CANARY, JUNIT)]), make_zip([("a.xml", JUNIT), ("a.xml", JUNIT)]),
                       make_zip([("private.pem", b"fake")]), make_zip([("container.bin", make_zip([("a.xml", JUNIT)]))])):
            with self.subTest(length=len(unsafe)):
                self.head.write_bytes(unsafe)
                with patch("coverwhy_report_archive.pair._comparison", side_effect=AssertionError("premature comparison")):
                    with self.assertRaises(ReportArchiveError):
                        self.plan()
                    with self.assertRaises(ReportArchiveError):
                        self.compare(token)
        self.head.write_bytes(make_zip([("report.xml", JUNIT)]))
        alias = self.root / "linked.zip"
        try:
            os.link(self.head, alias)
        except OSError:
            return
        with self.assertRaises(ReportArchiveError):
            plan_archives(str(self.base), str(alias), scope_confirmed=True, local_view=True)

    def test_combined_caps_apply_before_any_member_parse(self):
        self.save([("report.xml", JUNIT)], [("report.xml", JUNIT)])
        for cap, value in (("MAX_PAIR_ARCHIVE_BYTES", len(self.base.read_bytes())),
                           ("MAX_PAIR_EXPANDED_BYTES", len(JUNIT)), ("MAX_PAIR_ENTRIES", 1)):
            with self.subTest(cap=cap), patch("coverwhy_report_archive.pair." + cap, value), \
                    patch("coverwhy_report_archive.pair._capture", side_effect=AssertionError("premature decompression")):
                with self.assertRaises(ArchivePlanError) as caught:
                    self.plan()
                self.assertEqual(str(caught.exception), PAIR_LIMIT_ERROR)

    def test_revalidation_uses_exactly_two_captures_no_reopened_member_files(self):
        self.save([("report.xml", JUNIT)], [("report.xml", JUNIT)])
        before = self.base.read_bytes()
        after = self.head.read_bytes()
        token = self.plan()["plan_digest"]
        with patch("coverwhy_report_archive.pair.read_selected_bytes", side_effect=[before, after]) as reader, \
                patch("builtins.open", side_effect=AssertionError("unexpected file open")), \
                patch.object(Path, "open", side_effect=AssertionError("unexpected file open")), \
                patch("os.open", side_effect=AssertionError("unexpected file open")), \
                patch.object(zipfile.ZipFile, "extractall", side_effect=AssertionError("unexpected extraction")), \
                patch("coverwhy_report_archive.pair._comparison", side_effect=lambda a, b, timeout: _comparison(a, b)):
            # The actual worker subprocess opens trusted Python runtime pipes
            # and /dev/null; this control isolates the byte-only parser path.
            compared = self.compare(token)
        self.assertEqual(reader.call_count, 2)
        self.assertEqual(compared["counts"]["compared_pairs"], 1)
        self.assertEqual(hashlib.sha256(self.base.read_bytes()).digest(), hashlib.sha256(before).digest())

    def test_trusted_worker_input_is_only_framed_member_bytes_and_fixed_boot(self):
        import struct
        from coverwhy_doctor import ROOT as ENGINE_ROOT, BOOT
        self.save([("report.xml", JUNIT)], [("report.xml", JUNIT)])
        token = self.plan()["plan_digest"]
        expected = _comparison(JUNIT, JUNIT)
        response = subprocess.CompletedProcess([], 0, json.dumps(expected).encode("ascii"), b"")
        with patch("coverwhy_report_archive.pair.subprocess.run", return_value=response) as child:
            result = self.compare(token)
        self.assertEqual(result["counts"]["compared_pairs"], 1)
        child.assert_called_once()
        args, kwargs = child.call_args
        self.assertEqual(args[0], [sys.executable, "-I", "-B", "-S", "-c", BOOT, str(ENGINE_ROOT)])
        self.assertEqual(kwargs["input"], b"\x02" + struct.pack("!I", len(JUNIT)) + JUNIT
                         + struct.pack("!I", len(JUNIT)) + JUNIT)
        self.assertNotIn(str(self.base), str(args[0]))
        self.assertNotIn(str(self.head), str(args[0]))
        self.assertLessEqual(kwargs["timeout"], 25)
        self.assertFalse(kwargs["check"])
        self.assertLessEqual(set(kwargs["env"]), {"SystemRoot"})

    def test_worker_timeout_and_whole_comparison_budget_are_explicit(self):
        self.save([("report.xml", JUNIT)], [("report.xml", JUNIT)])
        token = self.plan()["plan_digest"]
        with patch("coverwhy_report_archive.pair.subprocess.run", side_effect=subprocess.TimeoutExpired(CANARY, 25)):
            result = self.compare(token)
        self.assertEqual(result["rows"][0]["state"], "diagnosis_unavailable")
        self.assertTrue(result["processing_error"])
        self.assertNotIn(CANARY, json.dumps(result))
        with patch("coverwhy_report_archive.pair.MAX_ENGINE_SECONDS", 0), \
                patch("coverwhy_report_archive.pair._comparison", side_effect=AssertionError("worker beyond budget")):
            result = self.compare(token)
        self.assertEqual(result["rows"][0]["state"], "diagnosis_unavailable")
        self.assertTrue(result["processing_error"])

    def test_processor_failure_is_explicit_and_private(self):
        self.save([("report.xml", JUNIT)], [("report.xml", JUNIT)])
        token = self.plan()["plan_digest"]
        with patch("coverwhy_report_archive.pair._comparison", side_effect=ValueError(CANARY)):
            result = self.compare(token)
        self.assertTrue(result["processing_error"])
        self.assertEqual(result["status"], "evidence_incomplete")
        self.assertEqual(result["rows"][0]["state"], "diagnosis_unavailable")
        self.assertNotIn(CANARY, json.dumps(result))
        self.assertIsNone(result["rows"][0]["diagnostic"])

    def test_cli_scope_confirmation_and_errors_do_not_echo_private_values(self):
        self.save([("report.xml", JUNIT)], [("report.xml", JUNIT)])
        token = self.plan()["plan_digest"]
        for args in (("compare", str(self.base), str(self.head), "--confirm-plan", token),
                     ("compare", str(self.base), str(self.head), "--confirm-scope", "--confirm-plan", CANARY),
                     ("plan", str(self.base), str(self.head), "--confirm-plan", token),
                     ("inspect", str(self.base), str(self.head)), ("plan", str(self.base))):
            proc = self.cli(*args)
            self.assertEqual(proc.returncode, 2)
            self.assertNotIn(CANARY.encode(), proc.stdout + proc.stderr)
            self.assertNotIn(token.encode(), proc.stdout + proc.stderr)
            self.assertNotIn(b"Traceback", proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
