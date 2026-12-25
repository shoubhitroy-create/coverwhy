"""LCOV evidence from Dart/Flutter reports, merged shards, and truncated or decorated input.

tests/fixtures/lcov/dart/README.md records how each report was obtained.
"""
import re
import unittest
from pathlib import Path

import coverwhy
import lcov

DART = Path(__file__).parent / "tests" / "fixtures" / "lcov" / "dart"
BOUNDARY = "end_of_record\n"


def read(name):
    return (DART / f"{name}.info").read_bytes().decode("utf-8")


def oracle(text):
    """Count lines without lcov.py: last SF above each DA, unique line, any non-zero hit."""
    measured, covered = {}, {}
    for match in re.finditer(r"^SF:([^\r\n]*)|^DA:(\d+),(\d+)", text, re.M):
        if match.group(1) is not None:
            path = match.group(1)
            measured.setdefault(path, set())
            covered.setdefault(path, set())
        else:
            measured[path].add(int(match.group(2)))
            if int(match.group(3)):
                covered[path].add(int(match.group(2)))
    return {path: (len(covered[path]), len(lines)) for path, lines in measured.items()}


def producer_totals(text):
    """The producer's own LF/LH totals (valid when each file has one section)."""
    return tuple(sum(int(n) for n in re.findall(rf"^{tag}:(\d+)", text, re.M)) for tag in ("LH", "LF"))


def shapes(prefix, area, main, never):
    return {
        prefix + "lib/src/area.dart": area,
        prefix + "lib/shapes.dart": main,
        prefix + "lib/src/never.dart": never,
    }


RUN_A = shapes("/work/shapes/", (4, 5), (4, 11), (0, 2))
RUN_B = shapes("/work/shapes/", (0, 5), (5, 11), (0, 2))
MERGED = shapes("/work/shapes/", (4, 5), (6, 11), (0, 2))
TRIVIA = "lib/features/number_trivia/"
MODELS = "D:\\Projects\\soccer-engine-dart-full\\engine\\lib\\src\\models\\"


class DartReportTests(unittest.TestCase):
    # name: (per-file counts, branch records present)
    EXPECTED = {
        "dart-run-a": (RUN_A, False),
        "dart-run-b": (RUN_B, False),
        "dart-run-a-functions-branches": (RUN_A, True),
        "dart-run-b-relative": (shapes("", (0, 5), (5, 11), (0, 2)), False),
        "dart-merged-format-coverage": (MERGED, False),
        "dart-merged-lcov-2.0": (MERGED, False),
        "dart-merged-lcov-2.3.1": (MERGED, True),
        "published-flutter-linux-paths": (
            {
                "lib/core/error/failures.dart": (0, 4),
                TRIVIA + "data/models/number_trivia_model.dart": (3, 11),
                TRIVIA + "data/repositories/number_trivia_repository_impl.dart": (10, 12),
                TRIVIA + "domain/entities/number_trivia.dart": (1, 7),
            },
            False,
        ),
        "published-dart-windows-paths": (
            {MODELS + "player.dart": (53, 58), MODELS + "player.g.dart": (20, 20)},
            False,
        ),
    }

    def test_reports_match_independent_counts(self):
        self.assertEqual(set(self.EXPECTED), {p.stem for p in DART.glob("*.info")})
        for name, (expected, branches) in self.EXPECTED.items():
            with self.subTest(name):
                text = read(name)
                profile = lcov.parse_lcov(text)
                self.assertEqual(oracle(text), expected)
                self.assertEqual(profile.files, expected)
                self.assertEqual(tuple(map(sum, zip(*profile.files.values()))), producer_totals(text))
                self.assertEqual(profile.notes, ())
                self.assertEqual(profile.branch_data_present, branches)
                self.assertEqual(coverwhy.detect_format(text), "lcov")

    def test_synthetic_crlf_and_backslash_paths(self):
        # Synthetic: the published Windows report has backslashes but LF newlines.
        for name in self.EXPECTED:
            with self.subTest(name):
                profile = lcov.parse_lcov(read(name))
                self.assertEqual(lcov.parse_lcov(read(name).replace("\n", "\r\n")), profile)
        unix = read("dart-run-b-relative")
        windows = re.sub(r"^SF:.*$", lambda m: m.group().replace("/", "\\"), unix, flags=re.M)
        base = lcov.parse_lcov(unix)
        head = lcov.parse_lcov(windows.replace("\n", "\r\n"))
        self.assertIn("lib\\src\\area.dart", head.files)
        self.assertEqual({p.replace("\\", "/"): c for p, c in head.files.items()}, base.files)
        report = coverwhy.compare(base, head, normalize_separators=True)
        self.assertEqual(report, coverwhy.compare(base, base))


class ShardTests(unittest.TestCase):
    def test_every_way_of_merging_shards_agrees(self):
        a, b = read("dart-run-a"), read("dart-run-b")
        self.assertEqual(lcov.parse_lcov(a + b).files, MERGED)
        self.assertEqual(lcov.parse_lcov(b + a).files, MERGED)
        self.assertEqual(lcov.parse_lcov(a + a).files, RUN_A)
        for name in ("dart-merged-format-coverage", "dart-merged-lcov-2.0", "dart-merged-lcov-2.3.1"):
            with self.subTest(name):
                self.assertEqual(lcov.parse_lcov(read(name)).files, MERGED)

    def test_shard_cut_mid_record_then_concatenated(self):
        a, b = read("dart-run-a"), read("dart-run-b")
        # Not covered: a cut inside a record name or free-text name can fuse with the next SF line.
        for cut in (a.index("DA:9"), a.index("DA:9") + 3, a.index("LF:"), a.rindex("end_of") + 6):
            with self.subTest(cut=cut), self.assertRaises(ValueError):
                lcov.parse_lcov(a[:cut] + b)


class DecorationTests(unittest.TestCase):
    def test_leading_blank_and_comment_lines(self):
        # Parser only; format auto-detection is tested with coverwhy.py.
        for name in ("dart-run-a", "published-dart-windows-paths"):
            text = read(name)
            expected = lcov.parse_lcov(text)
            for lead in ("\n", "\r\n\r\n", " \t\n", "# merged by CI\n", "#\n\n# SF:fake\n", "\ufeff# x\n"):
                with self.subTest(name=name, lead=lead):
                    self.assertEqual(lcov.parse_lcov(lead + text), expected)
            between = text.replace("\n", "\n\n# note, DA:1,1\n")
            self.assertEqual(lcov.parse_lcov(between), expected)


class TruncationTests(unittest.TestCase):
    def test_every_cut_point(self):
        """A cut is accepted only when no SF section is open; the format cannot reveal those."""
        for name in ("dart-run-a-functions-branches", "dart-merged-lcov-2.3.1"):
            text = read(name)
            complete = lcov.parse_lcov(text).files
            silent = set()
            for cut in range(len(text)):
                prefix = text[:cut]
                closed, _, tail = prefix.rpartition("end_of_record")
                undetectable = bool(closed) and tail.strip() in ("", "TN:")
                try:
                    result = lcov.parse_lcov(prefix).files
                except ValueError:
                    self.assertFalse(undetectable, (name, cut))
                else:
                    self.assertTrue(undetectable, (name, cut))
                    self.assertEqual(result, oracle(prefix))
                    silent.add(len(result))
            # Whole files vanish with no error or note: a known limit of LCOV.
            self.assertEqual(silent, set(range(1, len(complete) + 1)))

    def test_boundary_truncation_leaves_no_trace(self):
        text = read("dart-run-a")
        profile = lcov.parse_lcov(text[: text.index(BOUNDARY) + len(BOUNDARY)])
        self.assertEqual(profile.files, {"/work/shapes/lib/shapes.dart": (4, 11)})
        self.assertEqual(profile.notes, ())

    def test_records_lost_inside_a_section_are_noted(self):
        text = read("dart-run-a")
        profile = lcov.parse_lcov(text.replace("DA:5,1\n", "", 1))
        self.assertEqual(profile.files["/work/shapes/lib/shapes.dart"], (3, 10))
        self.assertEqual(len(profile.notes), 2)


if __name__ == "__main__":
    unittest.main()
