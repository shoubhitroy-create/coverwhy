from __future__ import annotations

import json
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import coverwhy_contract_reports as cr


def change(rule="private-rule", level=3, fingerprint="012345abcdef", **extra):
    return dict({"id": rule, "level": level, "text": "SECRET description",
                 "path": "/private", "operation": "GET", "fingerprint": fingerprint}, **extra)


def oas(*rows, fmt="oasdiff-changelog"):
    return cr.parse_report(fmt, json.dumps(rows).encode())


def annotation(rule="FIELD_SAME_TYPE", **extra):
    return dict({"type": rule, "path": "private.proto", "start_line": 4, "start_column": 2,
                 "end_line": 4, "end_column": 8, "message": "SECRET field details"}, **extra)


def buf(*rows):
    return cr.parse_report("buf-breaking", "".join(json.dumps(r) + "\n" for r in rows).encode())


def policy(base="1.2.3", head="1.3.0", *, applies=True, dangerous="review", additive="minor"):
    return cr.parse_policy(json.dumps(dict(schema_version=1, public_api_semver=applies,
                                           base_version=base, candidate_version=head,
                                           minimum_bumps=dict(breaking="major", dangerous=dangerous,
                                                              additive=additive, unclassified="review"))).encode())


class ContractReportTest(unittest.TestCase):
    def test_exact_official_oasdiff_formatter_test_snapshot(self):
        # Pinned oasdiff c8204c4 formatters/format_json_test.go,
        # TestJsonFormatter_RenderChangelog output snapshot (source-data fixture).
        raw = b'[{"id":"change_id","text":"This is a breaking change.","level":3,"section":"components","fingerprint":"f8cd9af6b117"}]'
        report = cr.summarize_reports([cr.parse_report("oasdiff-changelog", raw)])
        self.assertEqual(report["counts"], dict(breaking=1, dangerous=0, additive=0, unclassified=0))
        self.assertNotIn("change_id", json.dumps(report))
        self.assertNotIn("f8cd9af6b117", json.dumps(report))

    def test_official_buf_documented_output_shape(self):
        # Buf usage guide example, stored as the line-delimited JSON format.
        row = dict(path="acme/pet/v1/pet.proto", start_line=18, start_column=3,
                   end_line=18, end_column=9, type="FIELD_SAME_TYPE",
                   message='Field "1" on message "Pet" changed type from "enum" to "string".')
        result = cr.summarize_reports([buf(row)])
        self.assertEqual(result["counts"]["breaking"], 1)
        self.assertIn("FIELD_SAME_TYPE", json.dumps(result))
        self.assertNotIn("pet.proto", json.dumps(result))
        self.assertNotIn("Pet", json.dumps(result))

    def test_normalizes_severity_and_only_explicit_additions(self):
        report = oas(change(), change(level=2), change(rule="endpoint-added", level=1),
                     change(rule="something-added", level=1), change(level=4))
        result = cr.summarize_reports([report])
        self.assertEqual(result["counts"], dict(breaking=1, dangerous=1, additive=1, unclassified=2))
        self.assertTrue(result["partial"])
        self.assertFalse(result["scope_verified"])
        self.assertIn("not a downgrade", " ".join(result["evidence_limits"]))

    def test_oasdiff_disclaimers_preserve_warning_and_do_not_misclassify_info(self):
        report = oas(change(rule="endpoint-added", level=1, disclaimers=["private-disclaimer"]),
                     change(level=2, disclaimers=["all-of-not-flattened"]))
        result = cr.summarize_reports([report], policy=policy())
        self.assertEqual(result["counts"], dict(breaking=0, dangerous=1, additive=0, unclassified=1))
        self.assertEqual(result["policy"]["status"], "review_required")
        self.assertNotIn("private-disclaimer", json.dumps(result))

    def test_buf_custom_plugin_and_missing_type_unclassified(self):
        a = annotation(rule="FIELD_SAME_TYPE", plugin="private-plugin")
        b = annotation(rule="UNKNOWN_PLUGIN_RULE")
        c = annotation()
        del c["type"]
        result = cr.summarize_reports([buf(a, b, c)])
        self.assertEqual(result["counts"]["unclassified"], 3)
        self.assertTrue(result["partial"])
        self.assertNotIn("UNKNOWN_PLUGIN_RULE", json.dumps(result))
        self.assertNotIn("private-plugin", json.dumps(result))

    def test_buf_no_finding_is_not_a_pass_and_no_fake_stable_matches(self):
        empty = cr.parse_report("buf-breaking", b"")
        found = buf(annotation(), annotation())
        report = cr.compare_reports(found, empty, same_scope=True)
        self.assertFalse(report["stable_id_comparison"]["available"])
        self.assertEqual(report["category_count_changes"]["breaking"]["delta"], -2)
        self.assertFalse(report["candidate"]["scope_verified"])
        self.assertEqual(report["candidate"]["capture_status"], "no_observations")
        self.assertTrue(report["partial"])

    def test_oasdiff_fingerprint_match_move_and_reported_severity_change(self):
        a = oas(change(level=2, revisionSource={"file": "old.yaml", "line": 2, "column": 1}))
        b = oas(change(level=3, revisionSource={"file": "new.yaml", "line": 12, "column": 1, "endLine": 16}))
        r = cr.compare_reports(a, b, same_scope=True)
        d = r["stable_id_comparison"]
        self.assertEqual(d["counts"], {"reported_category_changed": 1})
        self.assertEqual(d["changes"][0]["base_category"], "dangerous")
        self.assertNotIn("old.yaml", json.dumps(r))
        # Source coordinates are not stable IDs and do not block matching
        # against the producer's own supplied stable fingerprint.

    def test_oasdiff_duplicate_fingerprint_and_conflict_never_claim_match(self):
        one = change()
        r = cr.compare_reports(oas(one, one), oas(one), same_scope=True)
        self.assertEqual(r["stable_id_comparison"]["counts"], {"ambiguous_duplicate_producer_id": 1})
        r = cr.compare_reports(oas(one), oas(change(path="/different")), same_scope=True)
        self.assertEqual(r["stable_id_comparison"]["counts"], {"ambiguous_producer_id_conflict": 1})
        self.assertTrue(r["partial"])

    def test_oasdiff_missing_or_new_fingerprint_observations_not_fixes(self):
        a = change()
        noid = change()
        noid.pop("fingerprint")
        b = change(fingerprint="123456abcdef")
        d = cr.compare_reports(oas(a, noid), oas(b), same_scope=True)["stable_id_comparison"]
        self.assertEqual(d["counts"], {"producer_id_only_in_base": 1, "producer_id_only_in_candidate": 1})
        self.assertEqual(d["base_without_stable_id"], 1)
        self.assertTrue(d["partial"])
        self.assertIn("not evidence", d["note"])
        d = cr.compare_reports(oas(noid), oas(noid), same_scope=True)["stable_id_comparison"]
        self.assertFalse(d["available"])

    def test_comparison_requires_explicit_same_scope_and_format(self):
        a, b = oas(change()), oas(change())
        self.assertFalse(cr.compare_reports(a, b)["stable_id_comparison"]["available"])
        r = cr.compare_reports(a, buf(annotation()), same_scope=True)
        self.assertFalse(r["stable_id_comparison"]["available"])
        self.assertIsNone(r["category_count_changes"])

    def test_policy_breaking_requires_major_candidate_no_bypass(self):
        a = oas(change())
        for version, status in [("1.2.4", "below_observed_minimum"), ("2.0.0", "observed_minimum_met_scope_unverified")]:
            result = cr.summarize_reports([a], policy=policy(head=version))["policy"]
            self.assertEqual(result["recommendation"], "major")
            self.assertEqual(result["status"], status)
            self.assertTrue(result["review_required"])
        for value in ("patch", "none", "minor"):
            raw = dict(schema_version=1, public_api_semver=True, base_version="1.2.3", candidate_version="1.2.4",
                       minimum_bumps=dict(breaking=value, dangerous="review", additive="minor", unclassified="review"))
            with self.assertRaises(cr.ReportError):
                cr.parse_policy(json.dumps(raw).encode())

    def test_policy_additive_warning_unknown_and_pre1(self):
        addition = oas(change(rule="endpoint-added", level=1))
        self.assertEqual(cr.summarize_reports([addition], policy=policy())["policy"]["recommendation"], "minor")
        self.assertEqual(cr.summarize_reports([addition], policy=policy(additive="major"))["policy"]["recommendation"], "major")
        warning = oas(change(level=2))
        self.assertEqual(cr.summarize_reports([warning], policy=policy())["policy"]["status"], "review_required")
        combined = cr.summarize_reports([warning, addition], policy=policy())["policy"]
        self.assertEqual(combined["recommendation"], "inconclusive")
        self.assertEqual(combined["status"], "review_required")
        self.assertEqual(cr.summarize_reports([warning], policy=policy(dangerous="major"))["policy"]["recommendation"], "major")
        self.assertEqual(cr.summarize_reports([addition], policy=policy(base="0.8.0", head="0.9.0"))["policy"]["status"],
                         "stable_public_semver_not_established")
        unknown = oas(change(level=1))
        self.assertEqual(cr.summarize_reports([unknown], policy=policy())["policy"]["recommendation"], "inconclusive")
        self.assertEqual(cr.summarize_reports([oas()], policy=policy())["policy"]["status"], "no_supported_bump_evidence")
        self.assertEqual(cr.summarize_reports([oas()], policy=policy(head="1.1.0"))["policy"]["status"],
                         "candidate_version_decreased")

    def test_comparison_policy_does_not_waive_existing_breaking_findings(self):
        r = cr.compare_reports(oas(change()), oas(change()), same_scope=True, policy=policy())
        self.assertEqual(r["stable_id_comparison"]["counts"]["same_reported_category"], 1)
        self.assertEqual(r["policy"]["status"], "below_observed_minimum")

    def test_no_fingerprint_or_malformed_id_policy_uncertain(self):
        r = cr.summarize_reports([oas(change(fingerprint="invalid"))], policy=policy(head="2.0.0"))
        self.assertTrue(r["partial"])
        self.assertEqual(r["policy"]["status"], "minimum_met_but_review_required")
        r = cr.summarize_reports([oas({"level": 3, "text": "private"})], policy=policy())
        self.assertEqual(r["counts"]["unclassified"], 1)
        self.assertEqual(r["policy"]["status"], "review_required")

    def test_default_privacy_and_opt_in_identifiers_only(self):
        report = oas(change(text="SECRET text", comment="SECRET comment", attributes={"token": "SECRET key"},
                            baseSource={"file": "base-private.json", "line": 2, "column": 1},
                            sharedSchema={"name": "private-schema", "properties": ["SECRET fields"]}))
        raw = json.dumps(cr.summarize_reports([report]))
        for secret in ("private-rule", "/private", "012345abcdef", "SECRET", "base-private", "private-schema"):
            self.assertNotIn(secret, raw)
        shown = json.dumps(cr.summarize_reports([report], show_identifiers=True))
        for value in ("private-rule", "/private", "012345abcdef", "base-private"):
            self.assertIn(value, shown)
        self.assertNotIn("SECRET", shown)
        self.assertNotIn("private-schema", shown)

    def test_strict_invalid_and_truncated_reports(self):
        invalid_oas = [b"", b"{}", b"null", b"[", b'[{"id":"x","level":true}]',
                       b'[{"id":"x","level":"ERR"}]', b'[{"id":"x","level":3,"level":2}]',
                       b'[{"id":"x","level":3,"unknown":1}]',
                       b'[{"id":"x","level":3,"baseSource":{"file":"x","line":-1}}]',
                       b'[{"id":"x","level":3,"attributes":{"x":NaN}}]']
        for data in invalid_oas:
            with self.subTest(data=data), self.assertRaises(cr.ReportError):
                cr.parse_report("oasdiff-changelog", data)
        raw = json.dumps(annotation()).encode()
        for data in (raw, b"\n", b"[]\n", b'{"start_line":1}\n', raw + b"\n{\n"):
            with self.subTest(data=data[:100]), self.assertRaises(cr.ReportError):
                cr.parse_report("buf-breaking", data)
        with self.assertRaises(cr.ReportError):
            buf(annotation(end_line=3))
        with self.assertRaises(cr.ReportError):
            buf(annotation(start_line=True))

    def test_deterministic_order_and_bounded_output(self):
        rnd = random.Random(42)
        findings = [change(rule=f"secret-{i}", fingerprint=f"{i:012x}") for i in range(40)]
        result = cr.summarize_reports([oas(*findings)])
        rnd.shuffle(findings)
        self.assertEqual(result, cr.summarize_reports([oas(*findings)]))
        with patch.object(cr, "MAX_OUTPUT", 3):
            r = cr.summarize_reports([oas(*findings)])
            self.assertEqual(r["reports"][0]["omitted_findings"], 37)
            self.assertEqual(r["counts"]["breaking"], 40)
            self.assertTrue(r["partial"])
        with patch.object(cr, "MAX_RECORDS", 1), self.assertRaises(cr.ReportError):
            oas(*findings)

    def test_reports_share_retention_budget_without_hiding_later_reports(self):
        with patch.object(cr, "MAX_OUTPUT", 4):
            r = cr.summarize_reports([oas(*[change(fingerprint=f"{i:012x}") for i in range(10)]),
                                      buf(annotation())])
        self.assertEqual([len(v["findings"]) for v in r["reports"]], [3, 1])
        self.assertEqual(r["counts"]["breaking"], 11)

    def test_stable_delta_limit_counts_and_privacy(self):
        a = oas(*(change(fingerprint=f"{n:012x}") for n in range(8)))
        b = oas(*(change(fingerprint=f"{n:012x}") for n in range(4, 12)))
        with patch.object(cr, "MAX_OUTPUT", 3):
            d = cr.compare_reports(a, b, same_scope=True)["stable_id_comparison"]
        self.assertEqual(d["counts"], {"producer_id_only_in_base": 4, "producer_id_only_in_candidate": 4,
                                       "same_reported_category": 4})
        self.assertEqual(d["omitted_changes"], 9)
        self.assertNotIn("000000000001", json.dumps(d))
        self.assertTrue(d["partial"])

    def test_cli_multi_report_and_errors_no_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            a, b = root / "private-a.json", root / "private-b.jsonl"
            a.write_text(json.dumps([change()]), encoding="utf-8")
            b.write_text(json.dumps(annotation()) + "\n", encoding="utf-8")
            args = [sys.executable, "-B", "-m", "coverwhy_contract_reports", "summarize",
                    "--report", f"oasdiff-changelog={a}", "--report", f"buf-breaking={b}"]
            result = subprocess.run(args + ["--json"], text=True, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["counts"]["breaking"], 2)
            self.assertNotIn(str(a), result.stdout)
            self.assertNotIn("SECRET", result.stdout)
            result = subprocess.run(args + ["--show-identifiers"], text=True, capture_output=True, timeout=10)
            self.assertIn("private-rule", result.stdout)
            self.assertNotIn(str(a), result.stdout)
            bad = subprocess.run(args + ["--show-identifier"], text=True, capture_output=True, timeout=10)
            self.assertEqual(bad.returncode, 2)
            self.assertNotIn("private-a.json", bad.stderr)
            bad = subprocess.run([sys.executable, "-B", "-m", "coverwhy_contract_reports", "summarize",
                                  "--report", "buf-breaking=https://private.example/file"], text=True,
                                 capture_output=True, timeout=10)
            self.assertEqual(bad.returncode, 2)
            self.assertNotIn("private.example", bad.stderr)


if __name__ == "__main__":
    unittest.main()
