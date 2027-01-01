"""Retained native fixture oracles, with no CI or remote calls."""
import hashlib
import json
from pathlib import Path
import unittest

import coverwhy_job_cohort as cohort

FIX = Path(__file__).parent / "tests/service-native"
ROOT = FIX / "src/base"


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def snapshot(partial=False):
    data, jobs = {}, {}
    for job, fmt, file, names in (
        ("py", "coverage-py", "shard-a.json" if partial else "coverage.json",
         ["py/shop/__init__.py", "py/shop/pricing.py"]),
        ("go", "go", "shard-a.out" if partial else "cover.out",
         ["go/calc/calc.go", "go/calc/step.go"]),
    ):
        data[job] = (FIX / "out/base" / job / file).read_bytes()
        jobs[job] = dict(format=fmt, sources={n: sha((ROOT / n).read_bytes()) for n in names},
                         configuration=sha(fmt.encode()), sha256=sha(data[job]))
    return data, jobs, ROOT


class Cohort(unittest.TestCase):
    def compare(self, left, right):
        return cohort.compare(left, right, expected_jobs=["go", "py"],
                              path_fixes=[{"from": "example.test/svc/", "to": ""}])

    def test_native_weighted_units_and_distinct_denominators(self):
        left, right = snapshot(), snapshot(True)
        result = self.compare(left, right)
        for fmt, job, expected in [("go", "go", (11, 3, 15)), ("coverage-py", "py", (16, 6, 19))]:
            def oracle(raw):
                if job == "py":
                    rows = json.loads(raw)["files"].values()
                    return (sum(len(f["executed_lines"]) for f in rows),
                            sum(len(f["executed_lines"] + f["missing_lines"]) for f in rows))
                cells = [tuple(map(int, x.split()[-2:])) for x in raw.splitlines()[1:]]
                return sum(size for size, hit in cells if hit), sum(size for size, _ in cells)
            before, total = oracle(left[0][job])
            after, new_total = oracle(right[0][job])
            self.assertEqual(total, new_total)
            self.assertEqual((before, after, total), expected)
            row = result["formats"][fmt]
            self.assertEqual(row["covered_change"], after-before)
            self.assertEqual(row["drop_pp"], {"numerator": 100*(before-after), "denominator": total})
        self.assertNotIn("total", result)
        self.assertTrue(result["advisory_only"])

    def test_config_drift_only_withholds_affected_format(self):
        right = snapshot(True)
        right[1]["go"]["configuration"] = sha(b"different settings")
        result = self.compare(snapshot(), right)["formats"]
        self.assertIsNone(result["go"]["drop_pp"])
        self.assertEqual(result["coverage-py"]["covered_change"], -10)

    def test_same_bytes_do_not_establish_fresh_measurement(self):
        result = self.compare(snapshot(), snapshot())
        self.assertEqual(result["repeated_jobs"], ["go", "py"])
        self.assertIsNone(result["formats"]["go"]["drop_pp"])

    def test_missing_even_on_both_sides(self):
        left = snapshot()
        for d in left[:2]:
            del d["py"]
        with self.assertRaises(ValueError):
            self.compare(left, left)

    def test_equal_size_different_lines_are_not_relative_evidence(self):
        # Synthetic LCOV selection on a retained real source file.
        path = "py/shop/pricing.py"
        def one(n):
            data = f"SF:{path}\nDA:{n},1\nend_of_record\n".encode()
            spec = dict(format="lcov", configuration=sha(b"fixed"), sha256=sha(data),
                        sources={path: sha((ROOT/path).read_bytes())})
            return {"unit": data}, {"unit": spec}, ROOT
        row = cohort.compare(one(3), one(7), expected_jobs=["unit"])["formats"]["lcov"]
        self.assertIsNone(row["drop_pp"])
        self.assertEqual(row["withheld"], ["measured_population_changed"])
