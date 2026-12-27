"""Actual saved native producer metadata and bounded independent controls."""

from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from coverwhy_native_interop import (
    openapi_auth,
    image_metadata,
    pdf_forms,
    parquet_metadata,
)
from coverwhy_native_interop.common import EvidenceError

ROOT = Path(__file__).absolute().parent
FIX = ROOT / "examples/native-interop-next"
CANARY = "IndependentPrivateFixture8142"


def raw(name: str) -> bytes:
    return (FIX / name).read_bytes()


def enc(item: object) -> bytes:
    return json.dumps(item).encode()


def load(name: str):
    return json.loads(raw(name))


def invoke(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-B", "-m", "coverwhy_native_interop", *args, "--json"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        timeout=20,
        check=False,
    )


class Authorization(unittest.TestCase):
    def test_native_scope_narrowing_and_reversal(self):
        a, b = raw("api-policy-before.json"), raw("api-policy-after.json")
        self.assertEqual(
            openapi_auth.analyze(a, b, True)["counts"],
            {"declared_auth_alternatives_narrowed_in_literal_presence_model": 1},
        )
        self.assertEqual(
            openapi_auth.analyze(b, a, True)["counts"],
            {"declared_auth_alternatives_widened_in_literal_presence_model": 1},
        )
        self.assertEqual(openapi_auth.analyze(a, a, True)["counts"], {})
        self.assertEqual(
            openapi_auth.analyze(a, b, False)["counts"],
            {"declared_auth_comparison_scope_unattested": 1},
        )

    def test_literal_or_vs_and_and_absorption(self):
        a = load("api-policy-before.json")
        a["components"]["securitySchemes"]["FixtureKey"] = {
            "type": "apiKey",
            "in": "header",
            "name": "X-Synthetic",
        }
        x = a["paths"]["/fixture"]["get"]
        x["security"] = [{"FixtureKey": []}, {"FixtureOAuth": ["read"]}]
        b = copy.deepcopy(a)
        b["paths"]["/fixture"]["get"]["security"] = [
            {"FixtureKey": [], "FixtureOAuth": ["read"]}
        ]
        self.assertEqual(
            openapi_auth.analyze(enc(a), enc(b), True)["counts"],
            {"declared_auth_alternatives_narrowed_in_literal_presence_model": 1},
        )
        b["paths"]["/fixture"]["get"]["security"] = [
            {"FixtureKey": []},
            {"FixtureOAuth": ["read"]},
            {"FixtureKey": [], "FixtureOAuth": ["read"]},
        ]
        self.assertEqual(openapi_auth.analyze(enc(a), enc(b), True)["counts"], {})
        b["paths"]["/fixture"]["get"]["security"] = [{"FixtureOAuth": ["write"]}]
        self.assertEqual(
            openapi_auth.analyze(enc(a), enc(b), True)["counts"],
            {"declared_auth_alternatives_changed_incomparable": 1},
        )

    def test_public_override_inherited_root_and_reference_uncertainty(self):
        a = load("api-policy-before.json")
        a["security"] = a["paths"]["/fixture"]["get"].pop("security")
        b = copy.deepcopy(a)
        b["paths"]["/fixture"]["get"]["security"] = []
        self.assertEqual(
            openapi_auth.analyze(enc(a), enc(b), True)["counts"],
            {"declared_auth_alternatives_widened_in_literal_presence_model": 1},
        )
        b["paths"]["/fixture"]["get"]["security"] = [{}]
        self.assertEqual(
            openapi_auth.analyze(enc(a), enc(b), True)["counts"],
            {"declared_auth_alternatives_widened_in_literal_presence_model": 1},
        )
        b["paths"]["/fixture"] = {"$ref": "https://example.invalid/" + CANARY}
        r = openapi_auth.analyze(enc(a), enc(b), True)
        self.assertEqual(r["compared_operations"], 0)
        self.assertTrue(all(x["uncertain"] for x in r["findings"]))
        self.assertNotIn(CANARY, json.dumps(r))

    def test_scheme_change_scope_unknown_and_non_oauth_roles(self):
        a = load("api-policy-before.json")
        b = copy.deepcopy(a)
        b["components"]["securitySchemes"]["FixtureOAuth"]["flows"]["password"][
            "tokenUrl"
        ] = "/different-fixture"
        r = openapi_auth.analyze(enc(a), enc(b), True)
        self.assertEqual(
            r["counts"],
            {"shared_security_scheme_definition_changed_comparability_unknown": 1},
        )
        b = copy.deepcopy(a)
        b["paths"]["/fixture"]["get"]["security"] = [{"FixtureOAuth": ["undeclared"]}]
        self.assertEqual(
            openapi_auth.analyze(enc(a), enc(b), True)["compared_operations"], 0
        )
        b["components"]["securitySchemes"]["FixtureOAuth"] = {
            "type": "http",
            "scheme": "bearer",
        }
        self.assertEqual(
            openapi_auth.analyze(enc(a), enc(b), True)["compared_operations"], 0
        )

    def test_malformed_alternatives_and_duplicate_scope_rejected(self):
        a = load("api-policy-before.json")
        for v in (
            {"FixtureOAuth": []},
            [{"FixtureOAuth": ["read", "read"]}],
            [{"FixtureOAuth": True}],
        ):
            b = copy.deepcopy(a)
            b["paths"]["/fixture"]["get"]["security"] = v
            with self.subTest(value=v), self.assertRaises(EvidenceError):
                openapi_auth.parse(enc(b))


class Images(unittest.TestCase):
    def test_native_equal_raw_dimensions_orientation_alpha_icc(self):
        a, b = raw("image-before.json"), raw("image-after.json")
        r = image_metadata.analyze(a, b, True)
        self.assertEqual(
            r["counts"],
            {
                "orientation_adjusted_dimension_order_differs_in_declared_metadata": 1,
                "recorded_alpha_or_transparency_declaration_changed": 1,
                "recorded_exif_orientation_declaration_changed": 1,
                "recorded_icc_profile_presence_changed": 1,
                "recorded_image_format_or_color_mode_changed": 1,
            },
        )
        self.assertEqual(r["raw_dimensions"][0], r["raw_dimensions"][1])
        self.assertEqual(image_metadata.analyze(a, a, True)["counts"], {})
        self.assertEqual(
            image_metadata.analyze(a, b, False)["counts"],
            {"image_export_comparison_scope_unattested": 1},
        )

    def test_missing_orientation_or_multiframe_abstains(self):
        a = load("image-before.json")
        b = copy.deepcopy(a)
        b["exif_orientation"] = None
        b["frame_count"] = 2
        r = image_metadata.analyze(enc(a), enc(b), True)
        self.assertNotIn(
            "orientation_adjusted_dimension_order_differs_in_declared_metadata",
            r["counts"],
        )
        self.assertEqual(r["inconclusive_records"], 2)

    def test_native_no_exif_cannot_establish_adjusted_geometry(self):
        a = raw("image-no-orientation.json")
        r = image_metadata.analyze(a, a, True)
        self.assertEqual(
            r["counts"], {"orientation_adjusted_geometry_not_established": 1}
        )
        self.assertEqual(r["inconclusive_records"], 1)
        self.assertNotIn(
            "orientation_adjusted_dimension_order_differs_in_declared_metadata",
            r["counts"],
        )
        p = invoke(
            "image-metadata",
            str(FIX / "image-no-orientation.json"),
            str(FIX / "image-no-orientation.json"),
            "--same-scope",
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["counts"], r["counts"])

    def test_invalid_metadata(self):
        a = load("image-before.json")
        for key, value in (
            ("exif_orientation", 0),
            ("size", [True, 16]),
            ("alpha_channel_present", False),
            ("frame_count", 0),
        ):
            with self.subTest(key=key), self.assertRaises(EvidenceError):
                image_metadata.parse(enc({**a, key: value}))


class Forms(unittest.TestCase):
    def test_actual_equal_counts_hide_field_and_flag_changes(self):
        a, b = raw("form-before.json"), raw("form-after.json")
        r = pdf_forms.analyze(a, b, True)
        self.assertEqual(r["field_counts"], [3, 3])
        self.assertEqual(
            r["counts"],
            {
                "candidate_form_field_not_observed_in_prior_inventory": 1,
                "matched_form_field_required_declaration_changed": 2,
                "matched_form_field_type_declaration_changed": 1,
                "prior_form_field_not_observed_in_candidate_inventory": 1,
            },
        )
        self.assertEqual(pdf_forms.analyze(a, a, True)["counts"], {})

    def test_general_bits_across_type_change_and_high_bits_unknown(self):
        a, b = load("form-before.json"), load("form-after.json")
        old = next(
            field
            for field in a["fields"]
            if field["field_type"] == "/Tx"
            and any(
                f["fully_qualified_name"] == field["fully_qualified_name"]
                and f["field_type"] == "/Btn"
                for f in b["fields"]
            )
        )
        new = next(
            field
            for field in b["fields"]
            if field["fully_qualified_name"] == old["fully_qualified_name"]
        )
        old["flags"] = 16
        new["flags"] = 16 | 1 | 2 | 4
        r = pdf_forms.analyze(enc(a), enc(b), True)
        self.assertEqual(
            r["counts"]["matched_form_field_read_only_declaration_changed"], 1
        )
        self.assertEqual(
            r["counts"]["matched_form_field_required_declaration_changed"], 2
        )
        self.assertEqual(
            r["counts"]["matched_form_field_no_export_declaration_changed"], 1
        )
        self.assertEqual(
            r["counts"]["matched_form_field_other_flag_semantics_unreviewed"], 1
        )
        p = invoke(
            "pdf-forms",
            str(FIX / "form-before.json"),
            str(FIX / "form-after.json"),
            "--same-scope",
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(
            json.loads(p.stdout)["counts"][
                "matched_form_field_required_declaration_changed"
            ],
            2,
        )

    def test_partial_inventory_and_unknown_flags(self):
        a, b = load("form-before.json"), load("form-after.json")
        b["complete_flat_field_inventory"] = False
        b["fields"][0]["flags"] = None
        r = pdf_forms.analyze(enc(a), enc(b), True)
        absent = [
            v
            for v in r["findings"]
            if v["code"] == "prior_form_field_not_observed_in_candidate_inventory"
        ]
        self.assertEqual(len(absent), 1)
        self.assertTrue(absent[0]["uncertain"])
        self.assertEqual(r["counts"]["matched_form_field_flag_evidence_unavailable"], 1)
        r = pdf_forms.analyze(enc(a), enc(b), False)
        self.assertEqual(
            r["counts"],
            {
                "form_field_inventory_scope_partial_or_unestablished": 1,
                "form_field_comparison_scope_unattested": 1,
            },
        )

    def test_duplicate_and_invalid_flags_rejected(self):
        a = load("form-before.json")
        b = copy.deepcopy(a)
        b["fields"].append(b["fields"][0])
        with self.assertRaises(EvidenceError):
            pdf_forms.parse(enc(b))
        a["fields"][0]["flags"] = True
        with self.assertRaises(EvidenceError):
            pdf_forms.parse(enc(a))


class Parquet(unittest.TestCase):
    def test_actual_storage_codec_and_groups(self):
        a, b = raw("parquet-before.json"), raw("parquet-after.json")
        r = parquet_metadata.analyze(a, b, True, None, None, None)
        self.assertEqual(r["row_counts"], [12, 12])
        self.assertEqual(r["row_group_counts"], [3, 4])
        self.assertEqual(
            r["counts"],
            {
                "recorded_column_chunk_byte_totals_changed": 2,
                "recorded_column_chunk_codec_set_changed": 2,
                "recorded_row_or_row_group_count_changed": 1,
            },
        )
        self.assertEqual(
            parquet_metadata.analyze(a, a, True, None, None, None)["counts"], {}
        )

    def test_actual_integer_range_bounds_and_missing_stats(self):
        a, b = raw("parquet-before.json"), raw("parquet-after.json")
        q = parquet_metadata.analyze(a, b, True, "metric", "5", "6")[
            "range_metadata_observations"
        ]
        self.assertEqual(
            q,
            {
                "recorded_outside_range_groups": 2,
                "recorded_outside_range_rows": 6,
                "unknown_range_groups": 0,
                "unknown_range_rows": 0,
                "overlapping_bound_groups": 2,
            },
        )
        r = parquet_metadata.analyze(
            a, raw("parquet-no-stats.json"), True, "metric", "5", "6"
        )
        self.assertEqual(r["range_metadata_observations"]["unknown_range_groups"], 4)
        self.assertEqual(r["range_metadata_observations"]["unknown_range_rows"], 12)
        self.assertEqual(
            r["range_metadata_observations"]["recorded_outside_range_groups"], 0
        )
        r = parquet_metadata.analyze(a, b, False, "label", "5", "6")
        self.assertIsNone(r["range_metadata_observations"])
        self.assertIn(
            "selected_range_column_absent_or_not_supported_integer", r["counts"]
        )

    def test_all_null_recorded_group_and_inclusive_bounds(self):
        a = load("parquet-after.json")
        b = copy.deepcopy(a)
        s = b["row_groups"][0]["chunks"][0]["statistics"]
        s.update(
            {
                "null_count": 3,
                "minimum_signed_integer": None,
                "maximum_signed_integer": None,
            }
        )
        r = parquet_metadata.analyze(enc(a), enc(b), True, "metric", "0", "11")
        self.assertEqual(
            r["range_metadata_observations"]["recorded_outside_range_groups"], 1
        )
        self.assertEqual(
            r["range_metadata_observations"]["overlapping_bound_groups"], 3
        )
        r = parquet_metadata.analyze(enc(a), enc(a), True, "metric", "2", "3")
        self.assertEqual(
            r["range_metadata_observations"]["overlapping_bound_groups"], 2
        )

    def test_inconsistent_metadata_and_invalid_queries(self):
        a = load("parquet-after.json")
        for mutation in (
            lambda b: b.update({"num_rows": 13}),
            lambda b: b["row_groups"][0]["chunks"].append(
                b["row_groups"][0]["chunks"][0]
            ),
            lambda b: b["row_groups"][0]["chunks"][0]["statistics"].update(
                {"null_count": 4}
            ),
            lambda b: b["row_groups"][0]["chunks"][0]["statistics"].update(
                {"minimum_signed_integer": 5, "maximum_signed_integer": 1}
            ),
        ):
            b = copy.deepcopy(a)
            mutation(b)
            with self.assertRaises(EvidenceError):
                parquet_metadata.parse(enc(b))
        for args in (
            ("metric", "1", None),
            ("metric", "6", "5"),
            ("metric", "1.5", "3"),
        ):
            with self.assertRaises(EvidenceError):
                parquet_metadata.analyze(enc(a), enc(a), True, *args)


class Cli(unittest.TestCase):
    def test_actual_cli_positive_and_adverse_all_four(self):
        before = {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in FIX.iterdir()
            if p.is_file()
        }
        cases = (
            ("openapi-auth", "api-policy"),
            ("image-metadata", "image"),
            ("pdf-forms", "form"),
            ("parquet-metadata", "parquet"),
        )
        for route, base in cases:
            a, b = str(FIX / (base + "-before.json")), str(FIX / (base + "-after.json"))
            for candidate, positive in ((a, True), (b, False)):
                p = invoke(route, a, candidate, "--same-scope")
                self.assertEqual(p.returncode, 0, p.stderr)
                r = json.loads(p.stdout)
                self.assertEqual(not bool(r["counts"]), positive)
                self.assertTrue(r["advisory_only"])
                self.assertFalse(r["scope_proven"])
                for secret in (
                    str(ROOT),
                    "FixtureOAuth",
                    "FixtureText",
                    "/synthetic-token",
                    "Synthetic contract",
                ):
                    self.assertNotIn(secret, p.stdout + p.stderr)
        p = invoke(
            "parquet-metadata",
            str(FIX / "parquet-before.json"),
            str(FIX / "parquet-no-stats.json"),
            "--same-scope",
            "--range-column",
            "metric",
            "--lower",
            "5",
            "--upper",
            "6",
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(
            json.loads(p.stdout)["range_metadata_observations"]["unknown_range_groups"],
            4,
        )
        self.assertEqual(
            before,
            {
                p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                for p in FIX.iterdir()
                if p.is_file()
            },
        )

    def test_invalid_cli_and_unsafe_link_selection_private(self):
        with tempfile.TemporaryDirectory(prefix="cw-native-next-") as directory:
            root = Path(directory).resolve()
            bad = root / "report.json"
            bad.write_text(CANARY, encoding="utf-8")
            for route, base in (
                ("openapi-auth", "api-policy"),
                ("image-metadata", "image"),
                ("pdf-forms", "form"),
                ("parquet-metadata", "parquet"),
            ):
                p = invoke(route, str(bad), str(FIX / (base + "-after.json")))
                self.assertEqual(p.returncode, 2)
                self.assertNotIn(CANARY, p.stdout + p.stderr)
                self.assertNotIn(str(root), p.stdout + p.stderr)
            private = root / "auth.json"
            private.write_bytes(raw("api-policy-before.json"))
            self.assertEqual(
                invoke(
                    "openapi-auth", str(private), str(FIX / "api-policy-after.json")
                ).returncode,
                2,
            )
            try:
                alias = root / "alias"
                alias.symlink_to(FIX, target_is_directory=True)
                hard = root / "second.json"
                os.link(bad, hard)
            except OSError:
                self.skipTest("local link creation unavailable")
            self.assertEqual(
                invoke(
                    "image-metadata",
                    str(alias / "image-before.json"),
                    str(FIX / "image-after.json"),
                ).returncode,
                2,
            )
            self.assertEqual(
                invoke("pdf-forms", str(hard), str(FIX / "form-after.json")).returncode,
                2,
            )


if __name__ == "__main__":
    unittest.main()
