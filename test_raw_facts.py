"""Native scope/count proof, deliberately independent expected file counts."""

import copy
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from coverwhy_raw_facts import RawFactError, verify_raw_facts

ROOT = Path(__file__).resolve().parent
FIXTURES = ROOT / "tests" / "raw-facts-native"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def facts(c, n):
    return {"covered": c, "measured": n}


def request(data, fmt, paths, counts):
    return {
        "schema_version": 1,
        "format": fmt,
        "sha256": sha(data),
        "paths": paths,
        "files": counts,
        "unit": "statements" if fmt == "go" else "lines",
        "covered": sum(c["covered"] for c in counts.values()),
        "measured": sum(c["measured"] for c in counts.values()),
    }


def fixture(fmt, name):
    if fmt == "go":
        raw = (FIXTURES / (name + ".go.out")).read_bytes()
        files = {
            "go/a.go": facts(2, 3),
            "go/b.go": facts(0 if name == "head-fail" else 2, 3),
        }
        paths = {"example.invalid/replay/" + Path(p).name: p for p in files}
    else:
        raw = (FIXTURES / (name + ".coverage.json")).read_bytes()
        files = {
            "py/a.py": facts(3, 4),
            "py/b.py": facts(1 if name == "head-fail" else 3, 4),
            "py/__init__.py": facts(0, 0),
        }
        if name == "head-omitted":
            files = {"py/a.py": facts(3, 4)}
        paths = {p: p for p in files}
    return raw, request(raw, fmt, paths, files)


class TestRawFacts(unittest.TestCase):
    def test_real_native_reports(self):
        for fmt, names in [
            ("go", ("base", "head-pass", "head-fail")),
            ("coverage-py", ("base", "head-pass", "head-fail", "head-omitted")),
        ]:
            for name in names:
                with self.subTest(fmt=fmt, name=name):
                    raw, spec = fixture(fmt, name)
                    got = verify_raw_facts(raw, spec)
                    self.assertEqual(got["files"], spec["files"])
                    self.assertEqual(
                        (got["covered"], got["measured"], got["unit"]),
                        (spec["covered"], spec["measured"], spec["unit"]),
                    )
                    self.assertFalse(got["source_authenticated"])
                    self.assertFalse(got["producer_authenticated"])
                    self.assertFalse(got["freshness_verified"])
                    self.assertFalse(got["policy_replayed"])

    def test_omission_same_percentage_fails_full_scope(self):
        _raw, spec = fixture("coverage-py", "head-pass")
        omitted, _ = fixture("coverage-py", "head-omitted")
        spec["sha256"] = sha(omitted)
        with self.assertRaisesRegex(RawFactError, "inventory"):
            verify_raw_facts(omitted, spec)

    def test_forged_denominator_same_percentage(self):
        raw, spec = fixture("coverage-py", "head-pass")
        spec["files"]["py/b.py"] = facts(0, 0)
        spec["covered"], spec["measured"] = 3, 4
        with self.assertRaisesRegex(RawFactError, "counts"):
            verify_raw_facts(raw, spec)

    def test_false_pass_same_digest(self):
        raw, spec = fixture("coverage-py", "head-fail")
        spec["files"]["py/b.py"] = facts(3, 4)
        spec["covered"] = 6
        with self.assertRaisesRegex(RawFactError, "counts"):
            verify_raw_facts(raw, spec)

    def test_pin_does_not_prove_freshness(self):
        raw, spec = fixture("go", "head-pass")
        base, _ = fixture("go", "base")
        self.assertEqual(raw, base)
        self.assertFalse(verify_raw_facts(base, spec)["freshness_verified"])

    def test_per_file_swap_cannot_hide_total(self):
        raw, spec = fixture("go", "head-fail")
        spec["files"]["go/a.go"], spec["files"]["go/b.go"] = (
            spec["files"]["go/b.go"],
            spec["files"]["go/a.go"],
        )
        with self.assertRaisesRegex(RawFactError, "counts"):
            verify_raw_facts(raw, spec)

    def test_native_go_statement_weight_and_or(self):
        # Declaration unit is statements, not rows or lines.
        raw = b"mode: count\nmodule/a.go:1.1,2.1 7 0\nmodule/a.go:1.1,2.1 7 3\nmodule/a.go:2.1,3.1 2 0\n"
        spec = request(raw, "go", {"module/a.go": "a.go"}, {"a.go": facts(7, 9)})
        self.assertEqual(verify_raw_facts(raw, spec)["covered"], 7)
        # Conflicting weight for the exact same Go block is not evidence.
        bad = raw.replace(b"7 3", b"6 3")
        spec["sha256"] = sha(bad)
        with self.assertRaisesRegex(RawFactError, "consistent"):
            verify_raw_facts(bad, spec)

    def test_coverage_py_summary_contradiction(self):
        raw, spec = fixture("coverage-py", "head-pass")
        obj = json.loads(raw)
        for modify in [
            lambda x: x["files"]["py/a.py"]["summary"].update(num_statements=5),
            lambda x: x["files"]["py/a.py"]["summary"].update(
                percent_statements_covered=99
            ),
            lambda x: x["totals"].update(covered_lines=9),
            lambda x: x["files"]["py/a.py"]["executed_lines"].append(4),
        ]:
            bad = copy.deepcopy(obj)
            modify(bad)
            data = json.dumps(bad).encode()
            bound = {**spec, "sha256": sha(data)}
            with self.assertRaisesRegex(RawFactError, "consistent"):
                verify_raw_facts(data, bound)

    def test_wrong_hash_unit_and_invalid_expected_counts(self):
        raw, spec = fixture("go", "base")
        for bad in [
            {"sha256": "0" * 64},
            {"sha256": "x" * 64},
            {"unit": "lines"},
            {"covered": True},
            {"measured": -1},
            {"covered": 5},
            {"schema_version": True},
            {"extra": True},
        ]:
            with self.subTest(bad=bad), self.assertRaises(RawFactError):
                verify_raw_facts(raw, {**spec, **bad})

    def test_path_mapping_rejects_aliases_ambiguous_or_unsafe(self):
        raw, spec = fixture("go", "base")
        for paths, files in [
            (
                {"module/a": "Go/a.go", "module/b": "go/A.go"},
                {"Go/a.go": facts(2, 3), "go/A.go": facts(2, 3)},
            ),
            (
                {"module/a": "a", "module/b": "a/b"},
                {"a": facts(2, 3), "a/b": facts(2, 3)},
            ),
            ({"module/a": "a", "module/b": "a"}, {"a": facts(4, 6)}),
            (
                {"module/a": "a", "module/b": "../b"},
                {"a": facts(2, 3), "../b": facts(2, 3)},
            ),
            (
                {"module/a": "a", "module/b": "b\\c"},
                {"a": facts(2, 3), "b\\c": facts(2, 3)},
            ),
            (
                {"module/a": "a", "module/b": "CON.py"},
                {"a": facts(2, 3), "CON.py": facts(2, 3)},
            ),
            ({"module/a": "a", "module/b": []}, {"a": facts(2, 3), "b": facts(2, 3)}),
        ]:
            with self.subTest(paths=paths), self.assertRaises(RawFactError):
                verify_raw_facts(raw, {**spec, "paths": paths, "files": files})

    def test_source_mapping_must_be_exact_not_guessed(self):
        raw, spec = fixture("go", "head-pass")
        spec["paths"] = {"bogus/a.go": "go/a.go", "bogus/b.go": "go/b.go"}
        with self.assertRaisesRegex(RawFactError, "inventory"):
            verify_raw_facts(raw, spec)

    def test_cli_native_and_forgery_rejection(self):
        for fmt, name in [("go", "head-pass"), ("coverage-py", "head-pass")]:
            raw, spec = fixture(fmt, name)
            with tempfile.TemporaryDirectory() as temp:
                r = Path(temp) / "raw"
                q = Path(temp) / "request.json"
                r.write_bytes(raw)
                q.write_text(json.dumps(spec))
                cmd = [
                    sys.executable,
                    str(ROOT / "coverwhy_raw_facts.py"),
                    "--report",
                    str(r),
                    "--request",
                    str(q),
                ]
                result = subprocess.run(cmd, capture_output=True, check=False)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout)["files"], spec["files"])
                spec["files"][
                    next(k for k, v in spec["files"].items() if v["covered"])
                ]["covered"] -= 1
                spec["covered"] -= 1
                q.write_text(json.dumps(spec))
                result = subprocess.run(cmd, capture_output=True, check=False)
                self.assertEqual(result.returncode, 2)
                self.assertFalse(result.stdout)
                self.assertNotIn(b"Traceback", result.stderr)

    def test_repeated_cli_option_and_unlinked_inputs(self):
        raw, spec = fixture("go", "base")
        with tempfile.TemporaryDirectory() as temp:
            r, q = Path(temp) / "raw", Path(temp) / "request.json"
            r.write_bytes(raw)
            q.write_text(json.dumps(spec))
            cmd = [
                sys.executable,
                str(ROOT / "coverwhy_raw_facts.py"),
                "--report",
                str(r),
                "--request",
                str(q),
            ]
            for extra in (["--report", str(r)], ["--request", str(q)]):
                result = subprocess.run(cmd + extra, capture_output=True, check=False)
                self.assertEqual(result.returncode, 2)
                self.assertFalse(result.stdout)
            link = Path(temp) / "symlink"
            try:
                link.symlink_to(r)
            except OSError:
                return
            result = subprocess.run(
                cmd[:3] + [str(link)] + cmd[4:], capture_output=True, check=False
            )
            self.assertEqual(result.returncode, 2)
            self.assertFalse(result.stdout)

    def test_duplicate_json_cli_rejected(self):
        raw, spec = fixture("go", "base")
        with tempfile.TemporaryDirectory() as temp:
            r = Path(temp) / "raw"
            q = Path(temp) / "request.json"
            r.write_bytes(raw)
            q.write_text(json.dumps(spec)[:-1] + ',"unit":"lines"}')
            result = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "coverwhy_raw_facts.py"),
                    "--report",
                    str(r),
                    "--request",
                    str(q),
                ],
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, b"")


if __name__ == "__main__":
    unittest.main()
