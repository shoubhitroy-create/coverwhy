"""Actual named-module, pkg-config and GNU ld saved native evidence controls."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from coverwhy_supply_evidence_next import jpms, link_map, pkg_config
from coverwhy_supply_evidence_next.common import EvidenceError
from test_supply_evidence_next import ALL, CANARY, FIX, invoke


def body(value):
    return json.dumps(value).encode()


class Jpms(unittest.TestCase):
    def test_actual_named_module_native_access_and_requires(self):
        a, b = ALL("jpms-before.txt"), ALL("jpms-after.txt")
        queries = ["fixture.api=java.logging", "fixture.reflect=java.xml"]
        r = jpms.analyze(a, b, queries, True)
        self.assertEqual(
            r["counts"],
            {
                "selected_consumer_export_grant_no_longer_declared": 1,
                "selected_consumer_reflection_open_grant_no_longer_declared": 1,
                "recorded_package_export_declarations_changed": 1,
                "recorded_package_open_declarations_changed": 1,
                "required_module_modifiers_changed": 2,
            },
        )
        self.assertEqual(r["queries"][0]["before_export_declaration"], "unqualified")
        self.assertEqual(
            r["queries"][0]["candidate_export_declaration"],
            "qualified_for_other_consumers",
        )
        self.assertEqual(jpms.analyze(a, a, queries, True)["counts"], {})
        self.assertEqual(
            jpms.analyze(a, b, queries, False)["counts"],
            {"named_module_comparison_scope_different_or_unattested": 1},
        )

    def test_actual_named_module_multi_target_and_open_header(self):
        a = b"fixture.module jar:file:///synthetic/mod.jar!/module-info.class\nrequires java.base mandated\nqualified exports fixture.api to java.logging java.xml\nqualified opens fixture.api to java.sql java.xml\n"
        b = a.replace(b"!/module-info.class\n", b"!/module-info.class open\n").replace(
            b"qualified opens fixture.api to java.sql java.xml\n", b""
        )
        r = jpms.analyze(a, b, ["fixture.api=java.logging"], True)
        self.assertEqual(
            r["queries"][0]["before_export_declaration"],
            "qualified_for_selected_consumer",
        )
        self.assertEqual(
            r["queries"][0]["candidate_open_declaration"], "open_module_declared"
        )
        self.assertIn(
            "selected_consumer_reflection_open_grant_newly_declared", r["counts"]
        )
        r = jpms.analyze(a, b, ["other.package=java.logging"], True)
        self.assertEqual(r["inconclusive_records"], 2)
        self.assertNotIn(
            "selected_consumer_export_grant_no_longer_declared", r["counts"]
        )

    def test_unsupported_descriptor_and_scope(self):
        a = ALL("jpms-before.txt")
        for raw in (
            b"No module descriptor found. Derived automatic module.\n",
            a + b"exports fixture.api\n",
            a + b"requires java.sql static\n",
            a + b"qualified opens fixture.api to java.sql java.sql\n",
            a.replace(
                b"!/module-info.class", b"!/META-INF/versions/11/module-info.class"
            ),
            a + b"unknown declaration\n",
        ):
            with self.assertRaises(EvidenceError):
                jpms.parse(raw)
        with self.assertRaises(EvidenceError):
            jpms.analyze(a, a, ["fixture.api=fixture.library"], True)

    def test_missing_java_base_and_duplicate_structure_reject(self):
        raw = ALL("jpms-before.txt")
        for malformed in (
            raw.replace(b"requires java.base mandated\n", b""),
            raw + b"requires fixture.library\n",
            raw + b"main-class fixture.One\nmain-class fixture.Two\n",
        ):
            with self.assertRaises(EvidenceError):
                jpms.parse(malformed)
        # Explicit, not merely implicit/mandated, java.base is supported.
        valid = raw.replace(b"requires java.base mandated", b"requires java.base")
        self.assertIn("java.base", jpms.parse(valid).requires)
        self.assertEqual(
            jpms.parse(
                b"java.base jar:file:///synthetic/base.jar!/module-info.class\n"
            ).module,
            "java.base",
        )


class PkgConfig(unittest.TestCase):
    def test_actual_native_static_only_regression(self):
        a, b = ALL("pkg-config-before.json"), ALL("pkg-config-after.json")
        r = pkg_config.analyze(a, b, True)
        self.assertEqual(
            r["counts"],
            {
                "recorded_static_link_flag_sequence_changed": 1,
                "recorded_static_link_flags_changed_while_normal_unchanged": 1,
                "prior_static_only_link_flag_occurrences_not_in_candidate": 1,
                "recorded_private_requirement_clauses_changed": 1,
            },
        )
        self.assertEqual(r["normal_flag_counts"], [2, 2])
        self.assertEqual(r["static_flag_counts"], [5, 2])
        self.assertEqual(pkg_config.analyze(a, a, True)["counts"], {})
        self.assertEqual(
            pkg_config.analyze(a, b, False)["counts"],
            {"pkg_config_comparison_scope_different_or_unattested": 1},
        )

    def test_quoted_tokens_and_repeated_requirement_clauses_are_literal(self):
        self.assertEqual(
            pkg_config.flags(r'-L"/fixture dir/lib" -lfoo -lfoo'),
            ["-L/fixture dir/lib", "-lfoo", "-lfoo"],
        )
        self.assertEqual(
            pkg_config.requirements("foo >= 1\nfoo < 2\nfoo >= 1\n")[
                ("foo", ">=", "1")
            ],
            2,
        )
        for value in ("-lfoo\n-lbar", "-lfoo\0", "'unclosed"):
            with self.assertRaises(ValueError):
                pkg_config.flags(value)
        a = json.loads(ALL("pkg-config-before.json"))
        with self.assertRaises(EvidenceError):
            pkg_config.parse(body({**a, "package": "foo=1"}))


class LinkMap(unittest.TestCase):
    def test_actual_native_archive_selection_and_discard_record(self):
        a, b = ALL("link-before.map"), ALL("link-after.map")
        old, new = link_map.parse(a), link_map.parse(b)
        self.assertEqual(len(old.archives or []), 1)
        self.assertEqual(len(new.archives or []), 2)
        self.assertIn(
            ("./libsupport.a(extra.o)", "main.o", "extra"), new.archives or []
        )
        self.assertTrue(any(item[0] == ".text.unused" for item in old.discarded or []))
        self.assertFalse(any(item[0] == ".text.unused" for item in new.discarded or []))
        r = link_map.analyze(a, b, True)
        self.assertEqual(
            r["counts"],
            {
                "candidate_archive_inclusion_record_newly_observed": 1,
                "candidate_discarded_section_record_newly_observed": 3,
                "prior_discarded_section_record_not_observed_in_candidate": 1,
            },
        )
        self.assertEqual(link_map.analyze(a, a, True)["counts"], {})
        self.assertEqual(
            link_map.analyze(a, b, False)["counts"], {"linker_map_scope_unattested": 1}
        )

    def test_partial_section_availability_and_wrapped_synthetic_rows(self):
        raw = (
            link_map.ARCHIVE
            + "\n\n./a.a(item.o)\n  main.o (symbol)\n\n"
            + link_map.DISCARDED
            + "\n\n .long_section\n   0x0 0x10 item.o\n\n"
            + "Memory Configuration\n\nLinker script and memory map\nOUTPUT(app elf64-x86-64)\n"
        ).encode()
        m = link_map.parse(raw)
        self.assertEqual(m.archives, [("./a.a(item.o)", "main.o", "symbol")])
        self.assertEqual(m.discarded, [(".long_section", "item.o", 16)])
        r = link_map.analyze(raw, raw, True)
        self.assertEqual(
            r["counts"],
            {"as_needed_inclusion_record_section_unavailable_on_one_or_both_sides": 1},
        )
        # Blank line in native section doesn't hide following malformed data.
        for invalid in (
            raw.replace(b"OUTPUT(app elf64-x86-64)\n", b""),
            raw.replace(b"main.o (symbol)", b"main.o (symbol)\n\nunknown row"),
            raw.replace(b"0x0 0x10", b"0x0 0xffffffffffffffff"),
            raw.replace(
                b"Linker script and memory map",
                b"Linker script and memory map\nLinker script and memory map",
            ),
        ):
            with self.subTest(invalid=invalid), self.assertRaises(EvidenceError):
                link_map.parse(invalid)

    def test_repeated_records_are_counted_without_identity_guessing(self):
        raw = (
            link_map.ARCHIVE
            + "\n\na.a(x.o) ref.o (x)\na.a(x.o) ref.o (x)\n\n"
            + "Memory Configuration\nLinker script and memory map\nOUTPUT(app)\n"
        ).encode()
        shorter = raw.replace(b"a.a(x.o) ref.o (x)\na.a(x.o)", b"a.a(x.o)")
        r = link_map.analyze(raw, shorter, True)
        self.assertEqual(
            r["counts"]["prior_archive_inclusion_record_not_observed_in_candidate"], 1
        )

    def test_pre_layout_section_order_and_actual_cli_rejection(self):
        raw = ALL("link-before.map").decode()
        start = raw.index(link_map.ARCHIVE)
        stop = raw.index("Merging program properties")
        block = raw[start:stop]
        rest = raw[:start] + raw[stop:]
        for marker in ("Linker script and memory map", "OUTPUT("):
            at = rest.index(marker)
            moved = rest[:at] + block + rest[at:]
            with self.assertRaises(EvidenceError):
                link_map.parse(moved.encode())
        with tempfile.TemporaryDirectory(prefix="cw-native-receipt-shape-") as tmp:
            root = Path(tmp).resolve()
            bad_map = root / "bad.map"
            bad_map.write_text(moved, encoding="utf-8")
            bad_mod = root / "bad-module.txt"
            bad_mod.write_bytes(
                ALL("jpms-before.txt").replace(b"requires java.base mandated\n", b"")
            )
            for args in (
                ["link-map", str(bad_map), str(FIX / "link-after.map"), "--same-scope"],
                ["jpms", str(bad_mod), str(FIX / "jpms-after.txt"), "--same-scope"],
            ):
                p = invoke(*args, "--json")
                self.assertEqual(p.returncode, 2, p.stderr)
                self.assertNotIn(str(root), p.stdout + p.stderr)


class CLI(unittest.TestCase):
    def test_actual_cli_three_routes_fixed_redacted_output(self):
        cases = [
            [
                "jpms",
                str(FIX / "jpms-before.txt"),
                str(FIX / "jpms-after.txt"),
                "--access",
                "fixture.api=java.logging",
                "--access",
                CANARY + "=java.xml",
                "--same-scope",
            ],
            [
                "pkg-config",
                str(FIX / "pkg-config-before.json"),
                str(FIX / "pkg-config-after.json"),
                "--same-scope",
            ],
            [
                "link-map",
                str(FIX / "link-before.map"),
                str(FIX / "link-after.map"),
                "--same-scope",
            ],
        ]
        for args in cases:
            p = invoke(*args, "--json")
            self.assertEqual(p.returncode, 0, p.stderr)
            r = json.loads(p.stdout)
            self.assertTrue(r["advisory_only"])
            self.assertFalse(r["scope_proven"])
            for val in (
                CANARY,
                "fixture.api",
                "java.logging",
                "/fixture/lib",
                "libsupport.a",
                "support.o",
                "main.o",
                "private_requires",
                "extra.o",
            ):
                # The fixed metric name private_requirement_counts is fine;
                # raw private_requires receipt key/text is not emitted.
                self.assertNotIn(val, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
