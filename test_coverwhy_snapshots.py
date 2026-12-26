"""Generated config/snapshot fixtures and adversarial input contracts."""
from __future__ import annotations

import ast
import dataclasses
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import coverwhy_snapshots as snap

HERE = Path(__file__).resolve().parent


def encoded(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=True).encode()


def compare(a, b, **kwargs):
    return snap.compare_json(snap.parse_json(encoded(a)), snap.parse_json(encoded(b)), **kwargs)


class JsonTests(unittest.TestCase):
    def test_generated_dataclass_snapshot_and_exact_numeric_semantics(self):
        @dataclasses.dataclass
        class Build:
            revision: str
            retries: int
            flags: dict
            outputs: list

        a = dataclasses.asdict(Build("abcd", 4, {"trace": True, "debug": False}, ["api", "cli"]))
        b = {key: a[key] for key in reversed(list(a))}
        b["flags"] = {"debug": False, "trace": True}
        self.assertEqual(compare(a, b)["status"], "identical")
        a = snap.parse_json(b'[9007199254740993, 1.00, -0, 1e-900, true]')
        b = snap.parse_json(b'[9007199254740992, 1e0, 0.0, 0, 1]')
        r = snap.compare_json(a, b)
        self.assertEqual(r["counts"]["value_changed"], 2)
        self.assertEqual(r["counts"]["type_changed"], 1)

    def test_structural_boundary_counting(self):
        old = {"count": 3, "old": {"deep": {"nested": "private"}}, "type": None,
               "sequence": [1, 2, 3], "stable": "abc"}
        new = {"count": 4, "created": [1, 2, 3], "type": [],
               "sequence": [1, 7], "stable": "abc"}
        r = compare(old, new, show_paths=True)
        self.assertEqual(r["counts"], {
            "key_added": 1, "key_removed": 1, "array_item_added": 0,
            "array_item_removed": 1, "type_changed": 1, "value_changed": 2,
        })
        self.assertEqual(r["structural_changes"], 4)
        rows = {row["pointer"]: row for row in r["changes"]}
        self.assertEqual(rows["/old"]["category"], "key_removed")
        self.assertIsNone(rows["/sequence/2"]["candidate_type"])
        self.assertEqual(rows["/type"]["base_type"], "null")
        self.assertNotIn("private", json.dumps(r["changes"]))

    def test_positional_arrays_top_level_scalars(self):
        r = compare([1, 2], [0, 1, 2])
        self.assertEqual(r["counts"]["value_changed"], 2)
        self.assertEqual(r["counts"]["array_item_added"], 1)
        r = compare(True, 1, show_paths=True)
        self.assertEqual(r["changes"][0]["pointer"], "")
        self.assertEqual(r["counts"]["type_changed"], 1)
        self.assertEqual(compare(None, None)["status"], "identical")

    def test_literal_escaped_masks_and_changed_values(self):
        a = {"time": 5, "nested": {"a/b": {"~key": "old"}, "*": 8}, "": "a", "real": 3}
        b = {"time": 6, "nested": {"a/b": {"~key": "new"}, "*": 9}, "": "b", "real": 3}
        r = compare(a, b, masks=["/time", "/nested/a~1b/~0key", "/nested/*", "/"], show_paths=True)
        self.assertEqual(r["status"], "equal_after_masks")
        self.assertEqual(r["mask_requested"], 4)
        self.assertEqual(r["mask_applied"], 4)
        self.assertEqual(r["masked_changed_values"], 4)
        self.assertEqual(r["value_changes"], 0)
        self.assertEqual({row["pointer"] for row in r["mask_results"]},
                         {"/time", "/nested/a~1b/~0key", "/nested/*", "/"})

    def test_mask_scope_mismatch_does_not_hide_structure(self):
        a = {"removed": 1, "wrongtype": 1, "compound": {"a": 1}, "scalar": 1, "arr": [1]}
        b = {"added": 7, "wrongtype": True, "compound": {"a": 2}, "scalar": 1, "arr": {"0": 3}}
        r = compare(a, b, masks=["/removed", "/added", "/wrongtype", "/compound",
                                 "/scalar", "/missing", "/arr/0"], show_paths=True,
                    max_structural_changes=100)
        self.assertEqual({x["pointer"]: x["status"] for x in r["mask_results"]}, {
            "/removed": "missing_in_candidate", "/added": "missing_in_base",
            "/wrongtype": "type_changed", "/compound": "non_scalar_target",
            "/scalar": "masked_equal", "/missing": "missing_in_both",
            "/arr/0": "ancestor_type_changed",
        })
        self.assertFalse(r["mask_scope_complete"])
        self.assertEqual(r["mask_applied"], 1)
        self.assertEqual(r["structural_changes"], 4)
        self.assertEqual(r["value_changes"], 1)
        self.assertEqual(r["budget"]["status"], "inconclusive")

    def test_bad_duplicate_overlapping_pointers(self):
        a = {"x": [1]}
        for masks in ([""], ["x"], ["/x/~2"], ["/x/0", "/x/0"], ["/x", "/x/0"], ["/x/~"]):
            with self.subTest(masks=masks), self.assertRaises(snap.SnapshotError):
                compare(a, a, masks=masks)
        r = compare(a, {"x": [2]}, masks=["/x/00"])
        self.assertEqual(r["mask_results"][0]["status"], "missing_in_both")
        self.assertEqual(r["value_changes"], 1)
        self.assertEqual(compare(a, a, masks=["/missing"])["status"], "equal_with_unapplied_masks")

    def test_missing_not_null(self):
        r = compare({"x": None}, {}, masks=["/x"])
        self.assertEqual(r["mask_results"][0]["status"], "missing_in_candidate")
        self.assertEqual(r["counts"]["key_removed"], 1)

    def test_privacy_never_include_values(self):
        a = {"sensitive-key-name": "first-private-value"}
        b = {"sensitive-key-name": "second-private-value", "another-private": 4}
        r = json.dumps(compare(a, b, masks=["/sensitive-key-name"]))
        for text in ("sensitive-key-name", "another-private", "first-private-value", "second-private-value"):
            self.assertNotIn(text, r)
        private = json.dumps(compare(a, b, show_paths=True))
        self.assertIn("sensitive-key-name", private)
        self.assertNotIn("first-private-value", private)
        self.assertNotIn("second-private-value", private)

    def test_bad_json_duplicates_surrogates_numbers(self):
        for malformed in (
            b'{"a":1,"a":2}', b'{"nested":{"a":1,"a":2}}', b'{"a":NaN}',
            b'[Infinity]', b'[1e999999]', b'[1e-999999]', b'["\\ud800"]',
            b'{"\\udc00":1}', b'[[[', b'\xff', b'{} true',
            b'1' * 300, b'[' * 70 + b']' * 70,
        ):
            with self.subTest(malformed=malformed[:30]), self.assertRaises(snap.SnapshotError):
                snap.parse_json(malformed)

    def test_limits_predecode_and_detail_counts(self):
        with patch.object(snap, "MAX_NODES", 4):
            with self.assertRaises(snap.SnapshotError):
                snap.parse_json(b"[" + b"0," * 20 + b"0]")
            with self.assertRaises(snap.SnapshotError):
                snap.parse_json(b"[1,2,3,4]")
            self.assertEqual(snap.parse_json(b"[1,2,3]").nodes, 4)
        with patch.object(snap, "MAX_BYTES", 4), self.assertRaises(snap.SnapshotError):
            snap.parse_json(b"[1,2]")
        with patch.object(snap, "MAX_ROWS", 3):
            r = compare({}, {str(i): i for i in range(30)}, max_structural_changes=2)
        self.assertEqual(r["structural_changes"], 30)
        self.assertEqual(len(r["changes"]), 3)
        self.assertEqual(r["omitted_change_rows"], 27)
        self.assertEqual(r["budget"]["status"], "exceeds_budget")

    def test_deterministic_rows_and_long_path_views(self):
        a = {"z": 1, "a/b": 2, "m": {"~raw": 1}}
        b = {"m": {"~raw": 3}, "z": 2, "a/b": 5}
        one = compare(a, b, show_paths=True)
        self.assertEqual(one, compare(dict(reversed(list(a.items()))), b, show_paths=True))
        self.assertEqual([x["pointer"] for x in one["changes"]], ["/a~1b", "/m/~0raw", "/z"])
        with patch.object(snap, "MAX_POINTER_CHARS", 2):
            r = compare({"long-key": 1}, {"long-key": 2}, show_paths=True)
        self.assertTrue(r["changes"][0]["pointer_omitted"])
        self.assertEqual(r["omitted_long_path_views"], 1)


class DotenvTests(unittest.TestCase):
    def test_generated_deployment_template_keys_and_locations(self):
        old = (
            "# local application config\nexport APP_MODE = development\n"
            "API_URL=https://example.invalid/api#fragment\n"
            "KEY=\"multi\nFAKE_KEY=not-an-assignment\nend\" # comment\n"
            "OLD_KEY='old-value'\n"
        ).encode()
        new = (
            "# release template\nexport APP_MODE=production\n"
            "API_URL=https://example.invalid/v2\n"
            "KEY='another\nNOT_A_REAL_KEY=yes\nending'\n"
            "NEW_KEY=$" + "{NOT_EVALUATED:-literal}\n"
        ).encode()
        a, b = snap.parse_dotenv(old), snap.parse_dotenv(new)
        self.assertEqual(dict(a.keys), {"APP_MODE": 2, "API_URL": 3, "KEY": 4, "OLD_KEY": 7})
        r = snap.compare_dotenv(a, b, show_keys=True)
        self.assertEqual(r["counts"], {"key_added": 1, "key_removed": 1, "key_present_in_both": 3})
        self.assertEqual(r["status"], "key_drift")
        self.assertNotIn("ending", json.dumps(r["changes"]))
        self.assertNotIn("NOT_EVALUATED", json.dumps(r["changes"]))
        self.assertEqual([item["key"] for item in r["changes"]], ["NEW_KEY", "OLD_KEY"])

    def test_quoted_escapes_comments_empty_crlf(self):
        raw = b"\xef\xbb\xbf# comment\r\nA='can\\'t'\r\nB=\"a\\\"b\"\r\nC= # comment\r\nD=foo#fragment\r\nE=foo # \"ignored quote\"\r\n"
        inv = snap.parse_dotenv(raw)
        self.assertEqual(dict(inv.keys), {"A": 2, "B": 3, "C": 4, "D": 5, "E": 6})
        self.assertEqual(inv.line_count, 6)
        self.assertEqual(snap.parse_dotenv(b"").keys, ())

    def test_invalid_dotenv_not_partial(self):
        for bad in (
            b"A=1\nA=2", b"export A\n", b"KEY=\"no closing\nFAKE=yes",
            b"A='quoted' trailing", b"A=abc\\\nB=1", b"export=1\nexport export=2",
            b"A=ab\"cd\"", b"A=invalid\rB=1", b"A=abc\x00", b"BAD-KEY=1",
            b"A='unterminated\\\nmore'\n", b"\xff",
        ):
            with self.subTest(bad=bad), self.assertRaises(snap.SnapshotError):
                snap.parse_dotenv(bad)

    def test_case_sensitive_values_not_compared(self):
        a = snap.parse_dotenv(b"KEY=1\nlow=old\n")
        b = snap.parse_dotenv(b"KEY=2\nLOW=new\n")
        r = snap.compare_dotenv(a, b)
        self.assertEqual(r["structural_changes"], 2)
        self.assertEqual(r["counts"]["key_present_in_both"], 1)
        self.assertNotIn("LOW", json.dumps(r["changes"]))
        self.assertEqual(snap.compare_dotenv(a, snap.parse_dotenv(b"KEY=x\nlow=y\n"))["status"],
                         "same_key_inventory")

    def test_no_expansion_or_execution_even_command_shape(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "never-created"
            text = (f"KEY=$(touch {target})\nOTHER=$" + "{SECRET}\nBACK=" + chr(96) + "id" + chr(96) + "\n").encode()
            with patch("os.getenv", side_effect=AssertionError("unexpected environment read")):
                self.assertEqual(set(dict(snap.parse_dotenv(text).keys)), {"KEY", "OTHER", "BACK"})
            self.assertFalse(target.exists())

    def test_key_line_limits_budget(self):
        with patch.object(snap, "MAX_ENV_KEYS", 1), self.assertRaises(snap.SnapshotError):
            snap.parse_dotenv(b"A=1\nB=2")
        with patch.object(snap, "MAX_ENV_LINES", 2), self.assertRaises(snap.SnapshotError):
            snap.parse_dotenv(b"A=1\nB=2\nC=3\n")
        a, b = snap.parse_dotenv(b"A=1"), snap.parse_dotenv(b"B=2")
        self.assertEqual(snap.compare_dotenv(a, b, max_structural_changes=1)["budget"]["status"],
                         "exceeds_budget")
        self.assertEqual(snap.compare_dotenv(a, b, max_structural_changes=2)["budget"]["status"],
                         "within_budget")


class CliTests(unittest.TestCase):
    def cli(self, args, data=b""):
        return subprocess.run([sys.executable, "-B", "-m", "coverwhy_snapshots", *args],
                              input=data, cwd=HERE, capture_output=True, timeout=20)

    def test_json_cli_advisory_zero_exit_privacy(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "private-baseline.json"
            path.write_bytes(b'{"ignored":"secret-old","x":2}')
            data = b'{"ignored":"secret-new","x":2,"y":1}'
            for flags in ([], ["--json"]):
                result = self.cli(["json", str(path), "-", "--mask", "/ignored",
                                   "--max-structural-changes", "0", *flags], data)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(b"exceeds_budget", result.stdout)
                self.assertNotIn(b"secret-new", result.stdout)
                self.assertNotIn(b"private-baseline", result.stdout)
            self.assertEqual(path.read_bytes(), b'{"ignored":"secret-old","x":2}')

    def test_dotenv_cli(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "example.env"
            path.write_bytes(b"APP=1\nOLD=2\n")
            result = self.cli(["dotenv", str(path), "-", "--json", "--show-keys"],
                              b"APP=2\nNEW=real-private-value\n")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["counts"]["key_added"], 1)
            self.assertIn(b"NEW", result.stdout)
            self.assertNotIn(b"real-private-value", result.stdout)

    def test_errors_hide_paths_args_values_masks(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "secret-absent-path"
            valid = Path(folder) / "valid.json"
            valid.write_bytes(b"{}")
            for args, data in (
                (["json", str(path), "-"], b"{}"),
                (["json", str(valid), "-", "--mask", "secret-invalid-pointer"], b"{}"),
                (["json", str(valid), "-"], b"secret-invalid-json"),
                (["dotenv", "-", "-"], b""),
                (["json", str(valid), "-", "--secret-invalid-option"], b"{}"),
            ):
                p = self.cli(args, data)
                self.assertEqual(p.returncode, 2, p.stderr)
                self.assertFalse(p.stdout)
                self.assertNotIn(b"secret-", p.stderr)
                self.assertNotIn(b"Traceback", p.stderr)

    @unittest.skipUnless(os.name == "posix", "POSIX path fixtures")
    def test_nonregular_input_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            actual = root / "real.json"
            actual.write_bytes(b"{}")
            alias = root / "alias"
            alias.symlink_to(actual)
            fifo = root / "fifo"
            os.mkfifo(fifo)
            for path in (root, alias, fifo):
                with self.assertRaises(snap.SnapshotError):
                    snap._read(str(path))

    def test_python39_grammar(self):
        ast.parse(Path(snap.__file__).read_text(encoding="utf-8"), feature_version=(3, 9))


if __name__ == "__main__":
    unittest.main()
