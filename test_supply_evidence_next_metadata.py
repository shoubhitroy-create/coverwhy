"""Pip/Node native fixtures and synthetic selected OCI graph/overlay controls."""

from __future__ import annotations

import hashlib
import io
import json
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from coverwhy_supply_evidence_next import (
    json_input,
    node_exports,
    oci_graph,
    oci_overlay,
    pip_receipts,
)
from coverwhy_supply_evidence_next.common import EvidenceError
from test_supply_evidence_next import ALL, CANARY, FIX, invoke


def body(value):
    return json.dumps(value, ensure_ascii=True).encode()


class JsonBoundary(unittest.TestCase):
    def test_duplicate_precision_depth_and_numeric_abstention(self):
        for raw in (
            b'{"x":1,"x":2}',
            b'{"x":9007199254740992}',
            b'{"x":NaN}',
            b'{"x":1.5}',
            b'{"x":' + b"[" * 35 + b"0" + b"]" * 35 + b"}",
        ):
            with self.assertRaises(EvidenceError):
                json_input.load(raw)
        self.assertEqual(json_input.load(b'{"x":"[[\\"}"}'), {"x": '[["}'})


class Pip(unittest.TestCase):
    def test_real_native_pip_receipts(self):
        a = ALL("pip-install-1.0.0.json")
        good = pip_receipts.analyze(a, ALL("pip-inspect-1.0.0.json"), True, True)
        self.assertEqual(good["counts"], {})
        bad = pip_receipts.analyze(a, ALL("pip-inspect-1.0.1.json"), True, True)
        self.assertEqual(
            bad["counts"],
            {
                "recorded_direct_archive_sha256_differs": 1,
                "recorded_direct_origin_url_text_differs": 1,
                "recorded_planned_and_installed_version_text_differs": 1,
            },
        )

    def test_context_and_missing_metadata_withhold(self):
        a = ALL("pip-install-1.0.0.json")
        b = json.loads(ALL("pip-inspect-1.0.0.json"))
        b["environment"]["python_version"] = "3.9"
        r = pip_receipts.analyze(a, body(b), True, True)
        self.assertEqual(
            r["counts"], {"install_inspect_context_different_or_unattested": 1}
        )
        self.assertEqual(r["inconclusive_records"], 1)
        b = json.loads(ALL("pip-inspect-1.0.0.json"))
        del b["installed"][0]["direct_url"]
        r = pip_receipts.analyze(a, body(b), True, True)
        self.assertEqual(r["counts"], {"expected_direct_url_metadata_not_recorded": 1})
        self.assertEqual(r["inconclusive_records"], 1)
        b["installed"] = []
        r = pip_receipts.analyze(a, body(b), True, False)
        self.assertEqual(r["inconclusive_records"], 1)
        self.assertEqual(
            r["counts"], {"planned_distribution_not_in_supplied_inspect_receipt": 1}
        )

    def test_direct_origin_modes_revision_and_subdirectories(self):
        a = json.loads(ALL("pip-install-1.0.0.json"))
        b = json.loads(ALL("pip-inspect-1.0.0.json"))
        a["install"][0]["download_info"] = {
            "url": "file:///fixture",
            "dir_info": {"editable": True},
            "subdirectory": "one",
        }
        b["installed"][0]["direct_url"] = {
            "url": "file:///fixture",
            "dir_info": {},
            "subdirectory": "two",
        }
        r = pip_receipts.analyze(body(a), body(b), True, True)
        self.assertEqual(
            r["counts"],
            {
                "recorded_direct_directory_editable_mode_differs": 1,
                "recorded_direct_origin_subdirectory_differs": 1,
            },
        )
        a["install"][0]["download_info"] = {
            "url": "https://example.invalid/a",
            "vcs_info": {"vcs": "git", "commit_id": "a" * 40},
        }
        b["installed"][0]["direct_url"] = {
            "url": "https://example.invalid/a",
            "vcs_info": {"vcs": "git", "commit_id": "b" * 40},
        }
        self.assertEqual(
            pip_receipts.analyze(body(a), body(b), True, True)["counts"],
            {"recorded_direct_vcs_revision_differs": 1},
        )

    def test_non_direct_not_proven_and_duplicate_normalized_names(self):
        a = json.loads(ALL("pip-install-1.0.0.json"))
        b = ALL("pip-inspect-1.0.0.json")
        a["install"][0]["is_direct"] = False
        a["install"][0]["download_info"]["url"] = "https://example.invalid/file"
        self.assertEqual(
            pip_receipts.analyze(body(a), b, True, True)["counts"],
            {"non_direct_planned_archive_not_proven_by_inspect_metadata": 1},
        )
        duplicate = json.loads(body(a["install"][0]))
        duplicate["metadata"]["name"] = "coverwhy-native-fixture"
        a["install"].append(duplicate)
        with self.assertRaises(EvidenceError):
            pip_receipts.parse(body(a), True)

    def test_wrong_version_and_conflicting_hash_fields_fail_closed(self):
        a = json.loads(ALL("pip-install-1.0.0.json"))
        a["version"] = "2"
        with self.assertRaises(EvidenceError):
            pip_receipts.parse(body(a), True)
        a["version"] = "1"
        a["install"][0]["download_info"]["archive_info"]["hash"] = "sha256=" + "a" * 64
        with self.assertRaises(EvidenceError):
            pip_receipts.parse(body(a), True)


class Node(unittest.TestCase):
    def test_matches_actual_node_resolution_oracle(self):
        used = [
            "import,node,node-addons,module-sync",
            "require,node,node-addons,module-sync",
            "development,import,node,node-addons,module-sync",
        ]
        a = json_input.load(ALL("node-before.json"))
        b = json_input.load(ALL("node-after.json"))
        for value, oracle in (
            (a, ALL("node-native-before.txt").decode().splitlines()),
            (b, ALL("node-native-after.txt").decode().splitlines()),
        ):
            for active, line in zip(used, (oracle[0], oracle[2], oracle[3])):
                status, target = node_exports.selected(
                    value, ".", set(active.split(","))
                )
                self.assertEqual(status, "mapped_to_literal_target")
                self.assertEqual(target, "./" + line)
            status, target = node_exports.selected(
                value, "./feature", {"import", "node", "node-addons", "module-sync"}
            )
            self.assertEqual(
                target,
                "./" + oracle[1]
                if oracle[1] != "ERR_PACKAGE_PATH_NOT_EXPORTED"
                else None,
            )
        r = node_exports.analyze(
            ALL("node-before.json"),
            ALL("node-after.json"),
            [".", "./feature"],
            used,
            True,
        )
        self.assertEqual(
            r["counts"],
            {
                "literal_export_target_changed_under_same_conditions": 3,
                "prior_literal_export_mapping_not_observed_for_selected_conditions": 3,
                "candidate_literal_export_targets_diverge_across_condition_groups": 1,
            },
        )

    def test_nested_no_match_can_fall_back_but_null_blocks(self):
        package = {
            "name": "a",
            "exports": {"node": {"import": "./a.js"}, "default": "./b.js"},
        }
        self.assertEqual(
            node_exports.selected(package, ".", {"node", "require"}),
            ("mapped_to_literal_target", "./b.js"),
        )
        package["exports"]["node"] = {"require": None}
        self.assertEqual(
            node_exports.selected(package, ".", {"node", "require"}),
            ("explicitly_null", None),
        )

    def test_unsupported_shapes_not_absence_or_success(self):
        for unsupported in (
            None,
            {"./*": "./lib/*.js"},
            ["./a.js", "./b.js"],
            {"./feature": ["./a.js"]},
            {"./feature": "./%2e%2e/a.js"},
            {"./feature": "./node_modules/a.js"},
            {"./feature": "../a.js"},
            {"./feature": {"1": "./a.js", "default": "./b.js"}},
            {"./feature": "./a.js", "node": "./b.js"},
        ):
            candidate = {"name": "a", "exports": unsupported}
            r = node_exports.analyze(
                body({"name": "a", "exports": {"./feature": "./a.js"}}),
                body(candidate),
                ["./feature"],
                ["node,import"],
                True,
            )
            self.assertNotIn(
                "prior_literal_export_mapping_not_observed_for_selected_conditions",
                r["counts"],
            )
            self.assertGreater(r["inconclusive_records"], 0)
        old = {"name": "a", "exports": "./a.js"}
        new = {"name": "b", "exports": "./b.js"}
        self.assertIn(
            "package_export_comparison_scope_unattested_or_different_name",
            node_exports.analyze(body(old), body(new), ["."], ["node"], True)["counts"],
        )


def mapping(name: str) -> tuple[str, Path]:
    path = FIX / name
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest(), path


class Oci(unittest.TestCase):
    def setUp(self):
        self.maps = [
            mapping(name)
            for name in (
                "oci-manifest.json",
                "oci-config.json",
                "oci-base.tar",
                "oci-top.tar",
            )
        ]

    def test_explicit_complete_descriptor_chain_and_scope(self):
        r = oci_graph.analyze(ALL("oci-index.json"), self.maps, ["linux/amd64"])
        self.assertEqual(r["counts"], {})
        self.assertFalse(r["platform_runtime_compatibility_verified"])
        r = oci_graph.analyze(ALL("oci-index.json"), self.maps[:-1], ["linux/arm64"])
        self.assertEqual(
            r["counts"],
            {
                "required_platform_declaration_not_observed_in_selected_index": 1,
                "referenced_descriptor_blob_not_explicitly_selected": 1,
            },
        )
        self.assertEqual(r["inconclusive_records"], 1)

    def test_forged_manifest_bytes_never_parsed(self):
        maps = self.maps.copy()
        maps[0] = (maps[0][0], FIX / "oci-config.json")
        r = oci_graph.analyze(ALL("oci-index.json"), maps, [])
        self.assertEqual(
            r["counts"]["selected_blob_bytes_do_not_match_descriptor_digest_or_size"], 1
        )
        self.assertEqual(r["actually_read_blob_bytes"], len(ALL("oci-config.json")))

    def test_index_platform_conflict_and_nested_index_uncertainty(self):
        index = json.loads(ALL("oci-index.json"))
        index["manifests"][0]["platform"]["architecture"] = "arm64"
        r = oci_graph.analyze(body(index), self.maps, ["linux/arm64"])
        self.assertEqual(
            r["counts"], {"index_platform_annotation_conflicts_with_selected_config": 1}
        )
        index["manifests"][0]["mediaType"] = oci_graph.INDEX
        with patch.object(
            oci_graph,
            "read_selected_bytes",
            side_effect=AssertionError("nested/unselected read"),
        ):
            r = oci_graph.analyze(body(index), self.maps, ["linux/riscv64"])
        self.assertIn("non_direct_image_manifest_descriptor_not_traversed", r["counts"])
        self.assertTrue(all(x["uncertain"] for x in r["findings"]))

    def test_actual_bytes_bound_to_wrong_ordered_diff_ids(self):
        with tempfile.TemporaryDirectory(prefix="cw-native-oci-") as tmp:
            root = Path(tmp).resolve()

            def store(name, content, media):
                path = root / name
                path.write_bytes(body(content))
                key = "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()
                return (key, path), {
                    "mediaType": media,
                    "digest": key,
                    "size": path.stat().st_size,
                }

            config = json.loads(ALL("oci-config.json"))
            config["rootfs"]["diff_ids"].reverse()
            cfg, cd = store("config.json", config, oci_graph.CONFIG)
            manifest = json.loads(ALL("oci-manifest.json"))
            manifest["config"] = cd
            man, md = store("manifest.json", manifest, oci_graph.MANIFEST)
            md["platform"] = {"os": "linux", "architecture": "amd64"}
            index = {"schemaVersion": 2, "manifests": [md]}
            r = oci_graph.analyze(body(index), [man, cfg, *self.maps[2:]], [])
            self.assertEqual(
                r["counts"],
                {
                    "uncompressed_layer_descriptor_disagrees_with_ordered_config_diff_id": 2
                },
            )
            config["rootfs"]["diff_ids"] = []
            cfg, cd = store("config.json", config, oci_graph.CONFIG)
            manifest["config"] = cd
            man, md = store("manifest.json", manifest, oci_graph.MANIFEST)
            md["platform"] = {"os": "linux", "architecture": "amd64"}
            index["manifests"] = [md]
            r = oci_graph.analyze(body(index), [man, cfg, *self.maps[2:]], [])
            self.assertEqual(
                r["counts"],
                {"config_rootfs_diff_id_count_differs_from_manifest_layer_count": 1},
            )

    def test_cached_digest_only_computed_once_for_reused_blob(self):
        d = oci_graph.descriptor(json.loads(ALL("oci-manifest.json"))["layers"][0])
        selected = oci_graph.Selected([self.maps[2]], oci_graph.Report("test"))
        with patch.object(oci_graph.hashlib, "sha256", wraps=hashlib.sha256) as digest:
            self.assertIsNotNone(selected.get(d, 1))
            self.assertIsNotNone(selected.get(d, 2))
            self.assertEqual(digest.call_count, 1)


def tar_bytes(rows):
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for name, value, kind in rows:
            info = tarfile.TarInfo(name)
            info.type = kind
            if value is not None:
                info.size = len(value)
                tar.addfile(info, io.BytesIO(value))
            else:
                tar.addfile(info)
    return data.getvalue()


class Overlay(unittest.TestCase):
    def test_regular_only_layer_stack_whiteouts_and_same_layer_readd(self):
        r = oci_overlay.analyze(
            [FIX / "oci-base.tar", FIX / "oci-top.tar"],
            [FIX / "oci-base.tar"],
            ["app/config", "app/replaced", "app/data/old.txt"],
            True,
        )
        self.assertEqual(r["candidate_visible_regular_files"], 3)
        self.assertEqual(r["before_visible_regular_files"], 4)
        self.assertEqual(
            r["counts"]["required_file_masked_by_recorded_selected_whiteout"], 2
        )
        self.assertEqual(r["counts"]["whiteout_masks_observed_lower_layer_paths"], 3)
        self.assertFalse(r["tar_extracted_or_container_executed"])

    def test_bad_tar_paths_links_duplicates_extension_and_appended_stream(self):
        file = tarfile.REGTYPE
        for raw in (
            tar_bytes([("../a", b"x", file)]),
            tar_bytes([("/", None, tarfile.DIRTYPE)]),
            tar_bytes([("link", None, tarfile.SYMTYPE)]),
            tar_bytes([("x", b"", file), ("./x", b"", file)]),
            tar_bytes([("foo/.wh.", b"", file)]),
            tar_bytes([("foo/.wh.a", b"x", file)]),
            ALL("oci-base.tar") + ALL("oci-top.tar"),
            ALL("oci-base.tar")[:100],
        ):
            with self.assertRaises(EvidenceError):
                oci_overlay.parse(raw)

    def test_overlapping_whiteouts_evaluate_same_lower_snapshot(self):
        with tempfile.TemporaryDirectory(prefix="cw-native-overlay-") as tmp:
            top = Path(tmp).resolve() / "overlap.tar"
            top.write_bytes(
                tar_bytes(
                    [
                        ("app/.wh.data", b"", tarfile.REGTYPE),
                        ("app/data/.wh..wh..opq", b"", tarfile.REGTYPE),
                    ]
                )
            )
            r = oci_overlay.analyze(
                [FIX / "oci-base.tar", top], [], ["app/data/old.txt"], True
            )
            self.assertEqual(
                r["counts"]["whiteout_masks_observed_lower_layer_paths"], 2
            )
            self.assertNotIn(
                "whiteout_target_not_present_in_supplied_lower_layers", r["counts"]
            )
            top.write_bytes(tar_bytes([("app/keep/.wh.x", b"", tarfile.REGTYPE)]))
            with self.assertRaises(EvidenceError):
                oci_overlay.analyze([FIX / "oci-base.tar", top], [], [], True)


class CLI(unittest.TestCase):
    def test_real_native_and_spec_fixture_commands(self):
        commands = [
            [
                "pip-receipts",
                str(FIX / "pip-install-1.0.0.json"),
                str(FIX / "pip-inspect-1.0.1.json"),
                "--same-scope",
                "--fresh-target",
            ],
            [
                "node-exports",
                str(FIX / "node-before.json"),
                str(FIX / "node-after.json"),
                "--subpath",
                ".",
                "--conditions",
                "node,import",
                "--same-scope",
            ],
            ["oci-graph", str(FIX / "oci-index.json"), "--platform", "linux/amd64"],
            [
                "oci-overlay",
                "--layer",
                str(FIX / "oci-base.tar"),
                "--layer",
                str(FIX / "oci-top.tar"),
                "--require-file",
                CANARY,
            ],
        ]
        for name in (
            "oci-manifest.json",
            "oci-config.json",
            "oci-base.tar",
            "oci-top.tar",
        ):
            key, path = mapping(name)
            commands[2].extend(["--blob", key + "=" + str(path)])
        for argv in commands:
            p = invoke(*argv, "--json")
            self.assertEqual(p.returncode, 0, p.stderr)
            data = json.loads(p.stdout)
            self.assertTrue(data["advisory_only"])
            self.assertFalse(data["scope_proven"])
            for value in (
                CANARY,
                "cw-native-fixture",
                "coverwhy_native_fixture",
                "debug.mjs",
                "app/",
                "sha256:",
                "file:///tmp/",
            ):
                self.assertNotIn(value, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
