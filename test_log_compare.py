"""Observable-log delta contract; no CI or network needed."""

import copy
import json
import random
import unittest

from log_classify import classify
from log_compare import compare


def summary(*rows, **metadata):
    return dict(clusters=[dict(category=c, signature=s, count=n) for c, s, n in rows], **metadata)


class LogCompareTest(unittest.TestCase):
    def test_five_statuses_and_stable_order(self):
        base = summary(("test", "same", 2), ("test", "down", 4), ("build", "gone", 1), ("test", "up", 1))
        cand = summary(("test", "up", 4), ("network", "new", 5), ("test", "same", 2), ("test", "down", 1))
        result = compare(base, cand)
        self.assertEqual([tuple(row[k] for k in ("signature", "base_count", "candidate_count", "delta", "status"))
                          for row in result["changes"]],
                         [("gone", 1, 0, -1, "only_in_base"), ("new", 0, 5, 5, "only_in_candidate"),
                          ("down", 4, 1, -3, "count_decreased"), ("same", 2, 2, 0, "same_count"),
                          ("up", 1, 4, 3, "count_increased")])
        self.assertEqual(result["counts"], {k: 1 for k in ("only_in_base", "only_in_candidate", "count_increased",
                                                            "count_decreased", "same_count")})
        self.assertFalse(result["scope_verified"])
        self.assertFalse(result["partial"])

    def test_empty_and_different_steps_do_not_certify_outcome(self):
        result = compare(summary(steps=["build"]), summary(steps=["lint"]))
        self.assertEqual(result["changes"], [])
        self.assertEqual(sum(result["counts"].values()), 0)
        self.assertFalse(result["scope_verified"])
        self.assertIn("steps", result["evidence_limits"][0])
        self.assertNotIn("lint", json.dumps(result))

    def test_duplicate_cluster_is_ambiguous_not_summed_or_overwritten(self):
        dup = summary(("test", "sample", 2), ("test", "sample", 1))
        with self.assertRaisesRegex(ValueError, "^Duplicate classifier cluster"):
            compare(dup, summary())

    def test_compound_key_keeps_similar_names_separate(self):
        before = summary(("a.b", "c", 1), ("a", "b.c", 1), ("other", "c", 1))
        result = compare(before, summary(("a.b", "c", 3), ("other", "c", 2)))
        self.assertEqual([(r["category"], r["signature"], r["delta"]) for r in result["changes"]],
                         [("a", "b.c", -1), ("a.b", "c", 2), ("other", "c", 1)])

    def test_known_limit_is_named_even_if_no_signatures(self):
        for flag in ("limited", "truncated", "incomplete", "uninspected_lines"):
            partial = summary(**{flag: 3 if flag == "uninspected_lines" else True})
            for pair, who in [((partial, summary()), "baseline"), ((summary(), partial), "candidate"),
                              ((partial, partial), "Both inputs")]:
                with self.subTest(flag=flag, who=who):
                    result = compare(*pair)
                    self.assertTrue(result["partial"])
                    self.assertIn(who, result["evidence_limits"][0])
                    self.assertIn("inspected portion", result["evidence_limits"][0])

    def test_invalid_input_not_reported_as_empty_log(self):
        for sample in [None, {}, {"clusters": None}, {"clusters": [1]}, {"clusters": [{}]},
                       summary(("test", "sample", True)), summary(("test", "sample", -2)),
                       summary(("test", "sample", 0)), summary(("test", "sample", 0.5)),
                       summary(("test", "sample", 1), matched_lines=2), summary(matched_lines=False),
                       summary(limited="false"), summary(uninspected_lines=-1), summary(uninspected_lines=True)]:
            with self.subTest(sample=sample), self.assertRaises(ValueError):
                compare(summary(), sample)

    def test_no_excerpts_or_identifying_values_in_errors_and_results(self):
        before = summary(("dependency", "example.module", 1))
        before["clusters"][0].update(example="actual secret /tmp/host-9", line_numbers=[1])
        before.update(source="user@example.com", steps=["private-step"])
        snap = copy.deepcopy(before)
        result = compare(before, summary())
        self.assertEqual(before, snap)
        encoded = json.dumps(result)
        for secret in ("actual secret", "/tmp", "host-9", "user@example.com", "private-step", "line_numbers"):
            self.assertNotIn(secret, encoded)
        for bad in ("echo secret", "unsafe\nmarker", "x" * 97):
            with self.assertRaises(ValueError) as exc:
                compare(summary(("test", bad, 1)), before)
            self.assertNotIn(bad, str(exc.exception))

    def test_classifier_integration_different_tests_same_family_not_a_new_failure(self):
        before = classify(["FAILED tests/test_old.py::test_X", "FAILED tests/test_old.py::test_X"])
        after = classify(["FAILED tests/test_new.py::test_Y", "npm error code ETIMEDOUT", "z" * 5000])
        result = compare(before, after)
        changes = {r["signature"]: r for r in result["changes"]}
        self.assertEqual(changes["pytest.failed"]["status"], "count_decreased")
        self.assertEqual(changes["npm.timeout"]["status"], "only_in_candidate")
        self.assertTrue(result["partial"])
        self.assertFalse(result["scope_verified"])
        self.assertNotIn("test_old", json.dumps(result))

    def test_generated_against_independent_counter_and_permutations(self):
        rng = random.Random(1701)
        for _ in range(60):
            keys = [("c" + str(i % 3), "s" + str(i // 3)) for i in range(40)]
            a, b = [[rng.randrange(4) for _ in keys] for _ in range(2)]
            inputs = [[(c, s, nums[i]) for i, (c, s) in enumerate(keys) if nums[i]] for nums in (a, b)]
            first = compare(*(summary(*rows) for rows in inputs))
            rev = compare(*(summary(*reversed(rows)) for rows in inputs))
            self.assertEqual(json.dumps(first), json.dumps(rev))
            result = {(r["category"], r["signature"]): r for r in first["changes"]}
            for i, key in enumerate(keys):
                left, right = a[i], b[i]
                if not (left or right):
                    self.assertNotIn(key, result)
                    continue
                self.assertEqual((result[key]["base_count"], result[key]["candidate_count"],
                                  result[key]["delta"]), (left, right, right - left))
            self.assertEqual(len(result), sum(first["counts"].values()))

    def test_large_batch_count_conservation(self):
        n = 5000
        before = summary(*[("build", "s" + str(i), i + 1) for i in range(n)])
        after = summary(*[("build", "s" + str(i), 1) for i in range(0, n, 2)])
        result = compare(before, after)
        self.assertEqual(len(result["changes"]), n)
        self.assertEqual(result["counts"]["only_in_base"], n // 2)
        self.assertEqual(sum(row["delta"] for row in result["changes"]), n // 2 - n * (n + 1) // 2)


if __name__ == "__main__":
    unittest.main()
