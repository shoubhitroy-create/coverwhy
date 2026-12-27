from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from coverwhy_supply_diagnostics import common, compile_db

EXAMPLE = (
    Path(__file__).resolve().parent / "examples/supply-diagnostics/compile-db.json"
)


def fixture():
    return json.loads(EXAMPLE.read_text())


class CompileTests(unittest.TestCase):
    def test_ten_distinct_controls(self):
        d = fixture()
        old = compile_db.analyze(d)["counts"]
        expected = set(compile_db.CODES.values()) | {
            "translation_unit_scope_changed",
            "distinct_translation_units_claim_same_output",
        }
        self.assertEqual(set(old), expected)
        for field, code in compile_db.CODES.items():
            d = fixture()
            a = d["baseline"][0]["arguments"]
            b = d["candidate"][0]["arguments"]
            slices = {
                "compiler": [0],
                "language_standard": [1],
                "include_search": [2, 3],
                "macros": [4],
                "forced_includes": [5, 6],
                "codegen_profile": [7, 8],
                "sanitizers": [9],
                "target_sdk": [10],
            }
            for index in slices[field]:
                b[index] = a[index]
            with self.subTest(code=code):
                self.assertNotIn(code, compile_db.analyze(d)["counts"])
        d = fixture()
        d["candidate"][1]["output"] = "new.o"
        self.assertNotIn(
            "distinct_translation_units_claim_same_output",
            compile_db.analyze(d)["counts"],
        )
        d["candidate"][1]["file"] = "src/old.cc"
        self.assertNotIn(
            "translation_unit_scope_changed", compile_db.analyze(d)["counts"]
        )

    def test_response_shell_ambiguous_and_incomplete(self):
        d = fixture()
        d["candidate"][0]["arguments"].append("@secret.rsp")
        self.assertNotIn(
            "recorded_macro_operations_changed", compile_db.analyze(d)["counts"]
        )
        d = fixture()
        d["candidate"][0].pop("arguments")
        d["candidate"][0]["command"] = "do-not-run"
        self.assertIn("shell_string_not_interpreted", compile_db.analyze(d)["counts"])
        d = fixture()
        d["candidate"].append(d["candidate"][0])
        self.assertIn(
            "compile_configuration_pair_ambiguous", compile_db.analyze(d)["counts"]
        )
        d = fixture()
        d["candidate_complete"] = False
        self.assertNotIn(
            "translation_unit_scope_changed", compile_db.analyze(d)["counts"]
        )

    def test_gcc_verified_joined_include_forms_and_split_equivalence(self):
        verified = {
            "-isystem": "ordered_include_search_changed",
            "-iquote": "ordered_include_search_changed",
            "-idirafter": "ordered_include_search_changed",
            "-include": "forced_include_or_pch_inputs_changed",
            "-imacros": "forced_include_or_pch_inputs_changed",
            "-isysroot": "target_architecture_or_sdk_flags_changed",
        }
        for flag, code in verified.items():
            with self.subTest(flag=flag):
                left = ["gcc", flag + "/opt/example/a", "-c", "app.c"]
                equal = ["gcc", flag, "/opt/example/a", "-c", "app.c"]
                changed = ["gcc", flag + "/opt/example/b", "-c", "app.c"]
                self.assertEqual(
                    compile_db.fields(left, "/build"),
                    compile_db.fields(equal, "/build"),
                )
                d = fixture()
                d["baseline"] = [d["baseline"][0]]
                d["candidate"] = [d["candidate"][0]]
                d["baseline"][0]["arguments"] = left
                d["candidate"][0]["arguments"] = changed
                self.assertEqual(compile_db.analyze(d)["counts"], {code: 1})
        self.assertEqual(
            compile_db.fields(["gcc", "--sysroot", "/opt/example/a"], "/build"),
            compile_db.fields(["gcc", "--sysroot=/opt/example/a"], "/build"),
        )

    def test_unsupported_relevant_joined_or_special_forms_abstain(self):
        for arg in (
            "-isystem-after",
            "-include-pch/opt/header.pch",
            "-I-",
            "-isystem=/opt/example/a",
            "-isystem$SYSROOT/example",
            "--sysroot=",
        ):
            with self.subTest(arg=arg):
                self.assertIsNone(
                    compile_db.fields(["clang", arg, "-c", "app.c"], "/build")
                )

    def test_actual_cli_joined_isystem_regression(self):
        root = EXAMPLE.parents[2]
        d = fixture()
        d["baseline"] = [d["baseline"][0]]
        d["candidate"] = [d["candidate"][0]]
        d["baseline"][0]["arguments"] = ["gcc", "-isystem/opt/example/a", "-c", "app.c"]
        d["candidate"][0]["arguments"] = [
            "gcc",
            "-isystem/opt/example/b",
            "-c",
            "app.c",
        ]
        with tempfile.TemporaryDirectory() as td:
            path = Path(td).resolve() / "compile-joined.json"
            path.write_text(json.dumps(d), encoding="utf-8")
            p = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    "-m",
                    "coverwhy_supply_diagnostics",
                    "compile-db",
                    str(path),
                    "--json",
                ],
                cwd=root,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(
                json.loads(p.stdout)["counts"], {"ordered_include_search_changed": 1}
            )
            self.assertNotIn("/opt/example", p.stdout)

    def test_scope_and_lexical_paths(self):
        d = fixture()
        d["same_context"] = False
        self.assertNotIn(
            "ordered_include_search_changed", compile_db.analyze(d)["counts"]
        )
        d = fixture()
        d["candidate"][0]["directory"] = "C:\\build"
        with self.assertRaises(common.EvidenceError):
            compile_db.analyze(d)
        self.assertNotIn("/build", json.dumps(compile_db.analyze(fixture())))
