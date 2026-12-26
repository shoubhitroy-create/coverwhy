"""Real Cobertura producers (Coverlet above all) against independent oracles.

Offline: reads stored reports only. Expected values come from marks written by
hand in the sample sources (`//@+-`), or for Go from the raw coverprofile; the
marks are also checked record by record against the stored XML. Nothing here
takes an expected value from cobertura.py. See the README next to the reports.
"""
import contextlib
import io
import re
import shutil
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

import coverwhy
from cobertura import parse_cobertura

REPORTS = Path(__file__).parent / "tests" / "fixtures" / "cobertura" / "producers"
SOURCES = REPORTS / "src"
MARK = re.compile(r"(?://|#)@([+-]+)$")
SOURCELINK = "https://raw.githubusercontent.com/example/shop/2f1e13f23b010972ba333f12f7041e8333d9cd87/"

# report: (sample, mark column or None for "any run hit it", {reported filename: source file},
#          producer's own (lines-covered, lines-valid) or None if it writes none)
SHOP_A = {"Cart.cs": "src/Shop/Cart.cs", "Pricing/Cart.Discounts.cs": "src/Shop/Pricing/Cart.Discounts.cs",
          "Types.cs": "src/Shop/Types.cs"}
SHOP_B = {"Shop/" + name: source for name, source in SHOP_A.items()}
SHOP_B["Extras/Extra.cs"] = "src/Extras/Extra.cs"
JAVA = {"shop/Calc.java": "shop/Calc.java", "shop/Main.java": "shop/Main.java"}
CASES = {
    "coverlet-tests-a.xml": ("coverlet", 0, SHOP_A, (26, 47)),
    "coverlet-tests-b.xml": ("coverlet", 1, SHOP_B, (25, 51)),
    "coverlet-merged.xml": ("coverlet", None, SHOP_B, (39, 51)),
    "coverlet-sourcelink.xml": ("coverlet", 0, {SOURCELINK + s: s for s in SHOP_A.values()}, (26, 47)),
    "coverlet-linked.xml": ("coverlet-linked", None, {n: n for n in ("One/One.cs", "Two/Two.cs", "shared/Guard.cs")},
                            (10, 14)),
    "coverlet-one-file.xml": ("coverlet-linked", None, {"work/linked/solo/Solo.cs": "solo/Solo.cs"}, (1, 2)),
    "simplecov.xml": ("simplecov", None, {"lib/calc.rb": "lib/calc.rb", "lib/util.rb": "lib/util.rb"}, (9, 11)),
    "java-cobertura.xml": ("java", None, JAVA, (11, 13)),
    "jacoco-cover2cover.xml": ("java", None, JAVA, None),
}
# Cobertura 2.1.1 warned that it could not instrument the anonymous class
# Calc$1 ("This feature requires ASM5"), so its only own line is not reported.
NOT_INSTRUMENTED = {"java-cobertura.xml": {("shop/Calc.java", 24)}}


def marked_lines(sample, source, column):
    lines = {}
    text = (SOURCES / sample / source).read_text(encoding="utf-8")
    for number, line in enumerate(text.splitlines(), 1):
        mark = MARK.search(line)
        if mark:
            lines[number] = "+" in mark.group(1) if column is None else mark.group(1)[column] == "+"
    return lines


def expected_lines(name):
    sample, column, files, _ = CASES[name]
    skipped = NOT_INSTRUMENTED.get(name, set())
    return {
        reported: {n: hit for n, hit in marked_lines(sample, source, column).items() if (source, n) not in skipped}
        for reported, source in files.items()
    }


def raw_records(name):
    """(filename, line, hits) for every class-level record, duplicates kept."""
    root = ET.fromstring((REPORTS / name).read_bytes())
    return root, [
        (cls.get("filename"), int(line.get("number")), int(line.get("hits")))
        for cls in root.iter("class") for line in cls.findall("lines/line")
    ]


def counts(files):
    return {name: (sum(lines.values()), len(lines)) for name, lines in files.items()}


def go_lines(profile):
    """Lines spanned by each block; a line is hit if any block on it ran."""
    files = {}
    for block in profile.splitlines()[1:]:
        path, start, end, count = re.fullmatch(r"(.+):(\d+)\.\d+,(\d+)\.\d+ \d+ (\d+)", block).groups()
        lines = files.setdefault(path, {})
        for number in range(int(start), int(end) + 1):
            lines[number] = lines.get(number, False) or int(count) > 0
    return files


class ProducerCountTests(unittest.TestCase):
    def test_every_report_is_covered_here(self):
        self.assertEqual({p.name for p in REPORTS.glob("*.xml")}, set(CASES) | {"gocover.xml"})

    def test_stored_records_match_the_marked_sources(self):
        for name in CASES:
            with self.subTest(name):
                actual = {}
                for path, number, hits in raw_records(name)[1]:
                    lines = actual.setdefault(path, {})
                    lines[number] = lines.get(number, False) or hits > 0
                self.assertEqual(actual, expected_lines(name))

    def test_profile_matches_the_marked_sources(self):
        for name in CASES:
            with self.subTest(name):
                profile = parse_cobertura((REPORTS / name).read_bytes())
                self.assertEqual(profile.files, counts(expected_lines(name)))
                self.assertEqual(profile.unit, "lines")

    def test_producer_totals(self):
        for name, (_, _, _, totals) in CASES.items():
            with self.subTest(name):
                data = (REPORTS / name).read_bytes()
                root, records = raw_records(name)
                if totals is None:
                    self.assertIsNone(root.get("lines-valid"))
                    continue
                self.assertEqual((int(root.get("lines-covered")), int(root.get("lines-valid"))), totals)
                self.assertEqual((sum(hits > 0 for _, _, hits in records), len(records)), totals)
                profile = parse_cobertura(data)
                ours = tuple(map(sum, zip(*profile.files.values())))
                # The only allowed difference is a source line reported twice.
                self.assertEqual(ours == totals, len({(p, n) for p, n, _ in records}) == len(records))
                self.assertEqual(ours == totals, not profile.notes)

    def test_gocover_against_the_raw_go_profile(self):
        expected = go_lines((REPORTS / "gocover-input.out").read_text(encoding="utf-8"))
        profile = parse_cobertura((REPORTS / "gocover.xml").read_bytes())
        self.assertEqual({"example.com/shop/" + n: c for n, c in profile.files.items()}, counts(expected))
        self.assertEqual(profile.files, {"calc/calc.go": (7, 11)})
        self.assertEqual(profile.notes, ())


class CoverletShapeTests(unittest.TestCase):
    """The stored reports really contain the shapes they are here to cover."""

    def test_partial_nested_generic_async_and_branches(self):
        root, _ = raw_records("coverlet-tests-a.xml")
        classes = [(c.get("name"), c.get("filename")) for c in root.iter("class")]
        self.assertIn(("Shop.Cart", "Cart.cs"), classes)
        self.assertIn(("Shop.Cart", "Pricing/Cart.Discounts.cs"), classes)
        in_types = {name for name, path in classes if path == "Types.cs"}
        self.assertEqual(in_types, {"Shop.Box`1", "Shop.Box`1/Lid`1", "Shop.Loader", "Shop.Loader/<LoadAsync>d__0",
                                    "Shop.Loader/<Numbers>d__1", "Shop.A"})
        self.assertEqual({line.get("branch") for line in root.iter("line")}, {"True", "False"})
        self.assertTrue(parse_cobertura((REPORTS / "coverlet-tests-a.xml").read_bytes()).branch_data_present)

    def test_linked_source_is_counted_once_with_a_note(self):
        _, records = raw_records("coverlet-linked.xml")
        guard = [number for path, number, _ in records if path == "shared/Guard.cs"]
        self.assertEqual(len(guard), 2 * len(set(guard)))
        profile = parse_cobertura((REPORTS / "coverlet-linked.xml").read_bytes())
        self.assertEqual(profile.files["shared/Guard.cs"], (5, 6))
        self.assertTrue(any("lines-valid='14'" in note and "(8)" in note for note in profile.notes))

    def test_filenames_depend_on_which_modules_were_loaded(self):
        """Coverlet strips the longest common folder, so one more module renames every file."""
        a, b = (set(parse_cobertura((REPORTS / f"coverlet-tests-{x}.xml").read_bytes()).files) for x in "ab")
        self.assertFalse(a & b)
        self.assertEqual({"Shop/" + name for name in a}, b - {"Extras/Extra.cs"})


class CollectorLayoutTests(unittest.TestCase):
    def test_random_result_folders_never_pass_a_threshold(self):
        """coverlet.collector writes TestResults/<random guid>/coverage.cobertura.xml."""
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        for side, guid, report in (("base", "2b0d0f4e-0000-4000-8000-000000000001", "coverlet-merged.xml"),
                                   ("head", "9c1a7f0e-0000-4000-8000-000000000002", "coverlet-tests-b.xml")):
            folder = root / side / "TestResults" / guid
            folder.mkdir(parents=True)
            shutil.copy(str(REPORTS / report), str(folder / "coverage.cobertura.xml"))
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            try:
                code = coverwhy.main([str(root / "base"), str(root / "head"), "--max-drop-pp", "1"])
            except SystemExit as error:
                code = error.code
        self.assertIn(code, (1, 2))  # 76.47% -> 49.02% must not look like a pass


if __name__ == "__main__":
    unittest.main()
