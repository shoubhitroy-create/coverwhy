"""Offline semantic lock/manifest tests; producer samples use local fixtures only."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import coverwhy_lock_integrity as li

HAS_TOML = sys.version_info >= (3, 11)


def uv_package(name, version="1.0.0", source='registry = "https://PRIVATE.example/simple"', deps=""):
    return f'[[package]]\nname = "{name}"\nversion = "{version}"\nsource = {{ {source} }}\n{deps}\n'


def uv_doc(*packages, options="", revision=5):
    return f'version = 1\nrevision = {revision}\nrequires-python = ">=3.11"\n{options}\n' + "\n".join(packages)


def cargo_package(name, version="1.0.0", source=None, deps=(), extra=""):
    out = f'[[package]]\nname = "{name}"\nversion = "{version}"\n'
    if source is not None:
        out += f"source = {json.dumps(source)}\n"
    if deps:
        out += f"dependencies = {json.dumps(list(deps))}\n"
    return out + extra + "\n"


def cargo_doc(*packages, version=4):
    return f"version = {version}\n" + "\n".join(packages)


def cargo_meta(*, missing_edge=False, no_resolve=False, extra=False):
    ids = ("path+file:///PRIVATE/path/app#1.0.0", "registry+https://PRIVATE/index#dep@1.0.0",
           "registry+https://PRIVATE/index#trans@2.0.0")
    src = "registry+https://PRIVATE/index"
    packages = [
        {"id": ids[0], "name": "app", "version": "1.0.0", "source": None},
        {"id": ids[1], "name": "dep", "version": "1.0.0", "source": src},
        {"id": ids[2], "name": "trans", "version": "2.0.0", "source": src},
    ]
    nodes = []
    for n, ident in enumerate(ids):
        deps = [ids[n + 1]] if n < 2 else []
        if missing_edge and n == 0:
            deps.append(ids[2])
        nodes.append({"id": ident, "dependencies": deps,
                      "deps": [{"pkg": d, "dep_kinds": [{"kind": None, "target": "cfg(PRIVATE_TARGET)"}]} for d in deps]})
    if extra:
        packages.append({"id": "extra-id", "name": "extra", "version": "1.0.0", "source": src})
    return {"version": 1, "packages": packages, "workspace_members": [ids[0]],
            "resolve": None if no_resolve else {"root": ids[0], "nodes": nodes}}


def npm_lock(root, entries=None, version=3):
    return {"lockfileVersion": version, "packages": {"": root, **(entries or {})}}


class IntegrityTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name, "base")
        self.head = Path(directory.name, "candidate")

    def command(self, mode, left, right=None, *options):
        self.base.write_text(left, encoding="utf-8")
        args = [sys.executable, "-m", "coverwhy_lock_integrity", mode, str(self.base)]
        if right is not None:
            self.head.write_text(right, encoding="utf-8")
            args.append(str(self.head))
        return subprocess.run(args + list(options), capture_output=True, check=False)

    @unittest.skipUnless(HAS_TOML, "TOML uses Python 3.11+ stdlib tomllib")
    def test_uv_native_fixture_transitive_change(self):
        root = Path(__file__).parent / "examples" / "lock-integrity"
        result = li.compare_locks(li.read_lock(str(root / "base.uv.lock"), "uv"),
                                  li.read_lock(str(root / "candidate.uv.lock"), "uv"))
        self.assertEqual(result["counts"]["unique_name_identity_changed"], 1)
        self.assertEqual(result["counts"]["exact_identity_metadata_changed"], 1)
        self.assertEqual(result["counts"]["exact_identity_unchanged"], 1)
        graph = li.uv_graph(li.read_lock(str(root / "candidate.uv.lock"), "uv"))["graph"]
        self.assertEqual(len(graph["observed_direct_records"]), 1)
        self.assertEqual(len(graph["observed_transitive_only_records"]), 1)

    @unittest.skipUnless(HAS_TOML, "TOML requires stdlib tomllib")
    def test_minimized_uv_reorder_unchanged_then_transitive_update(self):
        root = uv_package("root", source='virtual = "."', deps='dependencies = [{ name = "direct" }]')
        direct = uv_package("direct", deps='dependencies = [{ name = "leaf" }, { name = "other" }]')
        reordered = uv_package("direct", deps='dependencies = [{ name = "other" }, { name = "leaf" }]')
        leaf, other = uv_package("leaf"), uv_package("other")
        opts1 = '[options]\nexclude-newer = "2026-01-01"\nresolution = "highest"\n'
        opts2 = '[options]\nresolution = "highest"\nexclude-newer = "2026-01-01"\n'
        a = uv_doc(root, direct, leaf, other, options=opts1)
        b = uv_doc(other, leaf, reordered, root, options=opts2)
        same = li.compare_locks(li.parse_lock(a, "uv"), li.parse_lock(b, "uv"))
        self.assertFalse(same["recorded_difference"])
        self.assertFalse(same["options_changed"])
        changed = li.compare_locks(li.parse_lock(a, "uv"),
                                   li.parse_lock(uv_doc(other, uv_package("leaf", "1.1.0"), reordered, root,
                                                        options=opts2), "uv"))
        self.assertTrue(changed["recorded_difference"])
        self.assertFalse(changed["options_changed"])
        self.assertEqual(changed["counts"]["unique_name_identity_changed"], 1)
        self.assertEqual(changed["counts"]["exact_identity_metadata_changed"], 1)
        edge = next(row for row in changed["changes"] if row["status"] == "exact_identity_metadata_changed")
        self.assertEqual(edge["changes"]["added_recorded_edges"], 1)
        self.assertFalse(edge["changes"]["recorded_edge_selector_metadata_changed"])

    @unittest.skipUnless(HAS_TOML, "TOML requires stdlib tomllib")
    def test_uv_unknown_option_array_order_never_silently_ignored(self):
        a = uv_doc(uv_package("app"), options='[options]\nunknown-list = ["first", "second"]')
        b = uv_doc(uv_package("app"), options='[options]\nunknown-list = ["second", "first"]')
        result = li.compare_locks(li.parse_lock(a, "uv"), li.parse_lock(b, "uv"))
        self.assertTrue(result["options_changed"])

    @unittest.skipUnless(HAS_TOML, "TOML requires stdlib tomllib")
    def test_uv_explicit_markers_and_ambiguous_targets(self):
        root = uv_package("root", source='virtual = "."',
                          deps='dependencies = [{ name = "dep", marker = "PRIVATE_MARKER" }]')
        lock = li.parse_lock(uv_doc(root, uv_package("dep"), uv_package("dep", "2.0.0")), "uv")
        graph = li.uv_graph(lock)
        self.assertEqual(graph["status"], "observed_lower_bound")
        self.assertEqual(graph["graph"]["unresolved_reachable_edges"], 1)
        self.assertEqual(graph["graph"]["conditional_reachable_edges"], 1)
        self.assertNotIn("PRIVATE", json.dumps(graph))
        root = uv_package("root", source='virtual = "."',
                          deps='dependencies = [{ name = "dep", version = "2.0.0", marker = "PRIVATE_MARKER" }]')
        graph = li.uv_graph(li.parse_lock(uv_doc(root, uv_package("dep"), uv_package("dep", "2.0.0")), "uv"))
        self.assertEqual(graph["graph"]["observed_direct_records"], [3])

    @unittest.skipUnless(HAS_TOML, "TOML requires stdlib tomllib")
    def test_uv_optional_groups_not_traversed(self):
        root = uv_package("root", source='virtual = "."',
                          deps='[package.optional-dependencies]\nprivate = [{ name = "dep" }]\n')
        graph = li.uv_graph(li.parse_lock(uv_doc(root, uv_package("dep")), "uv"))
        self.assertEqual(graph["graph"]["observed_direct_records"], [])
        self.assertEqual(graph["graph"]["reachable_optional_or_dev_edges_not_traversed"], 1)
        self.assertNotIn("private", json.dumps(graph))

    @unittest.skipUnless(HAS_TOML, "TOML requires stdlib tomllib")
    def test_uv_root_explicit_selection_and_missing_root(self):
        lock = li.parse_lock(uv_doc(uv_package("one"), uv_package("two")), "uv")
        self.assertEqual(li.uv_graph(lock)["status"], "inconclusive")
        self.assertEqual(li.uv_graph(lock, "one")["graph"]["root_records"], [1])

    @unittest.skipUnless(HAS_TOML, "TOML requires stdlib tomllib")
    def test_uv_same_source_order_and_distribution_artifact_change(self):
        a = uv_package("one", source='registry = "PRIVATE", subdirectory = "SECRET"', deps='wheels = [{url="PRIVATE_A", hash="HASH_A"}]')
        b = uv_package("one", source='subdirectory = "SECRET", registry = "PRIVATE"', deps='wheels = [{url="PRIVATE_B", hash="HASH_B"}]')
        result = li.compare_locks(li.parse_lock(uv_doc(a), "uv"), li.parse_lock(uv_doc(b), "uv"))
        changes = result["changes"][0]["changes"]
        self.assertFalse(changes["source_changed"])
        self.assertTrue(changes["recorded_artifacts_or_checksum_changed"])
        for value in ("PRIVATE", "SECRET", "HASH"):
            self.assertNotIn(value, json.dumps(result))

    @unittest.skipUnless(HAS_TOML, "TOML requires stdlib tomllib")
    def test_cargo_exact_source_identity_and_ambiguous_multiversion(self):
        a = cargo_doc(cargo_package("a", "1.0.0", "registry+PRIVATE"), cargo_package("a", "2.0.0", "registry+PRIVATE"))
        b = cargo_doc(cargo_package("a", "1.1.0", "registry+PRIVATE"), cargo_package("a", "2.0.0", "registry+PRIVATE"))
        result = li.compare_locks(li.parse_lock(a, "cargo"), li.parse_lock(b, "cargo"))
        self.assertEqual(result["counts"]["exact_identity_unchanged"], 1)
        self.assertEqual(result["counts"]["ambiguous_base_only"], 1)
        self.assertEqual(result["counts"]["ambiguous_candidate_only"], 1)
        self.assertEqual(result["counts"]["unique_name_identity_changed"], 0)
        self.assertNotIn("PRIVATE", json.dumps(result))

    @unittest.skipUnless(HAS_TOML, "TOML requires stdlib tomllib")
    def test_single_unmatched_version_is_an_addition_or_removal(self):
        def lock(*versions):
            return li.parse_lock(cargo_doc(*(cargo_package("a", v, "registry+PRIVATE") for v in versions)), "cargo")
        one, two = lock("1.0.0"), lock("1.0.0", "2.0.0")
        for base, candidate, status in ((one, two, "added"), (two, one, "removed")):
            with self.subTest(status=status):
                counts = li.compare_locks(base, candidate)["counts"]
                self.assertEqual({k: v for k, v in counts.items() if v}, {"exact_identity_unchanged": 1, status: 1})
        # Unmatched versions on both sides still cannot be paired.
        counts = li.compare_locks(lock("1.0.0"), lock("2.0.0", "3.0.0"))["counts"]
        self.assertEqual({k: v for k, v in counts.items() if v},
                         {"ambiguous_base_only": 1, "ambiguous_candidate_only": 2})

    @unittest.skipUnless(HAS_TOML, "TOML requires stdlib tomllib")
    def test_cargo_git_edges_omit_the_locked_commit(self):
        def edges(*sources, edge):
            doc = cargo_doc(cargo_package("app", deps=[f"dup 1.0.0 ({edge})"]),
                            *(cargo_package("dup", "1.0.0", source) for source in sources))
            return li._lock_stats(li.parse_lock(doc, "cargo"))["recorded_edge_counts"]
        one, two = "git+https://h/a#1111", "git+https://h/b#2222"
        resolved = {"resolved": 1, "missing": 0, "ambiguous": 0}
        missing = {"resolved": 0, "missing": 1, "ambiguous": 0}
        self.assertEqual(edges(one, two, edge="git+https://h/a"), resolved)
        self.assertEqual(edges(one, "registry+https://h", edge="git+https://h/a"), resolved)
        # Two commits of one repository share the edge source, so the target stays unknown.
        self.assertEqual(edges(one, "git+https://h/a#3333", edge="git+https://h/a"),
                         {"resolved": 0, "missing": 0, "ambiguous": 1})
        self.assertEqual(edges("git+https://h/a?rev=x#1111", two, edge="git+https://h/a"), missing)
        self.assertEqual(edges("registry+https://h/a#1111", edge="registry+https://h/a"), missing)

    @unittest.skipUnless(HAS_TOML, "TOML requires stdlib tomllib")
    def test_cargo_checksum_and_source_change_flags(self):
        a = cargo_doc(cargo_package("dep", source="git+https://PRIVATE/repo#SECRET", extra='checksum = "PRIVATE_HASH_1"'))
        b = cargo_doc(cargo_package("dep", source="git+https://PRIVATE/repo#NEW_SECRET", extra='checksum = "PRIVATE_HASH_2"'))
        result = li.compare_locks(li.parse_lock(a, "cargo"), li.parse_lock(b, "cargo"))
        self.assertEqual(result["counts"]["unique_name_identity_changed"], 1)
        self.assertTrue(result["changes"][0]["changes"]["recorded_artifacts_or_checksum_changed"])
        self.assertTrue(result["changes"][0]["changes"]["source_changed"])
        self.assertNotIn("PRIVATE", json.dumps(result))

    @unittest.skipUnless(HAS_TOML, "TOML requires stdlib tomllib")
    def test_cargo_dependency_selector_spelling_not_target_change(self):
        src = "registry+https://private.test"
        a = cargo_doc(cargo_package("root", deps=["dep"]), cargo_package("dep", source=src))
        b = cargo_doc(cargo_package("root", deps=[f"dep 1.0.0 ({src})"]), cargo_package("dep", source=src))
        result = li.compare_locks(li.parse_lock(a, "cargo"), li.parse_lock(b, "cargo"))
        changes = result["changes"][0]["changes"]
        self.assertEqual(changes["added_recorded_edges"], 0)
        self.assertEqual(changes["removed_recorded_edges"], 0)
        self.assertTrue(changes["recorded_edge_selector_metadata_changed"])

    @unittest.skipUnless(HAS_TOML, "TOML requires stdlib tomllib")
    def test_duplicates_unsupported_versions_and_malformed_toml_rejected(self):
        for text, format in ((uv_doc(uv_package("x"), uv_package("x")), "uv"),
                             (uv_doc(uv_package("x"), revision=99), "uv"),
                             (cargo_doc(cargo_package("a"), cargo_package("a")), "cargo"),
                             (cargo_doc(cargo_package("a"), version=2), "cargo"),
                             ("version = 1\nversion = 1", "uv"),
                             (cargo_doc(cargo_package("a", deps=["bad id format"])), "cargo")):
            with self.subTest(text=text), self.assertRaises(li.IntegrityInputError):
                li.parse_lock(text, format)

    @unittest.skipUnless(HAS_TOML, "TOML requires stdlib tomllib")
    def test_cargo_metadata_crosscheck_mismatch_and_optional_narrower_scope(self):
        src = "registry+https://PRIVATE/index"
        lock = li.parse_lock(cargo_doc(cargo_package("app", deps=["dep"]),
                                       cargo_package("dep", source=src, deps=["trans"]),
                                       cargo_package("trans", "2.0.0", src),
                                       cargo_package("other", source=src)), "cargo")
        result = li.cargo_graph(cargo_meta(missing_edge=True, extra=True), lock)
        check = result["lock_check"]
        self.assertEqual(check["exact_identity_records"], 3)
        self.assertEqual(check["metadata_edges_not_recorded_in_lock"], 1)
        self.assertEqual(check["metadata_only_package_records"], [4])
        self.assertEqual(check["lock_only_package_records"], [4])
        self.assertNotIn("PRIVATE", json.dumps(result))

    @unittest.skipUnless(HAS_TOML, "TOML requires stdlib tomllib")
    def test_uv_cli_does_not_expose_sources_names_markers(self):
        a = uv_doc(uv_package("PRIVATE_PACKAGE", source='git = "https://PRIVATE/token"'))
        b = uv_doc(uv_package("PRIVATE_PACKAGE", "2.0.0", source='git = "https://SECRET/token"'))
        run = self.command("uv-compare", a, b, "--json")
        self.assertEqual(run.returncode, 0)
        self.assertNotIn(b"PRIVATE", run.stdout + run.stderr)
        self.assertNotIn(b"SECRET", run.stdout + run.stderr)

    @unittest.skipUnless(HAS_TOML, "TOML requires stdlib tomllib")
    def test_oversized_radix_integer_curated_input_error(self):
        # tomllib can parse these without decimal digit limits. The analyzer
        # must reject before converting any such integer to decimal text.
        for literal in ("0x" + "f" * 4000, "0o" + "7" * 1400, "0b" + "1" * 5000):
            data = uv_doc(uv_package("a"), options="[options]\nlarge = " + literal)
            with self.subTest(radix=literal[:2]), self.assertRaisesRegex(li.IntegrityInputError, "numeric field"):
                li.parse_lock(data, "uv")
            run = self.command("uv-compare", data, uv_doc(uv_package("a")), "--json")
            self.assertEqual(run.returncode, 2)
            self.assertEqual(json.loads(run.stdout)["status"], "inconclusive")
            self.assertNotIn(b"Traceback", run.stderr)
            self.assertNotIn(literal.encode(), run.stdout + run.stderr)

    @unittest.skipUnless(HAS_TOML, "TOML requires stdlib tomllib")
    def test_radix_integer_boundary_matches_decimal_cap(self):
        large = (10 ** 128) - 1
        a = uv_doc(uv_package("a"), options="[options]\nlarge = " + hex(large))
        b = uv_doc(uv_package("a"), options="[options]\nlarge = " + str(large))
        self.assertFalse(li.compare_locks(li.parse_lock(a, "uv"), li.parse_lock(b, "uv"))["recorded_difference"])
        for too_large in (10 ** 128, -(10 ** 127)):
            with self.subTest(sign=too_large < 0), self.assertRaises(li.IntegrityInputError):
                li._freeze(too_large)

    def test_json_numeric_bound_unchanged(self):
        self.assertEqual(li._json('{"n":' + "9" * 128 + '}')["n"], 10 ** 128 - 1)
        with self.assertRaisesRegex(li.IntegrityInputError, "numeric"):
            li._json('{"n":' + "9" * 129 + '}')

    def test_argument_errors_do_not_echo_private_selectors_or_paths(self):
        for args in (["PRIVATE_COMMAND"], ["npm-check", "PRIVATE_PATH", "PRIVATE_LOCK", "PRIVATE_EXTRA"],
                     ["uv-graph", "--PRIVATE_SELECTOR"]):
            run = subprocess.run([sys.executable, "-m", "coverwhy_lock_integrity", *args],
                                 capture_output=True, check=False)
            self.assertEqual(run.returncode, 2)
            self.assertNotIn(b"PRIVATE_", run.stdout + run.stderr)
            self.assertIn(b"use --help", run.stderr)
        help_result = subprocess.run([sys.executable, "-m", "coverwhy_lock_integrity", "uv-graph", "--help"],
                                     capture_output=True, check=False)
        self.assertEqual(help_result.returncode, 0)
        self.assertIn(b"--root", help_result.stdout)

    def test_toml_older_python_explicit_unsupported(self):
        with patch.object(li.sys, "version_info", (3, 9)), self.assertRaisesRegex(li.IntegrityInputError, "3.11"):
            li.parse_lock("version = 1", "uv")
        if not HAS_TOML:
            run = self.command("uv-compare", uv_doc(uv_package("a")), uv_doc(uv_package("a")), "--json")
            self.assertEqual(run.returncode, 2)
            self.assertEqual(json.loads(run.stdout)["status"], "inconclusive")
            self.assertIn(b"3.11", run.stdout)

    def test_npm_root_declaration_discrepancy_and_no_resolver_claim(self):
        manifest = {"name": "root", "version": "1.0.0", "dependencies": {"a": "^1", "b": "2"},
                    "devDependencies": {"dev": "1"}, "optionalDependencies": {"platform": "1"}}
        lock = npm_lock({"name": "root", "version": "1.0.0", "dependencies": {"a": "1", "c": "4"},
                         "devDependencies": {"dev": "1"}, "optionalDependencies": {"platform": "1"}},
                        {"node_modules/a": {}, "node_modules/dev": {}})
        result = li.check_npm(manifest, lock)
        self.assertTrue(result["recorded_declaration_discrepancy"])
        self.assertEqual(result["counts"]["spec_spelling_changed"], 1)
        self.assertEqual(result["counts"]["manifest_only_declaration"], 1)
        self.assertEqual(result["counts"]["lock_only_declaration"], 1)
        self.assertEqual(len(result["declarations_without_root_install_record"]), 2)

    def test_npm_missing_optional_root_install_separate(self):
        manifest = {"optionalDependencies": {"platform": "1"}}
        result = li.check_npm(manifest, npm_lock(manifest))
        self.assertFalse(result["recorded_declaration_discrepancy"])
        self.assertEqual(len(result["declarations_without_root_install_record"]), 1)
        self.assertEqual(result["root_metadata"]["name"], "unreported")

    def test_npm_root_identity_mismatch_and_missing_root_entry(self):
        result = li.check_npm({"name": "private-a"}, npm_lock({"name": "private-b"}))
        self.assertTrue(result["recorded_declaration_discrepancy"])
        self.assertEqual(result["root_metadata"]["name"], "different")
        with self.assertRaisesRegex(li.IntegrityInputError, "root packages"):
            li.check_npm({}, {"lockfileVersion": 3, "packages": {}})

    def test_npm_v2_v3_and_bad_sections(self):
        for version in (2, 3):
            self.assertFalse(li.check_npm({}, npm_lock({}, version=version))["recorded_declaration_discrepancy"])
        for bad in ({"dependencies": {"x": 1}}, {"dependencies": ["x"]}):
            with self.assertRaises(li.IntegrityInputError):
                li.check_npm(bad, npm_lock({}))

    def test_npm_native_sample_and_cli(self):
        root = Path(__file__).parent / "examples" / "lock-integrity" / "npm"
        run = subprocess.run([sys.executable, "-m", "coverwhy_lock_integrity", "npm-check",
                              str(root / "package.json"), str(root / "package-lock.json"), "--json"],
                             capture_output=True, check=False)
        self.assertEqual(run.returncode, 0)
        self.assertFalse(json.loads(run.stdout)["recorded_declaration_discrepancy"])

    def test_npm_cli_privacy_and_advisory_exit(self):
        result = self.command("npm-check", json.dumps({"dependencies": {"PRIVATE_PACKAGE": "https://PRIVATE/source"}}),
                              json.dumps(npm_lock({"dependencies": {"PRIVATE_PACKAGE": "file:SECRET"}})), "--json")
        self.assertEqual(result.returncode, 0)
        self.assertTrue(json.loads(result.stdout)["recorded_declaration_discrepancy"])
        self.assertNotIn(b"PRIVATE", result.stdout + result.stderr)
        self.assertNotIn(b"SECRET", result.stdout + result.stderr)

    def test_npm_same_directory_required(self):
        nested = self.base.parent / "other"
        nested.mkdir()
        with self.assertRaisesRegex(li.IntegrityInputError, "same local directory"):
            li.check_npm_files(str(self.base), str(nested / "lock"))

    def test_cargo_graph_json_direct_transitive_and_context(self):
        result = li.cargo_graph(cargo_meta())
        graph = result["graph"]
        self.assertEqual(graph["root_records"], [1])
        self.assertEqual(graph["observed_direct_records"], [2])
        self.assertEqual(graph["observed_transitive_only_records"], [3])
        self.assertEqual(graph["recorded_target_condition_entries"], 2)
        self.assertNotIn("PRIVATE", json.dumps(result))

    def test_cargo_metadata_no_resolve_inconclusive(self):
        result = li.cargo_graph(cargo_meta(no_resolve=True))
        self.assertEqual(result["status"], "inconclusive")
        self.assertIsNone(result["graph"])

    def test_cargo_graph_cycle_and_workspace_multi_root(self):
        data = cargo_meta()
        data["resolve"]["root"] = None
        data["workspace_members"] = [data["packages"][0]["id"], data["packages"][1]["id"]]
        result = li.cargo_graph(data)
        self.assertEqual(result["graph"]["root_records"], [1, 2])
        self.assertEqual(result["graph"]["observed_direct_records"], [3])
        self.assertEqual(result["graph"]["observed_transitive_only_records"], [])

    def test_cargo_metadata_rejects_inconsistent_edges(self):
        data = cargo_meta()
        data["resolve"]["nodes"][0]["deps"] = []
        with self.assertRaisesRegex(li.IntegrityInputError, "disagree"):
            li.cargo_graph(data)
        data = cargo_meta()
        data["resolve"]["nodes"].pop()
        with self.assertRaisesRegex(li.IntegrityInputError, "unresolved"):
            li.cargo_graph(data)

    def test_cargo_metadata_json_cli_on_all_python(self):
        run = self.command("cargo-graph", json.dumps(cargo_meta()), None, "--json")
        self.assertEqual(run.returncode, 0)
        self.assertEqual(json.loads(run.stdout)["graph"]["observed_direct_records"], [2])

    def test_json_bounds_duplicates_and_structure(self):
        for text in ('{"x":NaN}', '{"x":1,"x":2}', '{"x":'+"["*100+"0"+"]"*100+"}", '{"x":'+"9"*200+"}"):
            with self.subTest(size=len(text)), self.assertRaises(li.IntegrityInputError):
                li._json(text)
        with patch.object(li, "MAX_BYTES", 5), self.assertRaises(li.IntegrityInputError):
            li._json('{"key":0}')

    def test_regular_file_and_no_path_leak(self):
        self.base.write_text("{}")
        try:
            self.head.symlink_to(self.base)
        except (OSError, NotImplementedError):
            self.skipTest("host cannot create symlinks")
        with self.assertRaisesRegex(li.IntegrityInputError, "regular"):
            li._read(str(self.head))
        with self.assertRaisesRegex(li.IntegrityInputError, "local"):
            li._read("https://PRIVATE.example/lock")

    @unittest.skipUnless(hasattr(os, "mkfifo"), "no FIFOs")
    def test_fifo_rejected_before_open(self):
        os.mkfifo(self.base)
        with patch.object(li.os, "open", side_effect=AssertionError("not opened")):
            with self.assertRaisesRegex(li.IntegrityInputError, "regular"):
                li._read(str(self.base))


if __name__ == "__main__":
    unittest.main()
