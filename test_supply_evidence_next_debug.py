"""Native Node source-map and OpenJDK JAR fixtures plus bounded counterexamples."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from coverwhy_supply_evidence_next import jar_receipts, source_maps
from coverwhy_supply_evidence_next.common import EvidenceError
from test_supply_evidence_next import ALL, CANARY, FIX, invoke


def body(value):
    return json.dumps(value, ensure_ascii=True).encode()


def m(mappings, sources=None, names=None, **extra):
    return body(
        {
            "version": 3,
            "sources": ["fixture.js"] if sources is None else sources,
            "names": [] if names is None else names,
            "mappings": mappings,
            **extra,
        }
    )


class SourceMap(unittest.TestCase):
    def test_actual_native_node_transform_and_oracle(self):
        for side in ("before", "after"):
            raw = ALL(f"source-{side}.map.json")
            oracle = json.loads(ALL(f"source-{side}-oracle.json"))
            r = source_maps.analyze(
                raw,
                None,
                FIX / f"source-{side}.js",
                [(1, FIX / f"source-{side}.ts")],
                [f"{q['query'][0]}:{q['query'][1]}" for q in oracle],
                False,
            )
            self.assertEqual(r["generated_coordinate_outside_count"], 0)
            self.assertEqual(r["original_coordinate_outside_count"], 0)
            tested = 0
            for actual, observed in zip(r["lookup"], oracle):
                entry = observed["entry"]
                if actual["status"] == "recorded_preceding_mapping":
                    self.assertEqual(
                        actual["preceding_generated_line"], entry["generatedLine"]
                    )
                    self.assertEqual(
                        actual["preceding_generated_column"], entry["generatedColumn"]
                    )
                    self.assertEqual(
                        actual["recorded_original_line"], entry["originalLine"]
                    )
                    self.assertEqual(
                        actual["recorded_original_column"], entry["originalColumn"]
                    )
                    tested += 1
            self.assertGreaterEqual(tested, 3)
            self.assertGreaterEqual(r["positions_with_ambiguous_mapping"], 1)

    def test_cross_line_predecessor_generated_only_and_ambiguity(self):
        r = source_maps.analyze(
            m("AAAA,C,CAAC;;AACA"),
            None,
            None,
            [],
            ["0:0", "0:1", "0:3", "1:0", "2:0"],
            False,
        )
        self.assertEqual(
            [row["status"] for row in r["lookup"]],
            [
                "recorded_preceding_mapping",
                "explicit_generated_only_segment",
                "recorded_preceding_mapping",
                "recorded_preceding_mapping",
                "recorded_preceding_mapping",
            ],
        )
        self.assertTrue(r["lookup"][3]["cross_line_predecessor"])
        duplicate = source_maps.analyze(m("AAAA,AAAC"), None, None, [], ["0:0"], False)
        self.assertEqual(duplicate["positions_with_ambiguous_mapping"], 1)
        self.assertEqual(
            duplicate["lookup"][0]["status"], "ambiguous_preceding_mapping"
        )
        repeated = source_maps.analyze(m("AAAA,AAAA"), None, None, [], ["0:0"], False)
        self.assertEqual(repeated["positions_with_ambiguous_mapping"], 0)

    def test_utf16_actual_bounds_and_stale_embedded_content(self):
        with tempfile.TemporaryDirectory(prefix="cw-native-sourcemap-") as tmp:
            root = Path(tmp).resolve()
            g = root / "generated.js"
            s = root / "original.js"
            g.write_bytes("💡x\n".encode())
            s.write_bytes("💡x\n".encode())
            # Column 3 is valid at EOF of a line with astral code point.
            # Column 4 is out of bounds. Source coordinate is also 4.
            raw = m("GAAK,CAAD", sourcesContent=["old\n"])
            r = source_maps.analyze(raw, None, g, [(1, s)], ["0:3", "0:4"], False)
            self.assertEqual(r["generated_coordinate_outside_count"], 1)
            # First original cumulative col5, second col4; both invalid.
            self.assertEqual(r["original_coordinate_outside_count"], 2)
            self.assertIn(
                "selected_original_text_differs_from_embedded_sources_content",
                r["counts"],
            )
            self.assertEqual(
                r["lookup"][1]["status"], "query_outside_selected_generated_text"
            )
            self.assertTrue(r["lookup"][0]["selected_embedded_text_conflict"])
            correct = source_maps.analyze(
                m("GAAG", sourcesContent=["💡x\n"]), None, g, [(1, s)], ["0:3"], False
            )
            self.assertEqual(correct["counts"], {})
            self.assertEqual(correct["lookup"][0]["recorded_original_column"], 3)

    def test_comparison_explicit_scope_and_exact_source_identity(self):
        a = m("AAAA,C", sources=["first.js"])
        b = m("AAAA,CAAC", sources=["second.js"])
        r = source_maps.analyze(b, a, None, [], [], True)
        self.assertEqual(r["paired_changed_positions"], 2)
        self.assertIn(
            "paired_generated_positions_have_changed_recorded_mapping", r["counts"]
        )
        r = source_maps.analyze(b, a, None, [], [], False)
        self.assertIsNone(r["paired_changed_positions"])
        self.assertNotIn(
            "paired_generated_positions_have_changed_recorded_mapping", r["counts"]
        )

    def test_malformed_scope_and_vlq_bounds(self):
        cases = [
            m("A,"),
            m("A,,A"),
            m("!"),
            m("g"),
            m("AA"),
            m("AAAAAA"),
            m("B"),
            m("AAAA", sources=[]),
            m("ACAA"),
            m("AAAAC", names=[]),
            m("AAAA,DAAA"),
            m("AAAA", sources=["one", "one"]),
            m("AAAA", sourcesContent=[]),
            m("AAAA", sections=[]),
            m("AAAA", rangeMappings=""),
            m("gggggggA"),
            m("A" * 36),
        ]
        for raw in cases:
            with self.subTest(raw=raw), self.assertRaises(EvidenceError):
                source_maps.parse(raw)
        with (
            patch.object(source_maps, "MAX_ENTRIES", 3),
            self.assertRaises(EvidenceError),
        ):
            source_maps.parse(m("AAAA,AAAA,AAAA,AAAA"))
        for value in ("-1:0", "1.2:0", "0:1:2", "1:", "99999999999:0", "１:0"):
            with self.assertRaises(EvidenceError):
                source_maps.query(value)


def archive(entries):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as jar:
        for name, value in entries:
            jar.writestr(name, value)
    return stream.getvalue()


def manifest(multi=True):
    return (
        b"Manifest-Version: 1.0\r\nMulti-Release: "
        + (b"true" if multi else b"false")
        + b"\r\n\r\n"
    )


def cls(major, minor=0):
    # Header-only fixture supports header semantics, not valid bytecode.
    return (
        b"\xca\xfe\xba\xbe"
        + minor.to_bytes(2, "big")
        + major.to_bytes(2, "big")
        + b"fixture"
    )


class Jar(unittest.TestCase):
    def test_native_jarfile_release_selection_oracle(self):
        for side in ("before", "after"):
            jar = jar_receipts.Jar(ALL(f"jar-{side}.jar"))
            for line in ALL(f"jar-{side}-oracle.txt").decode().splitlines():
                feature, banner, provider, major = line.split()
                records = jar.effective(int(feature))
                self.assertEqual(
                    records["banner.txt"].record.info.orig_filename, banner
                )
                entry = records["example/Provider.class"]
                self.assertEqual(entry.record.info.orig_filename, provider)
                self.assertEqual(jar.header(entry), (int(major), 0))
        report = jar_receipts.analyze(
            ALL("jar-after.jar"),
            ALL("jar-before.jar"),
            ["8", "11", "21"],
            ["banner.txt", "example/Provider.class"],
            True,
            False,
        )
        self.assertEqual(
            report["counts"],
            {
                "declared_service_provider_class_not_in_selected_effective_jar": 3,
                "effective_class_header_major_exceeds_declared_java_release": 2,
                "selected_effective_jar_member_bytes_changed": 4,
                "selected_multi_release_member_version_changed": 2,
            },
        )
        self.assertEqual(
            [r["newer_class_major_headers"] for r in report["declared_targets"]],
            [1, 1, 0],
        )

    def test_no_multi_release_flag_and_versioned_meta_inf_uncertain(self):
        data = archive(
            [
                ("META-INF/MANIFEST.MF", manifest(False)),
                ("value.txt", b"base"),
                ("META-INF/versions/11/value.txt", b"eleven"),
                ("META-INF/versions/11/META-INF/services/a.Service", b"a.Provider"),
            ]
        )
        r = jar_receipts.analyze(data, None, ["11"], ["value.txt"], False, False)
        self.assertEqual(r["queries"][0]["candidate_selected_version"], 0)
        self.assertEqual(
            r["counts"],
            {
                "versioned_entries_present_without_multi_release_true_flag": 1,
                "versioned_meta_inf_entries_outside_supported_runtime_view": 1,
            },
        )

    def test_preview_and_header_semantics(self):
        data = archive(
            [
                ("META-INF/MANIFEST.MF", manifest()),
                ("a.class", cls(65, 65535)),
                ("b.class", b"invalid header"),
                ("c.class", cls(65, 2)),
            ]
        )
        r = jar_receipts.analyze(data, None, ["20", "21"], [], False, False)
        self.assertEqual(
            r["counts"]["effective_class_header_major_exceeds_declared_java_release"], 1
        )
        self.assertEqual(
            r["counts"]["effective_preview_class_requires_different_java_release"], 1
        )
        self.assertEqual(
            r["counts"][
                "effective_preview_class_requires_preview_setting_not_attested"
            ],
            1,
        )
        self.assertEqual(
            r["counts"]["effective_class_header_invalid_or_unsupported"], 4
        )
        r = jar_receipts.analyze(data, None, ["21"], [], False, True)
        self.assertNotIn(
            "effective_preview_class_requires_preview_setting_not_attested", r["counts"]
        )

    def test_service_scope_and_manifest_continuation(self):
        a = jar_receipts.attributes(
            b"Manifest-Version: 1.0\r\nMain-Class: example.\r\n Provider\r\n\r\n"
        )
        self.assertEqual(a["main-class"], "example.Provider")
        self.assertEqual(
            jar_receipts.providers(b"a.Provider # comment\n\na.Provider\nb.Provider\n"),
            ["a.Provider", "b.Provider"],
        )
        data = archive(
            [
                ("META-INF/MANIFEST.MF", manifest()),
                ("META-INF/services/a.Service", b"b.Missing"),
                ("META-INF/versions/11/b/Missing.class", cls(55)),
            ]
        )
        r = jar_receipts.analyze(data, None, ["8", "11"], [], False, False)
        self.assertEqual(
            r["counts"],
            {"declared_service_provider_class_not_in_selected_effective_jar": 1},
        )
        self.assertEqual(r["inconclusive_records"], 1)

    def test_archive_and_manifest_fail_closed(self):
        cases = [
            b"",
            ALL("jar-before.jar")[:-10],
            archive([("../a.class", cls(52))]),
            archive([("META-INF/versions/08/a.class", cls(52))]),
            archive(
                [
                    (
                        "META-INF/MANIFEST.MF",
                        b"Manifest-Version: 1.0\nMulti-Release: true\nmulti-release: false\n\n",
                    )
                ]
            ),
            archive([("meta-inf/manifest.mf", manifest())]),
        ]
        for raw in cases:
            with self.subTest(size=len(raw)), self.assertRaises(EvidenceError):
                jar_receipts.Jar(raw)
        for raw in (b"Manifest-Version: 1.0", b" continuation\n", b"Broken: val\n"):
            with self.assertRaises(EvidenceError):
                jar_receipts.attributes(raw)
        with self.assertRaises(EvidenceError):
            jar_receipts.providers(b"unsupported/Provider")
        with self.assertRaises(EvidenceError):
            jar_receipts.analyze(
                ALL("jar-before.jar"), None, ["11", "11"], [], False, False
            )


class CLI(unittest.TestCase):
    def test_actual_cli_redacted_metadata_and_precise_lookup(self):
        cases = [
            [
                "source-map",
                str(FIX / "source-after.map.json"),
                "--generated",
                str(FIX / "source-after.js"),
                "--source",
                "1=" + str(FIX / "source-after.ts"),
                "--lookup",
                "0:0",
            ],
            [
                "jar",
                str(FIX / "jar-after.jar"),
                "--before",
                str(FIX / "jar-before.jar"),
                "--release",
                "8",
                "--release",
                "11",
                "--entry",
                "banner.txt",
                "--entry",
                CANARY,
                "--same-scope",
            ],
        ]
        for args in cases:
            p = invoke(*args, "--json")
            self.assertEqual(p.returncode, 0, p.stderr)
            r = json.loads(p.stdout)
            self.assertTrue(r["advisory_only"])
            for val in (
                CANARY,
                "fixture.ts",
                "banner.txt",
                "example/Provider.class",
                "example.Missing",
                "source-after.js",
            ):
                self.assertNotIn(val, p.stdout + p.stderr)

    def test_bad_source_slot_and_unknown_jar_release_fixed_diagnostic(self):
        for args in (
            [
                "source-map",
                str(FIX / "source-after.map.json"),
                "--source",
                CANARY + "=bad",
            ],
            ["jar", str(FIX / "jar-after.jar"), "--release", CANARY],
        ):
            p = invoke(*args)
            self.assertEqual(p.returncode, 2, p.stderr)
            self.assertNotIn(CANARY, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
