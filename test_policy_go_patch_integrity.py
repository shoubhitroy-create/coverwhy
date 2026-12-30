"""Exact coverwhy-check CLI regression oracles for Go patch evidence."""
import difflib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

import coverwhy_policy as policy

ROOT = Path(__file__).resolve().parent
ADD = "package demo\n\nfunc Add(a, b int) int {\n\treturn a + b\n}\n"
SUB = "\nfunc Sub(a, b int) int {\n\treturn a - b\n}\n"
TEST = 'package demo\nimport "testing"\nfunc TestAdd(t *testing.T) { if Add(1,2) != 3 { t.Fatal("bad") } }\n'


def patch(path, before, after, *, added=False, deleted=False):
    mode = "new file mode 100644\n" if added else "deleted file mode 100644\n" if deleted else ""
    delta = "".join(difflib.unified_diff(before.splitlines(True), after.splitlines(True),
                                         "/dev/null" if added else f"a/{path}",
                                         "/dev/null" if deleted else f"b/{path}"))
    return f"diff --git a/{path} b/{path}\n{mode}{delta}"


class GoPatchNativeIntegrityTests(unittest.TestCase):
    def setUp(self):
        executable = shutil.which("go")
        if executable is None:
            self.skipTest("Go toolchain unavailable")
        probe = subprocess.run([executable, "version"], capture_output=True, text=True, timeout=10)
        if probe.returncode or not probe.stdout.startswith("go version go"):
            self.skipTest("No genuine Go compiler on PATH")
        self.go = executable
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.write("go.mod", "module example.com/demo\n\ngo 1.20\n")
        self.write("calc.go", ADD)
        self.write("calc_test.go", TEST)

    def write(self, path, source):
        target = self.root / path
        if isinstance(source, bytes):
            target.write_bytes(source)
        else:
            target.write_bytes(source.encode("utf-8"))
        return target

    def produce(self, report, *args):
        env = {**os.environ, "GOTOOLCHAIN": "local", "GOPROXY": "off", "GOSUMDB": "off", "GOFLAGS": "-mod=mod"}
        result = subprocess.run([self.go, "test", "-coverprofile="+report, *args, "./..."],
                                cwd=self.root, env=env, capture_output=True, text=True, timeout=90)
        self.assertEqual(result.returncode, 0, result.stderr)
        return (self.root / report).read_text(encoding="utf-8")

    def cli(self, reports, diff, *, expected, minimum="100", extra=None, project=None):
        cfg = {"schema_version": 1, "flags": {"unit": {"format": "go", "reports": reports}},
               "patch": {"min": minimum}}
        if extra:
            cfg.update(extra)
        if project is not None:
            cfg["project"] = {"min": project}
        config = self.write("coverwhy.json", json.dumps(cfg))
        diff_file = self.write("change.patch", diff)
        done = subprocess.run([sys.executable, "-B", str(ROOT / "coverwhy_policy.py"), "--json",
                               "--config", str(config), "--diff", str(diff_file)],
                              cwd=self.root, capture_output=True, text=True, timeout=20)
        self.assertEqual(done.returncode, expected, done.stdout + done.stderr)
        self.assertNotIn("Traceback", done.stderr)
        return json.loads(done.stdout)

    @staticmethod
    def gate(result, kind="patch"):
        return next(c["status"] for c in result["checks"] if c["scope"] == "total" and c["kind"] == kind)

    def test_actual_stale_profile_cannot_skip_untested_appended_function(self):
        self.produce("stale.out")
        new = ADD + SUB
        self.write("calc.go", new)
        self.produce("fresh.out")
        change = patch("calc.go", ADD, new)
        old = self.cli(["stale.out"], change, expected=1)
        self.assertEqual(self.gate(old), "inconclusive")
        self.assertIn(8, old["patch_files"]["calc.go"]["unmeasured"])
        self.assertTrue(any("lack measured statement blocks" in p["reason"] for p in old["problems"]))
        fresh = self.cli(["fresh.out"], change, expected=1)
        self.assertEqual(self.gate(fresh), "fail")
        self.assertEqual(fresh["patch_files"]["calc.go"]["uncovered"], [8])
        self.assertEqual((fresh["scopes"]["total"]["covered"], fresh["scopes"]["total"]["measured"]), (1, 2))
        self.assertEqual(fresh["scopes"]["total"]["unit"], "statements")

    def test_genuine_noncode_native_changes_keep_unmeasured_label(self):
        new = ("package demo\n\ntype Meta struct {\n\tValue int\n}\n\n"
               "func Add(\n\ta, b int,\n) int {\n\t// explanation\n\treturn a + b\n}\n")
        self.write("calc.go", new)
        self.produce("run.out")
        result = self.cli(["run.out"], patch("calc.go", ADD, new), expected=0)
        self.assertEqual(self.gate(result), "not_applicable")
        self.assertEqual(result["problems"], [])
        row = result["patch_files"]["calc.go"]
        self.assertEqual(row["covered"] + row["uncovered"] + row["partial"], [])
        self.assertTrue(row["unmeasured"])

    def test_native_one_line_mixed_blocks_are_partial_not_fully_covered(self):
        new = ADD + "\nfunc Pick(x bool) int { if x { return 1 }; return 2 }\n"
        self.write("calc.go", new)
        self.write("calc_test.go", TEST + 'func TestPick(t *testing.T) { if Pick(true)!=1 { t.Fatal("bad") } }\n')
        self.produce("run.out")
        result = self.cli(["run.out"], patch("calc.go", ADD, new), expected=1)
        self.assertEqual(self.gate(result), "fail")
        self.assertEqual(result["patch_files"]["calc.go"]["partial"], [7])
        self.assertEqual(result["patch_files"]["calc.go"]["covered"], [])

    def test_native_coordinates_use_bytes_and_accept_zero_statement_structural_blocks(self):
        old = ADD + "\nfunc Empty() {}\n"
        new = old + '\nfunc UTF8() string { return "é" }\n'
        self.write("calc.go", new.replace("\n", "\r\n").encode("utf-8"))
        self.write("calc_test.go", TEST + 'func TestUTF8(t *testing.T) { if UTF8()!="é" { t.Fatal("bad") }; Empty() }\n')
        profile = self.produce("native.out")
        self.assertRegex(profile, r" 0 [0-9]+\n")
        result = self.cli(["native.out"], patch("calc.go", old, new), expected=0)
        self.assertEqual(self.gate(result), "pass")
        self.assertEqual(result["problems"], [])
        lines = profile.splitlines()
        real = next(line for line in lines[1:] if re.search(r":9\.\d+,9\.\d+ 1 ", line))
        for coords in ("9.999,9.1000", "9.1,9.1"):
            mutated = re.sub(r"(?<=:)\d+\.\d+,\d+\.\d+", coords, real)
            self.write("bad.out", "\n".join(mutated if line == real else line for line in lines)+"\n")
            invalid = self.cli(["bad.out"], patch("calc.go", old, new), expected=1, project="100")
            self.assertEqual(self.gate(invalid), "inconclusive")
            self.assertEqual(self.gate(invalid, "project"), "inconclusive")
            self.assertTrue(any("byte coordinates" in p["reason"] for p in invalid["problems"]))

    def test_saved_diff_context_disagreement_and_deletion_only_context(self):
        new = ADD.replace("return a + b", "return a + b + 0")
        self.write("calc.go", new)
        self.produce("run.out")
        actual = patch("calc.go", ADD, new)
        self.assertEqual(self.gate(self.cli(["run.out"], actual, expected=0)), "pass")
        wrong = actual.replace(" func Add(a, b int) int {", " func Fake(a, b int) int {")
        self.assertNotEqual(wrong, actual)
        bad = self.cli(["run.out"], wrong, expected=1, minimum="0")
        self.assertEqual(self.gate(bad), "inconclusive")
        self.assertTrue(any("diff does not match" in p["reason"] for p in bad["problems"]))
        deletion = patch("calc.go", new + "// old comment\n", new)
        self.assertEqual(self.gate(self.cli(["run.out"], deletion, expected=0)), "not_applicable")
        wrong_deletion = deletion.replace(" \treturn a + b + 0", " \treturn a + b + 999")
        self.assertNotEqual(wrong_deletion, deletion)
        self.assertEqual(self.gate(self.cli(["run.out"], wrong_deletion, expected=1)), "inconclusive")

    def test_unreported_new_go_file_and_actual_deleted_file(self):
        self.produce("run.out")
        source = "package demo\nfunc Gone() int { return 0 }\n"
        self.write("gone.go", source)
        new_file = patch("gone.go", "", source, added=True)
        missing = self.cli(["run.out"], new_file, expected=1)
        self.assertEqual(self.gate(missing), "inconclusive")
        self.assertTrue(any("absent from every report" in p["reason"] for p in missing["problems"]))
        deletion = patch("gone.go", source, "", deleted=True)
        false_deletion = self.cli(["run.out"], deletion, expected=1)
        self.assertEqual(self.gate(false_deletion), "inconclusive")
        self.assertTrue(any("deleted but it still exists" in p["reason"] for p in false_deletion["problems"]))
        (self.root / "gone.go").unlink()
        actual_deletion = self.cli(["run.out"], deletion, expected=0)
        self.assertEqual(self.gate(actual_deletion), "not_applicable")
        self.assertEqual(actual_deletion["problems"], [])

    def test_module_posix_root_and_explicit_foreign_windows_reports(self):
        new = ADD.replace("return a + b", "return a + b + 0")
        self.write("calc.go", new)
        profile = self.produce("module.out")
        change = patch("calc.go", ADD, new)
        self.assertEqual(self.gate(self.cli(["module.out"], change, expected=0)), "pass")
        # Verify absolute paths under the actual running host's source root.
        absolute = profile.replace("example.com/demo/calc.go", (self.root / "calc.go").as_posix())
        self.write("absolute.out", absolute)
        self.assertEqual(self.gate(self.cli(["absolute.out"], change, expected=0)), "pass")
        foreign = profile.replace("example.com/demo/calc.go", r"D:\CI\BUILD\calc.go")
        self.write("foreign.out", foreign)
        opts = {"normalize_separators": True, "path_fixes": [{"from": r"D:\CI\BUILD"+"\\", "to": ""}]}
        self.assertEqual(self.gate(self.cli(["foreign.out"], change, expected=0, extra=opts)), "pass")
        if os.name != "nt":
            lower = {**opts, "path_fixes": [{"from": r"d:\ci\build"+"\\", "to": ""}]}
            self.assertEqual(self.gate(self.cli(["foreign.out"], change, expected=1, extra=lower)), "inconclusive")


class GoPathMappingLexicalTests(unittest.TestCase):
    def test_simulated_windows_drive_case_and_module_prefix_remain_exact(self):
        source = SimpleNamespace(root=PureWindowsPath(r"C:\repo"), go_module="example.com/demo")
        cfg = {"separators": False, "fixes": [(r"D:\ci\build"+"\\", "")]}
        with mock.patch.object(policy, "_WINDOWS", True):
            self.assertEqual(policy.normalize_path(r"c:\REPO\calc.go", "go", cfg, source), "calc.go")
            self.assertEqual(policy.normalize_path(r"d:\CI\build\calc.go", "go", cfg, source), "calc.go")
            self.assertEqual(policy.normalize_path(r"example.com/demo\calc.go", "go", cfg, source), "calc.go")
            self.assertIsNone(policy.normalize_path(r"C:\other\calc.go", "go", cfg, source))


if __name__ == "__main__":
    unittest.main()
