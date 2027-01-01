"""Compare actual native evidence against independent line identities and exit codes."""
import itertools
import json
import os
from pathlib import Path
import re
import unittest
from xml.etree import ElementTree

from coverwhy_line_aggregate import aggregate_jobs, PreviewError

HERE = Path(__file__).resolve().parent / "tests/gpt-corpus"
ROOT = Path(os.environ.get("CW_NATIVE_CORPUS", HERE))


class FourJobs(unittest.TestCase):
    def setUp(self):
        self.jobs = json.loads((ROOT / "manifest.json").read_bytes())
        self.expected = json.loads((HERE / "expected.json").read_bytes())
        self.assertEqual(set(self.jobs), set(self.expected))
        self.raw = {name: (ROOT / "reports" / name).read_bytes() for name in self.jobs}

    def aggregate(self, names):
        return aggregate_jobs({n: self.raw[n] for n in names}, {n: self.jobs[n] for n in names}, ROOT / "src")

    def test_native_measurements_and_outcomes(self):
        commands = json.loads((ROOT / "commands.json").read_bytes())
        for name, row in self.expected.items():
            with self.subTest(name=name):
                self.assertEqual(list(self.jobs[name]["sources"]), [row["path"]])
                if name.startswith("c_"):
                    args = ["./price"] + (["positive"] if name == "c_yes" else [])
                    observed = [r["exit"] for r in commands if r["argv"] == args]
                    text = (ROOT / "reports" / (name + ".gcov")).read_text()
                    counts = {int(n): v for v, n in re.findall(r"^ *([0-9#]+): *(\d+):", text, re.M)}
                    measured = sorted(counts)
                    hits = sorted(n for n, v in counts.items() if v.isdigit() and int(v))
                    self.assertNotIn(5, measured)
                    self.assertEqual(counts[6], "#####")
                else:
                    observed = [r["exit"] for r in commands if r["selector"] == name[3:]]
                    side = json.loads((ROOT / "reports" / (name + ".json")).read_bytes())
                    failures = ElementTree.fromstring(side["xml"]).findall(".//failure")
                    self.assertEqual(len(failures), row["exit"])
                    self.assertIn("# fail " + str(row["exit"]) + "\n", side["tap"])
                    summary = next(s for s in side["tap"].splitlines() if s.startswith("# choice.mjs"))
                    misses = set()
                    for item in summary.split("|")[-1].split():
                        span = list(map(int, item.split("-")))
                        misses.update(range(span[0], span[-1] + 1))
                    measured = list(range(1, len((ROOT / "src/choice.mjs").read_bytes().splitlines()) + 1))
                    hits = sorted(set(measured) - misses)
                self.assertEqual(observed, [row["exit"]])
                self.assertEqual((measured, hits), (row["measured"], row["hits"]))

    def test_every_nonempty_job_subset(self):
        for size in range(1, len(self.jobs) + 1):
            for names in itertools.combinations(self.jobs, size):
                with self.subTest(names=names):
                    result = self.aggregate(names)
                    self.assertEqual(result, self.aggregate(names[::-1]))
                    rows = [self.expected[n] for n in names]
                    def union(metric):
                        return len({(r["path"], n) for r in rows for n in r[metric]})
                    lines = result["coverage"]["line_subset"]["native"]
                    self.assertEqual((lines["covered"], lines["measured"]), (union("hits"), union("measured")))
                    paths = [r["path"] for r in rows]
                    self.assertEqual(result["overlap"], sorted({p for p in paths if paths.count(p) > 1}))
                    for fmt, metrics in result["metrics"].items():
                        functions = metrics["functions"]
                        self.assertEqual((functions["covered"], functions["measured"]),
                                         (2, 3) if fmt == "gcov-json" else (1, 2))
                        if fmt == "gcov-json" or paths.count("choice.mjs") == 2:
                            self.assertIsNone(metrics["branches"])
                        else:
                            branch = metrics["branches"]
                            self.assertEqual((branch["covered"], branch["measured"]), (2, 3))

    def test_required_job_missing_or_copied(self):
        del self.raw["js_no"]
        with self.assertRaises(PreviewError):
            aggregate_jobs(self.raw, self.jobs, ROOT / "src")
        self.raw["js_no"] = self.raw["js_yes"]
        self.jobs["js_no"] = self.jobs["js_yes"]
        with self.assertRaises(PreviewError):
            aggregate_jobs(self.raw, self.jobs, ROOT / "src")
