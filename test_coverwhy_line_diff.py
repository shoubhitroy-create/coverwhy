"""Conservative cross-ecosystem line-evidence checks, no network."""
from pathlib import Path
import tempfile
import unittest

import cobertura
import lcov
from coverwhy_line_diff import compare_changed_lines


def lc(path, hits):
    return ("SF:" + path + "\n" +
            "".join(f"DA:{n},{hit}\n" for n, hit in hits.items()) +
            f"LF:{len(hits)}\nLH:{sum(bool(h) for h in hits.values())}\nend_of_record\n")


def xml(paths, *, roots=(), summary=""):
    classes = "".join(
        f'<class name="{path}" filename="{path}"><lines>' +
        "".join(f'<line number="{n}" hits="{h}"/>' for n, h in hits.items()) +
        "</lines></class>" for path, hits in paths
    )
    return (f"<coverage {summary}><sources>" + "".join(f"<source>{p}</source>" for p in roots)
            + "</sources><packages><package><classes>" + classes + "</classes></package></packages></coverage>")


def patch(path="src/a.js"):
    return (f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n"
            "@@ -1 +1,3 @@\n old\n+new covered\n+new missed\n")


class MultiFormatLineDiffTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        (self.root / "src").mkdir()
        (self.root / "src/a.js").write_bytes(b"old\nnew covered\nnew missed\n")

    def compare(self, data, fmt="lcov", **kw):
        return compare_changed_lines(data, fmt, patch(), source_root=self.root, **kw)

    def test_lcov_cobertura_same_exact_line_evidence(self):
        for data, fmt in (
            (lc("src/a.js", {1: 1, 2: 1, 3: 0}), "lcov"),
            (xml([("src/a.js", {1: 1, 2: 1, 3: 0})]), "cobertura"),
        ):
            result = self.compare(data, fmt)
            self.assertEqual(result["counts"], dict(covered=1, uncovered=1, unmeasured=0, unknown=0, opaque_files=0))
            self.assertEqual(result["coverage_percent"], "50.00")
            self.assertEqual(result["status"], "complete")
            self.assertTrue(result["source_verified"])

    def test_absent_line_is_unmeasured_not_covered_or_missed(self):
        result = self.compare(lc("src/a.js", {1: 1, 2: 1}))
        self.assertEqual(result["files"][0]["unmeasured"], [3])
        self.assertEqual(result["coverage_percent"], "100.00")
        self.assertEqual(result["status"], "inconclusive")

    def test_missing_path_is_unknown_no_suffix_guess(self):
        result = self.compare(lc("a.js", {2: 1, 3: 1}))
        self.assertEqual(result["files"][0]["unknown"], [2, 3])
        self.assertIsNone(result["coverage_percent"])
        self.assertEqual(result["status"], "inconclusive")

    def test_exact_root_mapping(self):
        for raw, root, separators in (("/checkout/src/a.js", "/checkout", False),
                                       ("C:\\checkout\\src\\a.js", "C:\\checkout", True)):
            result = self.compare(lc(raw, {2: 1, 3: 0}), report_root=root, normalize_separators=separators)
            self.assertEqual(result["status"], "complete")
            self.assertEqual(result["counts"]["covered"], 1)
        self.assertEqual(self.compare(lc("/checkout/src/a.js", {2: 1, 3: 1}))["counts"]["unknown"], 2)
        self.assertEqual(self.compare(lc("/checkout2/src/a.js", {2: 1, 3: 1}), report_root="/checkout")["counts"]["unknown"], 2)

    def test_alias_collision_rejects(self):
        for data in (lc("./src/a.js", {2: 1}) + lc("src/a.js", {2: 0}),
                     lc("src\\a.js", {2: 1}) + lc("src/a.js", {2: 0})):
            with self.assertRaisesRegex(ValueError, "collision"):
                self.compare(data, normalize_separators=True)

    def test_incomplete_lcov_records_withheld(self):
        data = lc("src/a.js", {2: 1, 3: 1}).replace("LF:2", "LF:3")
        result = self.compare(data)
        self.assertEqual(result["counts"]["unknown"], 2)
        self.assertEqual(result["status"], "inconclusive")

    def test_conflicting_lcov_checksums_and_relative_repetitions_withheld(self):
        for data in (lc("src/a.js", {2: 1}) + lc("src/a.js", {3: 0}),
                     "SF:/checkout/src/a.js\nDA:2,1,first\nDA:2,0,other\nLF:1\nLH:1\nend_of_record\n"):
            result = self.compare(data, report_root="/checkout" if "/checkout" in data else None)
            self.assertEqual(result["counts"]["unknown"], 2)

    def test_cobertura_shared_source_roots_withheld_even_valid_aggregate(self):
        data = xml([("src/a.js", {2: 1}), ("src/a.js", {2: 0, 3: 0})], roots=("/a", "/b"),
                   summary='lines-valid="3" lines-covered="1"')
        result = self.compare(data, "cobertura")
        self.assertEqual(result["counts"]["unknown"], 2)
        self.assertIsNone(result["coverage_percent"])

    def test_no_source_and_source_mismatch_do_not_certify(self):
        data = lc("src/a.js", {2: 1, 3: 1})
        result = compare_changed_lines(data, "lcov", patch())
        self.assertFalse(result["source_verified"])
        self.assertEqual(result["status"], "inconclusive")
        (self.root / "src/a.js").write_text("old\nNOT THE CANDIDATE\nnew missed\n")
        with self.assertRaisesRegex(ValueError, "does not match"):
            self.compare(data)

    def test_report_line_past_end_rejected(self):
        with self.assertRaisesRegex(ValueError, "exceed"):
            self.compare(lc("src/a.js", {2: 1, 3: 1, 4: 1}))

    def test_noncanonical_report_paths_and_unsupported_formats_rejected(self):
        with self.assertRaisesRegex(ValueError, "noncanonical"):
            self.compare(lc("src/../a.js", {2: 1}))
        for fmt in ("go", "jacoco", "clover", "coverage-py"):
            with self.assertRaises(ValueError):
                self.compare("unsupported", fmt)

    def test_binary_and_empty_diff(self):
        data = lc("src/a.js", {2: 1})
        binary = "diff --git a/a.bin b/a.bin\nBinary files a/a.bin and b/a.bin differ\n"
        result = compare_changed_lines(data, "lcov", binary, source_root=self.root)
        self.assertEqual(result["counts"]["opaque_files"], 1)
        self.assertEqual(result["status"], "inconclusive")
        self.assertEqual(compare_changed_lines(data, "lcov", "")["status"], "no_measured_changed_lines")

    def test_only_unmeasured_line_remains_inconclusive(self):
        result = self.compare(lc("src/a.js", {1: 1}))
        self.assertEqual(result["status"], "inconclusive")
        self.assertEqual(result["counts"]["unmeasured"], 2)

    def test_copied_file_with_hunk_is_still_opaque(self):
        d = ("diff --git a/original.js b/src/a.js\n"
             "similarity index 50%\ncopy from original.js\ncopy to src/a.js\n"
             "--- a/original.js\n+++ b/src/a.js\n@@ -1 +1,3 @@\n old\n+new covered\n+new missed\n")
        r = compare_changed_lines(lc("src/a.js", {2: 1, 3: 1}), "lcov", d, source_root=self.root)
        self.assertEqual(r["status"], "inconclusive")
        self.assertEqual(r["counts"]["opaque_files"], 1)
        self.assertEqual(r["counts"]["unknown"], 2)
        self.assertIsNone(r["coverage_percent"])

    def test_symlink_rejected(self):
        target = self.root / "outside.js"
        target.write_bytes(b"old\nnew covered\nnew missed\n")
        source = self.root / "src/a.js"
        source.unlink()
        try:
            source.symlink_to(target)
        except (OSError, NotImplementedError):
            self.skipTest("symlink unavailable")
        result = self.compare(lc("src/a.js", {2: 1}))
        self.assertEqual(result["status"], "inconclusive")
        self.assertFalse(result["source_verified"])

    def test_native_report_line_oracle(self):
        # Existing producer artifacts, with controlled hunk coordinates and no
        # claim that the original source was supplied.
        examples = Path(__file__).parent / "examples/workspace-kits"
        jest = (examples / "jest/head/coverage/lcov.info").read_text()
        d = "diff --git a/price.js b/price.js\n--- a/price.js\n+++ b/price.js\n@@ -1 +1,3 @@\n x\n+y\n+z\n"
        r = compare_changed_lines(jest, "lcov", d)
        self.assertEqual(r["files"][0]["covered"], [2, 3])
        self.assertEqual(r["status"], "inconclusive")  # no source proof
        coverlet = (examples / "dotnet/head/TestResults/coverage.cobertura.xml").read_bytes()
        d = "diff --git a/Shop/Cart.cs b/Shop/Cart.cs\n--- a/Shop/Cart.cs\n+++ b/Shop/Cart.cs\n@@ -17 +17,3 @@\n x\n+y\n+z\n"
        r = compare_changed_lines(coverlet, "cobertura", d)
        self.assertEqual(r["files"][0]["uncovered"], [18, 19])
        self.assertEqual(r["status"], "inconclusive")

    def test_parser_aggregate_contract_unchanged(self):
        data = lc("src/a.js", {2: 1, 3: 0})
        self.assertEqual(lcov.parse_lcov(data), lcov.parse_lcov_lines(data)[0])
        data = xml([("src/a.js", {2: 1, 3: 0})]).encode()
        self.assertEqual(cobertura.parse_cobertura(data), cobertura.parse_cobertura_lines(data)[0])
