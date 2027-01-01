"""Native GNU gcov v2 unique physical-line policy acceptance."""
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

import coverwhy_gcov
import coverwhy_policy

ROOT = Path(__file__).resolve().parent
C = """int choose(int flag) {
    if (flag) {
        return 2;
    }
    return 4;
}
int main(int argc, char **argv) {
    (void)argv;
    return choose(argc > 1) == 2 ? 0 : 1;
}
"""
CPP = """template <typename T>
T choose(T value) {
    return value + 1;
}
int main() {
    return choose(1) == 2 && choose(2.0) == 3.0 ? 0 : 1;
}
"""


class NativeGcovPolicy(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.env = {**os.environ, "LC_ALL": "C", "PYTHONPATH": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1"}
        self.gcov = self.tool("gcov")

    def run_tool(self, args, rc=0, cwd=None):
        got = subprocess.run(list(map(str, args)), cwd=cwd or self.root, env=self.env,
                             capture_output=True, timeout=30, check=False)
        self.assertEqual(got.returncode, rc, (args, got.stdout, got.stderr))
        return got

    def tool(self, name):
        path = shutil.which(name)
        if not path:
            self.skipTest(f"{name} unavailable")
        banner = self.run_tool([path, "--version"]).stdout.decode().splitlines()[0]
        if "14.2.0" not in banner or "clang" in banner.lower():
            self.skipTest("native exact v2 oracle pinned to GNU 14.2.0")
        return path

    def compile(self, name, source, absolute=False):
        compiler = self.tool("g++" if name.endswith(".cpp") else "gcc")
        path = self.root / name
        path.write_text(source)
        self.run_tool([compiler, "--coverage", "-O0", *(["-fprofile-abs-path"] if absolute else []), name, "-o", "app"])
        return "app-" + name.rsplit(".", 1)[0] + ".gcno"

    def report(self, graph, name, args=(), rc=0, gzip=False):
        data_file = self.root / graph.replace(".gcno", ".gcda")
        if data_file.exists():
            data_file.unlink()
        self.run_tool([self.root / "app", *args], rc)
        raw = self.run_tool([self.gcov, "-b", "-j", "-t", graph]).stdout
        if json.loads(raw).get("format_version") != "2":
            self.skipTest("native producer does not export gcov JSON version 2")
        report = self.root / (name + ".json")
        report.write_bytes(raw)
        if gzip:
            self.run_tool([self.gcov, "-b", "-j", graph])
            generated = self.root / graph.replace(".gcno", ".gcov.json.gz")
            report = self.root / (name + ".gcov.json.gz")
            generated.rename(report)
        return report

    def check(self, reports, gates, rc, *, root=None, flags_extra=None, extras=None, args=()):
        root = root or self.root
        cfg = {"schema_version": 1, "flags": {"native": {
            "format": "gcov-json", "reports": list(reports), **(flags_extra or {})}}, **gates, **(extras or {})}
        (root / "coverwhy.json").write_text(json.dumps(cfg))
        p = self.run_tool([sys.executable, "-B", "-m", "coverwhy_policy", "--config", "coverwhy.json", "--json", *args],
                          rc, root)
        if rc == 2:
            self.assertNotIn(b"Traceback", p.stderr)
            return p.stderr.decode()
        return json.loads(p.stdout)

    def test_native_plain_gzip_complementary_project_and_snapshot(self):
        graph = self.compile("main.c", C)
        true = self.report(graph, "true", ("yes",))
        stdout = self.run_tool([self.gcov, graph]).stdout
        text = coverwhy_gcov.parse_gcov((self.root / "main.c.gcov").read_bytes())
        self.assertIn(b"83.33% of 6", stdout)
        self.assertEqual((text.executed, text.measured), (5, 6))
        a = coverwhy_gcov.parse_gcov_json_lines(true.read_bytes())
        self.assertEqual(a["main.c"], {1: True, 2: True, 3: True, 5: False, 7: True, 9: True})
        false = self.report(graph, "false", rc=1, gzip=True)
        b = coverwhy_gcov.parse_gcov_json_lines(false.read_bytes())
        self.assertEqual(b["main.c"], {1: True, 2: True, 3: False, 5: True, 7: True, 9: True})
        for path in (true, false):
            for minimum, rc, verdict in (("83.33", 0, "pass"), ("83.34", 1, "fail")):
                with self.subTest(path=path, minimum=minimum):
                    got = self.check([path.name], {"project": {"min": minimum}}, rc)
                    self.assertEqual((got["verdict"], got["checks"][0]["actual"]), (verdict, "83.33"))
        got = self.check([true.name, false.name], {"project": {"min": "100"}}, 0,
                         args=("--save-snapshot", "snapshot.json"))
        self.assertEqual(got["checks"][0]["actual"], "100.00")
        snap = coverwhy_policy.load_snapshot(self.root / "snapshot.json")
        self.assertTrue(snap["complete"])
        self.assertEqual(snap["flags"]["native"]["format"], "gcov-json")
        # Do not accept out-of-range rows when the current source shrinks.
        (self.root / "main.c").write_text("int main(void) { return 0; }\n")
        got = self.check([true.name], {"project": {"min": "0"}}, 1)
        self.assertEqual(got["verdict"], "inconclusive")
        self.assertIn("past the end", json.dumps(got["problems"]))

    def test_native_absolute_path_requires_explicit_relocation(self):
        graph = self.compile("main.c", C, absolute=True)
        raw = self.report(graph, "abs", ("yes",))
        self.assertEqual(json.loads(raw.read_bytes())["files"][0]["file"], str(self.root / "main.c"))
        relocated = self.root / "relocated"
        relocated.mkdir()
        shutil.copyfile(self.root / "main.c", relocated / "main.c")
        shutil.copyfile(raw, relocated / "raw.json")
        got = self.check(["raw.json"], {"project": {"min": "0"}}, 1, root=relocated)
        self.assertEqual(got["verdict"], "inconclusive")
        self.assertIn("cannot map report path", json.dumps(got["problems"]))
        got = self.check(["raw.json"], {"project": {"min": "83.33"}}, 0, root=relocated,
                         extras={"path_fixes": [{"from": self.root.as_posix() + "/", "to": ""}]})
        self.assertEqual(got["checks"][0]["actual"], "83.33")

    def test_native_multiline_cpp_instantiations_remain_advisory_only(self):
        graph = self.compile("main.cpp", CPP)
        raw = self.report(graph, "template")
        counts = coverwhy_gcov.parse_gcov_json(raw.read_bytes())["main.cpp"]
        self.assertGreater(counts.measured, counts.physical)
        with self.assertRaisesRegex(coverwhy_gcov.GcovError, "unique bounded physical"):
            coverwhy_gcov.parse_gcov_json_lines(raw.read_bytes())
        got = self.check([raw.name], {"project": {"min": "0"}}, 1)
        self.assertEqual(got["verdict"], "inconclusive")
        self.assertIn("unique bounded physical", json.dumps(got["problems"]))

    def test_native_positive_partial_line_and_unsupported_metrics(self):
        source = "int main(int argc, char **argv) { if (argc > 1) { return 0; } else { return 1; } }\n"
        graph = self.compile("main.c", source)
        raw = self.report(graph, "partial", ("yes",))
        rows = json.loads(raw.read_bytes())["files"][0]["lines"]
        self.assertTrue(any(x["count"] > 0 and x["unexecuted_block"] for x in rows))
        got = self.check([raw.name], {"project": {"min": "100"}}, 0)
        self.assertEqual(got["checks"][0]["actual"], "100.00")
        err = self.check([raw.name], {}, 2, flags_extra={"branches": {"project": {"min": "0"}}})
        self.assertIn("do not identify", err)
        got = self.check([raw.name], {"branches": {"project": {"min": "0"}}}, 1)
        self.assertEqual(got["verdict"], "inconclusive")
        got = self.check([raw.name], {"functions": {"project": {"min": "100"}}}, 0)
        self.assertEqual(got["checks"][0]["actual"], "100.00")


if __name__ == "__main__":
    unittest.main()
