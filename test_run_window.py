"""Window checks on retained pytest/Node XML with synthetic run metadata."""
from pathlib import Path
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest

import coverwhy_run_window as window

FIX = Path(__file__).resolve().parent / "tests/fixtures/junit"


def sha(b):
    return hashlib.sha256(b).hexdigest()


class WindowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "runs.json"
        self.runs = []
        self.doc = dict(schema="coverwhy-run-window-v1", project="shop", branch="main",
                        expected_shards=["pytest", "node"], runs=self.runs)
        for i, side in enumerate(["base", "head"], 1):
            shards = {}
            for job in self.doc["expected_shards"]:
                name = f"{job}.{side}.junit"
                shards[job] = self.save(name, (FIX / name).read_bytes())
            self.runs.append(dict(id=str(i), at=f"2026-01-0{i}T00:00:00Z", commit=str(i)*40, shards=shards))
        self.opts = dict(same_scope=True, branch="main", since=self.runs[0]["at"], until=self.runs[1]["at"],
                         base_commit="1"*40, head_commit="2"*40)

    def save(self, name, data):
        (self.path.parent / name).write_bytes(data)
        return dict(path=name, sha256=sha(data))

    def pin(self):
        data = json.dumps(self.doc).encode()
        self.path.write_bytes(data)
        return sha(data)

    def check(self, **overrides):
        return window.analyze_window(self.path, self.pin(), **{**self.opts, **overrides})

    def test_native_pair_drilldown(self):
        r = self.check()
        self.assertEqual(r["analysis"]["summary"]["test_identities"], 14)
        row = next(t for t in r["drilldown"] if t["name"] == "test_breaks")
        self.assertEqual(row["sequence"], ["passed", "failure"])
        self.assertEqual(row["shards"], ["pytest", "pytest"])
        self.assertEqual((row["adverse"], row["known"]), (1, 2))
        self.assertEqual(r["analysis"]["run_counts"]["observed"], 2)
        self.doc["expected_shards"].reverse()
        self.assertEqual(self.check()["drilldown"], r["drilldown"])

    def test_bounds_and_pins(self):
        for change in [dict(branch="other"), dict(head_commit="a"*40), dict(base_commit="b"*40),
                       dict(until=self.opts["since"]), dict(since="2026-02-31T00:00:00Z"),
                       dict(same_scope=False)]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.check(**change)
        with self.assertRaises(ValueError):
            window.analyze_window(self.path, "0"*64, **self.opts)
        (self.path.parent / "pytest.head.junit").write_bytes(b"stale")
        with self.assertRaises(ValueError):
            self.check()

    def test_no_reordering_or_repeated_ids(self):
        self.runs.reverse()
        with self.assertRaises(ValueError):
            self.check()
        self.runs.reverse()
        self.runs[1]["id"] = "1"
        with self.assertRaises(ValueError):
            self.check()

    def test_partial_missing_duplicate_overlap(self):
        shards = self.runs[1]["shards"]
        del shards["node"]
        self.assertIn("missing_shard", self.check()["analysis"]["runs"][1]["issues"])
        shards["node"] = self.runs[0]["shards"]["node"]
        self.assertEqual(self.check()["analysis"]["runs"][1]["shards"]["node"]["state"], "duplicate")
        shards["node"] = self.save("again", (FIX / "pytest.head.junit").read_bytes() + b"\n")
        result = self.check()
        self.assertIn("overlapping_shard_identities", result["analysis"]["runs"][1]["issues"])
        self.assertTrue(all(t["sequence"][1] == "partial" for t in result["drilldown"]))

    def test_cli_parity_and_incomplete_exit(self):
        for code in [0, 2]:
            args = [sys.executable, str(Path(window.__file__).resolve()), str(self.path),
                    "--sha256", self.pin(), "--same-scope"]
            for key, value in self.opts.items():
                if key != "same_scope":
                    args.extend(["--" + key.replace("_", "-"), value])
            for flag in [[], ["--json"]]:
                proc = subprocess.run(args + flag, capture_output=True, text=True)
                self.assertEqual(proc.returncode, code, proc.stderr)
                self.assertEqual(json.loads(proc.stdout) if flag else proc.stdout.strip(),
                                 self.check() if flag else window.render(self.check()).strip())
            self.runs[1]["shards"].pop("pytest", None)

    def test_window_alignment_duration_and_alternation_synthetic(self):
        self.runs.clear()
        for i in range(1, 7):
            duration = 1 if i <= 3 else 2
            first = "pytest" if i % 2 else "node"
            second = "node" if i % 2 else "pytest"
            reports = {}
            for job, name, inner in [(first, "slow", ""),
                                     (second, "toggle", "<failure/>" if i % 2 else "")]:
                data = (f'<testsuite name="unit" tests="1" timestamp="{i}">'
                        f'<testcase classname="a" name="{name}" time="{duration}">'
                        f'{inner}</testcase></testsuite>').encode()
                reports[job] = self.save(f"{name}{i}.xml", data)
            self.runs.append(dict(id=str(i), at=f"2026-01-0{i}T00:00:00Z",
                                  commit=str(i)*40, shards=reports))
        self.opts.update(until=self.runs[-1]["at"], head_commit="6"*40)
        rows = {t["name"]: t for t in self.check()["drilldown"]}
        self.assertTrue(rows["toggle"]["alternation"])
        self.assertTrue(rows["toggle"]["recurrent"])
        self.assertEqual(rows["toggle"]["known"], 6)
        self.assertEqual(rows["slow"]["timing"], "slower_candidate")
        self.assertEqual(rows["slow"]["shards"], ["pytest", "node"]*3)
        newer = self.check(since=self.runs[1]["at"], base_commit="2"*40)
        slow = next(t for t in newer["drilldown"] if t["name"] == "slow")
        self.assertEqual(slow["identity_sha256"], rows["slow"]["identity_sha256"])
        self.assertEqual(slow["timing"], "insufficient_samples")
        self.runs[2]["shards"] = self.runs[0]["shards"]
        with self.assertRaises(ValueError):
            self.check(since=self.runs[1]["at"], base_commit="2"*40)
