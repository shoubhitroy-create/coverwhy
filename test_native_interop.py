"""Native synthetic producer fixtures and isolated adversarial controls."""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
import warnings
import zipfile
from email.message import EmailMessage

from coverwhy_native_interop import cookie_headers, csv_literals, mime_message, openapi_ids, sqlite_pages, xlsx_evidence
from coverwhy_native_interop.common import EvidenceError
from coverwhy_package_artifacts import ArtifactInputError

ROOT = Path(__file__).absolute().parent
FIX = ROOT / "examples/native-interop"
CANARY = "PrivateSyntheticAudit5192"


def raw(name: str) -> bytes:
    return (FIX / name).read_bytes()


def enc(item: object) -> bytes:
    return json.dumps(item).encode()


def invoke(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-B", "-m", "coverwhy_native_interop", *args, "--json"], cwd=ROOT,
                          text=True, capture_output=True, timeout=20, check=False)


def alter_zip(payload: bytes, path: str, replacement: bytes | None) -> bytes:
    target = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(payload), "r") as source, zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as dest:
        for name in source.namelist():
            if name == path:
                continue
            dest.writestr(name, source.read(name))
        if replacement is not None:
            dest.writestr(path, replacement)
    return target.getvalue()


class OpenAPI(unittest.TestCase):
    def test_native_explicit_id_collision_and_rename(self):
        a, b = raw("openapi-before.json"), raw("openapi-after.json")
        self.assertEqual(openapi_ids.analyze(a, b, True)["counts"], {
            "duplicate_exact_operation_id_in_inline_paths": 1, "matched_operation_exact_operation_id_changed": 1})
        self.assertEqual(openapi_ids.analyze(a, a, True)["counts"], {})
        r = openapi_ids.analyze(a, b, False)
        self.assertNotIn("matched_operation_exact_operation_id_changed", r["counts"])
        self.assertEqual(r["inconclusive_records"], 1)

    def test_unresolved_path_and_callbacks_are_not_global_uniqueness(self):
        a = json.loads(raw("openapi-before.json"))
        a["paths"]["/fixture/a"] = {"$ref": "https://example.invalid/"+CANARY}
        a["webhooks"] = {"event": {"$ref": "https://example.invalid/"+CANARY}}
        r = openapi_ids.analyze(enc(a), enc(a), True)
        self.assertEqual(r["counts"], {"non_inline_or_non_path_operation_scope_not_reviewed": 4})
        self.assertNotIn(CANARY, json.dumps(r))

    def test_id_case_is_literal_case_sensitive(self):
        a = json.loads(raw("openapi-before.json"))
        a["paths"]["/fixture/a"]["get"]["operationId"] = "Read_b"
        self.assertEqual(openapi_ids.analyze(enc(a), enc(a), True)["counts"], {})
        del a["paths"]["/fixture/a"]["get"]["operationId"]
        r = openapi_ids.analyze(enc(a), enc(a), True)
        self.assertEqual(r["inconclusive_records"], 2)

    def test_invalid_shape_and_duplicate_keys(self):
        for invalid in (b'{"openapi":"3.1.0"}', b'{"openapi":"3.1.0","openapi":"3.0.0"}', b'[]'):
            with self.subTest(invalid=invalid), self.assertRaises(EvidenceError):
                openapi_ids.parse(invalid)


class Cookie(unittest.TestCase):
    def test_native_good_and_bad_prefix_and_samesite(self):
        self.assertEqual(cookie_headers.analyze(raw("headers-good.txt"))["counts"], {})
        self.assertEqual(cookie_headers.analyze(raw("headers-review.txt"))["counts"], {
            "host_prefixed_cookie_declares_domain": 1, "host_prefixed_cookie_lacks_explicit_root_path": 1,
            "prefixed_cookie_lacks_declared_secure_flag": 1, "same_site_none_without_declared_secure_flag": 1})

    def test_case_folded_prefix_and_explicit_unknown_attribute(self):
        r = cookie_headers.analyze(b"Set-Cookie: __seCure-fixture=synthetic; sAmEsItE=NONE; Example=1\n")
        self.assertEqual(r["counts"], {"additional_cookie_attribute_semantics_unreviewed": 1,
                                      "prefixed_cookie_lacks_declared_secure_flag": 1,
                                      "same_site_none_without_declared_secure_flag": 1})
        self.assertEqual(r["inconclusive_records"], 1)
        r = cookie_headers.analyze(b'Set-Cookie: fixture="synthetic"; SameSite=Unexpected\n')
        self.assertEqual(r["inconclusive_records"], 1)

    def test_invalid_duplicate_control_and_non_cookie_headers(self):
        for bad in (b"Cookie: fixture=synthetic\n", b"Set-Cookie: fixture=synthetic; Secure; secure\n",
                    b"Set-Cookie: fixture=synthetic; Secure=0\n", b"Set-Cookie: fixture=a,b\n",
                    b"Set-Cookie: fixture=synthetic\n Authorization: fixture\n",
                    b"Set-Cookie: fixture=a\xc2\x85Set-Cookie: second=b\n", b"Set-Cookie: fixture=a"):
            with self.subTest(bad=bad), self.assertRaises(EvidenceError):
                cookie_headers.analyze(bad)


class Csv(unittest.TestCase):
    def test_native_selected_literal_only(self):
        self.assertEqual(csv_literals.analyze(raw("literal-good.csv"), ["note"])["counts"], {})
        self.assertEqual(csv_literals.analyze(raw("literal-review.csv"), ["note"])["counts"], {"literal_export_cell_has_formula_shaped_prefix": 1})

    def test_leading_whitespace_fullwidth_and_multiline(self):
        data = 'note,amount\n"\tplain",-4\n"\n ＝1+1",8\n'.encode()
        r = csv_literals.analyze(data, ["note"])
        self.assertEqual(r["counts"], {"literal_export_cell_has_formula_shaped_prefix": 1,
                                      "literal_export_cell_has_leading_control_whitespace": 1})
        self.assertNotIn("＝1+1", json.dumps(r, ensure_ascii=False))

    def test_duplicate_missing_and_invalid_records(self):
        for data in (b"note,note\nx,y\n", b"other\nx\n", b"note,amount\nx\n", b"note\nx\0y\n"):
            with self.subTest(data=data), self.assertRaises(EvidenceError):
                csv_literals.analyze(data, ["note"])


class Mime(unittest.TestCase):
    def test_native_alternatives_and_inline_cid(self):
        self.assertEqual(mime_message.analyze(raw("message-good.eml"))["counts"], {})
        self.assertEqual(mime_message.analyze(raw("message-review.eml"))["counts"], {
            "html_display_body_without_plaintext_alternative": 1, "observed_inline_image_cid_not_in_related_parts": 1})

    def test_direct_html_alternative_cid_scope_is_not_silently_missed(self):
        msg = EmailMessage()
        msg.set_content("Synthetic plaintext display")
        msg.add_alternative('<html><img src="cid:missing@example.invalid"></html>', subtype="html")
        r = mime_message.analyze(msg.as_bytes())
        self.assertEqual(r["counts"], {"inline_reference_without_supported_related_scope": 1})
        self.assertEqual(r["inconclusive_records"], 1)
        # No related link can be proved missing here, and plaintext is present.
        self.assertNotIn("observed_inline_image_cid_not_in_related_parts", r["counts"])
        clean = EmailMessage()
        clean.set_content("Synthetic plaintext display")
        clean.add_alternative("<html><p>Synthetic display</p></html>", subtype="html")
        self.assertEqual(mime_message.analyze(clean.as_bytes())["counts"], {})
        with tempfile.TemporaryDirectory(prefix="cw-mime-cid-") as directory:
            p = Path(directory).resolve()/"sample.eml"
            p.write_bytes(msg.as_bytes())
            observed = invoke("mime-message", str(p))
            self.assertEqual(observed.returncode, 0, observed.stderr)
            self.assertEqual(json.loads(observed.stdout)["counts"], r["counts"])
            self.assertNotIn("missing@example.invalid", observed.stdout+observed.stderr)

    def test_actual_duplicate_cid_and_nonimage_part(self):
        msg = EmailMessage()
        msg.set_content('<img src="cid:target%40fixture.invalid">', subtype="html")
        msg.add_related(b"synthetic", maintype="application", subtype="octet-stream", cid="<target@fixture.invalid>")
        r = mime_message.analyze(msg.as_bytes())
        self.assertIn("observed_inline_image_cid_targets_nonimage_part", r["counts"])
        msg.add_related(b"synthetic", maintype="image", subtype="png", cid="<target@fixture.invalid>")
        r = mime_message.analyze(msg.as_bytes())
        self.assertIn("observed_inline_image_cid_ambiguous", r["counts"])

    def test_html_alternative_empty_and_unknown_encoding(self):
        msg = EmailMessage()
        msg.set_content("  ")
        msg.add_alternative("<p>fixture</p>", subtype="html")
        r = mime_message.analyze(msg.as_bytes())
        self.assertIn("html_alternative_has_no_established_nonempty_plaintext", r["counts"])
        data = msg.as_bytes().replace(b'charset="utf-8"', b'charset="unknown-charset"', 1)
        r = mime_message.analyze(data)
        self.assertGreater(r["inconclusive_records"], 0)

    def test_malformed_structural_headers(self):
        for input_bytes in (b"MIME-Version: 1.0\nContent-Type: text/html\nContent-Type: text/plain\n\nbody\n",
                            b"MIME-Version: 1.0\nContent-Type: multipart/mixed\n\nbody\n"):
            with self.subTest(input_bytes=input_bytes), self.assertRaises(EvidenceError):
                mime_message.analyze(input_bytes)


class Xlsx(unittest.TestCase):
    def test_native_formula_visibility_external_and_missing_cache(self):
        a, b = raw("workbook-before.xlsx"), raw("workbook-after.xlsx")
        r = xlsx_evidence.analyze(a, b, True)
        self.assertEqual(r["counts"], {"formula_cached_result_not_established": 5,
            "matched_sheet_visibility_declaration_changed": 1, "prior_scalar_formula_not_declared_at_matching_cell": 1,
            "same_cell_scalar_formula_text_changed": 1, "workbook_declares_hidden_sheet": 1,
            "workbook_records_external_workbook_link": 1})
        self.assertEqual(r["inconclusive_records"], 5)
        self.assertFalse(r["external_workbook_resources_read"])
        self.assertEqual(r["recorded_external_link_counts"], [0, 1])
        self.assertNotIn("Fixture Secondary", json.dumps(r))
        self.assertNotIn("not-present-fixture.xlsx", json.dumps(r))
        self.assertNotIn("prior_scalar_formula_not_declared_at_matching_cell", xlsx_evidence.analyze(a, b, False)["counts"])

    def test_native_cached_error_observed_not_calculated(self):
        a = raw("workbook-cache.xlsx")
        r = xlsx_evidence.analyze(a, a, True)
        self.assertEqual(r["counts"], {"cell_has_recorded_error_cache_type": 2})
        self.assertFalse(r["calculated_or_rendered_workbook"])

    def test_no_dtd_traversal_duplicate_or_nonregular_entry(self):
        a = raw("workbook-before.xlsx")
        with self.assertRaises(EvidenceError):
            xlsx_evidence.parse(alter_zip(a, "xl/workbook.xml", b'<!DOCTYPE workbook [<!ENTITY x "fixture">]><workbook>&x;</workbook>'))
        with self.assertRaises(ArtifactInputError):
            xlsx_evidence.parse(alter_zip(a, "../outside.xml", b"x"))
        target = io.BytesIO()
        with zipfile.ZipFile(target, "w") as zf, warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            zf.writestr("same.xml", b"x")
            zf.writestr("same.xml", b"y")
        with self.assertRaises(ArtifactInputError):
            xlsx_evidence.parse(target.getvalue())
        target = io.BytesIO()
        with zipfile.ZipFile(target, "w") as zf:
            info = zipfile.ZipInfo("link.xml")
            info.create_system = 3
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(info, b"target")
        with self.assertRaises(ArtifactInputError):
            xlsx_evidence.parse(target.getvalue())

    def test_unsupported_formula_forms_not_false_removal_and_related_xml_never_opened(self):
        a, b = raw("workbook-before.xlsx"), raw("workbook-after.xlsx")
        with zipfile.ZipFile(io.BytesIO(a)) as zf:
            xml = zf.read("xl/worksheets/sheet1.xml")
        # Unsupported shared formula instead of a plain literal formula.
        shared = xml.replace(b"<f>1+1</f>", b'<f t="shared" si="0">1+1</f>')
        self.assertNotEqual(xml, shared)
        changed = alter_zip(a, "xl/worksheets/sheet1.xml", shared)
        r = xlsx_evidence.analyze(a, changed, True)
        self.assertIn("formula_form_not_compared", r["counts"])
        self.assertNotIn("prior_scalar_formula_not_declared_at_matching_cell", r["counts"])
        opaque = xml.replace(b"<f>1+1</f>", b"<extLst/>")
        r = xlsx_evidence.analyze(a, alter_zip(a, "xl/worksheets/sheet1.xml", opaque), True)
        self.assertIn("formula_form_not_compared", r["counts"])
        self.assertNotIn("prior_scalar_formula_not_declared_at_matching_cell", r["counts"])
        # External-link markup is not read even if hostile; evidence is the
        # declaration in workbook metadata, not the external destination.
        with zipfile.ZipFile(io.BytesIO(b)) as zf:
            link = next(n for n in zf.namelist() if n.startswith("xl/externalLinks/") and n.endswith("externalLink1.xml"))
        broken = alter_zip(b, link, b"not a valid external-link XML file")
        r = xlsx_evidence.analyze(a, broken, True)
        self.assertIn("workbook_records_external_workbook_link", r["counts"])
        self.assertFalse(r["external_workbook_resources_read"])

    def test_native_array_formula_followers_not_definite_scalar_absence(self):
        old, new = raw("workbook-array-before.xlsx"), raw("workbook-array-after.xlsx")
        r = xlsx_evidence.analyze(old, new, True)
        self.assertEqual(r["counts"], {"formula_form_not_compared": 1,
            "paired_sheet_contains_unsupported_formula_scope": 1,
            "prior_scalar_formula_not_declared_at_matching_cell": 1})
        # The only definitive scalar loss is in the separate ordinary sheet,
        # not the two follower cells of the unsupported array range.
        changes = [x for x in r["findings"] if x["code"] == "prior_scalar_formula_not_declared_at_matching_cell"]
        self.assertEqual(len(changes), 1)
        self.assertEqual(changes[0]["slots"][0], 2)
        self.assertEqual(r["inconclusive_records"], 2)
        p = invoke("xlsx-evidence", str(FIX/"workbook-array-before.xlsx"), str(FIX/"workbook-array-after.xlsx"), "--same-scope")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["counts"], r["counts"])

    def test_oversize_selected_xml_and_duplicate_cells_are_invalid(self):
        a = raw("workbook-before.xlsx")
        with self.assertRaises(EvidenceError):
            xlsx_evidence.parse(alter_zip(a, "xl/workbook.xml", b" " * (xlsx_evidence.MAX_MEMBER + 1)))
        with zipfile.ZipFile(io.BytesIO(a)) as zf:
            xml = zf.read("xl/worksheets/sheet1.xml")
        import re
        first = re.search(rb'<c r="A1".*?</c>', xml)
        self.assertIsNotNone(first)
        duplicate = xml.replace(first.group(0), first.group(0)*2, 1)  # type: ignore[union-attr]
        with self.assertRaises(EvidenceError):
            xlsx_evidence.parse(alter_zip(a, "xl/worksheets/sheet1.xml", duplicate))


class Sqlite(unittest.TestCase):
    def test_real_pragma_freelist_growth_at_equal_page_bytes(self):
        a, b = raw("sqlite-before.json"), raw("sqlite-after.json")
        r = sqlite_pages.analyze(a, b, True)
        self.assertEqual(r["delta_allocated_page_bytes"], 0)
        self.assertGreater(r["delta_freelist_page_bytes"], 0)
        self.assertIn("allocated_page_bytes_did_not_shrink_while_nonfreelist_bytes_fell", r["counts"])
        self.assertEqual(sqlite_pages.analyze(a, a, True)["counts"], {})
        self.assertIsNone(sqlite_pages.analyze(a, b, False)["delta_freelist_page_bytes"])

    def test_invalid_page_shapes(self):
        base = json.loads(raw("sqlite-before.json"))
        for field, value in (("freelist_count", base["page_count"]+1), ("page_size", 1234), ("page_count", True), ("database", "temp")):
            with self.subTest(field=field), self.assertRaises(EvidenceError):
                sqlite_pages.parse(enc({**base, field: value}))


class Cli(unittest.TestCase):
    def test_every_source_cli_adverse_fixture_privacy_read_only(self):
        args = [
            ("openapi-ids", "openapi-before.json", "openapi-after.json", "--same-scope"),
            ("cookie-headers", "headers-review.txt"),
            ("csv-literals", "literal-review.csv", "--literal-column", "note"),
            ("mime-message", "message-review.eml"),
            ("xlsx-evidence", "workbook-before.xlsx", "workbook-after.xlsx", "--same-scope"),
            ("sqlite-pages", "sqlite-before.json", "sqlite-after.json", "--same-scope"),
        ]
        before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in FIX.iterdir() if p.is_file()}
        for route in args:
            p = invoke(*(str(FIX / v) if (FIX/v).is_file() else v for v in route))
            self.assertEqual(p.returncode, 0, p.stderr)
            report = json.loads(p.stdout)
            self.assertTrue(report["advisory_only"])
            self.assertFalse(report["scope_proven"])
            self.assertTrue(report["counts"])
            for secret in (str(ROOT), "read_b", "fixture.invalid", "=1+1", "fixture-image", "Fixture Secondary", "not-present-fixture", "#DIV/0!"):
                self.assertNotIn(secret, p.stdout+p.stderr)
        self.assertEqual(before, {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in FIX.iterdir() if p.is_file()})

    def test_every_source_cli_positive_fixture(self):
        cases = [
            ("openapi-ids", "openapi-before.json", "openapi-before.json", "--same-scope"),
            ("cookie-headers", "headers-good.txt"),
            ("csv-literals", "literal-good.csv", "--literal-column", "note"),
            ("mime-message", "message-good.eml"),
            ("xlsx-evidence", "workbook-cache-good.xlsx", "workbook-cache-good.xlsx", "--same-scope"),
            ("sqlite-pages", "sqlite-before.json", "sqlite-before.json", "--same-scope"),
        ]
        for case in cases:
            p = invoke(*(str(FIX / v) if (FIX / v).is_file() else v for v in case))
            self.assertEqual(p.returncode, 0, p.stderr)
            report = json.loads(p.stdout)
            self.assertEqual(report["counts"], {}, case[0])
            self.assertTrue(report["no_findings_is_not_a_pass"])

    def test_invalid_inputs_and_cli_argv_private(self):
        with tempfile.TemporaryDirectory(prefix="cw-native-interop-test-") as directory:
            parent = Path(directory).resolve()
            bad = parent / "invalid.txt"
            bad.write_text(CANARY, encoding="utf-8")
            for args in ((CANARY,), ("openapi-ids", str(bad), str(FIX/"openapi-after.json")),
                         ("cookie-headers", str(bad)), ("csv-literals", str(bad), "--literal-column", CANARY+"-absent"),
                         ("mime-message", str(bad)), ("xlsx-evidence", str(bad), str(FIX/"workbook-after.xlsx")),
                         ("sqlite-pages", str(bad), str(FIX/"sqlite-after.json"))):
                p = invoke(*args)
                # A message consisting only of nonheader text is accepted by
                # the lenient MIME stdlib as a valid plain text message; require
                # explicit generated structural headers in the analyzer.
                self.assertEqual(p.returncode, 2, (args[0], p.stdout, p.stderr))
                self.assertNotIn(CANARY, p.stdout+p.stderr)
                self.assertNotIn(str(parent), p.stdout+p.stderr)

    def test_unsafe_input_selection_rejected(self):
        with tempfile.TemporaryDirectory(prefix="cw-native-interop-boundary-") as directory:
            parent = Path(directory).resolve()
            actual = parent / "report.txt"
            actual.write_bytes(raw("headers-good.txt"))
            private = parent / "cookies.txt"
            private.write_bytes(raw("headers-good.txt"))
            self.assertEqual(invoke("cookie-headers", str(private)).returncode, 2)
            self.assertEqual(invoke("cookie-headers", str(parent)+"/../"+parent.name+"/report.txt").returncode, 2)
            try:
                symlink = parent / "alias"
                symlink.symlink_to(FIX, target_is_directory=True)
                hardlink = parent / "second.txt"
                os.link(actual, hardlink)
            except OSError:
                self.skipTest("local link creation unavailable")
            self.assertEqual(invoke("cookie-headers", str(symlink/"headers-good.txt")).returncode, 2)
            self.assertEqual(invoke("cookie-headers", str(hardlink)).returncode, 2)


if __name__ == "__main__":
    unittest.main()
