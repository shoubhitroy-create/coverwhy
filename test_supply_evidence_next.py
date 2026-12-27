"""Native-format fixtures plus adversarial evidence controls."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from coverwhy_supply_evidence_next import (
    checksums,
    depfiles,
    elf_dynamic,
    gitlinks,
    lfs,
)
from coverwhy_supply_evidence_next.common import EvidenceError

ROOT = Path(__file__).absolute().parent
FIX = ROOT / "examples/supply-evidence-next"
CANARY = "PrivateFixture61733"


def ALL(name: str) -> bytes:
    return (FIX / name).read_bytes()


def invoke(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-B", "-m", "coverwhy_supply_evidence_next", *arguments],
        cwd=ROOT,
        text=True,
        capture_output=True,
        timeout=20,
        check=False,
    )


class Checksums(unittest.TestCase):
    def test_actual_producer_good_changed_and_missing_selection(self):
        raw = ALL("SHA256SUMS")
        good = checksums.analyze(
            raw,
            [
                ("demo-artifact.bin", FIX / "demo-artifact.bin"),
                ("demo-second.bin", FIX / "demo-second.bin"),
            ],
        )
        self.assertEqual(good["exact_digest_matches"], 2)
        self.assertEqual(good["counts"], {})
        bad = checksums.analyze(raw, [("demo-artifact.bin", FIX / "demo-damaged.bin")])
        self.assertEqual(
            bad["counts"],
            {
                "actual_selected_bytes_disagree_with_manifest": 1,
                "manifest_artifact_not_explicitly_selected": 1,
            },
        )
        self.assertEqual(bad["findings"][1]["uncertain"], True)

    def test_unknown_selection_is_not_read(self):
        raw = ALL("SHA256SUMS")
        with patch.object(
            checksums,
            "read_selected_bytes",
            side_effect=AssertionError("unexpected read"),
        ):
            r = checksums.analyze(raw, [(CANARY, Path("/nonexistent/" + CANARY))])
        self.assertEqual(r["counts"]["selected_artifact_not_in_supplied_manifest"], 1)
        self.assertNotIn(CANARY, json.dumps(r))

    def test_manifest_rejects_unsafe_ambiguous_unsupported_records(self):
        digest = "a" * 64
        for raw in (
            b"",
            ALL("SHA256SUMS")[:-1],
            (digest + "  ../a\n").encode(),
            (digest + "  /a\n").encode(),
            (digest + "  a\n" + digest + "  a\n").encode(),
            ("\\" + digest + "  escaped\\nname\n").encode(),
            (digest + " *a\vother\n").encode(),
        ):
            with self.subTest(raw=raw), self.assertRaises(EvidenceError):
                checksums.manifest(raw)

    def test_aggregate_and_selection_duplicate_bounds(self):
        raw = ALL("SHA256SUMS")
        with self.assertRaises(EvidenceError):
            checksums.analyze(
                raw, [("demo-artifact.bin", FIX / "demo-artifact.bin")] * 2
            )
        with (
            patch.object(checksums, "MAX_TOTAL_BYTES", 10),
            self.assertRaises(ValueError),
        ):
            checksums.analyze(raw, [("demo-artifact.bin", FIX / "demo-artifact.bin")])


class Lfs(unittest.TestCase):
    def test_real_pointer_matches_materialization(self):
        raw = ALL("example.lfs")
        r = lfs.analyze(raw, FIX / "demo-artifact.bin")
        self.assertTrue(r["digest_and_size_match"])
        self.assertEqual(r["counts"], {})

    def test_unmaterialized_pointer_is_not_object_failure(self):
        raw = ALL("example.lfs")
        r = lfs.analyze(raw, FIX / "example.lfs")
        self.assertIsNone(r["digest_and_size_match"])
        self.assertEqual(r["inconclusive_records"], 1)
        self.assertIn("selected_bytes_are_lfs_pointer_not_materialization", r["counts"])
        self.assertIsNone(lfs.analyze(raw, None)["digest_and_size_match"])

    def test_materialized_change_and_same_size_corruption(self):
        raw = ALL("example.lfs")
        r = lfs.analyze(raw, FIX / "demo-damaged.bin")
        self.assertFalse(r["digest_and_size_match"])
        self.assertEqual(
            r["counts"],
            {
                "materialized_digest_disagrees_with_pointer": 1,
                "materialized_size_disagrees_with_pointer": 1,
            },
        )
        with tempfile.TemporaryDirectory(prefix="cw-native-lfs-") as tmp:
            p = Path(tmp).resolve() / "object.bin"
            p.write_bytes(b"x" * len(ALL("demo-artifact.bin")))
            r = lfs.analyze(raw, p)
            self.assertFalse(r["digest_and_size_match"])
            self.assertEqual(
                r["counts"], {"materialized_digest_disagrees_with_pointer": 1}
            )
            p.write_bytes(b"version https://git-lfs.github.com/spec/v2\n")
            r = lfs.analyze(raw, p)
            self.assertIsNone(r["digest_and_size_match"])
            p.write_bytes(raw.replace(b"git-lfs.github.com", b"hawser.github.com"))
            r = lfs.analyze(raw, p)
            self.assertIsNone(r["digest_and_size_match"])
            self.assertEqual(
                r["counts"], {"selected_bytes_resemble_unsupported_lfs_pointer": 1}
            )

    def test_unsupported_pointer_and_noncanonical_size(self):
        raw = ALL("example.lfs")
        for value in (
            raw[:-1],
            raw.replace(b"size 24", b"size 024"),
            raw.replace(b"size 24", b"size 9007199254740992"),
            raw.replace(b"size 24", b"ext-something foo\nsize 24"),
            b"",
        ):
            with self.subTest(value=value), self.assertRaises(EvidenceError):
                lfs.pointer(value)


class Depfiles(unittest.TestCase):
    def test_real_native_gcc_records(self):
        before, after = ALL("dep-before.d"), ALL("dep-after.d")
        self.assertEqual(
            depfiles.parse(before),
            {"build/example.o": {"src/example.c", "include/first header.h"}},
        )
        r = depfiles.analyze(after, before, ["include/second.h"], True)
        self.assertEqual(
            r["counts"],
            {
                "target_records_dependency_on_selected_changed_input": 1,
                "recorded_target_gained_dependency_edges": 1,
                "recorded_target_lost_dependency_edges": 1,
            },
        )
        self.assertEqual(depfiles.analyze(after, after, [], True)["counts"], {})

    def test_unknown_scope_and_change_missing_are_not_negative_proof(self):
        before, after = ALL("dep-before.d"), ALL("dep-after.d")
        r = depfiles.analyze(after, before, ["include/first header.h"], False)
        self.assertEqual(r["inconclusive_records"], 2)
        self.assertNotIn("recorded_target_lost_dependency_edges", r["counts"])
        self.assertIn(
            "selected_changed_input_not_in_saved_dependency_edges", r["counts"]
        )

    def test_supported_escape_and_continuation_forms(self):
        data = b"a.o: src.c space\\ name.h dollar$$x.h \\\n hash\\#name.h\n"
        self.assertEqual(
            depfiles.parse(data),
            {"a.o": {"src.c", "space name.h", "dollar$x.h", "hash#name.h"}},
        )

    def test_malformed_and_unsupported_rules(self):
        for data in (
            b"a.o: src.c",
            b"a.o: src.c \\\n",
            b"a.o: $(SRC)\n",
            b"a.o: src.c | order\n",
            b"a.o: src.c\na.o: other.c\n",
            b"orphan:\na.o: src.c\n",
            b"C:/a.o: src.c\n",
            b"a.o: src.c; run_command\n",
            b"a.o: a*.c\n",
            b"a.o: duplicate duplicate\n",
            b"a.o: src.c # instruction\n",
            b"URL=https://example.invalid/private\n",
            b"target=value.o: src.c\n",
        ):
            with self.subTest(data=data), self.assertRaises(EvidenceError):
                depfiles.parse(data)

    def test_multi_target_edge_budget_before_materialization(self):
        data = (
            " ".join(f"target{i}" for i in range(250))
            + ": "
            + " ".join(f"in{i}" for i in range(250))
            + "\n"
        ).encode()
        with self.assertRaises(EvidenceError):
            depfiles.parse(data)


class Gitlinks(unittest.TestCase):
    def test_real_saved_git_records(self):
        before = ALL("git-before.stage"), ALL("git-before.config")
        after = ALL("git-after.stage"), ALL("git-after.config")
        r = gitlinks.analyze(*after, *before, True)
        self.assertEqual(
            r["counts"],
            {
                "exact_gitlink_revision_changed": 1,
                "candidate_gitlink_path_not_observed_in_prior_index": 1,
                "gitlink_without_recorded_submodule_mapping": 1,
                "recorded_submodule_source_url_text_changed": 1,
                "submodule_mapping_without_recorded_stage_zero_gitlink": 1,
            },
        )
        self.assertEqual(gitlinks.analyze(*before, *before, True)["counts"], {})

    def test_conflict_and_unattested_scope_are_uncertain(self):
        stage = (
            f"160000 {'a' * 40} 1\texample/module\0"
            + f"160000 {'b' * 40} 2\texample/module\0"
        ).encode()
        r = gitlinks.analyze(stage, ALL("git-before.config"), None, None, True)
        self.assertEqual(
            r["counts"], {"submodule_mapping_has_unresolved_git_index_stages": 1}
        )
        self.assertEqual(r["inconclusive_records"], 1)
        r = gitlinks.analyze(
            ALL("git-after.stage"),
            ALL("git-after.config"),
            ALL("git-before.stage"),
            ALL("git-before.config"),
            False,
        )
        self.assertNotIn("exact_gitlink_revision_changed", r["counts"])
        self.assertNotIn("recorded_submodule_source_url_text_changed", r["counts"])
        self.assertTrue(all(x["uncertain"] for x in r["findings"]))

    def test_ambiguous_index_config_and_previous_pair(self):
        stage = ALL("git-before.stage")
        config = ALL("git-before.config")
        for data in (
            stage[:-1],
            stage + stage,
            stage.replace(b" 0\t", b" 1\t") + stage,
            stage.replace(b"160000", b"040000"),
        ):
            with self.assertRaises(EvidenceError):
                gitlinks.index(data)
        for data in (
            config[:-1],
            config + config,
            config + b"submodule.duplicate.path\nexample/module\0",
            b"submodule.orphan.url\nhttps://example.invalid/new\0",
        ):
            with self.assertRaises(EvidenceError):
                gitlinks.config(data)
        with self.assertRaises(EvidenceError):
            gitlinks.analyze(stage, config, stage, None, True)


class Elf(unittest.TestCase):
    def test_actual_shared_objects_with_changed_soname_rpath_and_needed(self):
        old, new = ALL("elf-before.txt"), ALL("elf-after.txt")
        r = elf_dynamic.analyze(old, new, True)
        self.assertEqual(
            r["counts"],
            {
                "recorded_needed_library_entry_not_in_prior": 2,
                "recorded_loader_search_path_declarations_changed": 1,
                "recorded_shared_object_name_changed": 1,
            },
        )
        self.assertEqual(elf_dynamic.analyze(new, new, True)["counts"], {})
        self.assertEqual(
            elf_dynamic.analyze(new, old, True)["counts"][
                "recorded_needed_library_entry_not_in_candidate"
            ],
            2,
        )
        r = elf_dynamic.analyze(old, new, False)
        self.assertEqual(
            r["counts"], {"dynamic_metadata_comparison_scope_unattested": 1}
        )

    def test_partial_wrong_tags_and_unsupported_dupes(self):
        raw = ALL("elf-after.txt")
        for altered in (
            raw.rsplit(b"\n", 3)[0],
            raw.replace(b"contains 24", b"contains 23"),
            raw.replace(b"0x0000000000000001 (NEEDED)", b"0x0000000000000002 (NEEDED)"),
            raw.replace(b"(NEEDED)", b"(UNKNOWN)"),
            raw.replace(
                b"\n 0x000000000000000f (RPATH)", b"\n 0x000000000000000e (SONAME)"
            ).replace(b"Library rpath:", b"Library soname:"),
            b"unexpected output",
        ):
            with self.assertRaises(EvidenceError):
                elf_dynamic.parse(altered)

    def test_order_drift_and_empty_vs_absent_are_distinct(self):
        def make(rows: list[bytes]) -> bytes:
            return (
                f"Dynamic section at offset 0x0 contains {len(rows) + 1} entries:\nTag Type Name/Value\n".encode()
                + b"\n".join(rows)
                + b"\n0x0 (NULL) 0x0\n"
            )

        a = b"0x1 (NEEDED) Shared library: [a]"
        b = b"0x1 (NEEDED) Shared library: [b]"
        old = make([a, b])
        new = make([b, a, b"0x1d (RUNPATH) Library runpath: []"])
        r = elf_dynamic.analyze(old, new, True)
        self.assertEqual(
            r["counts"],
            {
                "recorded_needed_library_order_changed": 1,
                "recorded_loader_search_path_declarations_changed": 1,
            },
        )


class CLI(unittest.TestCase):
    def test_every_actual_command_and_no_private_labels(self):
        cases = [
            (
                "checksums",
                str(FIX / "SHA256SUMS"),
                "--file",
                "demo-artifact.bin=" + str(FIX / "demo-damaged.bin"),
            ),
            ("lfs", str(FIX / "example.lfs"), "--object", str(FIX / "example.lfs")),
            (
                "depfiles",
                str(FIX / "dep-after.d"),
                "--before",
                str(FIX / "dep-before.d"),
                "--same-scope",
                "--changed",
                CANARY,
            ),
            (
                "gitlinks",
                str(FIX / "git-after.stage"),
                str(FIX / "git-after.config"),
                "--before-index",
                str(FIX / "git-before.stage"),
                "--before-config",
                str(FIX / "git-before.config"),
                "--complete-scope",
            ),
            (
                "elf-dynamic",
                str(FIX / "elf-before.txt"),
                str(FIX / "elf-after.txt"),
                "--same-scope",
            ),
        ]
        for case in cases:
            p = invoke(*case, "--json")
            self.assertEqual(p.returncode, 0, p.stderr)
            data = json.loads(p.stdout)
            self.assertTrue(data["advisory_only"])
            self.assertTrue(data["no_findings_is_not_a_pass"])
            self.assertFalse(data["scope_proven"])
            self.assertNotIn(CANARY, p.stdout + p.stderr)
            self.assertNotIn(str(ROOT), p.stdout + p.stderr)
            for marker in (
                "example/module",
                "libm.so.6",
                "include/second.h",
                "demo-damaged.bin",
            ):
                self.assertNotIn(marker, p.stdout + p.stderr)

    def test_invalid_argv_and_selected_input_not_echoed(self):
        for case in (
            (CANARY,),
            ("lfs", CANARY),
            ("depfiles", str(FIX / "dep-after.d"), "--" + CANARY),
            ("checksums", str(FIX / "SHA256SUMS"), "--file", CANARY),
        ):
            p = invoke(*case)
            self.assertEqual(p.returncode, 2)
            self.assertNotIn(CANARY, p.stderr + p.stdout)

    def test_explicit_ancestor_link_rejected_and_manifest_does_not_follow_label(self):
        with tempfile.TemporaryDirectory(prefix="cw-native-cli-") as tmp:
            root = Path(tmp).resolve()
            alias = root / "alias"
            try:
                alias.symlink_to(FIX, target_is_directory=True)
            except OSError:
                self.skipTest("symlink unavailable")
            p = invoke("lfs", str(alias / "example.lfs"))
            self.assertEqual(p.returncode, 2)
            self.assertNotIn(str(root), p.stderr)
            # Logical labels never become filesystem reads.
            manifest = root / "manifest.txt"
            manifest.write_text(
                hashlib.sha256(b"x").hexdigest() + "  " + CANARY + "\n",
                encoding="utf-8",
            )
            p = invoke(
                "checksums",
                str(manifest),
                "--file",
                CANARY + "=" + str(root / "missing"),
                "--json",
            )
            self.assertEqual(p.returncode, 2)
            self.assertNotIn(CANARY, p.stderr + p.stdout)


if __name__ == "__main__":
    unittest.main()
