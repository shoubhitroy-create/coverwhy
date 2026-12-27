"""Local tests for dependency snapshots. No package installation or network."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import coverwhy_dependencies as dep


def npm(entries, *, version=3, root=None):
    return json.dumps({"lockfileVersion": version, "packages": {"": root or {}, **entries}})


def package(version="1.0.0", **kwargs):
    return {"version": version, **kwargs}


class DependencyTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name, "base")
        self.candidate = Path(folder.name, "candidate")

    def compare(self, left, right, *, policy=None, show_identifiers=True):
        self.base.write_text(left, encoding="utf-8")
        self.candidate.write_text(right, encoding="utf-8")
        return dep.compare_snapshots(dep.read_snapshot(str(self.base)),
                                     dep.read_snapshot(str(self.candidate)), policy=policy,
                                     show_identifiers=show_identifiers)

    def command(self, left, right, *options):
        self.base.write_text(left, encoding="utf-8")
        self.candidate.write_text(right, encoding="utf-8")
        return subprocess.run(
            [sys.executable, "-m", "coverwhy_dependencies", "compare", str(self.base), str(self.candidate), *options],
            capture_output=True, check=False,
        )

    def test_npm_nested_scoped_duplicates_are_not_collapsed(self):
        before = npm({"node_modules/@scope/lib": package("1.0.0"),
                      "node_modules/other/node_modules/@scope/lib": package("2.0.0"),
                      "node_modules/other": package()})
        after = npm({"node_modules/@scope/lib": package("1.1.0"),
                     "node_modules/other/node_modules/@scope/lib": package("2.0.0"),
                     "node_modules/other": package()})
        report = self.compare(before, after)
        self.assertEqual(report["counts"]["upgraded"], 1)
        self.assertEqual(report["counts"]["unchanged"], 2)
        group = report["duplicate_installations"][0]
        self.assertEqual(group["name"], "@scope/lib")
        self.assertEqual(group["before"]["versions"], ["1.0.0", "2.0.0"])
        self.assertEqual(group["after"]["versions"], ["1.1.0", "2.0.0"])
        self.assertNotIn("node_modules", json.dumps(report))

    def test_move_is_location_add_remove_not_upgrade(self):
        report = self.compare(npm({"node_modules/a": package()}),
                              npm({"node_modules/x/node_modules/a": package("2.0.0")}))
        self.assertEqual(report["counts"]["added"], 1)
        self.assertEqual(report["counts"]["removed"], 1)
        self.assertEqual(report["counts"]["upgraded"], 0)

    def test_private_default_consistent_aliases_no_versions_or_names(self):
        name = "internal-customer-canary"
        before = npm({"node_modules/" + name: package("1.0.0+private-version-canary"),
                      "node_modules/x/node_modules/" + name: package("2.0.0")},
                     root={"dependencies": {name: "1"}})
        after = npm({"node_modules/" + name: package("1.1.0+private-version-canary"),
                     "node_modules/x/node_modules/" + name: package("2.0.0")},
                    root={"devDependencies": {name: "2"}})
        report = self.compare(before, after, show_identifiers=False)
        raw = json.dumps(report)
        self.assertFalse(report["identifiers_included"])
        for secret in (name, "private-version-canary", "2.0.0", "node_modules"):
            self.assertNotIn(secret, raw)
        self.assertEqual(report["counts"]["upgraded"], 1)
        group = report["duplicate_installations"][0]
        self.assertEqual(group["before"]["recognized_version_count"], 2)
        self.assertEqual(group["package_id"], report["changes"][0]["actual_package_before_id"])
        self.assertEqual(group["package_id"], report["root_declaration_changes"][0]["package_id"])
        self.assertEqual(report, self.compare(before, after, show_identifiers=False))
        visible = self.compare(before, after, show_identifiers=True)
        self.assertTrue(visible["identifiers_included"])
        self.assertEqual(visible["changes"][0]["name"], name)
        self.assertIn("private-version-canary", json.dumps(visible))
        for flags in ([], ["--json"]):
            proc = self.command(before, after, *flags)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertNotIn(name.encode(), proc.stdout)
            self.assertNotIn(b"private-version-canary", proc.stdout)
            proc = self.command(before, after, *flags, "--show-identifiers")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn(name.encode(), proc.stdout)

    def test_same_actual_package_unmatched_locations_inconclusive_not_paired_downgrade(self):
        before = npm({"node_modules/a/node_modules/alias": package("2.0.0", name="actual")})
        after = npm({"node_modules/other-alias": package("1.0.0", name="actual")})
        report = self.compare(before, after, policy={"deny_downgrades": True}, show_identifiers=False)
        self.assertEqual(report["counts"]["added"], 1)
        self.assertEqual(report["counts"]["removed"], 1)
        self.assertEqual(report["counts"]["downgraded"], 0)
        self.assertEqual(report["policy"]["status"], "inconclusive")
        move = report["possible_location_move_groups"][0]
        self.assertEqual(move["removed_locations"], 1)
        self.assertEqual(move["added_locations"], 1)
        self.assertNotIn("actual", json.dumps(move))
        self.assertEqual(report["policy"]["checks"][0]["possible_location_move_groups"], 1)

    DOWN = {"deny_downgrades": True}

    def hoisting(self, root, nested=None, *, dependent="node_modules/debug", edges=True):
        entries = {dependent: package("4.4.0", **({"dependencies": {"ms": "*"}} if edges else {})),
                   "node_modules/ms": package(root)}
        if nested:
            entries[dependent + "/node_modules/ms"] = package(nested)
        return npm(entries, root={"dependencies": {"debug": "4.4.0", "ms": root}})

    def test_nested_copy_change_that_lowers_a_dependent_is_not_satisfied(self):
        for left, right in ((("2.1.3",), ("2.1.3", "2.0.0")), (("2.0.0", "2.1.3"), ("2.0.0",))):
            with self.subTest(right=right):
                report = self.compare(self.hoisting(*left), self.hoisting(*right), policy=self.DOWN)
                check = report["policy"]["checks"][0]
                self.assertEqual(report["counts"]["downgraded"], 0)
                self.assertEqual(check["status"], "inconclusive")
                self.assertEqual(check["dependencies_loading_older_or_unordered_copy"], 1)
                self.assertEqual(check["unexplained_unmatched_copies"], 0)
                # The opposite change only raises the version the dependent loads.
                report = self.compare(self.hoisting(*right), self.hoisting(*left), policy=self.DOWN)
                self.assertEqual(report["policy"]["status"], "satisfied")

    def test_nested_copy_reason_is_shown_in_text(self):
        proc = self.command(self.hoisting("2.1.3"), self.hoisting("2.1.3", "2.0.0"), "--deny-downgrades")
        self.assertIn(b"1 recorded dependencies now load an older or unorderable copy", proc.stdout)

    def test_older_copy_for_an_unrelated_new_dependent_stays_satisfied(self):
        before = npm({"node_modules/ms": package("2.1.3")})
        after = npm({"node_modules/ms": package("2.1.3"),
                     "node_modules/new": package(dependencies={"ms": "2.0.0"}),
                     "node_modules/new/node_modules/ms": package("2.0.0")})
        self.assertEqual(self.compare(before, after, policy=self.DOWN)["policy"]["status"], "satisfied")

    def test_new_private_copy_of_a_dependent_is_followed(self):
        def doc(private):
            entries = {"node_modules/x": package(dependencies={"debug": "*"}),
                       "node_modules/debug": package("4.4.0", dependencies={"ms": "*"}), "node_modules/ms": package("2.1.3")}
            if private:
                entries["node_modules/x/node_modules/debug"] = package("4.4.0", dependencies={"ms": "*"})
                entries["node_modules/x/node_modules/debug/node_modules/ms"] = package("2.0.0")
            return npm(entries)
        check = self.compare(doc(False), doc(True), policy=self.DOWN)["policy"]["checks"][0]
        self.assertEqual((check["status"], check["dependencies_loading_older_or_unordered_copy"]), ("inconclusive", 1))

    def test_removed_dependent_with_its_own_newer_copy_stays_satisfied(self):
        kept = {"node_modules/min": package("9.0.0", dependencies={"brace": "*"}), "node_modules/brace": package("1.0.0")}
        gone = {"node_modules/jake": package(dependencies={"min": "*"}),
                "node_modules/jake/node_modules/min": package("9.0.0", dependencies={"brace": "*"}),
                "node_modules/jake/node_modules/brace": package("2.0.0")}
        report = self.compare(npm({**kept, **gone}), npm(kept), policy=self.DOWN)
        self.assertEqual(report["policy"]["status"], "satisfied")

    def test_exhausted_lookup_budget_is_not_satisfied(self):
        base = {"node_modules/a": package(dependencies={"b": "*", "new": "*"}), "node_modules/b": package("2.0.0")}
        added = {**base, "node_modules/new": package("1.0.0")}
        self.assertEqual(self.compare(npm(base), npm(added), policy=self.DOWN)["policy"]["status"], "satisfied")
        with patch.object(dep, "MAX_LOOKUPS", 0):
            check = self.compare(npm(base), npm(added), policy=self.DOWN)["policy"]["checks"][0]
            same = self.compare(npm(base), npm(base), policy=self.DOWN)["policy"]["status"]
        self.assertEqual((check["status"], check["unexplained_unmatched_copies"]), ("inconclusive", 1))
        self.assertEqual(same, "satisfied")

    def test_renamed_dependency_on_an_older_package_is_not_satisfied(self):
        debug = {"node_modules/debug": package("4.4.0", dependencies={"ms": "*"})}
        def doc(own, version):
            entries = {**debug, "node_modules/ms": package("2.1.3")}
            if own != "ms":
                entries["node_modules/" + own] = package(version, name="ms")
            return npm(entries, root={"dependencies": {"debug": "*", own: "*"}})
        for new, status in (("2.0.0", "inconclusive"), ("2.1.3", "satisfied"), ("3.0.0", "satisfied")):
            with self.subTest(new=new):
                check = self.compare(doc("ms", ""), doc("ms2", new), policy=self.DOWN)["policy"]["checks"][0]
                self.assertEqual(check["status"], status)
                self.assertEqual(check["dependencies_loading_older_or_unordered_copy"], int(new == "2.0.0"))
        # Two majors renamed together: 18 stays and 19 rises, as in pretty-format 30.5.
        # Another package keeps the old copies installed.
        old = {f"node_modules/r{v[:2]}": package(v, name="react-is") for v in ("18.3.1", "19.2.7")}
        old["node_modules/keep"] = package(dependencies={"r18": "*", "r19": "*"})
        def majors(prefix, *versions):
            names = [f"{prefix}{v.split('.')[0]}" for v in versions]
            entries = {f"node_modules/{n}": package(v, name="react-is") for n, v in zip(names, versions)}
            return npm({**old, **entries}, root={"dependencies": dict.fromkeys(names, "*")})
        for new, status in ((("18.3.1", "19.3.0"), "satisfied"), (("18.3.1", "19.1.0"), "inconclusive"),
                            (("18.3.1",), "inconclusive"), (("18.3.1", "19.x"), "inconclusive")):
            with self.subTest(new=new):
                report = self.compare(majors("r", "18.3.1", "19.2.7"), majors("s", *new), policy=self.DOWN)
                self.assertEqual(report["policy"]["status"], status)
        # The reverse rename lowers the package too.
        check = self.compare(doc("ms2", "3.0.0"), doc("ms", ""), policy=self.DOWN)["policy"]["checks"][0]
        self.assertEqual(check["status"], "inconclusive")

    def test_unmatched_copy_without_recorded_dependent_uses_the_version_rule(self):
        for nested, status, count in (("2.0.0", "inconclusive", 1), ("2.1.4", "satisfied", 0)):
            report = self.compare(self.hoisting("2.1.3", edges=False),
                                  self.hoisting("2.1.3", nested, edges=False), policy=self.DOWN)
            self.assertEqual(report["policy"]["status"], status)
            self.assertEqual(report["policy"]["checks"][0]["unexplained_unmatched_copies"], count)
        with patch.object(dep, "MAX_LOOKUPS", 0):
            report = self.compare(self.hoisting("2.1.3"), self.hoisting("2.1.3", "2.0.0"), policy=self.DOWN)
        self.assertEqual(report["policy"]["status"], "inconclusive")

    def test_workspace_dependent_uses_its_own_node_modules(self):
        def doc(nested):
            entries = {"node_modules/app": {"resolved": "packages/app", "link": True},
                       "packages/app": package(name="app", devDependencies={"ms": "*"}),
                       "node_modules/ms": package("2.1.3")}
            if nested:
                entries["packages/app/node_modules/ms"] = package(nested)
            return npm(entries)
        self.assertEqual(self.compare(doc(None), doc("2.0.0"), policy=self.DOWN)["policy"]["status"], "inconclusive")
        self.assertEqual(self.compare(doc(None), doc("3.0.0"), policy=self.DOWN)["policy"]["status"], "satisfied")

    def test_python_downgrade_check_has_no_npm_counts(self):
        check = self.compare("a==1.0", "a==1.0\nb==1.0", policy=self.DOWN)["policy"]["checks"][0]
        self.assertEqual(check, {"rule": "deny_downgrades", "status": "satisfied", "possible_location_move_groups": 0})

    def test_policy_paired_known_downgrade_wins_and_unrelated_add_remove_stays_observation(self):
        before = npm({"node_modules/sample": package("2.0.0"),
                      "node_modules/paired": package("2.0.0")})
        after = npm({"node_modules/x/node_modules/sample": package("1.0.0"),
                     "node_modules/paired": package("1.0.0")})
        report = self.compare(before, after, policy={"deny_downgrades": True})
        self.assertEqual(report["counts"]["downgraded"], 1)
        self.assertEqual(report["policy"]["status"], "violated")
        report = self.compare(npm({"node_modules/a": package("2.0.0")}),
                              npm({"node_modules/b": package("1.0.0")}),
                              policy={"deny_downgrades": True})
        self.assertEqual(report["possible_location_move_groups"], [])
        self.assertEqual(report["policy"]["status"], "satisfied")

    def test_private_version_text_and_argument_errors(self):
        proc = self.command("private-canary-package==1.0", "private-canary-package==2.0",
                            "--json")
        self.assertEqual(proc.returncode, 0)
        self.assertNotIn(b"private-canary-package", proc.stdout)
        proc = self.command("a==1", "a==2", "--private-invalid-canary")
        self.assertEqual(proc.returncode, 2)
        self.assertNotIn(b"private-invalid-canary", proc.stderr)

    def test_root_declarations_direct_scope_changes(self):
        entry = {"node_modules/a": package(), "node_modules/z/node_modules/a": package()}
        before = npm(entry, root={"dependencies": {"a": "^1.0"}})
        after = npm(entry, root={"devDependencies": {"a": "^1.0"}})
        report = self.compare(before, after)
        self.assertEqual(report["counts"]["unchanged"], 2)
        self.assertEqual(report["metadata_changed_records"], 1)
        row = report["changes"][0]
        self.assertEqual(row["directness_before"], "root_declared")
        self.assertEqual(row["scope_before"], ["runtime"])
        self.assertEqual(row["scope_after"], ["development"])
        self.assertEqual(report["root_declaration_changes"][0]["scope_after"], ["development"])
        group = report["duplicate_installations"][0]
        self.assertTrue(group["recorded_set_or_count_changed"])
        self.assertEqual(group["before"]["scope_counts"], {"root_declared:runtime": 1, "nonroot_location": 1})

    def test_nested_recorded_scope_flags_and_duplicate_drift(self):
        before = npm({"node_modules/a": package(), "node_modules/x/node_modules/a": package(dev=True)})
        after = npm({"node_modules/a": package(), "node_modules/x/node_modules/a": package(optional=True)})
        report = self.compare(before, after)
        self.assertEqual(report["changes"][0]["recorded_flags_before"], ["dev"])
        self.assertEqual(report["changes"][0]["recorded_flags_after"], ["optional"])
        self.assertTrue(report["duplicate_installations"][0]["recorded_set_or_count_changed"])
        self.assertEqual(report["duplicate_installations"][0]["before"]["flag_counts"], {"dev": 1})
        with self.assertRaises(dep.DependencyInputError):
            self.compare(npm({"node_modules/a": package(dev="false")}), npm({}))

    def test_workspace_target_mismatch_rejected(self):
        entries = {"node_modules/a": {"link": True, "resolved": "packages/a", "version": "2.0.0"},
                   "packages/a": package("1.0.0")}
        with self.assertRaisesRegex(dep.DependencyInputError, "version disagrees"):
            self.compare(npm(entries), npm({}))

    def test_missing_optional_root_declarations_are_reported(self):
        report = self.compare(npm({}, root={"optionalDependencies": {"platform-pkg": "1"}}),
                              npm({}, root={"optionalDependencies": {"platform-pkg": "2"}}))
        self.assertEqual(report["base_records"], 0)
        self.assertEqual(report["root_declaration_changes"][0]["name"], "platform-pkg")

    def test_alias_package_identity_change_uncomparable(self):
        report = self.compare(npm({"node_modules/alias": package(name="one")}),
                              npm({"node_modules/alias": package("2.0.0", name="two")}))
        self.assertEqual(report["counts"]["uncomparable"], 1)
        self.assertEqual(report["changes"][0]["version_basis"], "recorded_package_identity_changed")

    def test_opaque_versions_and_sources_never_emitted(self):
        before = npm({"node_modules/a": package("git+https://private-token@host.test/p", resolved="PRIVATE_SOURCE_A",
                                               integrity="PRIVATE_HASH_A")})
        after = npm({"node_modules/a": package("file:private-path", resolved="PRIVATE_SOURCE_B",
                                              integrity="PRIVATE_HASH_B")})
        run = self.command(before, after, "--json", "--show-identifiers", "--deny-source-changes", "--deny-downgrades")
        self.assertEqual(run.returncode, 0)
        for secret in (b"private-token", b"private-path", b"PRIVATE_SOURCE", b"PRIVATE_HASH", b"host.test"):
            self.assertNotIn(secret, run.stdout + run.stderr)
        report = json.loads(run.stdout)
        self.assertEqual(report["counts"]["uncomparable"], 1)
        row = report["changes"][0]
        self.assertIsNone(row["version_before"])
        self.assertEqual(row["source_change"], "different")
        self.assertEqual(row["integrity_change"], "different")
        self.assertEqual(report["policy"]["status"], "violated")
        self.assertEqual(report["policy"]["checks"][0]["status"], "inconclusive")

    def test_opaque_duplicate_versions_detect_set_drift(self):
        before = npm({"node_modules/a": package("file:A"), "node_modules/b/node_modules/a": package("file:B")})
        after = npm({"node_modules/a": package("file:C"), "node_modules/b/node_modules/a": package("file:B")})
        report = self.compare(before, after)
        self.assertTrue(report["duplicate_installations"][0]["recorded_set_or_count_changed"])
        self.assertNotIn("file:", json.dumps(report))

    def test_source_integrity_recorded_changes_without_version(self):
        report = self.compare(npm({"node_modules/a": package(resolved="a")}),
                              npm({"node_modules/a": package(integrity="b")}))
        self.assertEqual(report["counts"]["unchanged"], 1)
        self.assertEqual(report["metadata_changed_records"], 1)
        self.assertEqual(report["changes"][0]["source_change"], "no_longer_recorded")
        self.assertEqual(report["changes"][0]["integrity_change"], "became_recorded")

    def test_semver_numeric_and_prerelease_order(self):
        for a, b, expected in (
            ("1.9.0", "1.10.0", "upgraded"),
            ("2.0.0", "1.99.99", "downgraded"),
            ("1.0.0-rc.2", "1.0.0-rc.10", "upgraded"),
            ("1.0.0-rc", "1.0.0", "upgraded"),
            ("1.0.0", "1.0.0-beta", "downgraded"),
            ("1.0.0+build.1", "1.0.0+build.2", "changed"),
            ("1.0.0-01", "1.0.0", "uncomparable"),
            ("2.0", "2.0.0", "uncomparable"),
        ):
            with self.subTest(a=a, b=b):
                self.assertEqual(dep._change(a, b, "npm")[0], expected)

    def test_python_numeric_pep_subset(self):
        for a, b, expected in (
            ("1.0", "1.0.0", "changed"), ("1.0rc1", "1.0", "upgraded"),
            ("1.0.dev1", "1.0a1", "upgraded"),
            ("1.0", "1.0.post1.dev1", "upgraded"), ("1.0.post1.dev1", "1.0.post1", "upgraded"),
            ("1.0b2", "1.0a9", "downgraded"), ("1.0+local", "1.1+local", "uncomparable"),
            ("1!1.0", "2!1.0", "uncomparable"),
        ):
            with self.subTest(a=a, b=b):
                self.assertEqual(dep._change(a, b, "python")[0], expected)

    def test_python_normalize_name_and_detect_add_remove(self):
        report = self.compare("Some_Pkg==1.0\nRemoved==3\n# comment\n",
                              "some-pkg==2.0\nadded==1.0 # note\n")
        self.assertEqual(report["counts"]["upgraded"], 1)
        self.assertEqual(report["counts"]["added"], 1)
        self.assertEqual(report["counts"]["removed"], 1)
        row = next(r for r in report["changes"] if r["name"] == "some-pkg")
        self.assertEqual(row["directness_before"], "unknown")
        self.assertEqual(row["directness_after"], "unknown")

    def test_python_rejects_options_and_unpinned(self):
        for line in ("-r secret.txt", "--index-url https://host.test/a", "-e .", "project @ https://host.test/",
                     "project>=1", "project", "project==1.*", "project===1", "x==1; os_name == 'nt'",
                     "project[extra]==1", "-c x", "bad--==1", "project==nonsense", "project==1..2"):
            with self.subTest(line=line):
                run = self.command("good==1\n", "good==2\n" + line + "\n", "--json")
                self.assertEqual(run.returncode, 2)
                self.assertIn(b"line 2", run.stderr)
                self.assertNotIn(line.encode(), run.stderr)
                self.assertEqual(run.stdout, b"")

    def test_python_duplicate_normalized_names(self):
        with self.assertRaisesRegex(dep.DependencyInputError, "duplicate"):
            self.compare("a_pkg==1\na-pkg==1\n", "a-pkg==2")

    def test_npm_duplicate_json_key_and_unsupported_version(self):
        for data in ('{"lockfileVersion":3,"packages":{"":{},"":{}}}',
                     '{"lockfileVersion":1,"packages":{"":{}}}', '{"lockfileVersion":true,"packages":{"":{}}}',
                     '{"lockfileVersion":3,"packages":{}}', '{"lockfileVersion":3,"packages":{"":{},"x":NaN}}'):
            with self.subTest(data=data), self.assertRaises(dep.DependencyInputError):
                self.compare(data, npm({}))

    def test_npm_invalid_metadata_or_locations_are_not_skipped(self):
        for key, value in (
            ("node_modules/a", {"version": 1.0}),
            ("node_modules/a", {"name": "a"}),
            ("node_modules/a", {"link": "true"}),
            ("node_modules/a", {"link": True}),
            ("../x", package(name="a")),
            ("/absolute", package(name="a")),
            ("node_modules/@scope", package()),
            ("node_modules/a/b", package()),
            ("node_modules/a", package(resolved="contains\ncontrol")),
        ):
            with self.subTest(key=key, value=value), self.assertRaises(dep.DependencyInputError):
                self.compare(npm({key: value}), npm({}))

    def test_npm_ambiguous_case_locations(self):
        with self.assertRaisesRegex(dep.DependencyInputError, "ambiguous"):
            self.compare(npm({"node_modules/A": package(), "node_modules/a": package()}), npm({}))

    def test_npm_link_not_followed_to_filesystem(self):
        with patch.object(dep.os, "open", wraps=dep.os.open) as spy:
            report = self.compare(npm({"node_modules/a": {"link": True, "resolved": "../private-target"}}),
                                  npm({"node_modules/a": {"link": True, "resolved": "../private-target"}}))
            self.assertEqual(spy.call_count, 2)
        self.assertEqual(report["counts"]["uncomparable"], 1)
        self.assertNotIn("private-target", json.dumps(report))

    def test_hostile_json_depth_and_input_limit(self):
        with self.assertRaises(dep.DependencyInputError):
            self.compare('{"x":' + "[" * 3000 + "0" + "]" * 3000 + "}", npm({}))
        with patch.object(dep, "MAX_BYTES", 8), self.assertRaises(dep.DependencyInputError):
            self.compare("long_name==1", "x==1")

    def test_entry_limit_fails_without_partial_policy(self):
        with patch.object(dep, "MAX_ENTRIES", 1), self.assertRaisesRegex(dep.DependencyInputError, "limit"):
            self.compare("a==1\nb==2\n", "a==1", policy={"max_added": 0})

    def test_ecosystem_mismatch(self):
        with self.assertRaisesRegex(dep.DependencyInputError, "same dependency"):
            self.compare(npm({}), "a==1")

    def test_declared_policy_is_advisory_no_default_gate(self):
        report = self.compare("a==2", "a==1\nb==1")
        self.assertIsNone(report["policy"])
        run = self.command("a==2", "a==1\nb==1", "--max-added", "0", "--deny-downgrades", "--json")
        self.assertEqual(run.returncode, 0)
        report = json.loads(run.stdout)
        self.assertEqual(report["policy"]["status"], "violated")
        self.assertEqual([r["status"] for r in report["policy"]["checks"]], ["violated", "violated"])

    def test_policy_unknown_instead_of_false_success(self):
        report = self.compare("a==1.0+local", "a==2.0+other", policy={"deny_downgrades": True})
        self.assertEqual(report["policy"]["status"], "inconclusive")
        report = self.compare("a==1", "a==1", policy={"deny_source_changes": True})
        self.assertEqual(report["policy"]["status"], "inconclusive")
        report = self.compare(npm({"node_modules/a": package()}), npm({"node_modules/a": package()}),
                              policy={"deny_source_changes": True})
        self.assertEqual(report["policy"]["status"], "inconclusive")

    def test_invalid_policy_rules(self):
        for policy in ({"unknown": 1}, {"max_added": -1}, {"max_added": True}, {"deny_downgrades": 1}):
            with self.subTest(policy=policy), self.assertRaises(dep.DependencyInputError):
                self.compare("a==1", "a==2", policy=policy)

    def test_non_mapping_npm_policy_still_raises_input_error(self):
        lock = npm({"node_modules/a": package()})
        for policy in (["deny_downgrades"], "deny_downgrades", 1):
            with self.subTest(policy=policy), self.assertRaises(dep.DependencyInputError):
                self.compare(lock, lock, policy=policy)

    def test_native_producer_npm_v2_v3_examples(self):
        directory = Path(__file__).parent / "examples" / "dependencies"
        report = dep.compare_snapshots(
            dep.read_snapshot(str(directory / "base.package-lock.json")),
            dep.read_snapshot(str(directory / "candidate.package-lock.json")),
        )
        self.assertEqual(report["base_lockfile_version"], 2)
        self.assertEqual(report["candidate_lockfile_version"], 3)
        self.assertEqual(report["counts_by_location"]["installed_or_pinned"]["upgraded"], 1)
        self.assertEqual(report["counts_by_location"]["workspace_definitions"]["upgraded"], 1)
        self.assertEqual(report["duplicate_installations"], [])
        self.assertNotIn("packages/fixture-dep", json.dumps(report))

    def test_native_producer_pip_freeze_examples(self):
        directory = Path(__file__).parent / "examples" / "dependencies"
        report = dep.compare_snapshots(dep.read_snapshot(str(directory / "base.requirements.txt")),
                                       dep.read_snapshot(str(directory / "candidate.requirements.txt")))
        self.assertEqual(report["counts"]["upgraded"], 1)
        self.assertEqual(report["counts"]["added"], 1)

    def test_symlink_rejected(self):
        self.base.write_text("example==1")
        try:
            self.candidate.symlink_to(self.base)
        except (OSError, NotImplementedError):
            self.skipTest("host cannot create symlinks")
        with self.assertRaisesRegex(dep.DependencyInputError, "regular"):
            dep.read_snapshot(str(self.candidate))

    @unittest.skipUnless(hasattr(os, "mkfifo"), "no native FIFO support")
    def test_fifo_rejected_before_open(self):
        os.mkfifo(self.base)
        with patch.object(dep.os, "open", side_effect=AssertionError("must not open FIFO")):
            with self.assertRaisesRegex(dep.DependencyInputError, "regular"):
                dep.read_snapshot(str(self.base))

    def test_secret_path_error_curated(self):
        result = subprocess.run(
            [sys.executable, "-m", "coverwhy_dependencies", "compare", "TEST_PRIVATE_PATH", str(self.candidate)],
            capture_output=True, check=False,
        )
        self.assertEqual(result.returncode, 2)
        self.assertNotIn(b"TEST_PRIVATE_PATH", result.stderr)


if __name__ == "__main__":
    unittest.main()
