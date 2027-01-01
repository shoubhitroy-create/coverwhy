"""Exact arithmetic and stable ordering for ordinary large comparisons."""
import json
import random
import subprocess
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

from coverwhy import Profile, compare


ROOT = Path(__file__).parent


def reference_rows(base, head, key, rate, head_total, excluded_base=None, excluded_head=None):
    """Independent historical formula, evaluated with exact Fraction arithmetic."""
    results = []
    for name in sorted(set(base) | set(head)):
        a, b = base.get(name, (0, 0))
        c, d = head.get(name, (0, 0))
        eb = excluded_base.get(name, 0) if excluded_base is not None else 0
        eh = excluded_head.get(name, 0) if excluded_head is not None else 0
        if name in base and name in head and (a, b, eb) == (c, d, eh):
            continue
        scope = "head-only" if name not in base else "base-only" if name not in head else "both"
        impact = float((Fraction(c - a) - rate * (d - b)) * 100 / head_total)
        row = {key: name, "scope": scope, "before": [a, b], "after": [c, d], "impact_pp": impact}
        if excluded_base is not None:
            row.update(excluded_before=eb, excluded_after=eh)
        results.append(row)
    return sorted(results, key=lambda row: -abs(row["impact_pp"]))


def totals_by_package(files, excludes):
    counts, exclusions = {}, {}
    for name, (c, n) in files.items():
        package = name.rsplit("/", 1)[0]
        a, b = counts.get(package, (0, 0))
        counts[package] = (a + c, b + n)
        exclusions[package] = exclusions.get(package, 0) + excludes.get(name, 0)
    return counts, exclusions


class ComparisonScale(unittest.TestCase):
    def test_ordinary_deltas_match_fraction_oracle_exactly(self):
        rng = random.Random(491)
        base, head, eb, eh = {}, {}, {}, {}
        for i in range(3500):
            name = f"pkg{i % 73}/file{i:05}.py"
            measured = rng.randint(1, 2200)
            covered = rng.randint(0, measured)
            extra = rng.randint(0, 7)
            if i % 11:
                base[name], eb[name] = (covered, measured), extra
            if i % 13:
                shifted = min(measured, max(0, covered + (i % 9) - 4))
                head[name], eh[name] = (shifted, measured), extra + (i % 15 == 0)
        # Include equal-impact rows and a change only in excluded-line counts.
        for name in ["tie/z.py", "tie/a.py", "tie/m.py"]:
            base[name], head[name] = (1, 3), (2, 3)
        base["excluded/only.py"] = head["excluded/only.py"] = (1, 1)
        eb["excluded/only.py"], eh["excluded/only.py"] = 1, 2
        report = compare(
            Profile(base, "coverage-py", "executable lines", eb),
            Profile(head, "coverage-py", "executable lines", eh),
            by_package=True,
        )
        rate = Fraction(sum(c for c, _ in base.values()), sum(n for _, n in base.values()))
        head_total = sum(n for _, n in head.values())
        self.assertEqual(report["files"], reference_rows(base, head, "file", rate, head_total, eb, eh))
        base_pkg, eb_pkg = totals_by_package(base, eb)
        head_pkg, eh_pkg = totals_by_package(head, eh)
        self.assertEqual(report["packages"], reference_rows(base_pkg, head_pkg, "package", rate,
                                                           head_total, eb_pkg, eh_pkg))
        self.assertEqual([row["file"] for row in report["files"] if row["file"].startswith("tie/")],
                         ["tie/a.py", "tie/m.py", "tie/z.py"])

    def test_large_unchanged_inventory_and_sparse_changes(self):
        base = {f"pkg{i % 30}/file{i:06}.go": (i % 89, 91) for i in range(10000)}
        head = dict(reversed(list(base.items())))
        self.assertEqual(compare(base, head, by_package=True)["files"], [])
        self.assertEqual(compare(base, head, by_package=True)["packages"], [])
        head["pkg1/file000001.go"] = (3, 91)
        head["pkg2/new.go"] = (5, 10)
        del head["pkg3/file000003.go"]
        actual = compare(base, head, by_package=True)
        rate = Fraction(sum(c for c, _ in base.values()), sum(n for _, n in base.values()))
        n_head = sum(n for _, n in head.values())
        self.assertEqual(actual["files"], reference_rows(base, head, "file", rate, n_head))
        base_pkg, _ = totals_by_package(base, {})
        head_pkg, _ = totals_by_package(head, {})
        self.assertEqual(actual["packages"], reference_rows(base_pkg, head_pkg, "package", rate, n_head))

    def test_go_cli_preserves_lexical_order_of_tied_impacts(self):
        with tempfile.TemporaryDirectory() as temp:
            base, head = Path(temp) / "base.out", Path(temp) / "head.out"
            names = ["pkg/z.go", "pkg/a.go", "pkg/m.go"]
            base.write_text("mode: set\n" + "".join(f"{name}:1.1,1.9 1 0\n" for name in names),
                            encoding="utf-8")
            head.write_text("mode: set\n" + "".join(f"{name}:1.1,1.9 1 1\n" for name in names),
                            encoding="utf-8")
            result = subprocess.run([sys.executable, str(ROOT / "coverwhy.py"), str(base), str(head),
                                     "--json", "--by-package"], text=True, capture_output=True, check=True)
            report = json.loads(result.stdout)
            self.assertEqual([row["file"] for row in report["files"]], sorted(names))
            self.assertEqual([row["impact_pp"] for row in report["files"]], [100 / 3] * 3)


if __name__ == "__main__":
    unittest.main()
