"""GNU gcov intermediate JSON v2: CLI behavior and independent real producer tests."""
import copy
import gzip
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import coverwhy_gcov as gcov


ROOT = Path(__file__).resolve().parent


def export():
    return {"format_version": "2", "gcc_version": "14.2.0",
            "current_working_directory": "HIDDEN_METADATA", "files": [
                {"file": "src/example.cpp", "lines": [
                    {"line_number": 1, "function_name": "_Z4pickIiEiT_", "count": 1,
                     "branches": [{"count": 0, "throw": False, "fallthrough": True,
                                   "source_block_id": 2, "destination_block_id": 3}],
                     "unexecuted_block": True},
                    {"line_number": 1, "function_name": "_Z4pickIdEiT_", "count": 0,
                     "branches": [], "unexecuted_block": True}
                ]}]}


class GcovJsonV2(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name).resolve()

    def run_cli(self, first, second, expected=0, options=("--format", "json-v2")):
        result = subprocess.run([sys.executable, "-B", "-m", "coverwhy_gcov", *options,
                                 "--base", str(first), "--head", str(second)], cwd=ROOT,
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, expected, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertNotIn("HIDDEN_METADATA", result.stdout + result.stderr)
        self.assertNotIn("##[", result.stdout + result.stderr)
        if expected:
            self.assertEqual(result.stdout, "")
            return result.stderr
        return json.loads(result.stdout)

    def test_raw_and_compressed_branch_semantics_scope_and_redaction(self):
        a = export()
        a["files"][0]["file"] = "src/##[warning]example.cpp"
        b = copy.deepcopy(a)
        b["files"][0]["file"] = "new/example.cpp"
        row = b["files"][0]["lines"][0]
        row["branches"][0]["count"] = 2
        first = self.directory / "base.gz"
        second = self.directory / "head.json"
        first.write_bytes(gzip.compress(json.dumps(a).encode()))
        second.write_text(json.dumps(b))
        result = self.run_cli(first, second)
        self.assertEqual((result["before"], result["after"]), ([1, 2], [1, 2]))
        self.assertEqual(result["unit"], "reported source line instances")
        self.assertTrue(result["scope_changed"])
        self.assertFalse(result["report_completeness_verified"])
        self.assertEqual(result["observation_before"]["distinct_measured_line_numbers"], 1)
        self.assertEqual(result["observation_before"]["taken_branch_records"], 0)
        self.assertEqual(result["observation_after"]["taken_branch_records"], 1)
        self.assertIsNone(result["source_observations"][0]["before"])
        self.assertIsNone(result["source_observations"][1]["after"])
        self.assertEqual(result["source_observations"][1]["source"], a["files"][0]["file"])
        # No silent change to the default text dialect; no cross-dialect guessing.
        self.run_cli(first, second, expected=2, options=())

    def test_build_cwd_detects_relative_absolute_duplicate_without_rewriting_labels(self):
        for root, absolute, distinct in (
            ("/build", "/build/src/example.cpp", "/elsewhere/src/example.cpp"),
            (r"C:\build", r"c:\build\src\example.cpp", r"D:\build\src\example.cpp"),
        ):
            data = export()
            data["current_working_directory"] = root
            original = data["files"][0]
            copy_at = dict(original, file=absolute)
            src = self.directory / "sources.json"
            for order in ([original, copy_at], [copy_at, original]):
                data["files"] = order
                src.write_text(json.dumps(data))
                with self.subTest(root=root, first=order[0]["file"]):
                    self.assertIn("aliased", self.run_cli(src, src, expected=2))
            data["files"] = [original, dict(original, file=distinct)]
            src.write_text(json.dumps(data))
            out = self.run_cli(src, src)
            self.assertEqual(out["before"], [2, 4])
            self.assertEqual({x["source"] for x in out["source_observations"]},
                             {original["file"], distinct})
        # Without a usable absolute build root, do not guess using the reader's cwd.
        data["current_working_directory"] = "relative/build"
        data["files"] = [original, dict(original, file=absolute)]
        src.write_text(json.dumps(data))
        self.assertEqual(self.run_cli(src, src)["before"], [2, 4])

    def test_no_reported_arcs_is_unknown_not_zero_percent(self):
        data = export()
        data["files"][0]["lines"][0]["branches"] = []
        first = self.directory / "input"
        first.write_text(json.dumps(data))
        out = self.run_cli(first, first)
        self.assertIsNone(out["observation_before"]["taken_branch_records"])
        self.assertIsNone(out["observation_before"]["branch_records"])

    def test_unsupported_data_rejected_without_guessing(self):
        cases = []
        for key, value in (("count", -1), ("count", True), ("line_number", 0),
                           ("unexecuted_block", 1), ("branches", {}),
                           ("count", 2**64), ("function_name", "")):
            data = export()
            data["files"][0]["lines"][0][key] = value
            cases.append(data)
        d = export()
        d["files"][0]["lines"].append(d["files"][0]["lines"][0])
        cases.append(d)
        d = export()
        d["files"].append(dict(d["files"][0], file="src/./example.cpp"))
        cases.append(d)
        d = export()
        d["format_version"] = "3"
        cases.append(d)
        d = export()
        d["files"][0]["lines"][0]["branches"][0]["count"] = False
        cases.append(d)
        d = export()
        d["files"][0]["lines"] = []
        cases.append(d)
        for data in cases:
            with self.subTest(data=data), self.assertRaises(gcov.GcovError):
                gcov.parse_gcov_json(json.dumps(data).encode())

    def test_compression_and_document_boundaries(self):
        raw = json.dumps(export()).encode()
        member = gzip.compress(raw)
        cases = (member[:-1], member + member, member + b"tail",
                 gzip.compress(b" " * (gcov.JSON_MAX_BYTES + 1)),
                 b'{"format_version":"2", "format_version":"2"}',
                 b'{"x":NaN}', b'{"x":1e3}', b"\xff", b"[]")
        for i, data in enumerate(cases):
            with self.subTest(i=i), self.assertRaises(gcov.GcovError):
                gcov.parse_gcov_json(data)
        src = self.directory / "bad"
        src.write_bytes(member[:-1])
        self.run_cli(src, src, expected=2)

    def native_tool(self, name):
        path = shutil.which(name)
        if not path:
            self.skipTest(f"{name} unavailable")
        if name == "gcov":
            version = self.native(path, "--version").stdout.decode()
            if "14.2.0" not in version.splitlines()[0]:
                self.skipTest("exact native summaries pinned to GNU gcov 14.2.0")
        else:
            banner = self.native(path, "--version").stdout.decode().lower()
            if "clang" in banner or "14.2.0" not in banner.splitlines()[0]:
                self.skipTest("exact native summaries pinned to GNU GCC 14.2.0")
        return path

    def native(self, *args, **kwargs):
        return subprocess.run(list(args), cwd=self.directory,
                              capture_output=True, timeout=30,
                              env={**os.environ, "LC_ALL": "C"}, check=True, **kwargs)

    def require_v2(self, native_gcov, source):
        text = self.native(native_gcov, "-j", "-t", source).stdout
        version = json.loads(text).get("format_version")
        if version != "2":
            self.skipTest(f"gcov native oracle requires v2 (got {version})")
        return text

    def test_native_gcc_branch_taken_summary_not_branches_executed(self):
        compiler, native_gcov = self.native_tool("gcc"), self.native_tool("gcov")
        source = self.directory / "trial.c"
        source.write_text("int pick(int x) {\n    if (x > 1)\n        return 3;\n"
                          "    else\n        return 4;\n}\n"
                          "int main(int argc, char **argv) {\n    return pick(argc) < 0;\n}\n")
        self.native(compiler, "-O0", "--coverage", "trial.c", "-o", "trial")
        self.native(str(self.directory / "trial"))
        no_branches = self.require_v2(native_gcov, "trial.c")
        none = self.directory / "without-branch-flag.json"
        none.write_bytes(no_branches)
        self.assertIsNone(self.run_cli(none, none)["observation_before"]["branch_records"])
        native_file = self.directory / "trial.gcov.json.gz"
        summaries = []
        saved = []
        for step in ("base", "head"):
            if step == "head":
                self.native(str(self.directory / "trial"), "extra")
            summaries.append(self.native(native_gcov, "-j", "-b", "-c", "trial.c").stdout.decode())
            dest = self.directory / (step + ".gz")
            dest.write_bytes(native_file.read_bytes())
            saved.append(dest)
        self.assertIn("Lines executed:83.33% of 6", summaries[0])
        self.assertIn("Branches executed:100.00% of 2", summaries[0])
        self.assertIn("Taken at least once:50.00% of 2", summaries[0])
        self.assertIn("Lines executed:100.00% of 6", summaries[1])
        self.assertIn("Taken at least once:100.00% of 2", summaries[1])
        result = self.run_cli(*saved)
        self.assertEqual((result["before"], result["after"]), ([5, 6], [6, 6]))
        for side, n in (("before", 1), ("after", 2)):
            self.assertEqual(result["observation_" + side]["taken_branch_records"], n)
            self.assertEqual(result["observation_" + side]["branch_records"], 2)

    def test_native_gxx_templates_not_physical_line_percentage(self):
        compiler, native_gcov = self.native_tool("g++"), self.native_tool("gcov")
        (self.directory / "trial.cpp").write_text(
            "template<class T> int pick(T x) { return x ? 1 : 0; }\n"
            "int main(int argc, char **) { return pick(argc) + pick(0.0) == 100; }\n")
        self.native(compiler, "-O0", "--coverage", "trial.cpp", "-o", "trial")
        self.native(str(self.directory / "trial"))
        self.require_v2(native_gcov, "trial.cpp")
        summary = self.native(native_gcov, "-j", "-b", "-c", "trial.cpp").stdout.decode()
        self.assertIn("Lines executed:100.00% of 3", summary)
        self.assertIn("Taken at least once:50.00% of 4", summary)
        src = self.directory / "trial.gcov.json.gz"
        result = self.run_cli(src, src)
        detail = result["observation_after"]
        self.assertEqual((detail["executed_line_instances"], detail["measured_line_instances"],
                          detail["distinct_measured_line_numbers"]), (3, 3, 2))
        self.assertEqual((detail["taken_branch_records"], detail["branch_records"]), (2, 4))


if __name__ == "__main__":
    unittest.main()
