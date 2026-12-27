"""LCOV evidence from Dart/Flutter reports, merged shards, and truncated or decorated input.

tests/fixtures/lcov/dart/README.md records how each report was obtained.
"""
import json
import re
import subprocess
import sys
import tempfile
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

    def test_duplicate_da_cannot_conceal_missing_declared_distinct_line(self):
        # A complete section from the saved native Dart 2.17.6 producer export.
        # The corruption is synthetic: replace one uncovered line with a
        # duplicate hit without changing raw DA-row count or LF/LH summaries.
        path = "/work/shapes/lib/src/area.dart"
        text = read("dart-run-a")
        good = text[text.index("SF:" + path):]
        self.assertEqual(oracle(good), {path: (4, 5)})
        self.assertEqual(producer_totals(good), (4, 5))
        covered_duplicate = good.replace("DA:3,0\n", "DA:3,0\nDA:1,0\n", 1)
        honest = lcov.parse_lcov(covered_duplicate)
        self.assertEqual(honest.files, {path: (4, 5)})
        self.assertEqual(honest.incomplete, ())
        self.assertEqual(honest.notes, ())
        bad = good.replace("DA:3,0\n", "DA:1,1\n", 1)
        self.assertEqual(good.count("DA:"), bad.count("DA:"))
        broken = lcov.parse_lcov(bad)
        reason = f"{path}: LF declares 5 lines but only 4 distinct DA records are present"
        self.assertEqual(broken.files, {path: (4, 4)})
        self.assertEqual(broken.incomplete, ((path, reason),))
        self.assertEqual(oracle(bad), broken.files)
        inspection = coverwhy.inspect_profile(broken)
        self.assertEqual(inspection["total"], [4, 4])
        self.assertEqual(inspection["incomplete"], {"head": [reason]})
        self.assertTrue(coverwhy.evaluate_thresholds(inspection, min_coverage="100"))
        # Existing valid duplicate rows and real shard union remain admissible;
        # neither another file nor another SF section can erase a known gap.
        self.assertEqual(lcov.parse_lcov(covered_duplicate + good).incomplete, ())
        combined = lcov.parse_lcov(bad + good + "SF:other.dart\nDA:1,1\nLF:1\nLH:1\nend_of_record\n")
        self.assertEqual(combined.files, {path: (4, 5), "other.dart": (1, 1)})
        self.assertEqual(combined.incomplete, ((path, reason),))
        explicitly_excluded = coverwhy.inspect_profile(combined, exclude=[path])
        self.assertEqual(explicitly_excluded["total"], [1, 1])
        self.assertNotIn("incomplete", explicitly_excluded)
        self.assertEqual(coverwhy.evaluate_thresholds(explicitly_excluded, min_coverage="100"), [])
        # The actual CLI must fail closed even if the observed percentage rises.
        with tempfile.TemporaryDirectory() as tmp:
            base, head, duplicate = (Path(tmp) / name for name in ("base.info", "head.info", "duplicate.info"))
            base.write_text(good, encoding="utf-8")
            head.write_text(bad, encoding="utf-8")
            duplicate.write_text(covered_duplicate, encoding="utf-8")
            cli = Path(__file__).parent.resolve() / "coverwhy.py"
            for args, expected_code, expected_counts, incomplete in (
                ([base, "--min-coverage", "100"], 1, [4, 5], False),
                ([duplicate, "--min-coverage", "80"], 0, [4, 5], False),
                ([head, "--min-coverage", "100"], 1, [4, 4], True),
                ([base, head, "--max-drop-pp", "0"], 1, [4, 4], True),
                ([head], 0, [4, 4], True),
            ):
                with self.subTest(args=args):
                    proc = subprocess.run([sys.executable, "-B", str(cli), *map(str, args), "--json"],
                                          cwd=tmp, capture_output=True, text=True, check=False)
                    self.assertEqual(proc.returncode, expected_code, proc.stderr)
                    obj = json.loads(proc.stdout)
                    self.assertEqual(obj.get("total", obj.get("after")), expected_counts)
                    self.assertEqual(bool(obj.get("incomplete")), incomplete)
                    if incomplete:
                        self.assertEqual(obj["incomplete"]["head"], [reason])

    def test_distinct_lf_keeps_legacy_coveragepy_zero_line_behavior(self):
        fixtures = DART.parent.parent / "v071"
        for name in ("coveragepy-6.5.0-empty-module.info", "coveragepy-7.6.1-empty-module.info"):
            with self.subTest(name=name):
                profile = lcov.parse_lcov((fixtures / name).read_text(encoding="utf-8"))
                self.assertEqual(tuple(map(sum, zip(*profile.files.values()))), (4, 4))
                self.assertEqual(profile.incomplete, ())
        # Some old producers include the ignored virtual line in LF. It is
        # not measured; the following real line is the only denominator.
        text = ("SF:empty.py\nDA:0,1,1B2M2Y8AsgTpgAmY7PhCfg\nLF:1\nLH:1\nend_of_record\n"
                "SF:real.py\nDA:1,1\nLF:1\nLH:1\nend_of_record\n")
        self.assertEqual(lcov.parse_lcov(text).files, {"empty.py": (0, 0), "real.py": (1, 1)})
        self.assertEqual(lcov.parse_lcov(text).incomplete, ())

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
