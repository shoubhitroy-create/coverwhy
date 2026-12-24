"""Seeded differential checks with independent fixture-side expected accounting."""

import importlib.util
import json
import random
import subprocess
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

import coverwhy
import pydiff


class DifferentialProperties(unittest.TestCase):
    def test_go_duplicate_blocks_and_weighted_impacts(self):
        rng = random.Random(160024)
        for mode in ("set", "count", "atomic"):
            for case in range(36):
                with self.subTest(mode=mode, case=case):
                    profiles = []
                    expected = []
                    for side in range(2):
                        records = []
                        counts = {}
                        for file_index, path in enumerate(("mod/α/a.go", "C:\\pkg\\b.go", "/abs/pkg/c.go")):
                            if file_index and rng.random() < .2:
                                continue
                            covered, total = 0, 0
                            for block in range(12):
                                # Locations exceeding the compact-key range test the alternate path.
                                line = 70000 + block if block % 4 == 0 else block * 3 + 1
                                size = rng.randrange(0 if block else 1, 6)
                                hits = [rng.randrange(2 if mode == "set" else 20)
                                        for _ in range(rng.randrange(1, 5))]
                                covered += size if any(hits) else 0
                                total += size
                                for hit in hits:
                                    records.append(f"{path}:{line}.1,{line}.9 {size} {hit}")
                            counts[path] = (covered, total)
                        rng.shuffle(records)
                        raw = f"mode: {mode}\n" + "\n".join(records) + "\n"
                        profile = coverwhy.parse_profile(raw)
                        self.assertEqual(profile.files, counts)
                        profiles.append(profile)
                        expected.append(counts)
                    report = coverwhy.compare(*profiles, by_package=True)
                    before, after = ([sum(v[i] for v in side.values()) for i in (0, 1)]
                                     for side in expected)
                    delta = float(100 * (Fraction(*after) - Fraction(*before)))
                    self.assertEqual(report["before"], before)
                    self.assertEqual(report["after"], after)
                    self.assertEqual(report["delta_pp"], delta)
                    self.assertEqual(report["scope_changed"], expected[0].keys() != expected[1].keys())
                    self.assertAlmostEqual(sum(r["impact_pp"] for r in report["files"]), delta, places=10)
                    self.assertAlmostEqual(sum(r["impact_pp"] for r in report["packages"]), delta, places=10)
                    threshold = rng.randrange(0, 10001)
                    raw_threshold = f"{threshold // 100}.{threshold % 100:02d}"
                    self.assertEqual(
                        bool(coverwhy.evaluate_thresholds(report, min_coverage=raw_threshold)),
                        100 * Fraction(*after) < Fraction(threshold, 100),
                    )

    def test_mixed_monorepo_profiles_remain_separate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for side, go_hit, py_exec in (("base", 0, [1]), ("head", 1, [1, 2])):
                d = root / side
                d.mkdir()
                (d / "go.out").write_text(f"mode: set\nmod/a.go:1.1,2.2 2 {go_hit}\n")
                (d / "python.json").write_text(json.dumps({
                    "meta": {"format": 3, "branch_coverage": True},
                    "files": {"a.py": {"executed_lines": py_exec,
                                       "missing_lines": sorted({1, 2, 3} - set(py_exec))}},
                }))
            report = coverwhy.compare_dirs(root / "base", root / "head")
            self.assertNotIn("before", report)
            self.assertNotIn("after", report)
            self.assertNotIn("delta_pp", report)
            self.assertEqual(report["profiles"]["go.out"]["before"], [0, 2])
            self.assertEqual(report["profiles"]["go.out"]["after"], [2, 2])
            self.assertEqual(report["profiles"]["python.json"]["before"], [1, 3])
            self.assertEqual(report["profiles"]["python.json"]["after"], [2, 3])
            self.assertTrue(report["profiles"]["python.json"]["branch_data_ignored"])

    def test_python_randomized_real_git_edits(self):
        rng = random.Random(160025)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            source = root / "demo.py"

            def write(order):
                source.write_text("".join(f"value_{i} = {i}\n" for i in order), encoding="utf-8")

            def profile(order, status):
                lines = {key: [] for key in ("executed_lines", "missing_lines", "excluded_lines")}
                for n, i in enumerate(order, 1):
                    lines[status[i]].append(n)
                data = {"meta": {"format": 3}, "files": {"demo.py": lines}}
                return pydiff.parse_coverage_py_lines(json.dumps(data))

            labels = ("executed_lines", "missing_lines", "excluded_lines")
            for case in range(24):
                with self.subTest(case=case):
                    base = list(range(20))
                    head = [i for i in base if i == 0 or rng.random() >= .3]
                    for new in range(20, 26):
                        head.insert(rng.randrange(1, len(head) + 1), new)
                    b_status = {i: rng.choice(labels) if i else labels[0] for i in base}
                    h_status = {i: rng.choice(labels) if i else labels[0] for i in head}
                    write(base)
                    subprocess.run(["git", "add", "demo.py"], cwd=root, check=True)
                    subprocess.run(["git", "-c", "user.name=Fixture", "-c",
                                    "user.email=fixture@example.invalid", "commit", "--allow-empty",
                                    "-qm", str(case)], cwd=root, check=True)
                    write(head)
                    raw = subprocess.check_output(["git", "diff", "--no-ext-diff", "-U0", "HEAD",
                                                   "--", "demo.py"], cwd=root, text=True)
                    report = pydiff.compare_python_diff(profile(base, b_status),
                                                        profile(head, h_status),
                                                        pydiff.parse_git_diff(raw), source_root=root)
                    row = report["files"][0]
                    old_pos = {i: n for n, i in enumerate(base, 1)}
                    new_pos = {i: n for n, i in enumerate(head, 1)}
                    for field, label in zip(("covered", "missed", "excluded"), labels):
                        self.assertEqual(row["changed_" + field],
                                         sorted(new_pos[i] for i in set(head) - set(base)
                                                if h_status[i] == label))
                        self.assertEqual(row["deleted_" + field],
                                         sorted(old_pos[i] for i in set(base) - set(head)
                                                if b_status[i] == label))
                    for field, b_labels, h_labels in (
                        ("existing_newly_covered", (labels[1],), (labels[0],)),
                        ("existing_lost_coverage", (labels[0],), (labels[1],)),
                        ("newly_excluded", labels[:2], (labels[2],)),
                        ("no_longer_excluded", (labels[2],), labels[:2]),
                    ):
                        self.assertEqual(row[field],
                                         [{"old_line": old_pos[i], "new_line": new_pos[i]}
                                          for i in base if i in new_pos and b_status[i] in b_labels
                                          and h_status[i] in h_labels])
                    self.assertEqual(row["changed_unmapped"], [])
                    expected_before = [sum(v == labels[0] for v in b_status.values()),
                                       sum(v != labels[2] for v in b_status.values())]
                    expected_after = [sum(v == labels[0] for v in h_status.values()),
                                      sum(v != labels[2] for v in h_status.values())]
                    self.assertEqual(report["before"], expected_before)
                    self.assertEqual(report["after"], expected_after)
                    added = set(head) - set(base)
                    measured = [i for i in added if h_status[i] != labels[2]]
                    expected_pct = (float(100 * Fraction(sum(h_status[i] == labels[0] for i in measured),
                                                         len(measured))) if measured else None)
                    self.assertEqual(report["summary"]["changed_line_coverage_pct"], expected_pct)

    @unittest.skipUnless(importlib.util.find_spec("coverage"), "coverage.py unavailable")
    def test_native_branch_report_has_100_percent_lines_and_a_missed_branch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "demo.py").write_text("def f(flag):\n    if flag:\n        x = 1\n    return 2\n")
            (root / "run.py").write_text("from demo import f\nassert f(True) == 2\n")
            subprocess.run([sys.executable, "-m", "coverage", "run", "--branch", "run.py"],
                           cwd=root, check=True, capture_output=True)
            subprocess.run([sys.executable, "-m", "coverage", "json", "--include=demo.py", "-o", "cov.json"],
                           cwd=root, check=True, capture_output=True)
            report = json.loads((root / "cov.json").read_text())
            native = report["files"]["demo.py"]["summary"]
            self.assertEqual(native["covered_lines"], native["num_statements"])
            self.assertGreater(native["missing_branches"], 0)
            parsed = coverwhy.read_profile(root / "cov.json")
            self.assertEqual(parsed.files["demo.py"], (4, 4))
            self.assertTrue(parsed.branch_data_present)
            comparison = coverwhy.compare(parsed, parsed)
            self.assertEqual(comparison["before"], [4, 4])
            self.assertTrue(comparison["branch_data_ignored"])


if __name__ == "__main__":
    unittest.main()
