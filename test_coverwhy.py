import json
import os
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from coverwhy import (
    __version__,
    compare,
    compare_dirs,
    evaluate_thresholds,
    inspect_profile,
    parse,
    read,
    render_html,
    totals,
)

ROOT = Path(__file__).parent
BASE = ROOT / "examples/base.out"
HEAD = ROOT / "examples/head.out"
CLI = [sys.executable, str(ROOT / "coverwhy.py")]
SUMMARY = [sys.executable, "-I", str(ROOT / "summary.py")]


class Coverage(unittest.TestCase):
    def test_zero_statement_rows(self):
        profile = (
            "mode: set\n"
            "empty/blank.go:1.1,1.7 0 1\n"
            "live/missed.go:1.1,1.7 2 0\n"
            "live/covered.go:1.1,1.7 2 1\n"
            "live/blank.go:1.1,1.7 0 0\n"
        )
        report = inspect_profile(parse(profile.splitlines()))
        self.assertEqual(report["total"], [2, 4])
        self.assertEqual([(r["file"], r["pct"]) for r in report["files"]], [
            ("live/missed.go", 0.0), ("live/covered.go", 100.0),
            ("empty/blank.go", None), ("live/blank.go", None),
        ])
        self.assertEqual([(r["package"], r["pct"]) for r in report["packages"]],
                         [("live", 50.0), ("empty", None)])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            head, page = root / "mixed.out", root / "report.html"
            head.write_text(profile, encoding="utf-8")
            text = subprocess.check_output([*CLI, head, "--min-coverage", "50"], text=True)
            self.assertEqual(text.count("N/A  0/0"), 3)
            data = subprocess.check_output([*CLI, head, "--json", "--html", page], text=True)
            self.assertEqual(json.loads(data), report)
            self.assertEqual(page.read_text(encoding="utf-8").count("N/A</td><td></td>"), 3)
            env = {**os.environ, "COVER_BASE": "", "COVER_HEAD": str(head),
                   "COVER_BY_PACKAGE": "true", "GITHUB_STEP_SUMMARY": str(root / "summary"),
                   "GITHUB_OUTPUT": str(root / "outputs")}
            subprocess.run(SUMMARY, env=env, check=True)
            self.assertEqual((root / "summary").read_text(encoding="utf-8").count("0/0 | N/A |"), 3)
            self.assertIn("after_pct=50.00", (root / "outputs").read_text(encoding="utf-8"))
            bad = subprocess.run([*CLI, head, "--exclude", "live/*"], capture_output=True, text=True)
            self.assertEqual(bad.returncode, 2)
            self.assertIn("no measurable statements", bad.stderr)

    def test_scope(self):
        result = compare(read(BASE), read(HEAD))
        self.assertEqual(set(result.keys()), {"before", "after", "delta_pp", "scope_changed", "files"})
        self.assertEqual(result["delta_pp"], 40)
        self.assertEqual(result["files"][0]["scope"], "base-only")
        self.assertEqual(result["files"][0]["impact_pp"], 40)

    def test_weighted(self):
        result = parse(["mode: count", "a:1.1,2.2 99 0", "b:1.1,2.2 1 500"])
        self.assertEqual(compare(result, result)["before"], [1, 100])

    def test_duplicates(self):
        for mode in ("set", "count", "atomic"):
            block = "C:/a b.go:1.1,2.2 4 "
            self.assertEqual(parse(["mode: " + mode, block + "0", block + "1", block + "1"]),
                             {"C:/a b.go": (4, 4)})

    def test_invalid(self):
        for lines in [[], ["bad"], ["mode: set"], ["mode: count", "bad"],
                      ["mode: set", "a:2.1,1.1 1 1"], ["mode: set", "a:1.1,2.2 0 0"],
                      ["mode: set", "a:1.1,2.2 1 1", "a:1.1,2.2 2 0"]]:
            with self.assertRaises(ValueError):
                parse(lines)

    def test_empty_dict_guarded(self):
        with self.assertRaisesRegex(ValueError, "no measurable statements"):
            totals({})
        with self.assertRaisesRegex(ValueError, "no measurable statements"):
            compare({}, {"a.go": (1, 1)})
        with self.assertRaisesRegex(ValueError, "no measurable statements"):
            compare({"a.go": (1, 1)}, {})
        with self.assertRaisesRegex(ValueError, "no measurable statements"):
            totals({"a.go": (0, 0)})

    def test_identity(self):
        p = read(BASE)
        self.assertEqual(compare(p, p)["files"], [])

    def test_regression(self):
        self.assertEqual(compare({"a": (4, 4)}, {"a": (3, 4)})["delta_pp"], -25)

    def test_accounting_files_and_packages(self):
        rng = random.Random(42)
        dirs = ["app/api", "app/db", "pkg/auth", "pkg/http", "."]

        def profile():
            files = {}
            for i, n in enumerate(rng.choices(range(1, 100), k=rng.randint(1, 20))):
                d = rng.choice(dirs)
                name = f"f{i}.go" if d == "." else f"{d}/f{i}.go"
                files[name] = (rng.randint(0, n), n)
            return files

        for _ in range(1000):
            a, b = profile(), profile()
            r = compare(a, b, by_package=True)
            self.assertAlmostEqual(sum(row["impact_pp"] for row in r["files"]), r["delta_pp"])
            self.assertAlmostEqual(sum(row["impact_pp"] for row in r["packages"]), r["delta_pp"])
            self.assertAlmostEqual(r["delta_pp"], -compare(b, a, by_package=True)["delta_pp"])

    def test_version_flag(self):
        run = subprocess.run(CLI + ["--version"], capture_output=True, text=True)
        self.assertEqual(run.returncode, 0)
        self.assertIn(__version__, run.stdout)

    def test_cli(self):
        for target, status in [(HEAD, 1), (BASE, 0), (ROOT / "missing.out", 2)]:
            run = subprocess.run(CLI + [str(BASE), str(target), "--json", "--strict-scope"],
                                 capture_output=True, text=True)
            self.assertEqual(run.returncode, status)
            if status != 2:
                self.assertEqual(json.loads(run.stdout)["scope_changed"], bool(status))

    def test_single_profile_mode(self):
        report = inspect_profile({
            "pkg/high/h.go": (9, 10),
            "pkg/low/l.go": (1, 10),
            "root.go": (1, 2),
        })
        self.assertEqual(report["mode"], "single")
        self.assertEqual(report["total"], [11, 22])
        self.assertAlmostEqual(report["pct"], 50.0)
        self.assertEqual([f["file"] for f in report["files"]], ["pkg/low/l.go", "root.go", "pkg/high/h.go"])
        self.assertEqual([p["package"] for p in report["packages"]], ["pkg/low", ".", "pkg/high"])

        run = subprocess.run(CLI + [str(BASE), "--json"], capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        data = json.loads(run.stdout)
        self.assertEqual(data["mode"], "single")
        self.assertEqual(data["total"], [8, 20])
        self.assertEqual(data["files"][0]["file"], "app/db/db.go")

        bad_strict = subprocess.run(CLI + [str(BASE), "--strict-scope"], capture_output=True, text=True)
        self.assertEqual(bad_strict.returncode, 2)
        bad_drop = subprocess.run(CLI + [str(BASE), "--max-drop-pp", "1"], capture_output=True, text=True)
        self.assertEqual(bad_drop.returncode, 2)

    def test_exclude_globs(self):
        base = {
            "app/api/api.go": (8, 10),
            "app/proto/msg.pb.go": (0, 50),
            "app/gen/mock_gen.go": (0, 10),
        }
        head = {
            "app/api/api.go": (9, 10),
            "app/proto/msg.pb.go": (0, 50),
            "app/gen/mock_gen.go": (0, 10),
        }
        report = compare(base, head, exclude=["*.pb.go", "*_gen.go"], by_package=True)
        self.assertEqual(report["before"], [8, 10])
        self.assertEqual(report["after"], [9, 10])
        self.assertAlmostEqual(report["delta_pp"], 10.0)
        self.assertEqual(len(report["files"]), 1)
        self.assertEqual(report["packages"][0]["package"], "app/api")

        with self.assertRaisesRegex(ValueError, "no measurable statements"):
            compare(base, head, exclude=["*.go"])

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "p.out"
            p.write_text("mode: set\na.go:1.1,2.2 8 1\nb.pb.go:1.1,2.2 8 0\n", encoding="utf-8")
            run = subprocess.run(
                CLI + [str(p), "--exclude", "*.pb.go", "--json"],
                capture_output=True, text=True,
            )
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(json.loads(run.stdout)["total"], [8, 8])

    def test_exact_fraction_thresholds(self):
        # 2/3 = 66.6666666666...%
        rep = compare({"a.go": (2, 3)}, {"a.go": (2, 3)})
        self.assertEqual(evaluate_thresholds(rep, min_coverage="66.6666"), [])
        self.assertEqual(evaluate_thresholds(rep, min_coverage="200/3"), [])
        self.assertTrue(evaluate_thresholds(rep, min_coverage="66.6667"))
        self.assertTrue(evaluate_thresholds(rep, min_coverage="66.666666666666667"))

        # Exact drop boundary: 1/2 (50%) -> 1/3 (33.333...%), drop = 50/3 pp
        drop_rep = compare({"a.go": (1, 2)}, {"a.go": (1, 3)})
        self.assertEqual(evaluate_thresholds(drop_rep, max_drop_pp="50/3"), [])
        self.assertEqual(evaluate_thresholds(drop_rep, max_drop_pp="16.6667"), [])
        self.assertTrue(evaluate_thresholds(drop_rep, max_drop_pp="16.6666"))

        for bad in ("-1", "100.01", "NaN", "inf", "abc", "1/0"):
            with self.assertRaises(ValueError):
                evaluate_thresholds(rep, min_coverage=bad)
        for bad in ("-0.01", "NaN", "inf", "abc", "1/0"):
            with self.assertRaises(ValueError):
                evaluate_thresholds(rep, max_drop_pp=bad)

        run_fail = subprocess.run(
            CLI + [str(BASE), str(HEAD), "--min-coverage", "80.01", "--json"],
            capture_output=True, text=True,
        )
        self.assertEqual(run_fail.returncode, 1)
        self.assertIn("Threshold failed", run_fail.stderr)
        self.assertEqual(json.loads(run_fail.stdout)["delta_pp"], 40.0)

        run_ok = subprocess.run(
            CLI + [str(BASE), str(HEAD), "--min-coverage", "80", "--max-drop-pp", "0"],
            capture_output=True, text=True,
        )
        self.assertEqual(run_ok.returncode, 0, run_ok.stderr)

    def test_directory_compare(self):
        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp) / "base"
            hdir = Path(tmp) / "head"
            (bdir / "sub").mkdir(parents=True)
            (hdir / "sub").mkdir(parents=True)
            (bdir / "mod-a.out").write_text("mode: set\na/a.go:1.1,2.2 2 1\n", encoding="utf-8")
            (hdir / "mod-a.out").write_text("mode: set\na/a.go:1.1,2.2 2 1\n", encoding="utf-8")
            (bdir / "sub" / "mod-b.cov").write_text("mode: set\nb/b.go:1.1,2.2 4 2\n", encoding="utf-8")
            (hdir / "mod-c.out").write_text("mode: set\nc/c.go:1.1,2.2 2 0\n", encoding="utf-8")

            report = compare_dirs(bdir, hdir, by_package=True)
            self.assertEqual(report["mode"], "directory")
            self.assertTrue(report["scope_changed"])
            self.assertEqual(report["missing_in_head"], ["sub/mod-b.cov"])
            self.assertEqual(report["missing_in_base"], ["mod-c.out"])
            self.assertIn("mod-a.out", report["profiles"])

            html_path = Path(tmp) / "dir.html"
            run = subprocess.run(
                CLI + [str(bdir), str(hdir), "--strict-scope", "--by-package", "--html", str(html_path), "--json"],
                capture_output=True, text=True,
            )
            self.assertEqual(run.returncode, 1)
            data = json.loads(run.stdout)
            self.assertEqual(data["missing_in_head"], ["sub/mod-b.cov"])
            html_text = html_path.read_text(encoding="utf-8")
            self.assertIn("Missing in head:", html_text)
            self.assertIn("Missing in base:", html_text)
            self.assertIn("default-src 'none'", html_text)
            self.assertNotIn("<script", html_text.lower())

            mixed = subprocess.run(CLI + [str(bdir), str(HEAD)], capture_output=True, text=True)
            self.assertEqual(mixed.returncode, 2)

            empty = Path(tmp) / "empty"
            empty.mkdir()
            empty_run = subprocess.run(CLI + [str(empty), str(empty)], capture_output=True, text=True)
            self.assertEqual(empty_run.returncode, 2)

    def test_directory_minimum_checks_new_modules(self):
        with tempfile.TemporaryDirectory() as tmp:
            base, head = Path(tmp, "base"), Path(tmp, "head")
            base.mkdir()
            (head / "modules").mkdir(parents=True)
            for directory in (base, head):
                (directory / "core.out").write_text("mode: set\ncore.go:1.1,2.2 8 1\n")
            new = head / "modules" / "new.cov"
            new.write_text("mode: set\npkg/a.go:1.1,2.2 4 0\n")
            command = CLI + [str(base), str(head), "--json"]
            run = subprocess.run(command + ["--min-coverage", "80"], capture_output=True, text=True)
            self.assertEqual(run.returncode, 1, run.stderr)
            self.assertIn("modules/new.cov: coverage 0.00% (0/4)", run.stderr)
            data = json.loads(run.stdout)
            self.assertEqual(data["head_only_totals"], {"modules/new.cov": [0, 4]})
            self.assertEqual(list(data["profiles"]), ["core.out"])
            # Drop-only gating must not fabricate a baseline for an added module.
            self.assertFalse(evaluate_thresholds(data, max_drop_pp="0"))
            self.assertFalse(evaluate_thresholds(data, min_coverage="0"))

            # Filtering and exact arithmetic must be identical to a matched profile.
            new.write_text("mode: set\npkg/a.go:1.1,2.2 2 1\npkg/b.go:1.1,2.2 1 0\n"
                           "pkg/model.pb.go:1.1,2.2 12 0\n")
            data = compare_dirs(base, head, exclude=("*.pb.go",))
            self.assertEqual(data["head_only_totals"]["modules/new.cov"], [2, 3])
            self.assertFalse(evaluate_thresholds(data, min_coverage="200/3"))
            self.assertTrue(evaluate_thresholds(data, min_coverage="66.666666666666667"))

    def test_directory_gates_require_applicable_profiles(self):
        with tempfile.TemporaryDirectory() as tmp:
            base, head = Path(tmp, "base"), Path(tmp, "head")
            base.mkdir()
            head.mkdir()
            (base / "old.out").write_text("mode: set\nold.go:1.1,2.2 1 1\n")
            args = CLI + [str(base), str(head)]
            for flag, message in [("--min-coverage", "candidate profile"),
                                  ("--max-drop-pp", "matched profile")]:
                run = subprocess.run(args + [flag, "0"], capture_output=True, text=True)
                self.assertEqual(run.returncode, 2, run.stderr)
                self.assertIn(message, run.stderr)
            (head / "new.out").write_text("mode: set\nnew.go:1.1,2.2 1 1\n")
            self.assertEqual(subprocess.run(args + ["--min-coverage", "100"],
                                            capture_output=True).returncode, 0)
            self.assertEqual(subprocess.run(args + ["--max-drop-pp", "0"],
                                            capture_output=True).returncode, 2)
            self.assertEqual(subprocess.run(args, capture_output=True).returncode, 0)
            self.assertEqual(subprocess.run(args + ["--strict-scope"], capture_output=True).returncode, 1)

    def test_directory_rejects_unusable_new_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            base, head = Path(tmp, "base"), Path(tmp, "head")
            base.mkdir()
            head.mkdir()
            new = head / "new.out"
            new.write_text("not a coverage profile\n")
            with self.assertRaisesRegex(ValueError, "new.out: missing or invalid profile mode"):
                compare_dirs(base, head)
            new.write_text("mode: set\npkg/a.go:1.1,2.2 1 1\npkg\\a.go:1.1,2.2 1 0\n")
            with self.assertRaisesRegex(ValueError, "new.out: .*normalization collision"):
                compare_dirs(base, head, normalize_separators=True)
            with self.assertRaisesRegex(ValueError, "new.out: no measurable statements"):
                compare_dirs(base, head, exclude=("*.go",))

    def test_html_xss_escaping_and_csp(self):
        evil_path = 'pkg/<img src=x onerror="alert(1)">/a.go'
        report = compare({evil_path: (1, 2)}, {evil_path: (2, 2)}, by_package=True)
        out = render_html(report)
        self.assertIn("default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'", out)
        self.assertNotIn("script-src", out)
        self.assertNotIn("<script", out.lower())
        self.assertNotIn("<img", out.lower())
        self.assertIn("&lt;img src=x onerror=&quot;alert(1)&quot;&gt;", out)

        single_out = render_html(inspect_profile({evil_path: (1, 2)}))
        self.assertNotIn("<img", single_out.lower())
        self.assertIn("&lt;img", single_out)

    def test_normalize_separators_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            windows = Path(tmp) / "windows.out"
            windows.write_text(BASE.read_text(encoding="utf-8").replace("/", chr(92)),
                               encoding="utf-8")
            command = CLI + [str(BASE), str(windows), "--strict-scope"]
            exact = subprocess.run(command + ["--json"], capture_output=True, text=True)
            self.assertEqual(exact.returncode, 1)
            report = json.loads(exact.stdout)
            self.assertTrue(report["scope_changed"])
            self.assertEqual(len(report["files"]), 4)
            normalized = subprocess.run(command + ["--json", "--normalize-separators"],
                                        capture_output=True, text=True)
            self.assertEqual(normalized.returncode, 0, normalized.stderr)
            report = json.loads(normalized.stdout)
            self.assertFalse(report["scope_changed"])
            self.assertEqual(report["files"], [])
            self.assertEqual(report["before"], [8, 20])
            self.assertEqual(report["after"], [8, 20])
            rendered = subprocess.run(command + ["--normalize-separators"],
                                      capture_output=True, text=True)
            self.assertEqual(rendered.returncode, 0, rendered.stderr)
            self.assertEqual(len(rendered.stdout.splitlines()), 1)

    def test_normalize_separators_keeps_case_and_drive_letters(self):
        base = {"C:/src/Foo.go": (1, 2), "D:/src/bar.go": (2, 2)}
        head = {r"C:\src\foo.go": (1, 2), r"E:\src\bar.go": (2, 2)}
        report = compare(base, head, normalize_separators=True)
        self.assertTrue(report["scope_changed"])
        self.assertEqual(len(report["files"]), 4)
        self.assertEqual(report["before"], report["after"])
        self.assertIn(r"C:\src\foo.go", head)

    def test_normalize_separators_collision_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            collision = Path(tmp) / "collision.out"
            collision.write_text("mode: set\n"
                                 "app/a.go:1.1,2.2 1 1\n"
                                 "app\\a.go:1.1,2.2 1 0\n", encoding="utf-8")
            for base, head in [(collision, BASE), (BASE, collision)]:
                with self.subTest(base=base):
                    command = CLI + [str(base), str(head), "--json"]
                    exact = subprocess.run(command, capture_output=True, text=True)
                    self.assertEqual(exact.returncode, 0)
                    normalized = subprocess.run(command + ["--normalize-separators"],
                                                capture_output=True, text=True)
                    self.assertEqual(normalized.returncode, 2)
                    self.assertIn("collision", normalized.stderr)
                    self.assertIn("app/a.go", normalized.stderr)
                    self.assertEqual(normalized.stdout, "")

    def test_normalize_separators_reports_real_coverage_change(self):
        base = {"C:/src/foo.go": (1, 2)}
        head = {r"C:\src\foo.go": (2, 2)}
        report = compare(base, head, normalize_separators=True)
        self.assertFalse(report["scope_changed"])
        self.assertEqual(report["delta_pp"], 50)
        self.assertEqual(report["files"], [
            {"file": "C:/src/foo.go", "scope": "both",
             "before": [1, 2], "after": [2, 2], "impact_pp": 50.0}
        ])

    def test_summary_action_compare_and_thresholds(self):
        with tempfile.TemporaryDirectory() as tmp:
            gh_out = Path(tmp) / "output"
            gh_sum = Path(tmp) / "summary.md"
            env = {
                **os.environ,
                "COVER_BASE": str(BASE),
                "COVER_HEAD": str(HEAD),
                "COVER_STRICT": "false",
                "COVER_NORMALIZE": "false",
                "COVER_BY_PACKAGE": "true",
                "COVER_EXCLUDE": "",
                "COVER_MIN_COVERAGE": "85",
                "COVER_MAX_DROP_PP": "0",
                "GITHUB_OUTPUT": str(gh_out),
                "GITHUB_STEP_SUMMARY": str(gh_sum),
            }
            run = subprocess.run(SUMMARY, env=env, capture_output=True, text=True)
            self.assertEqual(run.returncode, 1)
            out_kv = dict(line.split("=", 1) for line in gh_out.read_text(encoding="utf-8").splitlines())
            self.assertEqual(out_kv["delta"], "40.0")
            self.assertEqual(out_kv["changed"], "true")
            self.assertEqual(out_kv["before_pct"], "40.00")
            self.assertEqual(out_kv["after_pct"], "80.00")
            self.assertEqual(out_kv["threshold_failed"], "true")
            md = gh_sum.read_text(encoding="utf-8")
            self.assertIn("Largest changes by package", md)
            self.assertIn("Threshold check failed", md)

    def test_summary_action_single_profile_and_security_bounds(self):
        with tempfile.TemporaryDirectory() as tmp:
            prof = Path(tmp) / "xss.out"
            lines = ["mode: set"]
            evil = "a|<script>alert(1)</script>/" + ("x" * 240) + ".go"
            lines.append(f"{evil}:1.1,2.2 4 1")
            for i in range(40):
                lines.append(f"pkg/f{i:02d}.go:1.1,2.2 2 {i % 2}")
            prof.write_text("\n".join(lines) + "\n", encoding="utf-8")

            gh_out = Path(tmp) / "output"
            gh_sum = Path(tmp) / "summary.md"
            env = {
                **os.environ,
                "COVER_BASE": "",
                "COVER_HEAD": str(prof),
                "COVER_STRICT": "false",
                "COVER_NORMALIZE": "false",
                "COVER_BY_PACKAGE": "true",
                "COVER_EXCLUDE": "",
                "COVER_MIN_COVERAGE": "",
                "COVER_MAX_DROP_PP": "",
                "GITHUB_OUTPUT": str(gh_out),
                "GITHUB_STEP_SUMMARY": str(gh_sum),
            }
            run = subprocess.run(SUMMARY, env=env, capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            out_kv = dict(line.split("=", 1) for line in gh_out.read_text(encoding="utf-8").splitlines())
            self.assertEqual(out_kv["delta"], "")
            self.assertEqual(out_kv["before_pct"], "")
            self.assertEqual(out_kv["changed"], "false")
            self.assertEqual(out_kv["threshold_failed"], "false")
            md = gh_sum.read_text(encoding="utf-8")
            self.assertNotIn("<script>", md)
            self.assertIn("&lt;script&gt;", md)
            self.assertIn("&#124;", md)
            # Table row count bounded to 30 entries per table.
            file_section = md.split("### Coverage by file", 1)[1]
            data_rows = [l for l in file_section.splitlines() if l.startswith("| <code>")]
            self.assertEqual(len(data_rows), 30)
            # Path truncated to 200 chars before escaping.
            self.assertNotIn("x" * 210, md)

    def test_summary_action_exits_2_on_invalid_inputs_and_strips_output_newlines(self):
        import summary

        with tempfile.TemporaryDirectory() as tmp:
            gh_out = Path(tmp) / "output"
            gh_sum = Path(tmp) / "summary.md"
            base_env = {
                **os.environ,
                "COVER_BASE": "",
                "COVER_HEAD": str(HEAD),
                "COVER_FORMAT": "auto",
                "COVER_STRICT": "false",
                "COVER_NORMALIZE": "false",
                "COVER_BY_PACKAGE": "false",
                "GITHUB_OUTPUT": str(gh_out),
                "GITHUB_STEP_SUMMARY": str(gh_sum),
            }
            cases = [
                ({"COVER_STRICT": "maybe"}, "COVER_STRICT must be true or false"),
                ({"COVER_FORMAT": "clover"}, "COVER_FORMAT must be one of"),
                ({"COVER_HEAD": ""}, "head input is required"),
                ({"COVER_HEAD": str(Path(tmp) / "missing.out")}, "Cannot compare coverage:"),
            ]
            for overrides, expected_err in cases:
                with self.subTest(overrides=overrides):
                    run = subprocess.run(
                        SUMMARY, env={**base_env, **overrides}, capture_output=True, text=True,
                    )
                    self.assertEqual(run.returncode, 2, run.stderr)
                    self.assertIn(expected_err, run.stderr)

            old_out = os.environ.get("GITHUB_OUTPUT")
            os.environ["GITHUB_OUTPUT"] = str(gh_out)
            try:
                summary._write_outputs([("delta", "1.0\r\nevil=injected")])
            finally:
                if old_out is None:
                    os.environ.pop("GITHUB_OUTPUT", None)
                else:
                    os.environ["GITHUB_OUTPUT"] = old_out
            self.assertEqual(gh_out.read_text(encoding="utf-8").splitlines(), ["delta=1.0  evil=injected"])


if __name__ == "__main__":
    unittest.main()
