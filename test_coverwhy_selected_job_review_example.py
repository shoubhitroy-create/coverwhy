"""Ordinary source-checkout selected-job review with actual local producers."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


EXAMPLE = Path(__file__).resolve().parent / "examples/selected-job-aggregate/review.py"


def digest(data):
    return hashlib.sha256(data).hexdigest()


@unittest.skipUnless(importlib.util.find_spec("coverage"), "local coverage.py runtime unavailable")
class SelectedJobReviewExample(unittest.TestCase):
    def test_native_mixed_job_review_and_missing_inventory(self):
        go = os.environ.get("CW_JOB_GO")
        if not go:
            self.skipTest("reviewed local Go toolchain not supplied")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = {**os.environ, "GOPROXY": "off", "GOSUMDB": "off", "GOTOOLCHAIN": "local",
                   "GOMAXPROCS": "2", "PYTHONDONTWRITEBYTECODE": "1"}
            def command(*args, rc=0):
                result = subprocess.run(args, cwd=root, env=env, capture_output=True,
                                        check=False, timeout=120)
                self.assertEqual(result.returncode, rc, (args, result.stdout, result.stderr))
                return result
            (root / "calc.py").write_text(
                "def choose(flag):\n    if flag:\n        return 1\n    return 0\n")
            jobs = {}
            def job(name, report, fmt, config, source):
                jobs[name] = {"report": report, "format": fmt,
                              "sha256": digest((root / report).read_bytes()),
                              "configuration": digest(config.encode()),
                              "sources": {source: digest((root / source).read_bytes())}}
            for name, flag in (("python-a", True), ("python-b", False)):
                (root / "run.py").write_text(f"from calc import choose\nchoose({flag})\n")
                command(sys.executable, "-m", "coverage", "run", "--branch", "--include=calc.py",
                        "run.py")
                command(sys.executable, "-m", "coverage", "json", "-o", name + ".json")
                native = json.loads((root / (name + ".json")).read_text())["files"]["calc.py"]["summary"]
                self.assertEqual((native["covered_lines"], native["num_statements"]), (3, 4))
                job(name, name + ".json", "coverage-py", "branch include=calc.py", "calc.py")
            g = root / "go"
            g.mkdir()
            (g / "go.mod").write_text("module example.org/reviewjobs\n\ngo 1.20\n")
            (g / "calc.go").write_text("package calc\nfunc One() int {return 1}\nfunc Two() int {return 2}\n")
            (g / "calc_test.go").write_text(
                'package calc\nimport "testing"\nfunc TestOne(t *testing.T) { if One()!=1 { t.Fail() } }\n')
            command(go, "-C", str(g), "test", "-coverprofile=coverage.out", ".")
            job("go-unit", "go/coverage.out", "go", "go test coverage", "go/calc.go")
            # The selected expected names are recorded explicitly, not discovered from disk.
            doc = {"schema_version": 1, "expected_jobs": ["python-a", "python-b", "go-unit"],
                   "jobs": jobs, "path_fixes": [{"from": "example.org/reviewjobs/", "to": "go/"}]}
            path = root / "jobs.json"
            path.write_text(json.dumps(doc))
            args = (sys.executable, str(EXAMPLE), "--manifest", str(path), "--source-root", str(root))
            text = command(*args)
            self.assertFalse(text.stderr)
            for expected in ("coverage-py: lines 4/4 (100.00%)",
                             "branches: 2/2 (100.00%)", "go: statements 1/2 (50.00%)",
                             "function entries: not available", "Combined line-only subset: 4/4 (100.00%)",
                             "Statement-only jobs excluded from line subset: go-unit",
                             "Compatible overlapping source paths: calc.py", "not a gate"):
                self.assertIn(expected, text.stdout.decode())
            out = command(*args, "--json")
            self.assertFalse(out.stderr)
            observation = json.loads(out.stdout)
            self.assertEqual(observation["coverage"]["by_format"]["go"]["unit"], "statements")
            self.assertEqual(observation["coverage"]["line_subset"]["native"]["measured"], 4)
            self.assertEqual(observation["metrics"]["coverage-py"]["branches"]["measured"], 2)
            self.assertIsNone(observation["metrics"]["go"]["branches"])
            # Ordinary interrupted collection: selected file no longer arrives.
            b = root / "python-b.json"
            saved = b.read_bytes()
            b.unlink()
            missing = command(*args, rc=2)
            self.assertFalse(missing.stdout)
            self.assertIn(b"job python-b: selected report is missing", missing.stderr)
            b.write_bytes(saved)
            # Ordinary manifest omission: independently selected expected list stays complete.
            removed = jobs.pop("python-b")
            path.write_text(json.dumps(doc))
            incomplete = command(*args, "--json", rc=2)
            self.assertFalse(incomplete.stdout)
            self.assertIn(b"missing ['python-b']", incomplete.stderr)
            jobs["python-b"] = removed
            path.write_text(json.dumps(doc))
            replay = command(*args, "--json")
            self.assertEqual(replay.stdout, out.stdout)


if __name__ == "__main__":
    unittest.main()
