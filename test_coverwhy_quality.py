"""Strict parser, identity, privacy, budgets and native producer-shaped fixtures."""
from __future__ import annotations

import ast
import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import coverwhy_quality as q

HERE = Path(__file__).resolve().parent


def encoded(value: object) -> bytes:
    return json.dumps(value).encode()


def ruff(line: int = 1, *, rule: str = "F401", path: str = "project/a.py",
         column: int = 1, message: str = "example") -> dict:
    return {
        "filename": path, "code": rule, "location": {"row": line, "column": column},
        "end_location": {"row": line, "column": column + 2},
        "message": message, "cell": None, "fix": None,
    }


def eslint(messages: list[dict], path: str = "/project/a.js") -> dict:
    return {
        "filePath": path, "messages": messages, "suppressedMessages": [],
        "errorCount": sum(m["severity"] == 2 for m in messages),
        "warningCount": sum(m["severity"] == 1 for m in messages),
        "fatalErrorCount": sum(m.get("fatal", False) for m in messages),
    }


def es_message(line: int = 1, severity: int = 2) -> dict:
    return {"ruleId": "no-unused-vars", "message": "example variable", "severity": severity,
            "line": line, "column": 2, "endLine": line, "endColumn": 3}


def sarif_result(line: int = 1, rule: str = "S1") -> dict:
    return {
        "ruleId": rule, "message": {"text": "sample message"},
        "locations": [{"physicalLocation": {"artifactLocation": {"uri": "src/a.py"},
                       "region": {"startLine": line, "startColumn": 2, "endColumn": 3}}}],
    }


def sarif(results: list[dict], version: str = "1.1") -> dict:
    return {
        "version": "2.1.0", "runs": [{
            "tool": {"driver": {
                "name": "sample-linter", "semanticVersion": version,
                "rules": [{"id": "S1", "defaultConfiguration": {"level": "note"}}],
            }},
            "results": results,
        }],
    }


class ParserTests(unittest.TestCase):
    def test_native_eslint_json_counts_and_scope(self) -> None:
        report = q.parse_report(encoded([
            eslint([es_message(), es_message(2, 1)]), eslint([], "/project/clean.js"),
        ]))
        self.assertEqual(report.format, "eslint")
        self.assertEqual([f.level for f in report.findings], ["error", "warning"])
        self.assertEqual(len(report.inventory or []), 2)
        self.assertEqual(report.findings[1].ref, 2)
        self.assertTrue(report.complete)

    def test_ruff_report_with_and_without_severity(self) -> None:
        first = ruff()
        second = dict(ruff(2), severity="warning")
        r = q.parse_report(encoded([first, second]))
        self.assertEqual([f.level for f in r.findings], ["unspecified", "warning"])
        self.assertIsNone(r.inventory)
        self.assertTrue(r.complete)
        self.assertEqual(r.findings[1].ref, 2)

    def test_sarif_rule_index_artifact_resolution_and_severity(self) -> None:
        result = sarif_result(5)
        doc = sarif([result])
        run = doc["runs"][0]
        run["artifacts"] = [{"location": {"uri": "src/a.py", "uriBaseId": "%SRCROOT%"}}]
        result["ruleIndex"] = 0
        location = result["locations"][0]["physicalLocation"]
        location["artifactLocation"] = {"index": 0}
        r = q.parse_report(encoded(doc))
        finding = r.findings[0]
        self.assertEqual(finding.source, ("%SRCROOT%", "src/a.py"))
        self.assertEqual(finding.rule, "S1")
        self.assertEqual(finding.level, "note")
        self.assertEqual((finding.line, finding.column, finding.end_line, finding.end_column), (5, 2, 5, 3))
        self.assertEqual(r.version, "1.1")
        self.assertEqual(r.producer, "sample-linter")

    def test_sarif_explicit_level_precedence_and_rule_ref(self) -> None:
        output = sarif_result()
        output.pop("ruleId")
        output["rule"] = {"index": 0, "id": "S1"}
        output["level"] = "error"
        r = q.parse_report(encoded(sarif([output])))
        self.assertEqual(r.findings[0].rule, "S1")
        self.assertEqual(r.findings[0].level, "error")

    def test_sarif_default_warning_without_rule_configuration(self) -> None:
        output = sarif_result(rule="unknown-rule")
        r = q.parse_report(encoded(sarif([output])))
        self.assertEqual(r.findings[0].level, "warning")

    def test_duplicates_and_invalid_json_are_rejected(self) -> None:
        for malformed in [
            b'{"a":1,"a":2}', b'{"run":{"a":1,"a":2}}', b'[NaN]', b'[Infinity]',
            b'[1e99999]', b'[123456789012345678901234567890]', b'\xff',
            b'[[[', b'[' * 80 + b']' * 80, b'[] garbage',
        ]:
            with self.subTest(malformed=malformed[:20]), self.assertRaises(q.QualityError):
                q.parse_report(malformed)

    def test_explicit_empty_native_format(self) -> None:
        with self.assertRaises(q.QualityError):
            q.parse_report(b"[]")
        for format in ("eslint", "ruff"):
            self.assertEqual(q.parse_report(b"[]", format).findings, ())
        self.assertEqual(q.parse_report(encoded(sarif([]))).findings, ())

    def test_eslint_strict_summary_severity_duplicate_paths(self) -> None:
        good = eslint([es_message()])
        mutations = [
            [dict(good, errorCount=0)],
            [good, good],
            [eslint([dict(es_message(), severity=True)])],
            [eslint([dict(es_message(), severity=3)])],
            [eslint([dict(es_message(), line=0)])],
            [eslint([dict(es_message(), endLine=0)])],
            [eslint([dict(es_message(), column="2")])],
            [dict(good, messages={})],
            [eslint([dict(es_message(), fatal=True, severity=1)])],
        ]
        for bad in mutations:
            with self.subTest(bad=bad), self.assertRaises(q.QualityError):
                q.parse_report(encoded(bad), "eslint")

    def test_ruff_strict_schema_unsupported_cells_and_locations(self) -> None:
        mutations = [
            dict(ruff(), severity="totally-new-kind"),
            dict(ruff(), cell=2),
            dict(ruff(), location={"row": True, "column": 1}),
            dict(ruff(4), end_location={"row": 3, "column": 1}),
            dict(ruff(), filename="file\x1bname.py"),
            dict(ruff(), code="rule\nname"),
            dict(ruff(), message=5),
        ]
        for bad in mutations:
            with self.subTest(bad=bad), self.assertRaises(q.QualityError):
                q.parse_report(encoded([bad]), "ruff")

    def test_unsupported_sarif_semantics_fail_whole_report(self) -> None:
        good = sarif([sarif_result()])
        variations = [
            dict(good, version="2.0"),
            dict(good, runs=[]),
            dict(good, runs=good["runs"] * 2),
        ]
        for mutate in (
            lambda run: run.update(externalPropertyFileReferences={}),
            lambda run: run.update(columnKind="bytes"),
            lambda run: run["tool"].update(extensions=[{"name": "ext"}]),
            lambda run: run["tool"]["driver"]["rules"].append({"id": "S1"}),
            lambda run: run["results"][0].update(kind="pass"),
            lambda run: run["results"][0].update(baselineState="absent"),
            lambda run: run["results"][0].update(suppressions=[{"kind": "inSource", "status": "rejected"}]),
            lambda run: run["results"][0].update(locations=[]),
            lambda run: run["results"][0].update(ruleIndex=99),
            lambda run: run["results"][0].update(ruleId="S2", ruleIndex=0),
            lambda run: run["results"][0].update(rule={"id": "S1", "toolComponent": {}}),
            lambda run: run["results"][0]["locations"][0]["physicalLocation"].update(
                artifactLocation={"index": 999}),
            lambda run: run["results"][0]["locations"][0]["physicalLocation"].update(
                region={"charOffset": 100}),
        ):
            bad = copy.deepcopy(good)
            mutate(bad["runs"][0])
            variations.append(bad)
        for item in variations:
            with self.subTest(item=item), self.assertRaises(q.QualityError):
                q.parse_report(encoded(item), "sarif")

    def test_failure_suppression_and_unknown_scope_not_complete(self) -> None:
        a = eslint([dict(es_message(), fatal=True, ruleId=None)])
        self.assertFalse(q.parse_report(encoded([a])).complete)
        a = eslint([])
        a["suppressedMessages"] = [es_message()]
        self.assertFalse(q.parse_report(encoded([a])).complete)
        self.assertFalse(q.parse_report(encoded([dict(ruff(), code="invalid-syntax")])).complete)
        doc = sarif([sarif_result()])
        doc["runs"][0]["invocations"] = [{"executionSuccessful": False}]
        self.assertFalse(q.parse_report(encoded(doc)).complete)

    def test_bounded_size_and_records(self) -> None:
        with patch.object(q, "MAX_BYTES", 10), self.assertRaises(q.QualityError):
            q.parse_report(b" " * 11)
        with patch.object(q, "MAX_FINDINGS", 1), self.assertRaises(q.QualityError):
            q.parse_report(encoded([ruff(), ruff(2)]), "ruff")


class CompareTests(unittest.TestCase):
    def test_stable_counts_exact_location_and_shifted_ambiguity(self) -> None:
        before = [ruff(1), ruff(3, rule="R003"), ruff(7, rule="R004"),
                  ruff(11, rule="R005"), ruff(11, rule="R005"), ruff(15, rule="R006")]
        after = [ruff(1, message="different"), ruff(4, rule="R003"),
                 ruff(8, rule="R007"), ruff(11, rule="R005"), ruff(15, rule="R006")]
        c = q.compare_reports(q.parse_report(encoded(before)), q.parse_report(encoded(after)))
        counts = c["counts"]
        self.assertEqual(counts["changed_at_location"], 1)
        self.assertEqual(counts["same_at_location"], 1)
        self.assertEqual(counts["only_in_base"], 1)
        self.assertEqual(counts["only_in_candidate"], 1)
        self.assertEqual(counts["ambiguous_groups"], 2)
        self.assertEqual(counts["ambiguous_base_findings"], 3)
        self.assertEqual(counts["ambiguous_candidate_findings"], 2)
        self.assertEqual({r["reason"] for r in c["changes"] if r["status"] == "ambiguous"},
                         {"repeated_exact_location", "unmatched_locations_in_same_file_rule"})
        self.assertTrue(any("message" in r["changed_fields"] for r in c["changes"]))

    def test_different_columns_are_not_paired_and_renames_are_not_claimed(self) -> None:
        a = q.parse_report(encoded([ruff(), ruff(9, rule="F841", path="old.py")]))
        b = q.parse_report(encoded([ruff(column=2), ruff(9, rule="F841", path="new.py")]))
        r = q.compare_reports(a, b, show_paths=True, show_rules=True)
        self.assertEqual(r["counts"]["ambiguous_groups"], 1)
        self.assertEqual(r["counts"]["only_in_base"], 1)
        self.assertEqual(r["counts"]["only_in_candidate"], 1)
        self.assertIn("not proof", r["interpretation"])
        self.assertEqual({v["path"] for v in r["files"]}, {"old.py", "new.py", "project/a.py"})

    def test_severity_change_without_line_change(self) -> None:
        a = q.parse_report(encoded([eslint([es_message(severity=1)])]))
        b = q.parse_report(encoded([eslint([es_message(severity=2)])]))
        r = q.compare_reports(a, b)
        self.assertEqual(r["changes"][0]["changed_fields"], ["severity"])
        self.assertEqual(r["counts"]["changed_at_location"], 1)
        self.assertEqual(r["severity_trends"][0]["delta"], 1)

    def test_cross_tool_or_known_version_mismatch_withholds_identity_and_budget(self) -> None:
        a = q.parse_report(encoded([ruff()]))
        b = q.parse_report(encoded([eslint([es_message()])]))
        r = q.compare_reports(a, b, confirm_comparable=True, max_new=0)
        self.assertFalse(r["identity_comparison_performed"])
        self.assertIsNone(r["counts"])
        self.assertEqual(r["budget"]["status"], "inconclusive")
        a = q.parse_report(encoded(sarif([sarif_result()], "1")))
        b = q.parse_report(encoded(sarif([sarif_result()], "2")))
        self.assertFalse(q.compare_reports(a, b)["identity_comparison_performed"])

    def test_uri_base_definition_change_blocks_budget(self) -> None:
        a, b = sarif([sarif_result()]), sarif([sarif_result()])
        a["runs"][0]["originalUriBaseIds"] = {"%SRCROOT%": {"uri": "file:///base"}}
        b["runs"][0]["originalUriBaseIds"] = {"%SRCROOT%": {"uri": "file:///other"}}
        r = q.compare_reports(q.parse_report(encoded(a)), q.parse_report(encoded(b)),
                              confirm_comparable=True, max_new=0)
        self.assertEqual(r["budget"]["status"], "inconclusive")
        self.assertIn("different_reported_uri_base_definitions", r["comparability_limits"])

    def test_advisory_budget_requires_attestation_scope_and_unambiguous_identity(self) -> None:
        a = q.parse_report(encoded([eslint([es_message()])]))
        b = q.parse_report(encoded([eslint([es_message(), dict(es_message(2), ruleId="no-debugger")])]))
        r = q.compare_reports(a, b, max_new=0)
        self.assertEqual(r["budget"]["status"], "inconclusive")
        r = q.compare_reports(a, b, confirm_comparable=True, max_new=0)
        self.assertEqual(r["budget"]["status"], "exceeds_budget")
        self.assertEqual(r["budget"]["basis"], 1)
        self.assertFalse(r["scope_verified"])
        self.assertEqual(q.compare_reports(a, b, confirm_comparable=True, max_new=1)["budget"]["status"],
                         "within_budget")
        shifted = q.parse_report(encoded([eslint([es_message(99)])]))
        self.assertEqual(q.compare_reports(a, shifted, confirm_comparable=True, max_new=0)["budget"]["status"],
                         "inconclusive")
        scope_change = q.parse_report(encoded([eslint([es_message()]), eslint([], "/new/file.js")]))
        self.assertEqual(q.compare_reports(a, scope_change, confirm_comparable=True, max_new=0)["budget"]["status"],
                         "inconclusive")

    def test_unlocated_findings_are_ambiguous(self) -> None:
        output = sarif_result()
        del output["locations"][0]["physicalLocation"]["region"]
        a = q.parse_report(encoded(sarif([output])))
        r = q.compare_reports(a, a, confirm_comparable=True, max_new=0)
        self.assertEqual(r["counts"]["ambiguous_groups"], 1)
        self.assertEqual(r["budget"]["status"], "inconclusive")

    def test_private_identifiers_and_raw_messages_not_default_output(self) -> None:
        f = ruff(path="/private-project/auth-canary", rule="custom-secret-rule", message="secret message body")
        a = q.parse_report(b"[]", "ruff")
        b = q.parse_report(encoded([f]))
        safe = json.dumps(q.compare_reports(a, b))
        for canary in ("private-project", "custom-secret-rule", "secret message body"):
            self.assertNotIn(canary, safe)
        local = json.dumps(q.compare_reports(a, b, show_paths=True, show_rules=True))
        self.assertIn("private-project", local)
        self.assertIn("custom-secret-rule", local)
        self.assertNotIn("secret message body", local)

    def test_detail_limits_leave_exact_aggregate_counts(self) -> None:
        a = q.parse_report(b"[]", "ruff")
        b = q.parse_report(encoded([ruff(i + 1, path=f"file{i}.py") for i in range(25)]))
        with patch.object(q, "MAX_ROWS", 3):
            r = q.compare_reports(a, b, confirm_comparable=True, max_new=1)
        self.assertEqual(r["counts"]["only_in_candidate"], 25)
        self.assertEqual(r["counts"]["omitted_rows"], 22)
        self.assertEqual(len(r["file_trends"]), 3)
        self.assertEqual(r["omitted_file_trends"], 22)
        self.assertEqual(r["budget"]["basis"], 25)

    def test_determinism_and_inventory_accounting(self) -> None:
        a = q.parse_report(encoded([ruff(2), ruff(3), ruff(5), ruff(5)]))
        b = q.parse_report(encoded([ruff(2), ruff(6), ruff(6), ruff(7)]))
        first = q.compare_reports(a, b)
        self.assertEqual(first, q.compare_reports(a, b))
        c = first["counts"]
        for side, total in (("base", len(a.findings)), ("candidate", len(b.findings))):
            self.assertEqual(c["same_at_location"] + c["changed_at_location"]
                             + c[f"only_in_{side}"] + c[f"ambiguous_{side}_findings"], total)


class CliTests(unittest.TestCase):
    def invoke(self, args: list[str], data: bytes = b"") -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-B", "-m", "coverwhy_quality", *args],
                              cwd=HERE, input=data, capture_output=True, timeout=20)

    def test_cli_json_and_text_advisory_zero_exit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "base.json"
            base.write_bytes(b"[]")
            data = encoded([ruff(message="sensitive-canary")])
            for fmt in ([], ["--json"]):
                cli = self.invoke([str(base), "-", "--format", "ruff", "--max-new", "0",
                                   "--confirm-comparable", *fmt], data)
                self.assertEqual(cli.returncode, 0, cli.stderr)
                self.assertIn(b"exceeds_budget", cli.stdout)
                self.assertNotIn(b"sensitive-canary", cli.stdout)
            self.assertEqual(base.read_bytes(), b"[]")

    def test_cli_errors_do_not_render_names_or_partial_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "private-name-canary.json"
            for args, data in [
                ([str(base), "-"], b"[]"), (["-", "-"], b""),
                (["--unsupported-secret-arg"], b""),
            ]:
                result = self.invoke(args, data)
                self.assertEqual(result.returncode, 2)
                self.assertFalse(result.stdout)
                for secret in (b"private-name-canary", b"unsupported-secret-arg", b"Traceback"):
                    self.assertNotIn(secret, result.stderr)

    @unittest.skipUnless(os.name == "posix", "POSIX symlink/FIFO fixture")
    def test_unsafe_report_paths_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            real = root / "base.json"
            real.write_bytes(b"[]")
            link = root / "alias"
            link.symlink_to(real)
            device = root / "fifo"
            os.mkfifo(device)
            for path in (root, link, device):
                with self.assertRaises(q.QualityError):
                    q.load_report(str(path), "ruff")

    def test_no_report_references_are_opened(self) -> None:
        doc = sarif([sarif_result()])
        doc["runs"][0]["results"][0]["locations"][0]["physicalLocation"]["artifactLocation"] = {
            "uri": "https://invalid.example/should-never-be-fetched"
        }
        with patch("builtins.open", side_effect=AssertionError("unexpected file open")):
            r = q.parse_report(encoded(doc))
            q.compare_reports(r, r)

    @unittest.skipUnless(shutil.which("ruff"), "Ruff not installed on PATH")
    def test_native_ruff_json_and_sarif(self) -> None:
        for fmt in ("json", "sarif"):
            reports = []
            for snippet in (b"import os\n", b"import os\nimport sys\n"):
                p = subprocess.run(
                    ["ruff", "check", "--isolated", "--no-cache", "--select", "F401",
                     "--output-format", fmt, "--stdin-filename", "fixture.py", "-"],
                    input=snippet, capture_output=True, timeout=15,
                )
                self.assertEqual(p.returncode, 1, p.stderr)
                reports.append(q.parse_report(p.stdout))
            report = q.compare_reports(*reports)
            self.assertEqual(report["counts"]["same_at_location"], 1)
            self.assertEqual(report["counts"]["only_in_candidate"], 1)

    def test_python39_grammar(self) -> None:
        ast.parse(Path(q.__file__).read_text(encoding="utf-8"), feature_version=(3, 9))


if __name__ == "__main__":
    unittest.main()
