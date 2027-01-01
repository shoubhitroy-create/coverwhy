"""Native GCC v2 function-entry gate; branch arrays are not inventory proof."""
from pathlib import Path
import json
import importlib.util
import os
import shutil
import subprocess
import sys
import unittest

import test_policy_gcov_json_native as gcov_fixture
from coverwhy_function_evidence import parse_functions

ROOT = Path(__file__).resolve().parent
SOURCE = """int first(int flag) {
    if (flag) {
        return 2;
    }
    return 4;
}
int second(int flag) {
    if (flag) {
        return 3;
    }
    return 5;
}
int main(int argc, char **argv) {
    (void)argv;
    if (argc > 1) return first(1) == 2 ? 0 : 1;
    return second(0) == 5 ? 0 : 1;
}
"""


class NativeGcovFunctions(unittest.TestCase):
    def setUp(self):
        self.fixture = gcov_fixture.NativeGcovPolicy()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.root = self.fixture.root
        self.env = {**os.environ, "LC_ALL": "C", "PYTHONPATH": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1",
                    "GIT_AUTHOR_NAME": "Controlled fixture", "GIT_COMMITTER_NAME": "Controlled fixture",
                    "GIT_AUTHOR_EMAIL": "fixture@example.invalid", "GIT_COMMITTER_EMAIL": "fixture@example.invalid"}
        self.graph = self.fixture.compile("main.c", SOURCE)
        self.first = self.fixture.report(self.graph, "first", ("yes",))
        no_branches = self.fixture.run_tool([self.fixture.gcov, "-j", "-t", self.graph]).stdout
        self.no_branches = self.root / "first-no-branches.json"
        self.no_branches.write_bytes(no_branches)
        self.second = self.fixture.report(self.graph, "second", gzip=True)

    def run_tool(self, args, rc=0):
        result = subprocess.run(list(map(str, args)), cwd=self.root, env=self.env,
                                capture_output=True, check=False, timeout=30)
        self.assertEqual(result.returncode, rc, (args, result.stdout, result.stderr))
        return result

    def config(self, reports, gate):
        return {"schema_version": 1, "flags": {"native": {"format": "gcov-json", "reports": list(reports)}},
                **gate}

    def check(self, config, rc, args=()):
        (self.root / "coverwhy.json").write_text(json.dumps(config))
        p = self.run_tool([sys.executable, "-B", "-m", "coverwhy_policy", "--config", "coverwhy.json",
                           "--json", *args], rc)
        return json.loads(p.stdout) if p.stdout else p.stderr.decode()

    def test_native_function_entry_counts_and_no_branch_export_union(self):
        raw = json.loads(self.no_branches.read_bytes())["files"][0]
        self.assertEqual({x["name"]: x["execution_count"] for x in raw["functions"]},
                         {"first": 1, "second": 0, "main": 1})
        self.assertFalse(any(row["branches"] for row in raw["lines"]))
        with_branches = json.loads(self.first.read_bytes())["files"][0]
        self.assertEqual(sum(len(row["branches"]) for row in with_branches["lines"]), 6)
        observed = parse_functions(self.no_branches.read_bytes(), "gcov-json")["files"]["main.c"]
        self.assertEqual(observed["status"], "measured")
        self.assertEqual((sum(observed["functions"].values()), len(observed["functions"])), (2, 3))
        for report in (self.first, self.no_branches, self.second):
            for minimum, rc, verdict in (("66.66", 0, "pass"), ("66.67", 1, "fail")):
                with self.subTest(report=report, minimum=minimum):
                    got = self.check(self.config([report.name], {"functions": {"project": {"min": minimum}}}), rc)
                    self.assertEqual((got["verdict"], got["checks"][0]["actual"]), (verdict, "66.66"))
        got = self.check(self.config([self.no_branches.name, self.second.name],
                                     {"functions": {"project": {"min": "100"}}}), 0)
        self.assertEqual(got["checks"][0]["actual"], "100.00")
        got = self.check(self.config([self.no_branches.name], {"branches": {"project": {"min": "0"}}}), 1)
        self.assertEqual(got["verdict"], "inconclusive")

    def test_native_function_inventory_scope_and_missing_metadata(self):
        # A missing function inventory in otherwise valid reported line data
        # cannot yield a function score. This deliberately edited receipt is
        # not claimed to be a native export.
        raw = json.loads(self.first.read_bytes())
        raw["files"][0].pop("functions")
        missing = self.root / "missing-functions.json"
        missing.write_text(json.dumps(raw))
        got = self.check(self.config([missing.name], {"functions": {"project": {"min": "0"}}}), 1)
        self.assertEqual(got["verdict"], "inconclusive")
        got = self.check(self.config([missing.name], {"project": {"min": "0"}}), 0)
        self.assertEqual(got["verdict"], "pass")
        # Native reports from substantially different function identity
        # universes must not be ORed even when their line positions agree.
        source = SOURCE.replace("second", "other")
        self.fixture.compile("main.c", source)
        other = self.fixture.report(self.graph, "other", ())
        got = self.check(self.config([self.first.name, other.name], {"functions": {"project": {"min": "0"}}}), 1)
        self.assertEqual(got["verdict"], "inconclusive")
        self.assertIn("function lists differ", json.dumps(got))
        # Native function end range extends beyond its last measured source
        # row; a shortened candidate cannot pass the function gate.
        (self.root / "main.c").write_text(SOURCE.rsplit("}\n", 1)[0])
        got = self.check(self.config([self.first.name], {"functions": {"project": {"min": "0"}}}), 1)
        self.assertEqual(got["verdict"], "inconclusive")

    def test_native_function_metric_not_blended_with_other_format(self):
        if importlib.util.find_spec("coverage") is None:
            self.skipTest("native coverage.py unavailable")
        (self.root / "pycode.py").write_text("def answer():\n    return 2\n")
        (self.root / "run.py").write_text("from pycode import answer\nanswer()\n")
        self.run_tool([sys.executable, "-m", "coverage", "run", "--include=*pycode.py", "run.py"])
        self.run_tool([sys.executable, "-m", "coverage", "lcov", "-o", "python.info"])
        config = self.config([self.first.name], {"functions": {"project": {"min": "0"}}})
        config["flags"]["python"] = {"format": "lcov", "reports": ["python.info"]}
        got = self.check(config, 1)
        self.assertEqual(got["verdict"], "inconclusive")
        self.assertIn("native gcov function gates require one compatible producer", json.dumps(got))
        # Independent function gates retain their own producer's semantics.
        del config["functions"]
        config["flags"]["native"]["functions"] = {"project": {"min": "66.66"}}
        config["flags"]["python"]["functions"] = {"project": {"min": "100"}}
        got = self.check(config, 0)
        self.assertEqual({x["scope"]: x["actual"] for x in got["checks"]},
                         {"flag:native": "66.66", "flag:python": "100.00"})

    def test_native_function_start_patch_uses_reported_entry_line(self):
        git = shutil.which("git")
        if not git:
            self.skipTest("native Git unavailable")
        config = self.config(["active.json"], {"functions": {"patch": {"min": "100"}}})
        (self.root / "coverwhy.json").write_text(json.dumps(config))
        path = self.root / "main.c"
        path.write_text(SOURCE.replace("int second(int flag)", "int second( int flag)"))
        self.run_tool([git, "init", "-q"])
        self.run_tool([git, "add", "main.c", "coverwhy.json"])
        self.run_tool([git, "commit", "-qm", "base"])
        base = self.run_tool([git, "rev-parse", "HEAD"]).stdout.decode().strip()
        path.write_text(SOURCE)
        self.run_tool([git, "add", "main.c"])
        self.run_tool([git, "commit", "-qm", "head"])
        head = self.run_tool([git, "rev-parse", "HEAD"]).stdout.decode().strip()
        args = ["--git-base", base, "--expect-tested-commit", head, "--policy-commit", base]
        for report, rc, verdict, actual in ((self.first, 1, "fail", "0.00"),
                                           (self.second, 0, "pass", "100.00")):
            shutil.copyfile(report, self.root / "active.json")
            got = self.check(config, rc, args)
            self.assertEqual((got["verdict"], got["checks"][0]["actual"]), (verdict, actual))


if __name__ == "__main__":
    unittest.main()
