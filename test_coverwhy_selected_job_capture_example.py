"""Ordinary capture-to-review journey on actual local Python and Go reports."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

EXAMPLES = Path(__file__).resolve().parent / "examples/selected-job-aggregate"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@unittest.skipUnless(importlib.util.find_spec("coverage"), "local coverage.py runtime unavailable")
class SelectedJobCaptureExample(unittest.TestCase):
    def test_native_capture_plan_and_review_manifest(self):
        go = os.environ.get("CW_JOB_GO")
        if not go:
            self.skipTest("reviewed local Go toolchain not supplied")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = {**os.environ, "GOPROXY": "off", "GOSUMDB": "off", "GOTOOLCHAIN": "local",
                   "GOMAXPROCS": "2", "PYTHONDONTWRITEBYTECODE": "1"}
            def command(*args, rc=0):
                done = subprocess.run(args, cwd=root, env=env, capture_output=True,
                                      check=False, timeout=120)
                self.assertEqual(done.returncode, rc, (args, done.stdout, done.stderr))
                return done
            (root / "calc.py").write_text("def choose(flag):\n    if flag:\n        return 1\n    return 0\n")
            g = root / "go"
            g.mkdir()
            (g / "go.mod").write_text("module example.org/capturedjobs\n\ngo 1.20\n")
            (g / "calc.go").write_text("package calc\nfunc One() int {return 1}\nfunc Two() int {return 2}\n")
            (g / "calc_test.go").write_text(
                'package calc\nimport "testing"\nfunc TestOne(t *testing.T) { if One()!=1 { t.Fail() } }\n')
            # Explicit recorded settings and planned names precede collection.
            (root / "python-settings.txt").write_text("coverage run --branch --include=calc.py run.py\n")
            (root / "go-settings.txt").write_text("go test -coverprofile=coverage.out .\n")
            plan = {"schema_version": 1, "expected_jobs": ["python-a", "python-b", "go-unit"],
                    "jobs": {name: {"format": "coverage-py", "report": name + ".json",
                                    "configuration_file": "python-settings.txt", "sources": ["calc.py"]}
                             for name in ("python-a", "python-b")},
                    "path_fixes": [{"from": "example.org/capturedjobs/", "to": "go/"}]}
            plan["jobs"]["go-unit"] = {"format": "go", "report": "go/coverage.out",
                                      "configuration_file": "go-settings.txt", "sources": ["go/calc.go"]}
            plan_path = root / "collection.json"
            plan_path.write_text(json.dumps(plan))
            retained = root / "recorded"
            retained.mkdir()
            out = retained / "jobs.json"
            args = (sys.executable, str(EXAMPLES / "capture.py"), "--plan", str(plan_path),
                    "--source-root", str(root), "--output", str(out))
            missing = command(*args, rc=2)
            self.assertIn(b"job python-a report: selected file is missing", missing.stderr)
            self.assertFalse(out.exists())
            for name, value in (("python-a", True), ("python-b", False)):
                (root / "run.py").write_text(f"from calc import choose\nchoose({value})\n")
                command(sys.executable, "-m", "coverage", "run", "--branch",
                        "--include=calc.py", "run.py")
                command(sys.executable, "-m", "coverage", "json", "-o", name + ".json")
            command(go, "-C", str(g), "test", "-coverprofile=coverage.out", ".")
            done = command(*args)
            self.assertIn(b"Recorded 3 explicitly selected local jobs", done.stdout)
            self.assertFalse(done.stderr)
            captured = json.loads(out.read_text())
            self.assertEqual(captured["expected_jobs"], plan["expected_jobs"])
            self.assertEqual(captured["path_fixes"], plan["path_fixes"])
            for name, selected in plan["jobs"].items():
                recorded = captured["jobs"][name]
                self.assertEqual((out.parent / recorded["report"]).resolve(), (root / selected["report"]).resolve())
                self.assertEqual(recorded["sha256"], sha(root / selected["report"]))
                self.assertEqual(recorded["configuration"], sha(root / selected["configuration_file"]))
                self.assertEqual(recorded["sources"], {p: sha(root / p) for p in selected["sources"]})
                self.assertEqual(recorded["format"], selected["format"])
            original = out.read_bytes()
            refusal = command(*args, rc=2)
            self.assertIn(b"output already exists", refusal.stderr)
            self.assertEqual(out.read_bytes(), original)
            review = command(sys.executable, str(EXAMPLES / "review.py"), "--manifest", str(out),
                             "--source-root", str(root), "--json")
            observed = json.loads(review.stdout)
            self.assertEqual(observed["coverage"]["line_subset"]["native"]["measured"], 4)
            self.assertEqual(observed["coverage"]["line_subset"]["native"]["covered"], 4)
            self.assertEqual(observed["metrics"]["coverage-py"]["branches"]["covered"], 2)
            self.assertEqual(observed["coverage"]["by_format"]["go"]["unit"], "statements")
            self.assertEqual(observed["coverage"]["by_format"]["go"]["covered"], 1)
            self.assertEqual(observed["coverage"]["by_format"]["go"]["measured"], 2)
            self.assertEqual(observed["overlap"], ["calc.py"])
            self.assertFalse(review.stderr)


if __name__ == "__main__":
    unittest.main()
