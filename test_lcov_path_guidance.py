"""A path hint is advice, not evidence that two source files are identical."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import lcov

ROOT = Path(__file__).resolve().parent
DART = ROOT / "tests" / "fixtures" / "lcov" / "dart"


def section(path, records):
    return f"SF:{path}\n" + "".join(f"DA:{number},{hits}\n" for number, hits in records) + "end_of_record\n"


def cli(*args):
    return subprocess.run([sys.executable, str(ROOT / "coverwhy.py"), *map(str, args)],
                          capture_output=True, text=True, check=False)


class PathGuidanceTests(unittest.TestCase):
    def test_dart_producer_absolute_relative_paths_are_left_distinct(self):
        a = DART / "dart-run-a.info"
        b = DART / "dart-run-b-relative.info"
        result = cli(a, b, "--explain", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["before"], [8, 18])
        self.assertEqual(report["after"], [5, 18])
        self.assertEqual(len(report["files"]), 6)
        self.assertTrue(report["scope_changed"])
        self.assertEqual({r["scope"] for r in report["files"]}, {"base-only", "head-only"})
        self.assertTrue(any("same project-relative paths" in n for n in report["notes"]))
        self.assertNotEqual(cli(a, b, "--strict-scope").returncode, 0)

    def test_relative_repetitions_preserve_line_union_and_advise_package_prefix(self):
        # Two packages can call a file lib/main.dart. The same text also describes
        # two shards for one file. There is no reliable way to choose between them.
        parts = [section("lib/main.dart", [(1, 1), (2, 0)]), section("lib/main.dart", [(2, 0), (3, 1)])]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.info"
            path.write_bytes(("\ufeff# combined by CI\n\n" + "".join(parts)).replace("\n", "\r\n").encode())
            result = cli(path, path, "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["before"], [2, 3])
        self.assertEqual(report["after"], [2, 3])
        self.assertFalse(report["scope_changed"])
        self.assertEqual(sum("Repeated relative source paths" in n for n in report["notes"]), 2)
        self.assertTrue(all("If combining packages" in n for n in report["notes"]))

    def test_shards_aggregate_one_note_even_if_repeated_many_times(self):
        text = section("pkg/a/lib/main.dart", [(1, 1)]) + section("pkg/b/lib/main.dart", [(1, 0)])
        profile = lcov.parse_lcov(text * 3)
        self.assertEqual(profile.files, {"pkg/a/lib/main.dart": (1, 1), "pkg/b/lib/main.dart": (0, 1)})
        self.assertEqual(len(profile.notes), 1)
        self.assertIn("expected for runs of the same file", profile.notes[0])
        self.assertFalse(lcov.parse_lcov(text).notes)
        self.assertFalse(lcov.parse_lcov(section("/root/a", [(1, 1)]) * 2).notes)
        self.assertFalse(lcov.parse_lcov(section("a", [(1, 0), (1, 1)])).notes)

    def test_platform_path_style_is_based_on_text_not_host_os(self):
        for absolute in ("/runner/src/code.py", r"C:\build\src\code.cs", "D:/build/src/code.cs",
                         r"\\buildbox\share\code.rs", "//buildbox/share/code.rs"):
            for relative in ("src/code.py", r"src\code.cs", "../pkg/src/code.c", "./code.c"):
                with self.subTest(absolute=absolute, relative=relative):
                    self.assertIsNotNone(lcov.path_style_note([absolute], [relative]))
                    self.assertIsNotNone(lcov.path_style_note([relative], [absolute]))
        for unclassified in (r"\relative-to-drive", "D:file.cc", "webpack:///./src/main.ts",
                             "package://src/main.dart"):
            self.assertIsNone(lcov.path_style_note(["/runner/src/code"], [unclassified]))
        for base, head in ((["a/foo"], ["b/foo"]), (["/r1/a"], ["/r2/a"]),
                           (["a", "/x"], ["b"]), ([], ["a"]), (["/r/a"], [])):
            self.assertIsNone(lcov.path_style_note(base, head))
