import importlib.util
import json
import os
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from coverwhy import (
    compare,
    compare_dirs,
    evaluate_thresholds,
    inspect_profile,
    parse_coverage_py_json,
    read_profile,
    render_html,
)

ROOT = Path(__file__).parent
GO_BASE = ROOT / "examples/base.out"
GO_HEAD = ROOT / "examples/head.out"
PY_BASE = ROOT / "examples/python-base.json"
PY_HEAD = ROOT / "examples/python-head.json"
CLI = [sys.executable, str(ROOT / "coverwhy.py")]
SUMMARY = [sys.executable, "-I", str(ROOT / "summary.py")]
HAS_COVERAGE = importlib.util.find_spec("coverage") is not None


def make_py_json(files, *, fmt=3, version="7.18.0", branch=False, totals=None):
    meta = {"version": version, "branch_coverage": branch}
    if fmt is not None:
        meta["format"] = fmt
    doc = {"meta": meta, "files": files}
    if totals is not None:
        doc["totals"] = totals
    return json.dumps(doc)


class PythonCoverageSupport(unittest.TestCase):
    def test_real_example_fixtures_compare_and_single(self):
        base = read_profile(PY_BASE)
        head = read_profile(PY_HEAD)
        self.assertEqual(base.format, "coverage-py")
        self.assertEqual(base.unit, "executable lines")
        report = compare(base, head, by_package=True)
        self.assertEqual(report["before"], [5, 14])
        self.assertEqual(report["after"], [5, 6])
        self.assertAlmostEqual(report["delta_pp"], 100 * (5 / 6 - 5 / 14))
        self.assertTrue(report["scope_changed"])
        self.assertEqual(report["format"], "coverage-py")
        self.assertEqual(report["unit"], "executable lines")
        self.assertEqual(report["files"][0]["file"], "app/db.py")
        self.assertEqual(report["files"][0]["scope"], "base-only")
        self.assertAlmostEqual(sum(r["impact_pp"] for r in report["packages"]), report["delta_pp"])

        single = inspect_profile(base)
        self.assertEqual(single["format"], "coverage-py")
        self.assertEqual(single["unit"], "executable lines")
        self.assertEqual(single["total"], [5, 14])
        # __init__.py has 0 executable lines and stays at the bottom as pct=None
        by_file = {row["file"]: row for row in single["files"]}
        self.assertIn("app/__init__.py", by_file)
        self.assertIsNone(by_file["app/__init__.py"]["pct"])
        self.assertEqual(single["files"][-1]["file"], "app/__init__.py")

    def test_legacy_meta_without_format_field(self):
        raw = make_py_json(
            {"pkg/a.py": {"executed_lines": [1, 2], "missing_lines": [3]}},
            fmt=None,
            version="6.5.0",
            branch=False,
        )
        p = parse_coverage_py_json(raw)
        self.assertEqual(p.files, {"pkg/a.py": (2, 3)})
        self.assertEqual(p.excluded, {"pkg/a.py": 0})
        self.assertFalse(p.branch_data_present)

    def test_excluded_lines_and_pragma_shift(self):
        base = parse_coverage_py_json(make_py_json({
            "pkg/a.py": {"executed_lines": [1, 2], "missing_lines": [3, 4], "excluded_lines": []},
            "pkg/b.py": {"executed_lines": [1], "missing_lines": [], "excluded_lines": [2]},
        }))
        head = parse_coverage_py_json(make_py_json({
            "pkg/a.py": {"executed_lines": [1, 2], "missing_lines": [], "excluded_lines": [3, 4]},
            "pkg/b.py": {"executed_lines": [1], "missing_lines": [], "excluded_lines": [2, 3]},
        }))
        report = compare(base, head, by_package=True)
        self.assertEqual(report["before"], [3, 5])
        self.assertEqual(report["after"], [3, 3])
        self.assertAlmostEqual(report["delta_pp"], 40.0)
        self.assertEqual(report["excluded_before"], 1)
        self.assertEqual(report["excluded_after"], 4)
        # pkg/b.py changed only excluded lines; still reported so reviewers spot it
        by_file = {r["file"]: r for r in report["files"]}
        self.assertEqual(by_file["pkg/b.py"]["excluded_before"], 1)
        self.assertEqual(by_file["pkg/b.py"]["excluded_after"], 2)
        self.assertEqual(by_file["pkg/a.py"]["excluded_before"], 0)
        self.assertEqual(by_file["pkg/a.py"]["excluded_after"], 2)

    def test_branch_data_notice_without_mixing_metric(self):
        raw = make_py_json(
            {
                "pkg/a.py": {
                    "executed_lines": [1, 2, 3],
                    "missing_lines": [4],
                    "excluded_lines": [],
                    "summary": {
                        "covered_lines": 3,
                        "num_statements": 4,
                        "missing_lines": 1,
                        "excluded_lines": 0,
                        # Combined branch+line percent differs from 75% executable lines
                        "percent_covered": 62.5,
                    },
                }
            },
            branch=True,
        )
        p = parse_coverage_py_json(raw)
        self.assertTrue(p.branch_data_present)
        self.assertEqual(p.files, {"pkg/a.py": (3, 4)})
        single = inspect_profile(p)
        self.assertTrue(single["branch_data_ignored"])
        self.assertAlmostEqual(single["pct"], 75.0)
        html_out = render_html(single)
        self.assertIn("executable-line coverage only", html_out)

    def test_explicit_line_only_percent_cannot_conceal_missing_rows(self):
        native = ROOT / "tests/fixtures/branch-evidence/coveragepy.json"
        raw = json.loads(native.read_text(encoding="utf-8"))
        original = parse_coverage_py_json(json.dumps(raw))
        self.assertEqual(original.files["calc.py"][0], raw["files"]["calc.py"]["summary"]["covered_lines"])
        expected_counts = [raw["totals"][k] for k in ("covered_lines", "num_statements")]
        self.assertNotEqual(raw["totals"]["percent_covered"], raw["totals"]["percent_statements_covered"])
        self.assertEqual(inspect_profile(original)["total"], expected_counts)
        # Synthetic omission of missed rows in a genuine report. Update only
        # integer count summaries, leaving the native line percentage stale.
        for entry in raw["files"].values():
            entry["missing_lines"] = []
            entry["summary"]["missing_lines"] = 0
            entry["summary"]["num_statements"] = entry["summary"]["covered_lines"]
        raw["totals"]["missing_lines"] = 0
        raw["totals"]["num_statements"] = raw["totals"]["covered_lines"]

        with tempfile.TemporaryDirectory() as tmp:
            head = Path(tmp) / "head.json"
            head.write_text(json.dumps(raw), encoding="utf-8")
            for args in ((head, "--min-coverage", "100"),
                         (native, head, "--min-coverage", "100", "--max-drop-pp", "0", "--strict-scope")):
                outcome = subprocess.run(CLI + list(map(str, args)) + ["--json"], capture_output=True, text=True)
                self.assertEqual(outcome.returncode, 2, outcome.stderr)
                self.assertIn("summary.percent_statements_covered", outcome.stderr)
                self.assertNotIn("Traceback", outcome.stderr)
        # A stale top-level line-only percentage must also fail independently.
        for entry in raw["files"].values():
            entry["summary"]["percent_statements_covered"] = 100.0
        with self.assertRaisesRegex(ValueError, r"totals: summary.percent_statements_covered"):
            parse_coverage_py_json(json.dumps(raw))
        # If every explicit line field is mutually consistent there is no
        # independent source proof; still use lines, not blended branches.
        raw["totals"]["percent_statements_covered"] = 100.0
        profile = parse_coverage_py_json(json.dumps(raw))
        self.assertEqual(inspect_profile(profile)["total"], [expected_counts[0]]*2)
        # Omitted optional line-only fields are still legal older-format data.
        for entry in raw["files"].values():
            entry["summary"].pop("percent_statements_covered")
        raw["totals"].pop("percent_statements_covered")
        self.assertEqual(parse_coverage_py_json(json.dumps(raw)), profile)

    def test_line_only_percent_is_raw_numeric_with_float_tolerance(self):
        native = ROOT / "tests/fixtures/branch-evidence/coveragepy.json"
        raw = json.loads(native.read_text(encoding="utf-8"))
        original = parse_coverage_py_json(json.dumps(raw))
        field = "percent_statements_covered"
        expected = raw["totals"][field]
        raw["totals"][field] = expected + 1e-12
        self.assertEqual(parse_coverage_py_json(json.dumps(raw)), original)
        for malformed in (None, True, "100", -1, 101, expected + 0.01):
            raw["totals"][field] = malformed
            with self.subTest(value=malformed), self.assertRaisesRegex(ValueError, field):
                parse_coverage_py_json(json.dumps(raw))
        # Valid JSON scientific notation can decode to infinity; refuse.
        raw["totals"][field] = 99.123456
        overflow = json.dumps(raw).replace('"percent_statements_covered": 99.123456',
                                          '"percent_statements_covered": 1e309')
        with self.assertRaisesRegex(ValueError, field):
            parse_coverage_py_json(overflow)
        # Actual coverage.py convention: zero-statement file reports 100.0.
        p = read_profile(PY_BASE)
        self.assertEqual(p.files["app/__init__.py"], (0, 0))

    def test_malformed_and_invalid_json_rejected(self):
        bad_payloads = [
            "",
            "   \n  ",
            "{bad json",
            "[]",
            '{"files": {}}',
            '{"meta": {}, "files": {"a.py": {"executed_lines": [1], "missing_lines": []}}}',
            '{"meta": {"format": 99}, "files": {"a.py": {"executed_lines": [1], "missing_lines": []}}}',
            '{"meta": {"format": true}, "files": {"a.py": {"executed_lines": [1], "missing_lines": []}}}',
            '{"meta": {"format": 3, "branch_coverage": "yes"}, "files": {"a.py": {"executed_lines": [1], "missing_lines": []}}}',
            '{"meta": {"format": 3}, "files": {}}',
            '{"meta": {"format": 3}, "files": "nope"}',
            '{"meta": {"format": 3}, "files": {"a.py": {"executed_lines": [], "missing_lines": [], "excluded_lines": [1, 2]}}}',
            # Duplicate JSON key in files
            '{"meta": {"format": 3}, "files": {"a.py": {"executed_lines": [1], "missing_lines": []}, "a.py": {"executed_lines": [], "missing_lines": [1]}}}',
            # Bad paths
            '{"meta": {"format": 3}, "files": {"": {"executed_lines": [1], "missing_lines": []}}}',
            '{"meta": {"format": 3}, "files": {"a\\nb.py": {"executed_lines": [1], "missing_lines": []}}}',
            # Missing fields / bad line entries
            '{"meta": {"format": 3}, "files": {"a.py": {"executed_lines": [1]}}}',
            '{"meta": {"format": 3}, "files": {"a.py": {"executed_lines": [true], "missing_lines": []}}}',
            '{"meta": {"format": 3}, "files": {"a.py": {"executed_lines": [0], "missing_lines": []}}}',
            '{"meta": {"format": 3}, "files": {"a.py": {"executed_lines": [1.5], "missing_lines": []}}}',
            '{"meta": {"format": 3}, "files": {"a.py": {"executed_lines": [2, 2], "missing_lines": []}}}',
            # Overlap between executed, missing, excluded
            '{"meta": {"format": 3}, "files": {"a.py": {"executed_lines": [1, 2], "missing_lines": [2]}}}',
            '{"meta": {"format": 3}, "files": {"a.py": {"executed_lines": [1], "missing_lines": [], "excluded_lines": [1]}}}',
            '{"meta": {"format": 3}, "files": {"a.py": {"executed_lines": [], "missing_lines": [3], "excluded_lines": [3]}}}',
            # Summary / totals mismatch
            '{"meta": {"format": 3}, "files": {"a.py": {"executed_lines": [1], "missing_lines": [2], "summary": {"covered_lines": 2}}}}',
            '{"meta": {"format": 3}, "files": {"a.py": {"executed_lines": [1], "missing_lines": [2], "summary": {"num_statements": 5}}}}',
            '{"meta": {"format": 3}, "files": {"a.py": {"executed_lines": [1], "missing_lines": [2], "summary": {"missing_lines": 0}}}}',
            '{"meta": {"format": 3}, "files": {"a.py": {"executed_lines": [1], "missing_lines": [], "excluded_lines": [2], "summary": {"excluded_lines": 0}}}}',
            '{"meta": {"format": 3}, "files": {"a.py": {"executed_lines": [1], "missing_lines": [2]}}, "totals": {"covered_lines": 2}}',
        ]
        for payload in bad_payloads:
            with self.subTest(payload=payload[:60]):
                with self.assertRaises(ValueError):
                    parse_coverage_py_json(payload)

    def test_incompatible_metric_rejection(self):
        go_p = read_profile(GO_BASE)
        py_p = read_profile(PY_BASE)
        with self.assertRaisesRegex(ValueError, "incompatible coverage metrics"):
            compare(go_p, py_p)
        with self.assertRaisesRegex(ValueError, "incompatible coverage metrics"):
            compare(py_p, go_p)

        run = subprocess.run(CLI + [str(GO_BASE), str(PY_HEAD)], capture_output=True, text=True)
        self.assertEqual(run.returncode, 2)
        self.assertIn("incompatible coverage metrics", run.stderr)

        bad_fmt = subprocess.run(CLI + [str(PY_BASE), "--format", "go"], capture_output=True, text=True)
        self.assertEqual(bad_fmt.returncode, 2)

        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp) / "base"
            hdir = Path(tmp) / "head"
            bdir.mkdir()
            hdir.mkdir()
            (bdir / "svc.json").write_text(GO_BASE.read_text(encoding="utf-8"), encoding="utf-8")
            (hdir / "svc.json").write_text(PY_HEAD.read_text(encoding="utf-8"), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "incompatible coverage metrics"):
                compare_dirs(bdir, hdir)

    def test_normalize_separators_and_collision_python(self):
        base = parse_coverage_py_json(make_py_json({
            "src/pkg/mod.py": {"executed_lines": [1, 2], "missing_lines": [3]},
        }))
        head = parse_coverage_py_json(make_py_json({
            r"src\pkg\mod.py": {"executed_lines": [1, 2, 3], "missing_lines": []},
        }))
        exact = compare(base, head)
        self.assertTrue(exact["scope_changed"])
        norm = compare(base, head, normalize_separators=True)
        self.assertFalse(norm["scope_changed"])
        self.assertAlmostEqual(norm["delta_pp"], 100 / 3)

        collision = parse_coverage_py_json(make_py_json({
            "src/a.py": {"executed_lines": [1], "missing_lines": []},
            r"src\a.py": {"executed_lines": [], "missing_lines": [1]},
        }))
        with self.assertRaisesRegex(ValueError, "collision"):
            compare(base, collision, normalize_separators=True)

    def test_exclude_and_exact_thresholds_python(self):
        base = read_profile(PY_BASE)
        head = read_profile(PY_HEAD)
        # Excluding app/db.py removes the only difference
        rep = compare(base, head, exclude=["app/db.py"])
        self.assertEqual(rep["before"], [5, 6])
        self.assertEqual(rep["after"], [5, 6])
        self.assertEqual(rep["delta_pp"], 0.0)
        self.assertFalse(rep["scope_changed"])

        with self.assertRaisesRegex(ValueError, "no measurable executable lines"):
            compare(base, head, exclude=["app/*.py"])

        # Exact fraction: 5/6 = 83.3333...%
        self.assertEqual(evaluate_thresholds(compare(base, head), min_coverage="250/3"), [])
        self.assertTrue(evaluate_thresholds(compare(base, head), min_coverage="83.3334"))

        run_fail = subprocess.run(
            CLI + [str(PY_BASE), str(PY_HEAD), "--min-coverage", "83.34", "--json"],
            capture_output=True, text=True,
        )
        self.assertEqual(run_fail.returncode, 1)
        self.assertIn("Threshold failed", run_fail.stderr)
        data = json.loads(run_fail.stdout)
        self.assertEqual(data["unit"], "executable lines")

    def test_directory_compare_python_json_and_new_module_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp) / "base"
            hdir = Path(tmp) / "head"
            bdir.mkdir()
            hdir.mkdir()
            (bdir / "svc-a.json").write_bytes(PY_BASE.read_bytes())
            (hdir / "svc-a.json").write_bytes(PY_HEAD.read_bytes())
            # Newly added Python service with 25% coverage
            (hdir / "svc-new.json").write_text(make_py_json({
                "new/mod.py": {"executed_lines": [1], "missing_lines": [2, 3, 4]},
            }), encoding="utf-8")
            report = compare_dirs(bdir, hdir, by_package=True)
            self.assertTrue(report["scope_changed"])
            self.assertEqual(report["missing_in_base"], ["svc-new.json"])
            self.assertEqual(report["head_only_totals"]["svc-new.json"], [1, 4])
            failures = evaluate_thresholds(report, min_coverage="50")
            self.assertEqual(len(failures), 1)
            self.assertIn("svc-new.json", failures[0])

    def test_html_xss_and_csp_python(self):
        evil_path = 'pkg/<script>alert("x")</script>.py'
        raw = make_py_json({
            evil_path: {"executed_lines": [1], "missing_lines": [2], "excluded_lines": [3]},
        })
        report = compare(parse_coverage_py_json(raw), parse_coverage_py_json(raw), by_package=True)
        out = render_html(report)
        self.assertIn("default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'", out)
        self.assertIn("executable lines", out)
        self.assertNotIn("<script", out.lower())

        single_out = render_html(inspect_profile(parse_coverage_py_json(raw)))
        self.assertNotIn("<script", single_out.lower())
        self.assertIn("&lt;script&gt;", single_out)

    def test_randomized_python_package_accounting(self):
        rng = random.Random(2026)
        pkgs = ["src/api", "src/db", "src/util", "."]

        def profile():
            files = {}
            for i in range(rng.randint(1, 15)):
                d = rng.choice(pkgs)
                path = f"m{i}.py" if d == "." else f"{d}/m{i}.py"
                n = rng.randint(1, 30)
                c = rng.randint(0, n)
                excl = rng.randint(0, 5)
                exec_l = list(range(1, c + 1))
                miss_l = list(range(c + 1, n + 1))
                excl_l = list(range(n + 1, n + 1 + excl))
                files[path] = {"executed_lines": exec_l, "missing_lines": miss_l, "excluded_lines": excl_l}
            return parse_coverage_py_json(make_py_json(files))

        for _ in range(1000):
            a, b = profile(), profile()
            r = compare(a, b, by_package=True)
            self.assertAlmostEqual(sum(x["impact_pp"] for x in r["files"]), r["delta_pp"])
            self.assertAlmostEqual(sum(x["impact_pp"] for x in r["packages"]), r["delta_pp"])
            self.assertAlmostEqual(r["delta_pp"], -compare(b, a, by_package=True)["delta_pp"])

    def test_summary_action_python_and_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            gh_out = Path(tmp) / "output"
            gh_sum = Path(tmp) / "summary.md"
            env = {
                **os.environ,
                "COVER_BASE": str(PY_BASE),
                "COVER_HEAD": str(PY_HEAD),
                "COVER_FORMAT": "coverage-py",
                "COVER_STRICT": "false",
                "COVER_NORMALIZE": "false",
                "COVER_BY_PACKAGE": "true",
                "COVER_EXCLUDE": "",
                "COVER_MIN_COVERAGE": "80",
                "COVER_MAX_DROP_PP": "",
                "GITHUB_OUTPUT": str(gh_out),
                "GITHUB_STEP_SUMMARY": str(gh_sum),
            }
            run = subprocess.run(SUMMARY, env=env, capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            out_kv = dict(line.split("=", 1) for line in gh_out.read_text(encoding="utf-8").splitlines())
            self.assertEqual(out_kv["before_pct"], "35.71")
            self.assertEqual(out_kv["after_pct"], "83.33")
            self.assertEqual(out_kv["changed"], "true")
            self.assertEqual(out_kv["threshold_failed"], "false")
            md = gh_sum.read_text(encoding="utf-8")
            self.assertIn("executable lines", md)
            self.assertIn("Excluded", md)
            self.assertIn("app/db.py", md)

            # Mixing Go and Python fails cleanly
            bad_env = {**env, "COVER_BASE": str(GO_BASE), "COVER_FORMAT": "auto"}
            bad_run = subprocess.run(SUMMARY, env=bad_env, capture_output=True, text=True)
            self.assertNotEqual(bad_run.returncode, 0)
            self.assertIn("incompatible coverage metrics", bad_run.stderr)

    @unittest.skipUnless(HAS_COVERAGE, "coverage.py not installed in this Python environment")
    def test_live_coverage_py_generation_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = root / "sample_pkg"
            pkg.mkdir()
            (pkg / "__init__.py").write_text("", encoding="utf-8")
            (pkg / "math_ops.py").write_text(
                "def add(a, b):\n"
                "    if a > 0:\n"
                "        return a + b\n"
                "    return b\n\n"
                "def mul(a, b):\n"
                "    return a * b\n\n"
                "def debug_only():  # pragma: no cover\n"
                "    return 'debug'\n",
                encoding="utf-8",
            )
            (pkg / "legacy.py").write_text(
                "def f1():\n    return 1\n\ndef f2():\n    return 2\n\ndef f3():\n    return 3\n",
                encoding="utf-8",
            )
            runner = root / "run.py"
            runner.write_text("from sample_pkg.math_ops import add\nassert add(1, 2) == 3\n", encoding="utf-8")

            def run_cov(out_name, branch=False):
                subprocess.run([sys.executable, "-m", "coverage", "erase"], cwd=root, check=True)
                cmd = [sys.executable, "-m", "coverage", "run", "--source=sample_pkg"]
                if branch:
                    cmd.append("--branch")
                cmd.append("run.py")
                subprocess.run(cmd, cwd=root, check=True)
                out_path = root / out_name
                subprocess.run(
                    [sys.executable, "-m", "coverage", "json", "-o", str(out_path)],
                    cwd=root, check=True, stdout=subprocess.DEVNULL,
                )
                return out_path, json.loads(out_path.read_text(encoding="utf-8"))

            base_path, base_raw = run_cov("base.json")
            # Scenario 1: Delete uncovered legacy.py -> misleading jump with zero new lines covered
            (pkg / "legacy.py").unlink()
            del_path, del_raw = run_cov("deleted.json")
            del_report = compare(read_profile(base_path), read_profile(del_path), by_package=True)
            self.assertEqual(
                del_report["before"],
                [base_raw["totals"]["covered_lines"], base_raw["totals"]["num_statements"]],
            )
            self.assertEqual(
                del_report["after"],
                [del_raw["totals"]["covered_lines"], del_raw["totals"]["num_statements"]],
            )
            self.assertGreater(del_report["delta_pp"], 0)
            self.assertEqual(del_report["before"][0], del_report["after"][0])
            self.assertTrue(del_report["scope_changed"])
            self.assertEqual(del_report["excluded_before"], base_raw["totals"]["excluded_lines"])

            # Scenario 2: Add real test covering mul() and else branch -> genuine line increase
            runner.write_text(
                "from sample_pkg.math_ops import add, mul\n"
                "assert add(1, 2) == 3\n"
                "assert add(0, 2) == 2\n"
                "assert mul(2, 3) == 6\n",
                encoding="utf-8",
            )
            real_path, real_raw = run_cov("real.json")
            real_report = compare(read_profile(del_path), read_profile(real_path), by_package=True)
            self.assertFalse(real_report["scope_changed"])
            self.assertGreater(real_report["after"][0], real_report["before"][0])
            self.assertEqual(
                real_report["after"],
                [real_raw["totals"]["covered_lines"], real_raw["totals"]["num_statements"]],
            )
            self.assertAlmostEqual(
                100 * real_report["after"][0] / real_report["after"][1],
                real_raw["totals"].get("percent_statements_covered", real_raw["totals"]["percent_covered"]),
            )

            # Scenario 3: Real branch-enabled report flags branch_data_ignored without mixing metrics
            branch_path, branch_raw = run_cov("branch.json", branch=True)
            branch_prof = read_profile(branch_path)
            self.assertTrue(branch_prof.branch_data_present)
            self.assertEqual(
                branch_prof.files[os.path.join("sample_pkg", "math_ops.py")],
                (
                    branch_raw["files"][os.path.join("sample_pkg", "math_ops.py")]["summary"]["covered_lines"],
                    branch_raw["files"][os.path.join("sample_pkg", "math_ops.py")]["summary"]["num_statements"],
                ),
            )
            self.assertTrue(inspect_profile(branch_prof)["branch_data_ignored"])

    def test_nan_infinity_and_empty_xml_lcov_rejected(self):
        for token in ("NaN", "Infinity", "-Infinity"):
            raw = (
                '{"meta": {"format": 3}, "files": {"a.py": {"executed_lines": [1], '
                f'"missing_lines": [], "summary": {{"percent_covered": {token}}}}}}}'
            )
            with self.assertRaisesRegex(ValueError, "invalid JSON constant"):
                parse_coverage_py_json(raw)

        with tempfile.TemporaryDirectory() as tmp:
            xml_p = Path(tmp) / "cov.xml"
            xml_p.write_text('<?xml version="1.0"?><coverage/>', encoding="utf-8")
            with self.assertRaises(ValueError):
                read_profile(xml_p)

            lcov_p = Path(tmp) / "lcov.info"
            lcov_p.write_text("TN:\nSF:src/a.js\nend_of_record\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                read_profile(lcov_p)

    def test_explain_delta_and_format_aware_scope_hint(self):
        py_del = compare(read_profile(PY_BASE), read_profile(PY_HEAD))
        py_out = subprocess.run(CLI + [str(PY_BASE), str(PY_HEAD)], check=True,
                                capture_output=True, text=True).stdout
        self.assertIn("Net covered executable lines unchanged (5 -> 5)", py_out)
        self.assertIn("Line identity is unknown without source/diff data.", py_out)
        self.assertIn("--source, --omit, exclusions", py_out)
        self.assertNotIn("build tags", py_out)
        py_html = render_html(py_del)
        self.assertIn("Net covered executable lines unchanged (5 -&gt; 5)", py_html)
        self.assertIn("Line identity is unknown without source/diff data.", py_html)

        go_out = subprocess.run(CLI + [str(GO_BASE), str(GO_HEAD)], check=True,
                                capture_output=True, text=True).stdout
        self.assertIn("Net covered statements unchanged (8 -> 8)", go_out)
        self.assertIn("Statement identity is unknown without source/diff data.", go_out)
        self.assertIn("build tags", go_out)

        # Equal-total net gain verdict (still explicitly notes line identity is unknown)
        base = parse_coverage_py_json(make_py_json({
            "app/a.py": {"executed_lines": [1], "missing_lines": [2, 3]},
        }))
        head = parse_coverage_py_json(make_py_json({
            "app/a.py": {"executed_lines": [1, 2], "missing_lines": [3]},
        }))
        with tempfile.TemporaryDirectory() as tmp:
            bp = Path(tmp) / "b.json"
            hp = Path(tmp) / "h.json"
            bp.write_text(make_py_json({"app/a.py": {"executed_lines": [1], "missing_lines": [2, 3]}}), encoding="utf-8")
            hp.write_text(make_py_json({"app/a.py": {"executed_lines": [1, 2], "missing_lines": [3]}}), encoding="utf-8")
            real_out = subprocess.run(CLI + [str(bp), str(hp)], check=True,
                                      capture_output=True, text=True).stdout
            self.assertIn("Net gain in covered executable lines: +1 (1 -> 2)", real_out)
            self.assertIn("Line identity is unknown without source/diff data.", real_out)
        self.assertAlmostEqual(compare(base, head)["delta_pp"], 100 / 3)

        # Coverage swap ({1,2} -> {3,4}) has zero net count change; HTML verdict warns identity is unknown
        swap_b = parse_coverage_py_json(make_py_json({
            "app/a.py": {"executed_lines": [1, 2], "missing_lines": [3, 4]},
        }))
        swap_h = parse_coverage_py_json(make_py_json({
            "app/a.py": {"executed_lines": [3, 4], "missing_lines": [1, 2]},
        }))
        swap_html = render_html(compare(swap_b, swap_h))
        self.assertIn("No net change in covered (2) or total measured (4) executable lines.", swap_html)
        self.assertIn("Line identity is unknown without source/diff data.", swap_html)

    def test_directory_render_shows_head_only_totals(self):
        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp) / "base"
            hdir = Path(tmp) / "head"
            bdir.mkdir()
            hdir.mkdir()
            (bdir / "svc-a.json").write_bytes(PY_BASE.read_bytes())
            (hdir / "svc-a.json").write_bytes(PY_HEAD.read_bytes())
            (hdir / "svc-new.json").write_text(make_py_json({
                "new/mod.py": {"executed_lines": [1], "missing_lines": [2, 3, 4]},
            }), encoding="utf-8")
            html_out = Path(tmp) / "dir.html"
            run = subprocess.run(
                CLI + [str(bdir), str(hdir), "--html", str(html_out)],
                check=True, capture_output=True, text=True,
            )
            self.assertIn("svc-new.json  1/4 (25.00%)", run.stdout)
            self.assertIn("1/4 (25.00%)", html_out.read_text(encoding="utf-8"))

    def test_legacy_coverage_py_overlap_and_non_statement_lines(self):
        from pydiff import compare_python_diff, parse_coverage_py_lines, parse_git_diff

        # Mirrors real coverage.py 7.12.0 JSON (coveragepy#2105):
        # - line 1 is a module docstring reported in executed_lines but omitted from summary.covered_lines
        # - line 10 is `if __name__ == "__main__":` reported in both executed_lines and excluded_lines
        def payload(version, *, exec_lines=None, miss_lines=None, excl_lines=None, covered=None, num_stmts=None):
            ex = [1, 2, 3, 10] if exec_lines is None else exec_lines
            ms = [4] if miss_lines is None else miss_lines
            xc = [10] if excl_lines is None else excl_lines
            cov = 2 if covered is None else covered
            tot = 3 if num_stmts is None else num_stmts
            return json.dumps({
                "meta": {"format": 3, "version": version, "branch_coverage": True},
                "files": {
                    "src/mod.py": {
                        "executed_lines": ex,
                        "missing_lines": ms,
                        "excluded_lines": xc,
                        "summary": {
                            "covered_lines": cov,
                            "num_statements": tot,
                            "missing_lines": len(ms),
                            "excluded_lines": len(xc),
                        },
                    }
                },
                "totals": {
                    "covered_lines": cov,
                    "num_statements": tot,
                    "missing_lines": len(ms),
                    "excluded_lines": len(xc),
                },
            })

        # Legacy versions (< 7.13.1, including pre-releases of 7.13.1) are accepted and match summary counts
        for ver in ("6.5.0", "7.12.0", "7.13.0", "7.13.1a1"):
            with self.subTest(version=ver):
                p = parse_coverage_py_json(payload(ver))
                self.assertEqual(p.files["src/mod.py"], (2, 3))
                self.assertEqual(p.excluded["src/mod.py"], 1)
                self.assertTrue(p.branch_data_present)

        # Fixed (>= 7.13.1) and missing/unparseable versions remain strictly rejected
        for ver in ("7.13.1", "7.13.1.post1", "7.18.0", "not-a-version"):
            with self.subTest(rejected_version=ver):
                with self.assertRaisesRegex(ValueError, "executed_lines and excluded_lines"):
                    parse_coverage_py_json(payload(ver))

        # Legacy mode still rejects impossible overlaps and invalid summary bounds
        invalid_legacy = [
            payload("7.12.0", exec_lines=[1, 2, 4], miss_lines=[4], excl_lines=[]),  # executed & missing
            payload("7.12.0", exec_lines=[1, 2], miss_lines=[4], excl_lines=[4]),     # missing & excluded
            payload("7.12.0", covered=4, num_stmts=5),                                # covered > len(exec - excl)=3
            payload("7.12.0", covered=-1, num_stmts=0),                               # negative covered_lines
            payload("7.12.0", covered=True, num_stmts=2),                             # bool covered_lines
            payload("7.12.0", covered=2, num_stmts=4),                                # num_statements != cov + miss
        ]
        for raw in invalid_legacy:
            with self.subTest(invalid_legacy=raw[:80]):
                with self.assertRaises(ValueError):
                    parse_coverage_py_json(raw)

        # pydiff preserves exact excluded stripping, covered_counts totals, and emits warning
        plp = parse_coverage_py_lines(payload("7.12.0"))
        self.assertNotIn(10, plp.files["src/mod.py"].executed)
        self.assertEqual(plp.to_profile().files["src/mod.py"], (2, 3))
        diff_report = compare_python_diff(plp, plp, parse_git_diff(""))
        self.assertEqual(diff_report["before"], [2, 3])
        self.assertEqual(diff_report["after"], [2, 3])
        self.assertTrue(any("coverage.py < 7.13.1" in w for w in diff_report["source_warnings"]))


if __name__ == "__main__":
    unittest.main()
