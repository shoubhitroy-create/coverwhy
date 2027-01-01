"""Offline native acceptance: put Go 1.20+ and an installed coverwhy on PATH, then run this file."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

HELPER = Path(__file__).resolve().parents[1] / "examples" / "go-integration-trial" / "compare_runs.py"


def invoke(*args, cwd=None, env=None):
    return subprocess.run(list(map(str, args)), cwd=cwd, env=env,
                          text=True, capture_output=True, timeout=120)


def files_snapshot(root):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in root.iterdir()}


class GoIntegrationTrial(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("go") or not shutil.which("coverwhy"):
            raise RuntimeError("This acceptance run needs Go 1.20+ and an installed CoverWhy on PATH")
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.root = Path(cls.tmp.name)
        env = dict(os.environ, GOENV="off", GOFLAGS="", GOPROXY="off", GOSUMDB="off",
                   GOTOOLCHAIN="local", GOWORK="off", GO111MODULE="on")
        (cls.root / "go.mod").write_text("module sample.local/coverpilot\n\ngo 1.20\n", encoding="utf-8")
        (cls.root / "main.go").write_text(
            'package main\nimport "os"\nfunc main() {\n'
            'if len(os.Args)>1 {\nprintln("integration")\n} else {\nprintln("default")\n}\n}\n',
            encoding="utf-8")
        exe = cls.root / ("app.exe" if os.name == "nt" else "app")
        build = invoke("go", "build", "-buildvcs=false", "-cover", "-o", exe, ".", cwd=cls.root, env=env)
        if build.returncode:
            raise RuntimeError(build.stderr)
        cls.base, cls.head = cls.root / "before, backup", cls.root / "after run"
        for target, args in ((cls.base, []), (cls.base, ["second"]), (cls.head, [])):
            target.mkdir(exist_ok=True)
            run = invoke(exe, *args, cwd=cls.root, env=dict(env, GOCOVERDIR=str(target)))
            if run.returncode:
                raise RuntimeError(run.stderr)

    def check_blocked(self, directory, message):
        result = invoke(sys.executable, HELPER, self.base, directory)
        self.assertEqual(2, result.returncode, result.stdout + result.stderr)
        self.assertIn(message, result.stderr)
        self.assertNotIn("Diagnosis [", result.stdout)

    def test_valid_unchanged_inputs_and_counter_difference(self):
        snapshots = [files_snapshot(p) for p in (self.base, self.head)]
        result = invoke(sys.executable, HELPER, self.base, self.head)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn("Covered statements: 3 -> 2", result.stdout)
        self.assertEqual(snapshots, [files_snapshot(p) for p in (self.base, self.head)])

    def test_tools_found_on_relative_path(self):
        """Resolve executables relative to the launch cwd, not an artifact or temp cwd."""
        go, coverwhy = shutil.which("go"), shutil.which("coverwhy")
        if not go or not coverwhy:
            self.fail("The native test needs Go and the installed CoverWhy CLI")
        try:
            tool_dirs = [os.path.relpath(Path(tool).absolute().parent, self.root)
                         for tool in (go, coverwhy)]
        except ValueError:
            self.skipTest("cannot create a relative PATH across different drives")
        env = dict(os.environ, PATH=os.pathsep.join(tool_dirs + [os.environ.get("PATH", "")]))
        result = invoke(sys.executable, HELPER, self.base, self.head, cwd=self.root, env=env)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertIn("Covered statements: 3 -> 2", result.stdout)

    def test_missing_counter_would_be_silently_accepted(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            shutil.copy(next(self.head.glob("covmeta.*")), directory)
            out = self.root / "unchecked-profile.out"
            raw = invoke("go", "tool", "covdata", "textfmt", "-i=.", "-o=" + str(out), cwd=directory)
            self.assertEqual(0, raw.returncode, raw.stderr)
            statements = out.read_text(encoding="utf-8").splitlines()[1:]
            self.assertEqual(3, len(statements))
            self.assertTrue(all(row.endswith(" 0") for row in statements))
            self.check_blocked(directory, "no execution counters")

    def test_counter_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copy(next(self.head.glob("covcounters.*")), tmp)
            self.check_blocked(Path(tmp), "no coverage metadata")

    def test_counter_from_other_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            shutil.copy(next(self.head.glob("covmeta.*")), directory)
            shutil.copy(next(self.head.glob("covcounters.*")), directory / ("covcounters." + "f"*32 + ".1.1"))
            self.check_blocked(directory, "IDs do not match")

    def test_damaged_nonempty_counter(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            shutil.copy(next(self.head.glob("covmeta.*")), directory)
            (directory / next(self.head.glob("covcounters.*")).name).write_bytes(b"truncated")
            self.check_blocked(directory, "go tool covdata reported")

    def test_same_directory(self):
        self.check_blocked(self.base, "distinct run directories")

    def test_empty_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.check_blocked(Path(tmp), "no coverage metadata")


if __name__ == "__main__":
    unittest.main(verbosity=2)
