"""Explicit component flag/path intersection on real CLI processes."""
import copy
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

from test_coverwhy_policy import Workspace, patch_text
from test_policy_metric_gates import SOURCE, lcov

SOURCE_ROOT = Path(__file__).resolve().parent
HAS_COVERAGE = importlib.util.find_spec("coverage") is not None


class ComponentFlags(Workspace):
    def setUp(self):
        super().setUp()
        self.write("api/a.js", "a()\nb()\nc()\n")
        self.write("web/w.js", "x()\ny()\n")
        self.lcov("unit.info", {"api/a.js": {1: 1, 2: 1, 3: 0}})
        self.lcov("e2e.info", {"api/a.js": {1: 0, 2: 0, 3: 1}, "web/w.js": {1: 1, 2: 1}})
        self.flags = {"unit": {"format": "lcov", "reports": ["unit.info"]},
                      "e2e": {"format": "lcov", "reports": ["e2e.info"]}}

    def invoke(self, config, *args, code):
        config_path = self.write("coverwhy.json", json.dumps({"schema_version": 1, **config}))
        script = (f"import sys;sys.path.insert(0,{str(SOURCE_ROOT)!r});"
                  "import coverwhy_policy;sys.exit(coverwhy_policy.main())")
        run = subprocess.run([sys.executable, "-B", "-I", "-c", script,
                              "--config", str(config_path), "--json", *map(str, args)],
                             cwd=self.root, capture_output=True, timeout=30)
        self.assertEqual(run.returncode, code, (run.stdout, run.stderr))
        if code == 2:
            self.assertFalse(run.stdout)
            self.assertNotIn(b"Traceback", run.stderr)
            return run.stderr.decode()
        self.assertFalse(run.stderr)
        return json.loads(run.stdout)

    def config(self, flags, *, paths=None, **gates):
        component = {"paths": ["api/**"] if paths is None else paths, **gates}
        if flags is not None:
            component["flags"] = flags
        return {"flags": copy.deepcopy(self.flags), "components": {"api": component}}

    def row(self, report):
        return report["scopes"]["component:api"]

    def status(self, report, kind, rule="min"):
        return self.statuses(report)["component:api", kind, rule]

    def test_single_explicit_flag_does_not_borrow_excluded_hits(self):
        old = self.invoke(self.config(None, project={"min": "90"}), code=0)
        self.assertEqual(self.row(old)["percent"], "100.00")
        report = self.invoke(self.config(["unit"], project={"min": "90"}), code=1)
        self.assertEqual((self.row(report)["covered"], self.row(report)["measured"]), (2, 3))
        self.assertEqual(self.status(report, "project"), "fail")
        self.assertEqual(self.row(report)["selected_flags"], ["unit"])
        self.assertEqual(report["scopes"]["total"]["covered"], 5)

    def test_multi_flag_subset_filters_path_and_ors_only_compatible_selected_hits(self):
        self.lcov("unit.info", {"api/a.js": {1: 1, 2: 0, 3: 0}, "web/w.js": {1: 1, 2: 0}})
        self.lcov("other.info", {"api/a.js": {1: 0, 2: 1, 3: 0}, "web/w.js": {1: 0, 2: 1}})
        self.flags["other"] = {"format": "lcov", "reports": ["other.info"]}
        report = self.invoke(self.config(["other", "unit"], project={"min": "90"}), code=1)
        self.assertEqual((self.row(report)["covered"], self.row(report)["measured"]), (2, 3))
        self.assertEqual(self.row(report)["selected_flags"], ["other", "unit"])
        self.assertEqual(self.status(report, "project"), "fail")
        self.assertEqual(report["scopes"]["total"]["percent"], "100.00")
        # Configuration order cannot change the selection, gates or JSON.
        again = self.invoke(self.config(["unit", "other"], project={"min": "90"}), code=1)
        self.assertEqual(report, again)

    def test_explicit_all_flags_matches_legacy_path_only_except_selection_label(self):
        legacy = self.invoke(self.config(None, project={"min": "100"}), code=0)
        explicit = self.invoke(self.config(["unit", "e2e"], project={"min": "100"}), code=0)
        self.assertEqual(self.row(explicit).pop("selected_flags"), ["e2e", "unit"])
        self.assertEqual(legacy, explicit)

    def test_bad_flag_selectors_reject_not_silent_defaults(self):
        for bad in ([], ["unit", "unit"], ["unknown"], ["unit", "missing"], ["u.*"],
                    "unit", 1, [1], [""], {"unit": True}):
            with self.subTest(bad=bad):
                self.assertIn("components.api.flags", self.invoke(self.config(bad, project={"min":"0"}), code=2))
        conf = self.config(["unit"], project={"min":"0"})
        conf["components"]["api"]["flags"] = None
        self.assertIn("components.api.flags", self.invoke(conf, code=2))

    def test_baseline_relative_and_patch_use_selected_subset_not_total(self):
        # All lines are covered globally even as unit's own coverage falls.
        self.lcov("e2e.info", {"api/a.js": {1: 1, 2: 1, 3: 1}, "web/w.js": {1: 1, 2: 1}})
        config = self.config(None, project={"min": "100"})
        snapshot = self.root / "base.json"
        self.invoke(config, "--save-snapshot", snapshot, "--commit", "a"*40, code=0)
        self.assertTrue(json.loads(snapshot.read_bytes())["complete"])
        before, after = "a()\nb()\nc()\n", "aa()\nb()\nc()\n"
        self.write("api/a.js", after)
        patch = self.write("change.patch", patch_text("api/a.js", before, after))
        self.lcov("unit.info", {"api/a.js": {1: 0, 2: 1, 3: 0}})
        conf = self.config(["unit"], project={"max_drop_pp": "0"}, patch={"min": "100"})
        conf["project"] = {"max_drop_pp": "0"}
        conf["patch"] = {"min": "100"}
        report = self.invoke(conf, "--baseline", snapshot, "--diff", patch, code=1)
        self.assertEqual(self.status(report, "project", "max_drop_pp"), "fail")
        self.assertEqual(self.status(report, "patch"), "fail")
        self.assertEqual(self.row(report)["patch"]["covered"], 0)
        self.assertEqual(self.row(report)["patch"]["uncovered"], 1)
        self.assertEqual(self.statuses(report)["total", "project", "max_drop_pp"], "pass")
        self.assertEqual(self.statuses(report)["total", "patch", "min"], "pass")

    def test_missing_or_partial_selected_flag_never_borrowed_from_excluded_flag(self):
        self.lcov("third.info", {"api/a.js": {1: 1, 2: 1, 3: 1}})
        self.flags["third"] = {"format": "lcov", "reports": ["third.info"]}
        (self.root / "e2e.info").unlink()
        report = self.invoke(self.config(["unit", "e2e"], project={"min": "0"}), code=1)
        self.assertIsNone(self.row(report)["percent"])
        self.assertEqual(self.status(report, "project"), "inconclusive")
        self.flags["e2e"]["reports"] = ["e2e.info", "e2e-more.info"]
        self.lcov("e2e-more.info", {"api/a.js": {1: 0, 2: 0, 3: 1}})
        report = self.invoke(self.config(["unit", "e2e"], project={"min": "0"}), code=1)
        self.assertEqual(self.status(report, "project"), "inconclusive")
        self.assertIsNone(self.row(report)["percent"])

    def test_unselected_missing_flag_does_not_change_local_measurement_but_global_stays_strict(self):
        (self.root / "e2e.info").unlink()
        report = self.invoke(self.config(["unit"], project={"min": "60"}), code=1)
        self.assertEqual(self.row(report)["percent"], "66.66")
        self.assertEqual(self.status(report, "project"), "pass")
        self.assertEqual(report["verdict"], "inconclusive")
        self.assertIsNone(report["scopes"]["total"]["percent"])

    def test_no_selected_report_for_changed_source_cannot_be_green(self):
        self.write("api/new.py", "a=1\n")
        self.lcov("e2e.info", {"api/a.js": {1: 0, 2: 0, 3: 1}, "api/new.py": {1: 1}})
        patch = self.write("change.patch", patch_text("api/new.py", "", "a=1\n"))
        report = self.invoke(self.config(["unit"], patch={"min":"0"}), "--diff", patch, code=1)
        self.assertEqual(self.status(report, "patch"), "inconclusive")
        self.assertIsNone(self.row(report)["patch"]["percent"])
        self.assertIn("component:api", self.reasons(report))

    def test_patch_outside_component_is_not_applicable(self):
        before, after = "x()\ny()\n", "x2()\ny()\n"
        self.write("web/w.js", after)
        patch = self.write("change.patch", patch_text("web/w.js", before, after))
        report = self.invoke(self.config(["unit"], patch={"min":"100"}), "--diff", patch, code=0)
        self.assertEqual(self.status(report, "patch"), "not_applicable")
        self.assertEqual(self.row(report)["patch"]["measured"], 0)

    def test_selected_carryforward_is_historical_only_for_component(self):
        self.flags["e2e"]["carryforward"] = True
        config = self.config(None)
        snapshot = self.root / "base.json"
        self.invoke(config, "--commit", "a"*40, "--save-snapshot", snapshot, code=0)
        (self.root / "e2e.info").unlink()
        report = self.invoke(self.config(["e2e"], project={"min":"0"}), "--baseline", snapshot, code=1)
        self.assertEqual(self.status(report, "project"), "inconclusive")
        self.assertEqual(self.row(report)["measured"], 0)
        self.assertIsNone(self.row(report)["percent"])
        self.assertIsNotNone(report["flags"]["e2e"]["historical_reference_only"])

    def test_selected_metric_gates_do_not_borrow_excluded_outcomes_or_entries(self):
        self.write("api/m.js", SOURCE)
        self.write("unit.info", lcov(path="api/m.js"))
        self.write("other.info", lcov(path="api/m.js", lines=((2, 0), (3, 1), (6, 0)),
                                      branches=((2, 0, 0, "0"), (2, 0, 1, "0")),
                                      functions=((1, "a", 0), (5, "b", 0))))
        self.write("e2e.info", lcov(path="api/m.js", lines=((2, 1), (3, 1), (6, 1)),
                                    branches=((2, 0, 0, "1"), (2, 0, 1, "1")),
                                    functions=((1, "a", 1), (5, "b", 1))))
        self.flags["other"] = {"format":"lcov", "reports":["other.info"]}
        gates = {"branches":{"project":{"min":"100"},"patch":{"min":"100"}},
                 "functions":{"project":{"min":"100"},"patch":{"min":"100"}}}
        patch = self.write("change.patch", patch_text("api/m.js", "", SOURCE))
        report = self.invoke(self.config(["unit", "other"], **gates), "--diff", patch, code=1)
        for metric, kind in (("branches", "branch"), ("functions", "function")):
            for section in ("project", "patch"):
                self.assertEqual(self.status(report, kind+"_"+section), "fail")
                self.assertEqual(self.row(report)["metrics"][metric][section]["percent"], "50.00")

    def test_selected_union_conflict_not_hidden_and_excluded_conflict_is_local_only(self):
        self.flags["other"] = {"format": "lcov", "reports": ["other.info"]}
        self.lcov("other.info", {"api/a.js": {3: 1}})
        report = self.invoke(self.config(["unit", "other"], project={"min": "0"}), code=1)
        self.assertEqual(self.status(report, "project"), "inconclusive")
        self.assertIsNone(self.row(report)["percent"])
        self.assertEqual(self.row(report)["measured"], 0)
        report = self.invoke(self.config(["unit"], project={"min": "60"}), code=1)
        self.assertEqual(self.status(report, "project"), "pass")
        self.assertEqual(self.row(report)["percent"], "66.66")
        self.assertEqual(report["verdict"], "inconclusive")

    def test_multi_flag_relative_baseline_union_is_not_global(self):
        self.flags["other"] = {"format":"lcov", "reports":["other.info"]}
        self.lcov("unit.info", {"api/a.js": {1: 1, 2: 0, 3: 0}})
        self.lcov("other.info", {"api/a.js": {1: 0, 2: 1, 3: 0}})
        self.lcov("e2e.info", {"api/a.js": {1: 1, 2: 1, 3: 1}, "web/w.js": {1: 1, 2: 1}})
        snapshot = self.root / "base.json"
        self.invoke(self.config(None), "--commit", "a"*40, "--save-snapshot", snapshot, code=0)
        self.lcov("other.info", {"api/a.js": {1: 0, 2: 0, 3: 0}})
        config = self.config(["unit", "other"], project={"max_drop_pp": "0"})
        config["project"] = {"max_drop_pp": "0"}
        report = self.invoke(config, "--baseline", snapshot, code=1)
        self.assertEqual(self.status(report, "project", "max_drop_pp"), "fail")
        check = next(c for c in report["checks"] if c["scope"] == "component:api")
        self.assertEqual(check["baseline"], "66.66")
        self.assertEqual(self.row(report)["percent"], "33.33")
        self.assertEqual(self.statuses(report)["total", "project", "max_drop_pp"], "pass")

    def test_extensionless_known_changed_source_is_not_silently_not_applicable(self):
        self.write("api/script", "run-task\n")
        self.lcov("e2e.info", {"api/a.js": {1: 0, 2: 0, 3: 1}, "api/script": {1: 1}})
        diff = self.write("change.patch", patch_text("api/script", "", "run-task\n"))
        report = self.invoke(self.config(["unit"], patch={"min":"0"}), "--diff", diff, code=1)
        self.assertEqual(self.status(report, "patch"), "inconclusive")
        self.assertIsNone(self.row(report)["patch"]["percent"])

    def test_missing_selected_metric_evidence_never_borrowed(self):
        self.write("api/m.js", SOURCE)
        self.write("unit.info", lcov(path="api/m.js", branches=None, functions=None))
        self.write("e2e.info", lcov(path="api/m.js", branches=((2,0,0,"1"),(2,0,1,"1"))))
        report = self.invoke(self.config(["unit"], branches={"project":{"min":"0"}},
                                         functions={"project":{"min":"0"}}), code=1)
        self.assertEqual(self.status(report, "branch_project"), "inconclusive")
        self.assertEqual(self.status(report, "function_project"), "inconclusive")

    @unittest.skipUnless(HAS_COVERAGE, "native coverage.py producer unavailable")
    def test_native_coverage_py_lcov_selected_branch_and_line_evidence(self):
        self.write("api/m.py", "def choose(x):\n    if x:\n        return 1\n    return 0\n")
        # No dependence on external packages, network or installed repository.
        env = dict(os.environ, COVERAGE_FILE=str(self.root/".coverage"),
                   PYTHONDONTWRITEBYTECODE="1")
        for name, choice in (("unit", "True"), ("e2e", "False")):
            self.write("run.py", f"from api.m import choose\nchoose({choice})\n")
            subprocess.run([sys.executable, "-B", "-m", "coverage", "run", "--branch", "--include=api/m.py", "run.py"],
                           cwd=self.root, env=env, capture_output=True, check=True)
            subprocess.run([sys.executable, "-B", "-m", "coverage", "lcov", "-o", name+".info"],
                           cwd=self.root, env=env, capture_output=True, check=True)
        report = self.invoke(self.config(["unit"], project={"min":"100"},
                                         branches={"project":{"min":"100"}}), code=1)
        self.assertEqual(self.row(report)["percent"], "75.00")
        self.assertEqual(self.row(report)["metrics"]["branches"]["project"]["percent"], "50.00")
        self.assertEqual(self.status(report, "branch_project"), "fail")
        self.assertEqual(report["scopes"]["total"]["percent"], "100.00")


if __name__ == "__main__":
    unittest.main()
