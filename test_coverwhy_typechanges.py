"""Native mypy, Pyright-shaped fixtures, type debt and completion contracts."""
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

import coverwhy_quality as quality
import coverwhy_typechanges as types

HERE = Path(__file__).resolve().parent


def mypy_record(line=1, *, code="assignment", severity="error", path="src/example.py",
                column=0, message="private type detail"):
    return {"file": path, "line": line, "column": column, "end_line": line,
            "end_column": column+3, "message": message, "hint": None,
            "code": code, "severity": severity}


def mypy_report(*entries, exit=1, version=None):
    data = "\n".join(json.dumps(entry) for entry in entries).encode()
    return types.parse_type_report(data, "mypy", exit_code=exit, version=version)


def pyright_record(line=0, *, code="reportAssignmentType", severity="error",
                   path="/workspace/app.py", column=0):
    return {
        "file": path, "severity": severity, "message": "sensitive type detail",
        "range": {"start": {"line": line, "character": column},
                  "end": {"line": line, "character": column + 3}},
        "rule": code,
    }


def pyright_doc(*entries, files=2, version="1.1.500"):
    return {
        "version": version, "generalDiagnostics": list(entries),
        "summary": {
            "filesAnalyzed": files,
            "errorCount": sum(e["severity"] == "error" for e in entries),
            "warningCount": sum(e["severity"] == "warning" for e in entries),
            "informationCount": sum(e["severity"] == "information" for e in entries),
            "timeInSec": 0.1,
        },
    }


def parse_pyright(doc, exit=1):
    return types.parse_type_report(json.dumps(doc).encode(), "pyright", exit_code=exit)


class ParseTests(unittest.TestCase):
    def test_mypy_ndjson_coordinates_and_notes(self):
        report = mypy_report(
            mypy_record(3, column=0), mypy_record(4, code=None, severity="note"),
            mypy_record(7, code="no-untyped-def"), exit=1,
        )
        self.assertEqual([f.line for f in report.errors], [3, 7])
        self.assertEqual(report.inventory.findings[0].column, 1)
        self.assertEqual(report.inventory.findings[0].end_column, 4)
        self.assertEqual([f.ref for f in report.errors], [1, 3])
        r = types.compare_type_reports(report, report)
        self.assertEqual(r["base"]["note_records"], 1)
        self.assertEqual(r["base"]["error_categories"]["annotation_or_unknown_type"], 1)
        self.assertEqual(r["counts"]["same_at_location"], 2)

    def test_empty_mypy_has_no_machine_completion_evidence(self):
        unknown = mypy_report(exit=None)
        success = mypy_report(exit=0)
        r = types.compare_type_reports(unknown, success, confirm_comparable=True, max_new_errors=0)
        self.assertEqual(r["base"]["execution_observation"], "completion_unverified")
        self.assertEqual(r["candidate"]["execution_observation"], "recorded_completed_no_errors")
        self.assertEqual(r["budget"]["status"], "inconclusive")

    def test_mypy_strict_ndjson_schema_and_duplicate_json(self):
        bad = [
            b"Success: no issues found", b"\xff", b'{"file":"a","file":"b"}',
            json.dumps(dict(mypy_record(), column=True)).encode(),
            json.dumps(dict(mypy_record(), severity="other")).encode(),
            json.dumps(dict(mypy_record(), line=0)).encode(),
            json.dumps(dict(mypy_record(), line=-1, column=0)).encode(),
            json.dumps(dict(mypy_record(), end_line=0)).encode(),
        ]
        for data in bad:
            with self.subTest(data=data[:50]), self.assertRaises(quality.QualityError):
                types.parse_type_report(data, "mypy")

    def test_mypy_crlf_missing_coordinates_and_bom(self):
        entry = mypy_record()
        entry.update(line=-1, column=-1, end_line=None, end_column=None)
        data = b"\xef\xbb\xbf" + json.dumps(entry).encode() + b"\r\n"
        r = types.parse_type_report(data, "mypy")
        self.assertIsNone(r.errors[0].line)
        self.assertIsNone(r.errors[0].column)

    def test_pyright_summary_and_zero_based_positions(self):
        doc = pyright_doc(pyright_record(2), pyright_record(3, severity="warning"),
                          pyright_record(5, severity="information"))
        report = parse_pyright(doc)
        self.assertEqual(report.files_analyzed, 2)
        self.assertEqual(report.errors[0].line, 3)
        self.assertEqual(report.errors[0].column, 1)
        self.assertEqual(report.inventory.findings[2].level, "info")
        out = types.compare_type_reports(report, report)
        self.assertEqual(out["base"]["information_records"], 1)
        self.assertEqual(out["base"]["warning_records"], 1)
        self.assertEqual(out["counts"]["same_at_location"], 1)

    def test_pyright_strict_count_range_severity_version(self):
        doc = pyright_doc(pyright_record())
        changes = []
        for mutate in (
            lambda d: d["summary"].update(errorCount=2),
            lambda d: d["summary"].update(filesAnalyzed=True),
            lambda d: d["generalDiagnostics"][0].update(severity="fatal"),
            lambda d: d["generalDiagnostics"][0]["range"]["start"].update(line=-1),
            lambda d: d["generalDiagnostics"][0]["range"]["end"].update(character=-1),
            lambda d: d["generalDiagnostics"][0]["range"]["start"].update(character=5),
            lambda d: d.pop("summary"),
            lambda d: d.pop("version"),
        ):
            bad = copy.deepcopy(doc)
            mutate(bad)
            changes.append(bad)
        for bad in changes:
            with self.subTest(bad=bad), self.assertRaises(quality.QualityError):
                parse_pyright(bad)
        with self.assertRaises(quality.QualityError):
            types.parse_type_report(json.dumps(doc).encode(), "pyright", version="other")

    def test_limits_strict_bounded_line_records(self):
        raw = json.dumps(mypy_record()).encode()
        with patch.object(types, "MAX_RECORDS", 1), self.assertRaises(quality.QualityError):
            types.parse_type_report(raw + b"\n" + raw, "mypy")
        with patch.object(types, "MAX_LINE_BYTES", 5), self.assertRaises(quality.QualityError):
            types.parse_type_report(raw, "mypy")
        with patch.object(types, "MAX_BYTES", 5), self.assertRaises(quality.QualityError):
            types.parse_type_report(raw, "mypy")
        with patch.object(types, "MAX_PYRIGHT_STRUCTURAL_TOKENS", 3), self.assertRaises(quality.QualityError):
            types.parse_type_report(json.dumps(pyright_doc(pyright_record())).encode(), "pyright")


class ComparisonTests(unittest.TestCase):
    def test_error_only_debt_shifts_duplicates_and_warnings(self):
        a = mypy_report(mypy_record(1), mypy_record(2, code="arg-type"),
                        mypy_record(8, code="name-defined"), mypy_record(8, code="name-defined"))
        b = mypy_report(mypy_record(1), mypy_record(3, code="arg-type"),
                        mypy_record(8, code="name-defined"), mypy_record(9, code="return-value"),
                        mypy_record(10, code="foo", severity="note"))
        r = types.compare_type_reports(a, b, confirm_comparable=True, max_new_errors=2)
        self.assertEqual(r["counts"]["same_at_location"], 1)
        self.assertEqual(r["counts"]["ambiguous_groups"], 2)
        self.assertEqual(r["counts"]["only_in_candidate"], 1)
        self.assertEqual(r["candidate"]["note_records"], 1)
        self.assertEqual(r["budget"]["status"], "inconclusive")

    def test_same_location_different_code_possible_replacement(self):
        a = mypy_report(mypy_record(code="assignment"))
        b = mypy_report(mypy_record(code="no-untyped-def"))
        r = types.compare_type_reports(a, b, confirm_comparable=True, max_new_errors=0)
        self.assertEqual(r["code_transition_count"], 1)
        self.assertEqual(r["code_transitions_at_same_location"][0]["base_category"], "type_constraint")
        self.assertEqual(r["code_transitions_at_same_location"][0]["candidate_category"],
                         "annotation_or_unknown_type")
        self.assertEqual(r["budget"]["status"], "inconclusive")
        self.assertNotIn("no-untyped-def", json.dumps(r))
        local = types.compare_type_reports(a, b, show_paths=True, show_rules=True)
        self.assertEqual(local["code_transitions_at_same_location"][0]["candidate_code"], "no-untyped-def")
        self.assertNotIn("private type detail", json.dumps(local))

    def test_import_information_and_syntax_are_incomplete(self):
        for code, category in (("import-not-found", "missing_type_information"),
                               ("syntax", "syntax_or_check_blocker"),
                               (None, "syntax_or_check_blocker")):
            r = mypy_report(mypy_record(code=code))
            out = types.compare_type_reports(r, r, confirm_comparable=True, max_new_errors=0)
            self.assertFalse(out["base"]["eligibility_for_attested_budget"])
            self.assertEqual(out["base"]["error_categories"][category], 1)
            self.assertEqual(out["budget"]["status"], "inconclusive")

    def test_completion_conflict_failed_and_pyright_zero_files(self):
        for recs, exit, status in (
            ([], 1, "recorded_status_conflicts_with_error_inventory"),
            ([mypy_record()], 0, "recorded_status_conflicts_with_error_inventory"),
            ([], 2, "recorded_check_failed_or_interrupted"),
        ):
            a = mypy_report(*recs, exit=exit)
            out = types.compare_type_reports(a, a, confirm_comparable=True, max_new_errors=0)
            self.assertEqual(out["base"]["execution_observation"], status)
            self.assertEqual(out["budget"]["status"], "inconclusive")
        zero = parse_pyright(pyright_doc(files=0), exit=0)
        out = types.compare_type_reports(zero, zero, confirm_comparable=True, max_new_errors=0)
        self.assertIn("pyright_reported_zero_files", out["base"]["caveats"])
        self.assertEqual(out["budget"]["status"], "inconclusive")

    def test_budget_only_under_attested_complete_records(self):
        a = mypy_report(exit=0)
        b = mypy_report(mypy_record())
        self.assertEqual(types.compare_type_reports(a, b, max_new_errors=0)["budget"]["status"],
                         "inconclusive")
        r = types.compare_type_reports(a, b, max_new_errors=0, confirm_comparable=True)
        self.assertEqual(r["budget"]["status"], "exceeds_budget")
        self.assertEqual(r["budget"]["basis"], 1)
        self.assertEqual(types.compare_type_reports(a, b, max_new_errors=1,
                         confirm_comparable=True)["budget"]["status"], "within_budget")

    def test_pyright_file_count_changes_and_known_version_mismatch(self):
        a = parse_pyright(pyright_doc(files=2), exit=0)
        b = parse_pyright(pyright_doc(pyright_record(), files=3))
        r = types.compare_type_reports(a, b, confirm_comparable=True, max_new_errors=0)
        self.assertIn("pyright_reported_file_count_changed", r["comparability_limits"])
        self.assertEqual(r["budget"]["status"], "inconclusive")
        b = parse_pyright(pyright_doc(pyright_record(), version="1.2"))
        r = types.compare_type_reports(a, b, confirm_comparable=True, max_new_errors=0)
        self.assertFalse(r["identity_comparison_performed"])
        self.assertIsNone(r["counts"])

    def test_cross_producer_api_disallows_identity_and_rule_trends(self):
        a, b = mypy_report(mypy_record()), parse_pyright(pyright_doc(pyright_record()))
        r = types.compare_type_reports(a, b, confirm_comparable=True, max_new_errors=0)
        self.assertFalse(r["identity_comparison_performed"])
        self.assertEqual(r["error_category_trends"], [])
        self.assertEqual(r["budget"]["status"], "inconclusive")

    def test_privacy_and_determinism(self):
        a = mypy_report(exit=0)
        b = mypy_report(mypy_record(path="/hidden-customer-project.py", code="private-code",
                                    message="private-exact-type-message"))
        r = types.compare_type_reports(a, b)
        self.assertEqual(r, types.compare_type_reports(a, b))
        for secret in ("hidden-customer-project", "private-code", "private-exact-type-message"):
            self.assertNotIn(secret, json.dumps(r))
        visible = json.dumps(types.compare_type_reports(a, b, show_paths=True, show_rules=True))
        self.assertIn("hidden-customer-project", visible)
        self.assertIn("private-code", visible)
        self.assertNotIn("private-exact-type-message", visible)


class CliTests(unittest.TestCase):
    def cli(self, args, data=b""):
        return subprocess.run([sys.executable, "-B", "-m", "coverwhy_typechanges", *args],
                              cwd=HERE, input=data, capture_output=True, timeout=20)

    def test_cli_advisory_zero_exit_private_output(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder) / "base.jsonl"
            base.write_bytes(b"")
            candidate = json.dumps(mypy_record(path="/sensitive/path.py")).encode()
            for flags in ([], ["--json"]):
                result = self.cli([str(base), "-", "--format", "mypy", "--base-exit-code", "0",
                                   "--candidate-exit-code", "1", "--confirm-comparable",
                                   "--max-new-errors", "0", *flags], candidate)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(b"exceeds_budget", result.stdout)
                self.assertNotIn(b"/sensitive/path.py", result.stdout)
                self.assertNotIn(b"private type detail", result.stdout)

    def test_invalid_input_no_leak_or_partial_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "private-absent-path"
            p = self.cli([str(path), "-", "--format", "mypy"], b"")
            self.assertEqual(p.returncode, 2)
            self.assertFalse(p.stdout)
            self.assertNotIn(b"private-absent-path", p.stderr)
            self.assertNotIn(b"Traceback", p.stderr)

    @unittest.skipUnless(os.name == "posix", "POSIX regular-file checks")
    def test_symlink_fifo_and_directory_denied(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "file.json"
            path.write_bytes(b"")
            link = root / "link"
            link.symlink_to(path)
            fifo = root / "fifo"
            os.mkfifo(fifo)
            for invalid in (root, link, fifo):
                with self.assertRaises(quality.QualityError):
                    types._read(str(invalid))

    @unittest.skipUnless(shutil.which("mypy"), "mypy not installed on PATH")
    def test_actual_local_mypy_json_reports(self):
        tool = shutil.which("mypy")
        help_output = subprocess.run([tool, "--help"], capture_output=True, timeout=10)
        if b"--output" not in help_output.stdout:
            self.skipTest("installed mypy lacks structured output option")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            config = root / "mypy.ini"
            config.write_text("[mypy]\n", encoding="utf-8")
            source = root / "fixture.py"
            reports = []
            for text in ('x: int = "wrong"\n', 'x: int = "wrong"\ny: str = 3\n', "x: int = 3\n"):
                source.write_text(text, encoding="utf-8")
                args = [tool, "--output", "json", "--strict", "--no-incremental",
                        "--cache-dir", str(root / "cache"), "--config-file", str(config), str(source)]
                p = subprocess.run(args, cwd=root, capture_output=True, timeout=30)
                reports.append(types.parse_type_report(p.stdout, "mypy", exit_code=p.returncode))
        self.assertEqual([len(r.errors) for r in reports], [1, 2, 0])
        r = types.compare_type_reports(reports[0], reports[1], confirm_comparable=True, max_new_errors=0)
        self.assertEqual(r["counts"]["only_in_candidate"], 1)
        self.assertEqual(r["budget"]["status"], "exceeds_budget")
        self.assertEqual(types.compare_type_reports(reports[-1], reports[-1])["base"]["execution_observation"],
                         "recorded_completed_no_errors")

    def test_python39_grammar(self):
        ast.parse(Path(types.__file__).read_text(encoding="utf-8"), feature_version=(3, 9))


if __name__ == "__main__":
    unittest.main()
