"""coverwhy-check against reports produced here by Go and coverage.py, plus adversarial inputs.

The projects are small controlled ones written by these tests; they are not user data.
Producer tests skip when the tool is absent.
"""
import contextlib
import difflib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import coverwhy_policy as policy

HAS_GO = shutil.which("go") is not None
HAS_COVERAGE = importlib.util.find_spec("coverage") is not None


def patch_text(path, before, after):
    body = "".join(difflib.unified_diff(before.splitlines(True), after.splitlines(True),
                                        f"a/{path}", f"b/{path}"))
    return f"diff --git a/{path} b/{path}\n{body}" if body else ""


class Workspace(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def lcov(self, name, files):
        out = []
        for path, lines in files.items():
            out.append(f"SF:{path}")
            out.extend(f"DA:{n},{hit}" for n, hit in lines.items())
            out.append("end_of_record")
        self.write(name, "\n".join(out) + "\n")

    def check(self, config, *args, code=None):
        self.write("coverwhy.json", json.dumps({"schema_version": 1, **config}))
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = policy.main(["--config", str(self.root / "coverwhy.json"), "--json", *args])
        if code is not None:
            self.assertEqual(status, code, out.getvalue() + err.getvalue())
        return (json.loads(out.getvalue()) if out.getvalue() else err.getvalue()), status

    def statuses(self, report):
        return {(c["scope"], c["kind"], c["rule"]): c["status"] for c in report["checks"]}

    def reasons(self, report):
        return " | ".join(p["reason"] for p in report["problems"])


GO_BEFORE = """package calc

func Add(a, b int) int {
\treturn a + b
}
"""
GO_AFTER = GO_BEFORE + """
func Sub(a, b int) int {
\t// never exercised
\treturn a - b
}
"""
GO_TEST = """package calc

import "testing"

func TestAdd(t *testing.T) {
\tif Add(1, 2) != 3 {
\t\tt.Fatal("bad")
\t}
}
"""


@unittest.skipUnless(HAS_GO, "Go toolchain not installed")
class GoProducerTests(Workspace):
    def setUp(self):
        super().setUp()
        self.write("go.mod", "module example.com/demo\n\ngo 1.20\n")
        self.write("calc/calc.go", GO_AFTER)
        self.write("calc/calc_test.go", GO_TEST)
        env = dict(os.environ, GOFLAGS="-mod=mod", GOTOOLCHAIN="local")
        subprocess.run(["go", "test", "-coverprofile=../unit.out", "./..."], cwd=self.root / "calc",
                       check=True, capture_output=True, env=env)
        shutil.move(str(self.root / "unit.out"), str(self.root / "unit.out"))
        self.write("change.patch", patch_text("calc/calc.go", GO_BEFORE, GO_AFTER))
        self.config = {"flags": {"unit": {"format": "go", "reports": ["unit.out"]}}}

    def test_patch_coverage_from_a_real_profile(self):
        report, _ = self.check({**self.config, "patch": {"min": "80"}},
                               "--diff", str(self.root / "change.patch"), code=1)
        rows = report["patch_files"]["calc/calc.go"]
        self.assertEqual(rows["uncovered"], [9])  # signature, comment and brace lines are not code
        self.assertEqual(rows["covered"], [])
        self.assertIn(8, rows["unmeasured"])
        self.assertEqual(report["verdict"], "fail")
        self.assertEqual(report["scopes"]["total"]["unit"], "statements")

    def test_project_and_patch_gates_are_independent(self):
        report, _ = self.check({**self.config, "project": {"min": "50"}, "patch": {"min": "80"}},
                               "--diff", str(self.root / "change.patch"), code=1)
        self.assertEqual(self.statuses(report), {("total", "project", "min"): "pass",
                                                 ("total", "patch", "min"): "fail"})


@unittest.skipUnless(HAS_GO, "Go toolchain not installed")
class GoShardTests(Workspace):
    """Profiles from separate real test runs of one package."""

    def setUp(self):
        super().setUp()
        self.write("go.mod", "module example.com/demo\n\ngo 1.20\n")
        self.write("calc/calc.go", GO_AFTER)
        self.write("calc/calc_test.go", GO_TEST + """
func TestSub(t *testing.T) {
\tif Sub(3, 2) != 1 {
\t\tt.Fatal("bad")
\t}
}
""")
        for name, only in (("add", "TestAdd"), ("sub", "TestSub")):
            subprocess.run(["go", "test", "-run", only, f"-coverprofile={self.root / name}.out", "./calc"],
                           cwd=self.root, check=True, capture_output=True,
                           env=dict(os.environ, GOTOOLCHAIN="local"))

    def flags(self, *reports):
        return {"flags": {"unit": {"format": "go", "reports": list(reports)}}}

    def test_shards_merge_and_a_dropped_test_shows_as_lost_lines(self):
        report, _ = self.check({**self.flags("add.out", "sub.out"), "project": {"min": "100"}},
                               "--save-snapshot", str(self.root / "base.json"), code=0)
        self.assertEqual(report["scopes"]["total"]["covered"], 2)
        # Preserve the same declared report inventory; a fresh zero-coverage
        # invocation of the second workload is a comparable observation, whereas
        # deleting a report from the config changes the measurement identity.
        subprocess.run(["go", "test", "-run", "^$", f"-coverprofile={self.root / 'sub.out'}", "./calc"],
                       cwd=self.root, check=True, capture_output=True, env=dict(os.environ, GOTOOLCHAIN="local"))
        report, _ = self.check({**self.flags("add.out", "sub.out"), "indirect": {"max_lost_lines": 0}},
                               "--baseline", str(self.root / "base.json"), code=1)
        self.assertEqual(report["indirect"]["lost"], {"calc/calc.go": [9]})


PY_BEFORE = """def sign(n):
    if n > 0:
        return 1
    return 0
"""
PY_AFTER = """def sign(n):
    if n > 0:
        return 1
    if n < 0:
        return -1
    return 0
"""


@unittest.skipUnless(HAS_COVERAGE, "coverage.py not installed")
class CoveragePyProducerTests(Workspace):
    def produce(self, call):
        self.write("app.py", PY_AFTER)
        self.write("run.py", f"import app\n{call}\n")
        env = dict(os.environ, COVERAGE_FILE=str(self.root / ".coverage"))
        for command in (["run", "--include=app.py", "run.py"], ["json", "-o", "cov.json"],
                        ["lcov", "-o", "cov.lcov"], ["xml", "-o", "cov.xml"]):
            subprocess.run([sys.executable, "-m", "coverage", *command], cwd=self.root,
                           check=True, capture_output=True, env=env)
        self.write("change.patch", patch_text("app.py", PY_BEFORE, PY_AFTER))

    def test_three_producer_formats_agree(self):
        self.produce("app.sign(1); app.sign(0)")
        for fmt, name in (("coverage-py", "cov.json"), ("lcov", "cov.lcov"), ("cobertura", "cov.xml")):
            with self.subTest(fmt):
                report, _ = self.check({"flags": {"unit": {"format": fmt, "reports": [name]}},
                                        "patch": {"min": "60"}},
                                       "--diff", str(self.root / "change.patch"), code=1)
                self.assertEqual(report["patch_files"]["app.py"],
                                 {"covered": [4], "uncovered": [5], "partial": [], "unmeasured": []}, report)
                self.assertEqual(report["scopes"]["total"]["patch"]["percent"], "50.00")


class CppHeaderPolicyTests(Workspace):
    """C/C++ reports establish language scope, including source in headers."""

    def setUp(self):
        super().setUp()
        self.before = "int main() {\n    return 1;\n}\n"
        self.after = "int main() {\n    return 0;\n}\n"
        self.write("main.cpp", self.after)
        self.config = {"flags": {"unit": {"format": "lcov", "reports": ["unit.info"]}},
                       "project": {"min": "100"}, "patch": {"min": "100"}}
        self.lcov("unit.info", {"main.cpp": {1: 1, 2: 1, 3: 1}})

    def evaluate(self, path, body, *, with_cpp=False, code):
        self.write(path, body)
        diff = patch_text(path, "", body)
        if with_cpp:
            diff = patch_text("main.cpp", self.before, self.after) + diff
        self.write("change.patch", diff)
        return self.check(self.config, "--diff", str(self.root/"change.patch"), code=code)[0]

    def test_unreported_header_implementation_blocks_patch_gate(self):
        body = "inline int untested() {\n    return 42;\n}\n"
        for suffix in (".h", ".hh", ".hpp", ".hxx", ".h++", ".H", ".inl", ".ipp", ".tpp", ".tcc"):
            for with_cpp in (False, True):
                with self.subTest(suffix=suffix, with_cpp=with_cpp):
                    path = "feature" + suffix
                    report = self.evaluate(path, body, with_cpp=with_cpp, code=1)
                    self.assertEqual(self.statuses(report)[("total","patch","min")], "inconclusive")
                    self.assertEqual(self.statuses(report)[("total","project","min")], "pass")
                    self.assertIn("absent from every report", self.reasons(report))
                    self.assertIn(path, [p["path"] for p in report["problems"]])

    def test_measured_header_and_noncode_controls(self):
        body = "inline int tested() {\n    return 42;\n}\n"
        self.lcov("unit.info", {"main.cpp": {1: 1, 2: 1, 3: 1},
                                "feature.hpp": {1: 1, 2: 1, 3: 1}})
        report = self.evaluate("feature.hpp", body, code=0)
        self.assertEqual(self.statuses(report)[("total","patch","min")], "pass")
        self.assertEqual(report["patch_files"]["feature.hpp"]["covered"], [1,2,3])
        self.lcov("unit.info", {"main.cpp": {1: 1, 2: 1, 3: 1}})
        for path, text in (("comment.hpp", "// Comment only.\n"), ("notes.md", "Documentation.\n")):
            report = self.evaluate(path, text, with_cpp=True, code=0)
            self.assertFalse(report["problems"])

class PolicyTests(Workspace):
    """Hand-written LCOV, so that each hazard is exact."""

    def setUp(self):
        super().setUp()
        self.write("api/a.js", "a()\nb()\nc()\n")
        self.write("web/w.js", "x()\ny()\n")
        self.lcov("unit.info", {"api/a.js": {1: 1, 2: 1, 3: 0}})
        self.lcov("e2e.info", {"web/w.js": {1: 1, 2: 1}})
        self.config = {"flags": {"unit": {"format": "lcov", "reports": ["unit.info"]},
                                 "e2e": {"format": "lcov", "reports": ["e2e.info"], "carryforward": True}},
                       "components": {"api": {"paths": ["api/**"], "project": {"min": "90"}},
                                      "web": {"paths": ["web/**"], "project": {"min": "90"}}},
                       "project": {"min": "70", "max_drop_pp": "0"}}

    def baseline(self):
        self.check(self.config, "--save-snapshot", str(self.root / "base.json"), "--commit", "a" * 40,
                   "--advisory", code=0)
        return str(self.root / "base.json")

    def test_component_and_flag_scopes(self):
        report, _ = self.check(self.config, code=1)
        self.assertEqual(report["scopes"]["component:api"]["percent"], "66.66")  # rounded down
        self.assertEqual(report["scopes"]["flag:e2e"]["percent"], "100.00")
        statuses = self.statuses(report)
        self.assertEqual(statuses[("component:api", "project", "min")], "fail")
        self.assertEqual(statuses[("component:web", "project", "min")], "pass")
        self.assertEqual(statuses[("total", "project", "max_drop_pp")], "inconclusive")  # no baseline

    def test_missing_report_never_passes(self):
        os.remove(self.root / "e2e.info")
        report, _ = self.check(self.config, code=1)
        self.assertIn("expected report is missing", self.reasons(report))
        self.assertEqual(self.statuses(report)[("total", "project", "min")], "inconclusive")
        self.assertEqual(report["scopes"]["flag:e2e"]["measured"], 0)

    def test_missing_shard_of_a_glob(self):
        self.config["flags"]["unit"] = {"format": "lcov", "reports": ["unit*.info"], "expected_reports": 2}
        report, _ = self.check(self.config, code=1)
        self.assertIn("expected 2 reports, found 1", self.reasons(report))

    def test_same_shard_twice(self):
        shutil.copy(self.root / "unit.info", self.root / "unit2.info")
        self.config["flags"]["unit"]["reports"] = ["unit.info", "unit2.info"]
        report, _ = self.check(self.config, code=1)
        self.assertIn("byte-identical", self.reasons(report))

    def test_shards_are_ored(self):
        self.lcov("unit2.info", {"api/a.js": {1: 0, 2: 0, 3: 1}})
        self.config["flags"]["unit"]["reports"] = ["unit.info", "unit2.info"]
        report, _ = self.check({"flags": self.config["flags"]}, code=0)
        self.assertEqual(report["scopes"]["flag:unit"]["covered"], 3)

    def test_shards_that_measure_different_lines(self):
        self.lcov("unit2.info", {"api/a.js": {1: 1}})
        self.config["flags"]["unit"]["reports"] = ["unit.info", "unit2.info"]
        report, _ = self.check(self.config, code=1)
        self.assertIn("measure different lines", self.reasons(report))

    def test_stale_and_foreign_reports(self):
        for files, reason in (({"api/a.js": {9: 1}}, "past the end"),
                              ({"api/gone.js": {1: 1}}, "not in the source tree"),
                              ({"/ci/build/api/a.js": {1: 1}}, "add path_fixes"),
                              ({"../api/a.js": {1: 1}}, "add path_fixes")):
            with self.subTest(reason):
                self.lcov("unit.info", files)
                report, _ = self.check(self.config, code=1)
                self.assertIn(reason, self.reasons(report))

    def test_path_fixes_and_absolute_paths_under_the_root(self):
        self.lcov("unit.info", {"/ci/build/api/a.js": {1: 1, 2: 1, 3: 1}})
        self.lcov("e2e.info", {str(self.root / "web/w.js"): {1: 1, 2: 1}})
        self.config["path_fixes"] = [{"from": "/ci/build/", "to": ""}]
        del self.config["project"]
        report, _ = self.check(self.config, code=0)
        self.assertEqual(report["verdict"], "pass")

    def test_windows_separators_and_drive_case(self):
        config = {"separators": False, "fixes": [("D:\\ci\\build\\", "")]}
        source = policy.Source(self.root)
        upper = str(self.root).upper().replace("/", "\\") + "\\web\\w.js"
        with mock.patch.object(policy, "_WINDOWS", True):
            for raw, expected in (("api\\a.js", "api/a.js"), (upper, "web/w.js"),
                                  ("d:\\CI\\build\\api\\a.js", "api/a.js"), ("E:\\other\\a.js", None)):
                with self.subTest(raw):
                    self.assertEqual(policy.normalize_path(raw, "lcov", config, source), expected)
        with mock.patch.object(policy, "_WINDOWS", False):  # a backslash is a name character
            self.assertEqual(policy.normalize_path("api\\a.js", "lcov", config, source), "api\\a.js")

    def test_link_leaving_the_root_is_not_read(self):
        outside = tempfile.NamedTemporaryFile(delete=False)
        outside.close()
        self.addCleanup(os.remove, outside.name)
        try:
            os.symlink(outside.name, self.root / "api/link.js")
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable")
        self.lcov("unit.info", {"api/link.js": {1: 1}})
        report, _ = self.check(self.config, code=1)
        self.assertIn("not in the source tree", self.reasons(report))

    def test_baseline_round_trip_passes(self):
        snapshot = self.baseline()
        self.config["components"] = {}
        report, _ = self.check(self.config, "--baseline", snapshot, code=0)
        self.assertEqual(self.statuses(report)[("total", "project", "max_drop_pp")], "pass")

    def test_denominator_shrinkage_is_not_an_improvement(self):
        snapshot = self.baseline()
        self.write("api/b.js", "q()\n")
        self.lcov("unit.info", {"api/a.js": {1: 1, 2: 1, 3: 0}, "api/b.js": {1: 0}})
        self.check(self.config, "--save-snapshot", str(self.root / "base2.json"), "--advisory", code=0)
        self.lcov("unit.info", {"api/a.js": {1: 1, 2: 1, 3: 0}})  # b.js drops out of the report
        report, _ = self.check(self.config, "--baseline", str(self.root / "base2.json"), code=1)
        self.assertIn("now missing from every report", self.reasons(report))
        self.assertEqual(self.statuses(report)[("total", "project", "max_drop_pp")], "inconclusive")
        self.assertEqual(self.statuses(report)[("total", "project", "min")], "inconclusive")
        self.assertTrue(snapshot)

    def test_deleted_file_is_a_legitimate_change(self):
        self.write("api/b.js", "q()\n")
        self.lcov("unit.info", {"api/a.js": {1: 1, 2: 1, 3: 0}, "api/b.js": {1: 0}})
        snapshot = self.baseline()
        os.remove(self.root / "api/b.js")
        self.lcov("unit.info", {"api/a.js": {1: 1, 2: 1, 3: 0}})
        del self.config["components"]["api"]
        report, _ = self.check(self.config, "--baseline", snapshot, code=0)
        self.assertEqual(report["problems"], [])

    def test_indirect_loss_on_an_unchanged_file(self):
        snapshot = self.baseline()
        self.lcov("unit.info", {"api/a.js": {1: 1, 2: 0, 3: 1}})
        config = {"flags": self.config["flags"], "indirect": {"max_lost_lines": 0}}
        report, _ = self.check(config, "--baseline", snapshot, code=1)
        self.assertEqual(report["indirect"], {"lost": {"api/a.js": [2]}, "gained": {"api/a.js": [3]}})

    def test_indirect_changes_follow_moved_lines(self):
        snapshot = self.baseline()
        before, after = "a()\nb()\nc()\n", "new()\na()\nb()\nc()\n"
        self.write("api/a.js", after)
        self.write("change.patch", patch_text("api/a.js", before, after))
        self.lcov("unit.info", {"api/a.js": {1: 1, 2: 1, 3: 0, 4: 0}})
        config = {"flags": self.config["flags"], "indirect": {"max_lost_lines": 0}}
        report, _ = self.check(config, "--baseline", snapshot, "--diff", str(self.root / "change.patch"), code=1)
        self.assertEqual(report["indirect"]["lost"], {"api/a.js": [3]})

    def test_diff_from_the_wrong_base(self):
        snapshot = self.baseline()
        self.write("api/a.js", "a()\nb()\nchanged()\n")
        self.write("change.patch", "")
        report, _ = self.check(self.config, "--baseline", snapshot, "--diff", str(self.root / "change.patch"), code=1)
        self.assertIn("wrong base", self.reasons(report))

    def test_carryforward_is_visible_and_bounded(self):
        snapshot = self.baseline()
        os.remove(self.root / "e2e.info")
        del self.config["components"]["api"]
        report, _ = self.check(self.config, "--baseline", snapshot,
                               "--commit", "b" * 40, "--save-snapshot", str(self.root / "next.json"), code=1)
        self.assertEqual(report["flags"]["e2e"]["carried"],
                         {"from_commit": "a" * 40, "runs": 1, "changed_files": []})
        self.assertEqual(report["flags"]["e2e"]["historical_reference_only"]["covered"], 2)
        self.assertEqual(report["flags"]["e2e"]["reports"], [])
        self.assertIsNone(report["scopes"]["flag:e2e"]["percent"])
        self.assertFalse(json.loads((self.root / "next.json").read_text())["complete"])
        report, _ = self.check(self.config, "--baseline", str(self.root / "next.json"), code=1)
        self.assertIn("itself incomplete", self.reasons(report))
        self.assertIsNone(report["flags"]["e2e"]["carried"])

    def test_carried_coverage_of_changed_file_is_not_current_measurement(self):
        snapshot = self.baseline()
        os.remove(self.root / "e2e.info")
        before, after = "x()\ny()\n", "x()\nz()\n"
        self.write("web/w.js", after)
        self.write("change.patch", patch_text("web/w.js", before, after))
        self.config["flags"]["e2e"]["patch"] = {"min": "0"}
        report, _ = self.check(self.config, "--baseline", snapshot, "--diff", str(self.root / "change.patch"), code=1)
        self.assertEqual(report["scopes"]["component:web"]["covered"], 0)
        self.assertEqual(report["scopes"]["component:web"]["measured"], 0)
        self.assertIsNone(report["scopes"]["component:web"]["percent"])
        self.assertEqual(report["flags"]["e2e"]["historical_reference_only"]["covered"], 2)
        self.assertEqual(self.statuses(report)[("flag:e2e", "patch", "min")], "inconclusive")
        self.assertIn("absent from every report", self.reasons(report))

    def test_new_file_is_not_missed_when_every_flag_is_carried(self):
        self.config = {"flags": {"e2e": self.config["flags"]["e2e"]}, "patch": {"min": "0"}}
        snapshot = self.baseline()
        os.remove(self.root / "e2e.info")
        self.write("web/new.js", "n()\n")
        self.write("change.patch", patch_text("web/new.js", "", "n()\n"))
        report, _ = self.check(self.config, "--baseline", snapshot,
                               "--diff", str(self.root / "change.patch"), code=1)
        self.assertIn("absent from every report", self.reasons(report))

    def test_no_baseline_means_no_carryforward(self):
        os.remove(self.root / "e2e.info")
        report, _ = self.check(self.config, code=1)
        self.assertIsNone(report["flags"]["e2e"]["carried"])

    def test_partly_uploaded_flag_is_not_carried(self):
        snapshot = self.baseline()
        self.config["flags"]["e2e"]["reports"] = ["e2e.info", "e2e-second.info"]
        report, _ = self.check(self.config, "--baseline", snapshot, code=1)
        self.assertIsNone(report["flags"]["e2e"]["carried"])
        self.assertIn("e2e-second.info", self.reasons(report))

    def test_incompatible_or_incomplete_baseline(self):
        snapshot = self.baseline()
        self.config["ignore"] = ["vendor/**"]
        report, _ = self.check(self.config, "--baseline", snapshot, code=1)
        self.assertIn("different flags", self.reasons(report))
        del self.config["ignore"]
        os.remove(self.root / "e2e.info")
        self.check(self.config, "--save-snapshot", str(self.root / "partial.json"), code=1)
        self.lcov("e2e.info", {"web/w.js": {1: 1, 2: 1}})
        report, _ = self.check(self.config, "--baseline", str(self.root / "partial.json"), code=1)
        self.assertIn("itself incomplete", self.reasons(report))

    def test_changed_source_absent_from_reports(self):
        self.write("api/new.ts", "export const f = () => 1\n")
        self.write("change.patch", patch_text("api/new.ts", "", "export const f = () => 1\n"))
        report, _ = self.check({"flags": self.config["flags"], "patch": {"min": "0"}},
                               "--diff", str(self.root / "change.patch"), code=1)
        self.assertEqual(self.statuses(report)[("total", "patch", "min")], "inconclusive")
        report, _ = self.check({"flags": self.config["flags"], "patch": {"min": "0"}, "ignore": ["**/*.ts"]},
                               "--diff", str(self.root / "change.patch"), code=0)

    def test_report_outside_the_project_is_refused(self):
        outside = tempfile.NamedTemporaryFile("w", delete=False)
        outside.write("private\n")
        outside.close()
        self.addCleanup(os.remove, outside.name)
        self.config["flags"]["unit"]["reports"] = [outside.name]
        message, status = self.check(self.config, code=2)
        self.assertNotIn("private", message)

    def test_advisory_mode_and_text_output(self):
        self.write("coverwhy.json", json.dumps({"schema_version": 1, **self.config}))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            status = policy.main(["--config", str(self.root / "coverwhy.json"), "--advisory"])
        self.assertEqual(status, 0)
        self.assertIn("CoverWhy check: FAIL", out.getvalue())
        self.assertIn("component:api: 66.66% (2/3 lines)", out.getvalue())

    @unittest.skipUnless(shutil.which("git"), "git not installed")
    def test_diff_taken_from_local_git(self):
        def git(*args):
            return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                                   "-c", "commit.gpgsign=false", *args], cwd=self.root, check=True,
                                  capture_output=True, text=True).stdout.strip()
        self.write(".gitignore", "*.info\n*.json\n")
        git("init", "-q")
        git("add", ".")
        git("commit", "-qm", "base")
        first = git("rev-parse", "HEAD")
        snapshot = str(self.root / "base.json")
        self.check(self.config, "--save-snapshot", snapshot, "--commit", first, "--advisory", code=0)
        self.write("api/a.js", "a()\nb()\nc()\nd()\n")
        git("commit", "-qam", "head")
        self.lcov("unit.info", {"api/a.js": {1: 1, 2: 1, 3: 0, 4: 1}})
        report, _ = self.check({"flags": self.config["flags"], "patch": {"min": "100"}},
                               "--git-base", first, "--baseline", snapshot, code=0)
        self.assertEqual(report["patch_files"]["api/a.js"]["covered"], [4])
        self.assertEqual(report["commit"], git("rev-parse", "HEAD"))

    def test_usage_errors_are_exit_2(self):
        for config in ({"flags": self.config["flags"], "projects": {"min": "1"}},
                       {"flags": self.config["flags"], "project": {"minimum": "1"}},
                       {"flags": self.config["flags"], "project": {"min": 80}},
                       {"flags": self.config["flags"], "project": {}},
                       {"flags": {"u": {"format": "lcov", "reports": ["*.info"]}}},
                       {"flags": {}}):
            with self.subTest(config=config):
                self.check(config, code=2)
        self.check(self.config, "--baseline", str(self.root / "unit.info"), code=2)

    def test_existing_snapshot_is_not_overwritten(self):
        snapshot = self.baseline()
        self.check(self.config, "--save-snapshot", snapshot, code=2)


class GlobTests(unittest.TestCase):
    def test_segments(self):
        match = lambda pattern, path: bool(policy.glob_regex(pattern).match(path))
        self.assertTrue(match("api/**", "api/x/y.go"))
        self.assertTrue(match("**/*.go", "main.go"))
        self.assertFalse(match("api/*", "api/x/y.go"))
        self.assertFalse(match("api/**", "web/api/x.go"))


if __name__ == "__main__":
    unittest.main()
