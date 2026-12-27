"""Saved GNU size/nm and OCI descriptor contracts with native producer smoke."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from coverwhy_binary_sizes import (
    InputError, MAX_BYTES, MAX_DETAILS, MAX_DESCRIPTORS, MAX_SYMBOLS, MAX_JSON_DEPTH, MAX_JSON_STRUCTURAL_TOKENS,
    compare_oci, compare_sections, compare_symbols, format_report,
    parse_oci, parse_sections, parse_symbols,
)

ROOT = Path(__file__).resolve().parent
OCI = "application/vnd.oci.image.manifest.v1+json"
DOCKER = "application/vnd.docker.distribution.manifest.v2+json"
CONFIG = "application/vnd.oci.image.config.v1+json"
GZIP = "application/vnd.oci.image.layer.v1.tar+gzip"
ZSTD = "application/vnd.oci.image.layer.v1.tar+zstd"
TAR = "application/vnd.oci.image.layer.v1.tar"


def sections(*records):
    content = ["text\tdata\tbss\tdec\thex\tfilename"]
    for name, t, d, b in records:
        total = t+d+b
        content.append(f"{t}\t{d}\t{b}\t{total}\t{total:x}\t{name}")
    return ("\n".join(content)+"\n").encode()


def descriptor(ch, size, media=GZIP):
    return {"digest": "sha256:"+ch*64, "size": size, "mediaType": media}


def manifest(*layers, config=None, media=OCI):
    return {"schemaVersion": 2, "mediaType": media, "config": config or descriptor("a", 100, CONFIG),
            "layers": list(layers)}


def encoded(value):
    return json.dumps(value).encode()


class SectionsTests(unittest.TestCase):
    def test_text_data_bss_changes_are_separate(self):
        before = parse_sections(sections(("private path with spaces", 100, 20, 10)))
        after = parse_sections(sections(("private path with spaces", 130, 15, 1000)))
        r = compare_sections(before, after, confirmed=True, max_text_data_growth=24, max_bss_growth=990)
        a, = r["artifacts"]
        self.assertEqual(a["delta"], {"text": 30, "data": -5, "bss": 990, "text_plus_data": 25, "reported_total": 1015})
        self.assertEqual(r["budgets"]["text_plus_data_growth_per_matched_artifact"]["status"], "observed_exceedance")
        self.assertEqual(r["budgets"]["bss_growth_per_matched_artifact"]["status"], "within_reported_scope")
        self.assertNotIn("private path", json.dumps(r))
        self.assertIn("not an on-disk file size", format_report(r))

    def test_exact_scope_and_no_false_pass(self):
        a = parse_sections(sections(("a", 0, 0, 0), ("b", 1, 1, 1)))
        b = parse_sections(sections(("a", 0, 0, 0), ("c", 1, 1, 1)))
        r = compare_sections(a, b, confirmed=True, max_text_data_growth=0)
        self.assertEqual(r["presence_counts"], {"both_supplied": 1, "only_in_base": 1, "only_in_candidate": 1})
        self.assertEqual(r["budgets"]["text_plus_data_growth_per_matched_artifact"]["status"], "incomplete_scope")
        self.assertEqual(compare_sections(a, a, max_bss_growth=1)["budgets"]["bss_growth_per_matched_artifact"]["status"], "unverified")

    def test_reject_inconsistent_totals_and_other_formats(self):
        malformed = [
            b"filename :\nsection size addr\n.text 123 0\nTotal 123\n",
            b"text data bss dec hex filename\n1 2 3 6 6 file\n",  # tab delimiter absent
            sections(("a", 1, 2, 3)).replace(b"\t6\t6\t", b"\t7\t6\t"),
            sections(("a", 1, 2, 3)).replace(b"\t6\t6\t", b"\t6\t7\t"),
            sections(("a", 1, 2, 3), ("a", 1, 2, 3)),
            sections(("object.o (ex lib.a)", 1, 2, 3)),
            sections(("(TOTALS)", 1, 2, 3)),
            sections(("a\tprivate", 1, 2, 3)),
            sections(("a", 1 << 53, 2, 3)),
            b"\xff\n",
        ]
        for raw in malformed:
            with self.subTest(raw=raw), self.assertRaises(InputError):
                parse_sections(raw)


class SymbolTests(unittest.TestCase):
    def test_unknown_undefined_weak_zero_separate(self):
        base = parse_symbols(b"grow T 100 10\nzero T 120 0\nweak W 130 3\nextern U   \nweak_unresolved w \nunknown T 140 \n")
        new = parse_symbols(b"grow T 150 30\nzero T 180 0\nweak W 190 3\nextern U   \nweak_unresolved w \nunknown T 200 \n")
        r = compare_symbols(base, new, confirmed=True, max_symbol_growth=10, show=True)
        self.assertEqual(r["base"]["zero_size_records"], 1)
        self.assertEqual(r["base"]["unknown_size_records"], 1)
        self.assertEqual(r["base"]["weak_records"], 2)
        self.assertEqual(r["base"]["undefined_records"], 2)
        by_name = {x["symbol"]: x for x in r["symbols"]}
        self.assertEqual(by_name["grow"]["size_delta_bytes"], 20)
        self.assertEqual(by_name["zero"]["size_delta_bytes"], 0)
        self.assertIsNone(by_name["extern"]["size_delta_bytes"])
        self.assertIsNone(by_name["unknown"]["size_delta_bytes"])
        self.assertEqual(r["budget"]["status"], "observed_exceedance")

    def test_duplicates_and_aliases_held_out(self):
        a = parse_symbols(b"same t 1 10\nsame t 10 8\nalias T 1 10\nother T 2 3\n")
        b = parse_symbols(b"same t 1 20\nalias T 5 15\nother T 8 3\n")
        r = compare_symbols(a, b, show=True, confirmed=True, max_symbol_growth=10)
        self.assertEqual(r["base"]["ambiguous_name_type_pairs"], 1)
        self.assertEqual(r["base"]["repeated_identical_interval_groups"], 1)
        self.assertGreater(r["base"]["observed_overlapping_interval_records"], 0)
        self.assertEqual(r["match_counts"]["ambiguous_duplicate"], 1)
        by_name = {x["symbol"]: x for x in r["symbols"]}
        self.assertIsNone(by_name["same"]["size_delta_bytes"])
        self.assertEqual(by_name["alias"]["size_delta_bytes"], 5)
        self.assertEqual(r["budget"]["status"], "incomplete_scope")
        self.assertIn("Do not sum", r["interpretation"])

    def test_identity_name_and_type_not_address(self):
        a = parse_symbols(b"same T 100 5\n")
        b = parse_symbols(b"same W 100 5\n")
        r = compare_symbols(a, b)
        self.assertEqual(r["match_counts"], {"only_in_base": 1, "only_in_candidate": 1})
        self.assertTrue(all(x["size_delta_bytes"] is None for x in r["symbols"]))

    def test_no_invalid_underscore_or_name_output(self):
        a = parse_symbols(b"PRIVATE_CREDENTIAL T 0 5\n")
        b = parse_symbols(b"PRIVATE_CREDENTIAL T 6 10\n")
        r = compare_symbols(a, b)
        self.assertNotIn("PRIVATE_CREDENTIAL", json.dumps(r))
        self.assertNotIn("PRIVATE_CREDENTIAL", format_report(r))
        self.assertIn("PRIVATE_CREDENTIAL", json.dumps(compare_symbols(a, b, show=True)))

    def test_bounded_top_changes_and_total_counts(self):
        a = parse_symbols("".join(f"s{i} T {i*100} 1\n" for i in range(MAX_DETAILS+50)).encode())
        b = parse_symbols("".join(f"s{i} T {i*100} {i+1}\n" for i in range(MAX_DETAILS+50)).encode())
        result = compare_symbols(a, b)
        self.assertEqual(len(result["symbols"]), MAX_DETAILS)
        self.assertEqual(result["omitted_symbol_details"], 50)
        self.assertEqual(result["symbols"][0]["size_delta_bytes"], MAX_DETAILS+49)
        self.assertEqual(result["match_counts"]["size_changed"], MAX_DETAILS+49)

    def test_one_sided_symbols_rank_by_size_and_ties_are_stable(self):
        small = "".join(f"n{i:04d} T {i*8} 4\n" for i in range(MAX_DETAILS+50))
        few, many = b"keep T 0 16\nzz_grown T 100 10\n", (small + "keep T 0 16\nzz_grown T 100 40\nzz_large D 9000 5000000\n").encode()
        for a, b, state, field in ((few, many, "only_in_candidate", "candidate_size_bytes"),
                                   (many, few, "only_in_base", "base_size_bytes")):
            with self.subTest(state=state):
                result = compare_symbols(parse_symbols(a), parse_symbols(b), show=True)
                self.assertEqual((result["symbols"][0]["symbol"], result["symbols"][0]["state"], result["symbols"][0][field]),
                                 ("zz_large", state, 5000000))
                self.assertEqual(result["symbols"][1]["symbol"], "zz_grown")
                self.assertIsNone(result["symbols"][0]["size_delta_bytes"])
                self.assertEqual([x["symbol"] for x in result["symbols"][2:5]], ["n0000", "n0001", "n0002"])
                self.assertEqual(len(result["symbols"]), MAX_DETAILS)
                self.assertEqual(result["omitted_symbol_details"], 53)
                self.assertIn("reported size 5000000; size delta unavailable", format_report(result))
        # An undefined symbol has no size to report or to rank by.
        result = compare_symbols(parse_symbols(b"keep T 0 16\n"), parse_symbols(b"keep T 0 16\naa U\nzz T 20 4\n"), show=True)
        self.assertEqual([x["symbol"] for x in result["symbols"]], ["zz", "aa", "keep"])
        self.assertIn("(U): only_in_candidate; size delta unavailable", format_report(result))

    def test_rows_over_the_budget_are_not_displaced_by_large_new_symbols(self):
        def run(hot, new, limit=100):
            a = "".join(f"hot{i:04d} T {i*8} 100\n" for i in range(hot)) + "calm T 0 1\n"
            b = "".join(f"hot{i:04d} T {i*8} 900\n" for i in range(hot)) + "calm T 0 1\n"
            b += "".join(f"n{i:04d} T {i*8} 1000\n" for i in range(new))
            result = compare_symbols(parse_symbols(a.encode()), parse_symbols(b.encode()), show=True, confirmed=True,
                                     max_symbol_growth=limit)
            listed = [x["symbol"] for x in result["symbols"]]
            self.assertEqual(result["omitted_symbol_details"], hot + new + 1 - len(listed))
            return result, sum(name.startswith("hot") for name in listed), listed
        result, hot, listed = run(1, 300)
        self.assertEqual((hot, listed[0], result["omitted_budget_exceedances"]), (1, "n0000", 0))
        self.assertIn('"hot0000" (T): 100 -> 900 (+800)', format_report(result))
        result, hot, _ = run(MAX_DETAILS, 300)
        self.assertEqual((hot, result["omitted_budget_exceedances"]), (MAX_DETAILS, 0))
        result, hot, _ = run(MAX_DETAILS + 30, 300)
        self.assertEqual((hot, result["omitted_budget_exceedances"]), (MAX_DETAILS, 30))
        self.assertEqual(result["budget"]["observed_exceedances"], MAX_DETAILS + 30)
        self.assertIn("30 symbols over the budget are not listed", format_report(result))
        # At the limit is not over it, and without a budget nothing is reserved.
        for limit in (800, None):
            result, hot, _ = run(1, 300, limit)
            self.assertEqual((hot, result["omitted_budget_exceedances"]), (0, 0))

    def test_native_gnu_246_negative_computed_boundary_symbol_is_unavailable(self):
        # Exact row emitted by GNU nm 2.46-3ubuntu2 POSIX --size-sort for
        # the synthetic C fixture. No negative byte or fabricated zero delta.
        a = parse_symbols(b"__TMC_END__ D 16408 -4\nbuffer B 16432 16\n")
        b = parse_symbols(b"__TMC_END__ D 16408 4\nbuffer B 16432 20\n")
        self.assertIsNone(a[0].size)
        self.assertTrue(a[0].negative_reported_size)
        report = compare_symbols(a, b, confirmed=True, show=True, max_symbol_growth=5)
        self.assertEqual(report["base"]["negative_reported_size_records"], 1)
        self.assertEqual(report["base"]["unknown_size_records"], 1)
        self.assertEqual(report["base"]["zero_size_records"], 0)
        symbols = {row["symbol"]: row for row in report["symbols"]}
        boundary = symbols["__TMC_END__"]
        self.assertTrue(boundary["base_negative_reported_size"])
        self.assertIsNone(boundary["base_size_bytes"])
        self.assertIsNone(boundary["size_delta_bytes"])
        self.assertEqual(boundary["state"], "size_unavailable")
        self.assertEqual(symbols["buffer"]["size_delta_bytes"], 4)
        self.assertEqual(report["budget"]["status"], "incomplete_scope")

    def test_reject_invalid_format_or_numeric(self):
        for raw in (
            b"00000001 00000002 T symbol\n", b"one symbol T 1 5\n",
            b"a U 1 1\n", b"a T\n", b"a T -1 2\n", b"a T 1 -0\n", b"a T 1 -9223372036854775809\n", b"a T 0x10 2\n",
            b"a T 18446744073709551615 2\n", b"a T 0 9007199254740992\n", b"a T 1 5 extra\n",
            b"file.o:\na T 10 1\n", b"\n",
        ):
            with self.subTest(raw=raw), self.assertRaises(InputError):
                parse_symbols(raw)


class OCITests(unittest.TestCase):
    def test_official_schema_example(self):
        raw = (ROOT/"examples/binary-sizes/oci-schema-example.json").read_bytes()
        parsed = parse_oci(raw)
        r = compare_oci(parsed, parsed)
        self.assertEqual(r["base"]["unique_layers"], 3)
        self.assertEqual(r["base"]["recognized_compressed_descriptor_bytes"], 675598 + 156 + 148)
        self.assertEqual(r["config"]["base_descriptor_bytes"], 1470)
        self.assertEqual(r["layer_changes"]["reused"]["unique_layers"], 3)

    def test_added_removed_reused_and_config_separate(self):
        a = parse_oci(encoded(manifest(descriptor("1", 10), descriptor("2", 20, TAR))))
        b = parse_oci(encoded(manifest(descriptor("1", 10), descriptor("3", 40, ZSTD), config=descriptor("b", 110, CONFIG))))
        r = compare_oci(a, b, confirmed=True, max_new_layer_bytes=39, max_layer_growth=20)
        self.assertEqual(r["layer_changes"]["added"]["recognized_compressed_descriptor_bytes"], 40)
        self.assertEqual(r["layer_changes"]["removed"]["recognized_uncompressed_descriptor_bytes"], 20)
        self.assertEqual(r["layer_changes"]["reused"]["unique_descriptor_bytes"], 10)
        self.assertEqual(r["unique_layer_descriptor_growth_bytes"], 20)
        self.assertEqual(r["config"]["delta_bytes"], 10)
        self.assertEqual(r["budgets"]["added_unique_layer_descriptor_bytes"]["status"], "observed_exceedance")
        self.assertEqual(r["budgets"]["net_unique_layer_descriptor_growth_bytes"]["status"], "within_reported_scope")
        self.assertNotIn("sha256:", json.dumps(r))
        self.assertIn("sha256:", json.dumps(compare_oci(a,b,show=True)))

    def test_repeated_layers_and_reorder_do_not_invent_bytes(self):
        a = descriptor("1", 9)
        b = descriptor("2", 11)
        before = parse_oci(encoded(manifest(a,b,a)))
        after = parse_oci(encoded(manifest(b,a,a)))
        r = compare_oci(before,after)
        self.assertEqual(r["base"]["layer_occurrences"], 3)
        self.assertEqual(r["base"]["unique_layers"], 2)
        self.assertEqual(r["base"]["unique_descriptor_bytes"], 20)
        self.assertEqual(r["unique_layer_descriptor_growth_bytes"], 0)
        self.assertFalse(r["same_layer_digest_sequence"])
        self.assertTrue(r["same_layer_digest_multiset"])

    def test_unknown_layer_compression_remains_unknown(self):
        a = parse_oci(encoded(manifest(descriptor("1", 5, "application/example"))))
        r = compare_oci(a, a)
        self.assertEqual(r["base"]["unclassified_descriptor_bytes"], 5)
        self.assertEqual(r["base"]["recognized_compressed_descriptor_bytes"], 0)
        self.assertEqual(r["layers"][0]["compression"], "unknown")

    def test_conflicting_descriptor_digests_reject(self):
        with self.assertRaises(InputError):
            parse_oci(encoded(manifest(descriptor("1", 5), descriptor("1", 6))))
        before = parse_oci(encoded(manifest(descriptor("1", 5))))
        after = parse_oci(encoded(manifest(descriptor("1", 6))))
        with self.assertRaises(InputError):
            compare_oci(before, after)
        with self.assertRaises(InputError):
            parse_oci(encoded(manifest(descriptor("a", 100))))

    def test_incomparable_manifest_types_budget_unverified(self):
        a = parse_oci(encoded(manifest(descriptor("1", 5))))
        b = parse_oci(encoded(manifest(descriptor("2", 8), media=DOCKER)))
        r = compare_oci(a, b, confirmed=True, max_new_layer_bytes=1)
        self.assertFalse(r["manifest_media_types_match"])
        self.assertEqual(r["budgets"]["added_unique_layer_descriptor_bytes"]["status"], "unverified")

    def test_json_depth_and_token_budget_is_explicit(self):
        # Ignored metadata still needs allocation bounds; braces in strings
        # and escaped quotes must not be counted as actual object nesting.
        base = encoded(manifest(descriptor("1",3)))
        deep = base[:-1] + b',"ignored":' + b'[' * MAX_JSON_DEPTH + b'0' + b']' * MAX_JSON_DEPTH + b'}'
        with self.assertRaisesRegex(InputError, "nesting"):
            parse_oci(deep)
        many = base[:-1] + b',"ignored":[' + b'0,' * MAX_JSON_STRUCTURAL_TOKENS + b'0]}'
        with self.assertRaisesRegex(InputError, "token"):
            parse_oci(many)
        valid = {**manifest(descriptor("1",3)), "ignored": '[' * 200 + '"\\' + '}' * 200}
        self.assertEqual(parse_oci(encoded(valid)).layers[0].size, 3)

    def test_invalid_manifest_shapes_and_bounds(self):
        a = descriptor("1", 3)
        bad = [
            b'{"schemaVersion":2,"schemaVersion":2}', b"\xff", b"{}",
            encoded({**manifest(a), "schemaVersion": True}),
            encoded({**manifest(a), "manifests": []}),
            encoded({**manifest(a), "artifactType": "example"}),
            encoded({**manifest(a), "subject": descriptor("2",1)}),
            encoded({**manifest(a), "mediaType": None}),
            encoded(manifest()), encoded(manifest({**a,"size":-1})),
            encoded(manifest({**a,"size":True})), encoded(manifest({**a,"size":1.2})),
            encoded(manifest({**a,"size":1 << 53})), encoded(manifest({**a,"digest":"invalid"})),
            encoded(manifest(*([a]*(MAX_DESCRIPTORS+1)))),
            encoded(manifest(descriptor("1",(1<<53)-1),descriptor("2",1))),
        ]
        for raw in bad:
            with self.subTest(length=len(raw)), self.assertRaises(InputError):
                parse_oci(raw)


class CliTests(unittest.TestCase):
    def test_invalid_and_private_cli(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td)/"SECRET_PATH"
            path.write_bytes(sections(("SECRET_BINARY",3,2,1)))
            args = [sys.executable,"-m","coverwhy_binary_sizes","sections",str(path),"-","--json"]
            r = subprocess.run(args,cwd=ROOT,input=sections(("SECRET_BINARY",5,2,1)),capture_output=True,check=True)
            self.assertNotIn(b"SECRET",r.stdout)
            self.assertEqual(json.loads(r.stdout)["artifacts"][0]["delta"]["text"],2)
            path.write_bytes(b"PRIVATE_RAW_CONTENT\n")
            r = subprocess.run(args,cwd=ROOT,input=sections(("SECRET_BINARY",5,2,1)),capture_output=True)
            self.assertEqual(r.returncode,2)
            self.assertNotIn(b"SECRET",r.stderr)
            self.assertNotIn(b"PRIVATE_RAW",r.stderr)
            self.assertFalse(r.stdout)

    def test_raw_bounds(self):
        for parser in (parse_sections,parse_symbols,parse_oci):
            with self.assertRaises(InputError):
                parser(b"x"*(MAX_BYTES+1))
        with self.assertRaises(InputError):
            parse_symbols(b"s T 1 1\n"*(MAX_SYMBOLS+1))

    def test_budget_invalid_even_with_valid_files(self):
        a = parse_sections(sections(("a",1,1,1)))
        with self.assertRaises(InputError):
            compare_sections(a,a,max_text_data_growth=-1)


@unittest.skipUnless(sys.platform.startswith("linux") and all(shutil.which(cmd) for cmd in ("gcc","size","nm")), "native Linux GNU C/binutils unavailable")
class NativeProducerTests(unittest.TestCase):
    def test_real_binary_rebuild_sections_symbols_without_execution(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            def build(n):
                (root/"app.c").write_text(f"char buffer[{n}]; int value = 7; int calculate(void) {{ return value + buffer[0]; }} int main(void) {{ return calculate(); }}")
                subprocess.run(["gcc","-O0","-g0","-o","app","app.c"],cwd=root,check=True,capture_output=True)
                size=subprocess.check_output(["size","--format=berkeley","--radix=10","app"],cwd=root)
                nm=subprocess.check_output(["nm","--format=posix","--print-size","--radix=d","--no-demangle","app"],cwd=root)
                sorted_nm=subprocess.check_output(["nm","--format=posix","--print-size","--size-sort","--radix=d","--no-demangle","app"],cwd=root)
                return parse_sections(size),parse_symbols(nm),parse_symbols(sorted_nm)
            a,b,s=build(16)
            c,d,t=build(4096)
            section=compare_sections(a,c,confirmed=True)
            self.assertGreater(section["artifacts"][0]["delta"]["bss"],0)
            self.assertEqual(section["artifacts"][0]["delta"]["text_plus_data"],0)
            for result in (compare_symbols(b,d,show=True),compare_symbols(s,t,show=True)):
                buffer=next(x for x in result["symbols"] if x["symbol"]=="buffer")
                self.assertEqual(buffer["size_delta_bytes"],4096-16)


if __name__ == "__main__":
    unittest.main()
