"""Retained native coverage.py JSON and Go statement profiles, caller-selected metadata."""
from pathlib import Path
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest

from coverwhy_scope_evidence import observe

HERE = Path(__file__).resolve().parent
DATA = HERE / "tests/service-native"
ROOT = DATA / "src/base"
PRICE = "py/shop/pricing.py"
STEP = "go/calc/step.go"
COMMIT = "a" * 40  # Synthetic operator selection.


def sha(data):
    return hashlib.sha256(data).hexdigest()


class ScopedEvidence(unittest.TestCase):
    def setUp(self):
        self.reports = {}
        jobs = {}
        for tool, fmt, ext, paths in (
            ("py", "coverage-py", "json", [PRICE, "py/shop/__init__.py"]),
            ("go", "go", "out", [STEP, "go/calc/calc.go"]),
        ):
            for shard in "ab":
                name = tool + shard
                data = (DATA / "out/base" / tool / f"shard-{shard}.{ext}").read_bytes()
                self.reports[name] = data
                jobs[name] = dict(format=fmt, sha256=sha(data), configuration=sha(fmt.encode()),
                                  sources={p: sha((ROOT / p).read_bytes()) for p in paths})
        self.doc = dict(schema_version=1, commit=COMMIT, expected_jobs=list(jobs), jobs=jobs,
                        native_exits=dict(pya=0, pyb=1, goa=0, gob=None),
                        flags=dict(smoke=["pya", "goa"], python=["pya", "pyb"]),
                        components=dict(core=[PRICE, STEP], pricing=[PRICE], empty=["py/shop/__init__.py"]),
                        path_fixes=[{"from": "example.test/svc/", "to": ""}])

    def run_view(self):
        return observe(self.reports, self.doc, ROOT, expected_commit=COMMIT)

    def test_exact_intersecting_components_and_flags(self):
        data = self.run_view()
        # Native coverage.py independent executable line and branch union.
        py = [json.loads(self.reports[k])["files"][PRICE] for k in ("pya", "pyb")]
        lines = set().union(*(r["executed_lines"] for r in py))
        arcs = set().union(*({tuple(a) for a in r["executed_branches"]} for r in py))
        self.assertEqual((len(lines), len(arcs)), (16, 5))
        core = data["components"]["core"]
        self.assertEqual(core["by_format"]["coverage-py"]["covered"], len(lines))
        self.assertEqual(core["metrics"]["coverage-py"]["branches"]["covered"], len(arcs))
        self.assertEqual(core["by_format"]["go"]["measured"], 1)
        self.assertEqual(core["by_format"]["go"]["unit"], "statements")
        self.assertEqual(data["project"]["by_format"]["go"]["measured"], 15)
        self.assertEqual(data["project"]["by_format"]["go"]["covered"], 11)
        self.assertEqual(data["flags"]["smoke"]["by_format"]["go"]["covered"], 3)
        self.assertEqual(data["flags"]["python"]["by_format"]["coverage-py"]["measured"], 19)
        self.assertEqual(data["components"]["pricing"]["native_exits"], {"pya": 0, "pyb": 1})
        self.assertEqual(data["components"]["empty"]["status"], "unmeasured")
        self.assertIsNone(core["metrics"]["go"]["branches"])
        self.doc["expected_jobs"].reverse()
        self.reports = dict(reversed(list(self.reports.items())))
        self.assertEqual(data, self.run_view())

    def test_incomplete_inventory_and_unsupported_carry(self):
        for key, bad in (("commit", "b"*40), ("flags", {"x": ["pya", "pya"]}),
                         ("native_exits", {}), ("components", {"x": ["gone.py"]}),
                         ("expected_jobs", ["pya"]), ("carryforward", True)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                observe(self.reports, dict(self.doc, **{key: bad}), ROOT, expected_commit=COMMIT)
        self.reports["pyb"] = self.reports["pya"]
        self.doc["jobs"]["pyb"]["sha256"] = sha(self.reports["pyb"])
        with self.assertRaises(ValueError):
            self.run_view()
        del self.reports["pya"]
        with self.assertRaises(ValueError):
            self.run_view()

    def test_pinned_cli_and_missing_report(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for job, data in self.reports.items():
                self.doc["jobs"][job]["report"] = job
                (root / job).write_bytes(data)
            manifest = json.dumps(self.doc).encode()
            (root / "review.json").write_bytes(manifest)
            cmd = [sys.executable, str(HERE / "coverwhy_scope_evidence.py"), "--source-root", str(ROOT),
                   "--manifest", "review.json", "--expect-commit", COMMIT, "--expect-sha256", sha(manifest)]
            def run(code):
                result = subprocess.run(cmd, cwd=root, capture_output=True)
                self.assertEqual(result.returncode, code, result.stderr)
                if code:
                    self.assertEqual(result.stdout, b"")
                return result.stdout
            self.assertEqual(json.loads(run(0))["project"]["native_exits"]["pyb"], 1)
            (root / "review.json").write_bytes(manifest + b" ")
            run(2)
            (root / "review.json").write_bytes(manifest)
            (root / "goa").unlink()
            run(2)

    def test_synthetic_zero_measurement_and_hardlink_alias(self):
        import os
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = b"f();\n"
            report = b"SF:x.js\nDA:1,0\nend_of_record\nSF:y.js\nDA:1,1\nend_of_record\n"
            for name in ("x.js", "y.js"):
                (root / name).write_bytes(raw)
            job = dict(format="lcov", sha256=sha(report), configuration=sha(b"lcov"),
                       sources={"x.js": sha(raw), "y.js": sha(raw)})
            doc = dict(schema_version=1, jobs={"unit": job}, expected_jobs=["unit"],
                       flags={}, native_exits={"unit": None}, commit=COMMIT,
                       components={"x": ["x.js"], "y": ["y.js"]})
            data = observe({"unit": report}, doc, root, expected_commit=COMMIT)
            self.assertEqual(data["components"]["x"]["by_format"]["lcov"]["percent"], "0.00")
            (root / "y.js").unlink()
            try:
                os.link(root / "x.js", root / "y.js")
            except OSError:
                self.skipTest("hard link unavailable")
            with self.assertRaises(ValueError):
                observe({"unit": report}, doc, root, expected_commit=COMMIT)
