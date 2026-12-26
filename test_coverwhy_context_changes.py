"""Exact recorded change-context arithmetic, identity and CLI safety tests."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from typing import Optional

import coverwhy_context_changes as context


ROOT = Path(__file__).resolve().parent
EXAMPLES = ROOT / "examples/context-changes"
PATCH = (EXAMPLES / "change.patch").read_bytes()
MANIFEST = json.loads((EXAMPLES / "context.json").read_text(encoding="utf-8"))
CANARY = "PRIVATE_CONTEXT_CANARY_A031"


def run_manifest(data: dict, patch: bytes = PATCH, **kwargs: object) -> dict:
    return context.correlate(patch, context.parse_manifest(json.dumps(data).encode()), **kwargs)  # type: ignore[arg-type]


def by_record(report: dict, report_slot: int, record_slot: int) -> dict:
    return next(row for row in report["findings"] if
                (row["report_slot"], row["record_slot"]) == (report_slot, record_slot))


def one_file_manifest(patch: bytes, base: Optional[str], head: Optional[str], *, side: str = "head") -> dict:
    data = deepcopy(MANIFEST)
    data["patch_sha256"] = hashlib.sha256(patch).hexdigest()
    data["files"] = [{"id": "one", "base_path": base, "head_path": head, "module_id": None, "identity_attested": True}]
    data["reports"] = [{
        "id": "local-lint", "domain": "lint", "scope": data["scope"],
        "base_revision": data["base_revision"], "head_revision": data["head_revision"], "complete": True,
        "bindings": [{"source_ref": "opaque-1", "file_id": "one", "side": side,
                      "recorded_path": base if side == "base" else head,
                      "identity_attested": True, "line_coordinates_attested": True}],
        "findings": [{"id": "one", "state": "observed", "location_ref": "opaque-1", "start_line": 2, "end_line": 2}],
    }]
    return data


class ParsingTests(unittest.TestCase):
    def test_actual_native_git_example_manifest(self) -> None:
        manifest = context.parse_manifest((EXAMPLES / "context.json").read_bytes())
        self.assertEqual(len(manifest.files), 6)
        self.assertEqual(len(manifest.reports), 4)
        self.assertEqual(manifest.patch_sha256, hashlib.sha256(PATCH).hexdigest())
        self.assertTrue(manifest.patch_complete)

    def test_duplicate_json_keys_noninteger_and_unsupported_fields(self) -> None:
        raw = json.dumps(MANIFEST).encode()
        invalid = [
            raw.replace(b'"schema": "coverwhy-change-context-v1"',
                        b'"schema": "coverwhy-change-context-v1", "schema": "other"', 1),
            raw.replace(b'"start_line": 4', b'"start_line": 4.0', 1),
            raw.replace(b'"start_line": 4', b'"start_line": NaN', 1),
            raw.replace(b'"start_line": 4', b'"start_line": 999999999999999999999999999', 1),
            raw.replace(b'"start_line": 4', b'"start_line": true', 1),
            raw.replace(b'"start_line": 4', b'"start_line": -1', 1),
            raw.replace(b'"patch_complete": true', b'"patch_complete": 1', 1),
            raw.replace(b'"patch_complete": true', b'"patch_complete": true, "raw_message": "' + CANARY.encode() + b'"', 1),
            b"{}", b"[]", b"\xff", b"{" + b'[' * 50000,
        ]
        for index, data in enumerate(invalid):
            with self.subTest(index=index), self.assertRaises(context.ContextInputError) as caught:
                context.parse_manifest(data)
            self.assertNotIn(CANARY, str(caught.exception))

    def test_invalid_path_and_line_range(self) -> None:
        for path in ("../private.py", "/private.py", "C:/private.py", "a\\b", "a//b",
                     "a/./b", "a\x00b", "a\u202eb", "a\ud800"):
            data = deepcopy(MANIFEST)
            data["files"][0]["head_path"] = path
            with self.subTest(path=repr(path)), self.assertRaises(context.ContextInputError):
                context.parse_manifest(json.dumps(data).encode())
        for start, end, ref in ((0, 1, "alias-1"), (5, 4, "alias-1"), (None, 4, "alias-1"),
                                (1, None, "alias-1"), (1, 2, None), (True, 2, "alias-1")):
            data = deepcopy(MANIFEST)
            finding = data["reports"][0]["findings"][0]
            finding.update(start_line=start, end_line=end, location_ref=ref)
            with self.subTest(start=start,end=end,ref=ref), self.assertRaises(context.ContextInputError):
                context.parse_manifest(json.dumps(data).encode())

    def test_duplicate_ids_or_same_side_path_collision_rejected(self) -> None:
        for kind in ("file-id", "file-path", "report", "binding", "finding"):
            data = deepcopy(MANIFEST)
            if kind == "file-id":
                data["files"][1]["id"] = data["files"][0]["id"]
            elif kind == "file-path":
                data["files"][1]["head_path"] = data["files"][0]["head_path"]
            elif kind == "report":
                data["reports"][1]["id"] = data["reports"][0]["id"]
            elif kind == "binding":
                data["reports"][0]["bindings"].append(deepcopy(data["reports"][0]["bindings"][0]))
            else:
                data["reports"][0]["findings"].append(deepcopy(data["reports"][0]["findings"][0]))
            with self.subTest(kind=kind), self.assertRaises(context.ContextInputError):
                context.parse_manifest(json.dumps(data).encode())

    def test_bounds_on_records_nodes_bytes_and_unique_files(self) -> None:
        raw = json.dumps(MANIFEST).encode()
        for constant, limit in (("MAX_MANIFEST_BYTES", 100), ("MAX_JSON_DEPTH", 2), ("MAX_JSON_TOKENS", 5),
                                ("MAX_REPORTS", 1), ("MAX_FILES", 1), ("MAX_BINDINGS", 2), ("MAX_FINDINGS", 4)):
            with self.subTest(constant=constant), mock.patch.object(context, constant, limit), self.assertRaises(context.ContextInputError):
                context.parse_manifest(raw)
        with self.assertRaises(context.ContextInputError):
            context.correlate(PATCH, context.parse_manifest(raw), top=201)

    def test_regular_file_only_and_private_io_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            good = root / "patch"
            good.write_bytes(PATCH)
            self.assertEqual(context._read_regular(str(good), len(PATCH)), PATCH)
            for name in ("https://example.invalid/private", r"\\host\share\file", "-", str(root), str(root / CANARY)):
                with self.subTest(name=name), self.assertRaises(context.ContextInputError) as caught:
                    context._read_regular(name, len(PATCH))
                self.assertNotIn(CANARY, str(caught.exception))
            with self.assertRaises(context.ContextInputError):
                context._read_regular(str(good), len(PATCH) - 1)
            link = root / "link"
            try:
                link.symlink_to(good)
            except OSError:
                import stat
                fake = mock.Mock(st_mode=stat.S_IFLNK, st_file_attributes=0)
                with mock.patch.object(context.os, "lstat", return_value=fake), self.assertRaises(context.ContextInputError):
                    context._read_regular(str(link), len(PATCH))
            else:
                with self.assertRaises(context.ContextInputError):
                    context._read_regular(str(link), len(PATCH))


class CorrelationTests(unittest.TestCase):
    def test_actual_native_git_example_exact_counts(self) -> None:
        result = run_manifest(MANIFEST)
        self.assertEqual(result["scope_status"], "caller_attested_declarations_match")
        self.assertEqual(result["patch_digest_status"], "matched_declared_digest")
        self.assertEqual(result["relationship_counts"], {
            "changed_file_line_unavailable": 1, "changed_file_only": 1, "changed_lines_overlap": 5,
            "outside_recorded_changed_files": 1, "unknown": 2,
        })
        match = by_record(result, 1, 1)
        self.assertEqual(match["overlap_line_count"], 2)
        self.assertEqual(match["recorded_patch_kind"], "modify")
        for item in match["overlap_ranges"]:
            self.assertTrue(PATCH.splitlines()[item["patch_hunk_line"] - 1].startswith(b"@@"))
        context_line = by_record(result, 1, 2)
        self.assertEqual(context_line["overlap_line_count"], 0)
        self.assertEqual(context_line["relationship"], "changed_file_only")
        resolved = by_record(result, 1, 3)
        self.assertEqual(resolved["side"], "base")
        self.assertEqual(resolved["overlap_line_count"], 1)
        self.assertEqual(by_record(result, 1, 4)["relationship"], "outside_recorded_changed_files")
        self.assertEqual(by_record(result, 1, 5)["relationship"], "unknown")
        self.assertEqual(by_record(result, 2, 1)["recorded_patch_kind"], "rename")
        self.assertEqual(by_record(result, 3, 1)["relationship"], "changed_file_line_unavailable")
        self.assertEqual(by_record(result, 3, 2)["recorded_patch_kind"], "create")
        self.assertEqual(by_record(result, 4, 1)["relationship"], "unknown")
        self.assertTrue(result["advisory_only"])

    def test_local_alias_equal_across_reports_never_creates_file_join(self) -> None:
        data = deepcopy(MANIFEST)
        data["reports"][1]["findings"] = data["reports"][1]["findings"][:1]
        result = run_manifest(data)
        self.assertEqual(by_record(result, 1, 1)["file_slot"], 1)
        self.assertEqual(by_record(result, 2, 1)["file_slot"], 2)
        self.assertEqual(result["file_cooccurrence"]["observed_groups"], 0)
        # This module association is real declared evidence, not an alias join.
        group = next(g for g in result["module_cooccurrence"]["rows"] if g["domain_counts"] == {"lint": 2, "typecheck": 1})
        self.assertEqual(group["side"], "head")
        for file in data["files"]:
            file["module_id"] = None
        self.assertEqual(run_manifest(data)["module_cooccurrence"]["observed_groups"], 0)

    def test_different_aliases_with_explicit_mapping_join_once_by_domain_and_side(self) -> None:
        result = run_manifest(MANIFEST)
        group = result["file_cooccurrence"]["rows"][0]
        self.assertEqual(group["domain_counts"], {"lint": 2, "typecheck": 1})
        self.assertEqual(group["evidence_records"], 3)
        self.assertEqual(group["side"], "head")
        self.assertNotIn({"report_slot": 1, "record_slot": 3}, group["references"])  # base-side resolved row
        self.assertNotIn({"report_slot": 4, "record_slot": 1}, group["references"])  # stale report
        self.assertEqual(result["file_cooccurrence"]["observed_groups"], 1)

    def test_opaque_reference_requires_explicit_attestation(self) -> None:
        data = deepcopy(MANIFEST)
        data["reports"][0]["bindings"][0]["recorded_path"] = None
        self.assertEqual(by_record(run_manifest(data), 1, 1)["relationship"], "changed_lines_overlap")
        data["reports"][0]["bindings"][0]["identity_attested"] = False
        row = by_record(run_manifest(data), 1, 1)
        self.assertEqual(row["relationship"], "unknown")
        self.assertIn("binding_identity_not_attested", row["evidence_gaps"])

    def test_path_conflict_no_case_or_prefix_guess(self) -> None:
        for path in ("src/A.py", "elsewhere/a.py"):
            data = deepcopy(MANIFEST)
            data["reports"][0]["bindings"][0]["recorded_path"] = path
            row = by_record(run_manifest(data), 1, 1)
            self.assertEqual(row["relationship"], "unknown")
            self.assertIn("recorded_path_mapping_conflict", row["evidence_gaps"])
            self.assertIsNone(row["file_slot"])

    def test_rename_requires_exact_attested_transition(self) -> None:
        data = deepcopy(MANIFEST)
        data["files"][1]["identity_attested"] = False
        row = by_record(run_manifest(data), 2, 1)
        self.assertEqual(row["relationship"], "unknown")
        self.assertIn("file_identity_not_attested", row["evidence_gaps"])
        data = deepcopy(MANIFEST)
        data["files"][1]["base_path"] = "src/wrong.py"
        row = by_record(run_manifest(data), 2, 1)
        self.assertEqual(row["relationship"], "unknown")
        self.assertIn("unverified_or_conflicting_path_transition", row["evidence_gaps"])
        data["files"][1]["base_path"] = "src/rename_new.py"
        row = by_record(run_manifest(data), 2, 1)
        self.assertEqual(row["relationship"], "unknown")
        self.assertIn("path_lifecycle_or_identity_conflict", row["evidence_gaps"])

    def test_partial_patch_no_overlap_or_absence_never_unrelated(self) -> None:
        data = deepcopy(MANIFEST); data["patch_complete"] = False
        result = run_manifest(data)
        self.assertEqual(by_record(result, 1, 1)["relationship"], "changed_lines_overlap")
        self.assertEqual(by_record(result, 1, 2)["relationship"], "changed_file_line_unavailable")
        self.assertEqual(by_record(result, 1, 4)["relationship"], "patch_scope_unknown")
        self.assertNotIn("outside_recorded_changed_files", result["relationship_counts"])
        self.assertIn("patch_declared_partial", by_record(result, 1, 1)["evidence_gaps"])

    def test_missing_or_conflicting_context_never_cooccurs(self) -> None:
        for changes in ({"scope_attested": False}, {"scope": None}, {"base_revision": None},
                        {"head_revision": MANIFEST["base_revision"]}, {"head_revision": "e" * 64},
                        {"patch_sha256": None}, {"patch_sha256": "0" * 64}):
            with self.subTest(changes=changes):
                data = deepcopy(MANIFEST); data.update(changes)
                result = run_manifest(data)
                self.assertEqual(result["scope_status"], "inconclusive")
                self.assertEqual(result["relationship_counts"], {"unknown": 10})
                self.assertEqual(result["file_cooccurrence"]["observed_groups"], 0)
                self.assertEqual(result["module_cooccurrence"]["observed_groups"], 0)

    def test_report_conflicting_scope_or_revision_and_missing_metadata(self) -> None:
        for changes in ({"scope": "different"}, {"scope": None},
                        {"base_revision": "a" * 40}, {"head_revision": None}):
            data = deepcopy(MANIFEST); data["reports"][0].update(changes)
            result = run_manifest(data)
            self.assertFalse(result["reports"][0]["comparable_declarations"])
            self.assertEqual(by_record(result, 1, 1)["relationship"], "unknown")
            self.assertTrue(by_record(result, 1, 1)["evidence_gaps"])
            self.assertEqual(result["file_cooccurrence"]["observed_groups"], 0)

    def test_partial_report_positive_only_and_unknown_line_coordinates(self) -> None:
        data = deepcopy(MANIFEST)
        data["reports"][0]["complete"] = False
        data["reports"][0]["bindings"][0]["line_coordinates_attested"] = False
        result = run_manifest(data)
        row = by_record(result, 1, 1)
        self.assertEqual(row["relationship"], "changed_file_line_unavailable")
        self.assertIsNone(row["overlap_line_count"])
        self.assertIn("line_coordinates_not_attested", row["evidence_gaps"])
        self.assertIn("report_declared_partial", row["evidence_gaps"])
        self.assertEqual(result["file_cooccurrence"]["observed_groups"], 1)  # explicit file association remains
        data["reports"][0]["findings"][0]["state"] = "resolved"
        self.assertEqual(by_record(run_manifest(data), 1, 1)["relationship"], "unknown")

    def test_pure_deletion_never_marks_candidate_adjacent_line_changed(self) -> None:
        patch = (b"diff --git a/x.py b/x.py\nindex 1111111..2222222 100644\n--- a/x.py\n+++ b/x.py\n"
                 b"@@ -2,2 +2,1 @@\n-removed\n context\n")
        head = run_manifest(one_file_manifest(patch, "x.py", "x.py"), patch)
        self.assertEqual(head["findings"][0]["relationship"], "changed_file_only")
        self.assertEqual(head["findings"][0]["overlap_line_count"], 0)
        base = run_manifest(one_file_manifest(patch, "x.py", "x.py", side="base"), patch)
        self.assertEqual(base["findings"][0]["overlap_line_count"], 1)

    def test_no_newline_markers_and_nonregular_mode_are_not_guessed(self) -> None:
        regular = (b"diff --git a/x.py b/x.py\nindex 1111111..2222222 100644\n--- a/x.py\n+++ b/x.py\n"
                   b"@@ -1 +1 @@\n-old\n\\ No newline at end of file\n+new\n\\ No newline at end of file\n")
        for mode, expected in ((b"100644", "changed_lines_overlap"),
                               (b"120000", "changed_file_line_unavailable")):
            patch = regular.replace(b"100644", mode)
            data = one_file_manifest(patch, "x.py", "x.py")
            data["reports"][0]["findings"][0].update(start_line=1, end_line=1)
            result = run_manifest(data, patch)
            self.assertEqual(result["findings"][0]["relationship"], expected)
            if mode == b"120000":
                self.assertIsNone(result["findings"][0]["overlap_line_count"])
            else:
                self.assertEqual(result["findings"][0]["overlap_line_count"], 1)

    def test_copy_source_unchanged_and_destination_has_no_inferred_line_change(self) -> None:
        patch = (b"diff --git a/src/orig.py b/src/copy.py\nsimilarity index 100%\n"
                 b"copy from src/orig.py\ncopy to src/copy.py\n")
        original = run_manifest(one_file_manifest(patch, "src/orig.py", "src/orig.py"), patch)
        self.assertEqual(original["findings"][0]["relationship"], "outside_recorded_changed_files")
        dest = run_manifest(one_file_manifest(patch, None, "src/copy.py"), patch)
        self.assertEqual(dest["findings"][0]["relationship"], "changed_file_only")
        self.assertEqual(dest["findings"][0]["recorded_patch_kind"], "copy")
        continuity = run_manifest(one_file_manifest(patch, "src/orig.py", "src/copy.py"), patch)
        self.assertEqual(continuity["findings"][0]["relationship"], "unknown")

    def test_explicit_empty_patch_no_history_inference_and_no_record_pass_claim(self) -> None:
        data = one_file_manifest(b"", "x.py", "x.py")
        result = run_manifest(data, b"")
        self.assertEqual(result["findings"][0]["relationship"], "outside_recorded_changed_files")
        self.assertIn("reverted/transient", result["limitations"][0])
        data["reports"][0]["findings"] = []
        result = run_manifest(data, b"")
        self.assertEqual(result["finding_records"], 0)
        self.assertEqual(result["relationship_counts"], {})
        self.assertIn("none supplied", context.render_text(result))
        self.assertTrue(result["advisory_only"])

    def test_default_privacy_opt_in_paths_and_exact_detail_limits(self) -> None:
        data = deepcopy(MANIFEST)
        data["scope"] = CANARY
        for report in data["reports"]:
            report["scope"] = CANARY
        data["reports"][0]["id"] = CANARY + "-report"
        data["reports"][0]["findings"][0]["id"] = CANARY + "-finding"
        default = run_manifest(data)
        text = json.dumps(default) + context.render_text(default)
        self.assertNotIn(CANARY, text)
        self.assertNotIn("src/a.py", text)
        self.assertNotIn(data["head_revision"], text)
        self.assertNotIn(data["patch_sha256"], text)
        with_paths = run_manifest(data, show_paths=True, top=1)
        self.assertIn("src/a.py", context.render_text(with_paths))
        self.assertNotIn(CANARY, context.render_text(with_paths))
        self.assertEqual(with_paths["relationship_counts"], default["relationship_counts"])
        self.assertEqual(with_paths["omitted_finding_rows"], 9)
        self.assertEqual(with_paths["module_cooccurrence"]["omitted_groups"], 1)

    def test_group_references_capped_without_losing_aggregate_counts(self) -> None:
        data = deepcopy(MANIFEST)
        # 20 unique finding IDs in two explicitly mapped domains.
        for slot in (0, 1):
            binding = "alias-1" if slot == 0 else "different-ref"
            data["reports"][slot]["findings"] = [
                {"id": f"record-{i}", "state": "new", "location_ref": binding, "start_line": 4, "end_line": 4}
                for i in range(10)
            ]
        group = run_manifest(data, top=1)["file_cooccurrence"]["rows"][0]
        self.assertEqual(group["domain_counts"], {"lint": 10, "typecheck": 10})
        self.assertEqual(len(group["references"]), 8)
        self.assertEqual(group["omitted_references"], 12)

    def test_independent_range_index_arithmetic_oracle(self) -> None:
        rng = random.Random(834)
        for _ in range(100):
            selected = sorted(rng.sample(range(1, 250), 70))
            intervals = [context.Interval(pos, pos, idx + 1) for idx, pos in enumerate(selected)]
            index = context.RangeIndex(intervals)
            start, end = sorted(rng.sample(range(1, 251), 2))
            expected = [pos for pos in selected if start <= pos <= end]
            count, ranges, refs = index.overlap(start, end)
            self.assertEqual(count, len(expected))
            self.assertEqual(ranges, len(expected))
            self.assertEqual([item["start_line"] for item in refs], expected[:context.MAX_REFERENCES])
        index = context.RangeIndex([context.Interval(2, 12, 1), context.Interval(20, 30, 2)])
        self.assertEqual(index.overlap(5, 24)[:2], (13, 2))

    def test_no_source_file_access_during_pure_correlation(self) -> None:
        parsed = context.parse_manifest(json.dumps(MANIFEST).encode())
        with mock.patch("builtins.open", side_effect=AssertionError), mock.patch.object(Path, "open", side_effect=AssertionError):
            result = context.correlate(PATCH, parsed)
        self.assertEqual(result["finding_records"], 10)


class CliTests(unittest.TestCase):
    def invoke(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, "-m", "coverwhy_context_changes", *args], cwd=ROOT,
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20)

    def test_actual_cli_example_and_advisory_exit(self) -> None:
        result = self.invoke(str(EXAMPLES / "change.patch"), str(EXAMPLES / "context.json"), "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["relationship_counts"]["changed_lines_overlap"], 5)
        self.assertTrue(report["advisory_only"])
        self.assertNotIn("src/a.py", result.stdout)
        text = self.invoke(str(EXAMPLES / "change.patch"), str(EXAMPLES / "context.json"), "--show-paths")
        self.assertEqual(text.returncode, 0)
        self.assertIn("src/a.py", text.stdout)

    def test_invalid_input_and_argv_never_echo_private_content(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / CANARY
            file.write_text(CANARY, encoding="utf-8")
            for args in ((str(file), str(EXAMPLES / "context.json"), "--json"),
                         (str(EXAMPLES / "change.patch"), str(file), "--json"),
                         (str(file), str(file), CANARY),
                         (str(file), str(file), "--top", CANARY)):
                with self.subTest(args=args):
                    result = self.invoke(*args)
                    self.assertEqual(result.returncode, 2)
                    self.assertNotIn(CANARY, result.stdout + result.stderr)
                    self.assertNotIn("Traceback", result.stderr)

    def test_native_closed_pipe_exits_cleanly(self) -> None:
        with subprocess.Popen([sys.executable, "-m", "coverwhy_context_changes", str(EXAMPLES / "change.patch"),
                               str(EXAMPLES / "context.json"), "--json"], cwd=ROOT,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            assert proc.stdout is not None
            proc.stdout.close()
            proc.stdout = None
            _, err = proc.communicate(timeout=20)
            self.assertEqual(proc.returncode, 0, err)
            self.assertNotIn(b"Traceback", err)


if __name__ == "__main__":
    unittest.main()
