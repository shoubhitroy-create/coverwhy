"""Independent source-policy comparisons with explicit lockfile inputs."""
import json
import unittest

import coverwhy_dependencies as dep


class SourceEvidence(unittest.TestCase):
    @staticmethod
    def record(url="https://example.org/old", **fields):
        return {"version": "1.0.0", "resolved": url, "integrity": "sha512-test", **fields}

    @staticmethod
    def snapshot(entries):
        return dep._npm(json.dumps({"lockfileVersion": 3, "packages": {"": {}, **entries}}))

    def compare(self, left, right, **rules):
        policy = {"deny_source_changes": True, **rules}
        return dep.compare_snapshots(self.snapshot(left), self.snapshot(right), policy=policy)

    def test_source_requires_matching_evidence(self):
        for keep in (False, True):
            stable = {"node_modules/keep": self.record("https://example.org/stable")} if keep else {}
            before = {**stable, "node_modules/lib": self.record()}
            for path, expected in (("node_modules/host/node_modules/lib", "inconclusive"),
                                   ("node_modules/lib", "violated")):
                with self.subTest(keep=keep, path=path):
                    after = {**stable, path: self.record("https://example.org/new")}
                    self.assertEqual(self.compare(before, after)["policy"]["status"], expected)

    def test_empty_or_completely_unpaired_evidence_is_inconclusive(self):
        for before, after in (({}, {}), ({}, {"node_modules/a": self.record()}),
                              ({"node_modules/a": self.record()}, {}),
                              ({"node_modules/a": self.record()}, {"node_modules/b": self.record()})):
            with self.subTest(before=before, after=after):
                self.assertEqual(self.compare(before, after)["policy"]["status"], "inconclusive")

    def test_workspace_move_does_not_change_downgrade_check(self):
        stable = {"node_modules/keep": self.record()}
        before = {**stable, "packages/one": self.record(name="workspace")}
        after = {**stable, "packages/two": self.record("https://example.org/new", name="workspace")}
        result = self.compare(before, after, deny_downgrades=True)
        self.assertEqual(result["policy"]["status"], "inconclusive")
        self.assertEqual(result["possible_location_move_groups"], [])
        self.assertEqual([c["status"] for c in result["policy"]["checks"]], ["satisfied", "inconclusive"])

    def test_known_violation_wins_over_unknown_move_and_missing_fields(self):
        before = {"node_modules/stable": self.record(), "node_modules/lib": self.record(),
                  "node_modules/no-fields": {"version": "1.0.0"}}
        after = {"node_modules/stable": self.record("https://example.org/changed"),
                 "node_modules/host/node_modules/lib": self.record(),
                 "node_modules/no-fields": {"version": "1.0.0"}}
        self.assertEqual(self.compare(before, after)["policy"]["status"], "violated")

    def test_unrelated_additions_removals_and_identical_pairs_still_satisfy(self):
        stable = {"node_modules/stable": self.record()}
        for before, after in ((stable, stable),
                              ({**stable, "node_modules/a": self.record()},
                               {**stable, "node_modules/b": self.record()})):
            with self.subTest(before=before, after=after):
                self.assertEqual(self.compare(before, after)["policy"]["status"], "satisfied")

    def test_alias_move_detected_by_actual_name_not_install_name(self):
        stable = {"node_modules/keep": self.record()}
        before = {**stable, "node_modules/old-alias": self.record(name="actual")}
        after = {**stable, "node_modules/new-alias": self.record("https://example.org/new", name="actual")}
        self.assertEqual(self.compare(before, after)["policy"]["status"], "inconclusive")


if __name__ == "__main__":
    unittest.main()
