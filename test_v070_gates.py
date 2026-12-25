"""Incomplete reports must not pass a gate silently, and LCOV must be recognised by content."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import coverwhy

ROOT = Path(__file__).resolve().parent
GO = "mode: set\nf.go:1.1,2.2 1 1\n"


def lcov(hits, lead="", files=("a.js",)):
    return lead + "".join(f"TN:\nSF:{f}\nDA:1,{hits}\nend_of_record\n" for f in files)


def good_text(name):
    return lcov(1) if name.endswith("info") else (
        '<coverage><packages><package><classes><class filename="a"><lines>'
        '<line number="1" hits="1"/></lines></class></classes></package></packages></coverage>')


class Case(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)

    def put(self, name, text):
        path = self.tmp / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        return path

    def run_cli(self, *args):
        return subprocess.run([sys.executable, "-B", str(ROOT / "coverwhy.py"), *map(str, args)],
                              cwd=self.tmp, capture_output=True, text=True)


class LcovDetection(Case):
    def test_leading_blank_and_comment_lines(self):
        leads = ["\n", "\r\n\r\n", "  \t\n", "# geninfo\n", "\ufeff# x\n\n", "#" + "x" * 9000 + "\n",
                 "# mode: set\n", "# <coverage>\n", "# {}\n", "\n" * 2000]
        for lead in leads:
            for name in ("report.info", "report.txt"):
                with self.subTest(lead=lead[:12], name=name):
                    profile = coverwhy.read_profile(self.put(name, lcov(1, lead)))
                    self.assertEqual((profile.format, dict(profile.files)), ("lcov", {"a.js": (1, 1)}))

    def test_other_content_is_not_called_lcov(self):
        for text in ("# only a comment\n", "# c\nhello\n", "DA:1,1\n", "x SF:a\n", " " * 600 + "x\nSF:a\n"):
            with self.subTest(text=text[:20]), self.assertRaises(ValueError):
                coverwhy.read_profile(self.put("r.txt", text))
        self.assertEqual(coverwhy.read_profile(self.put("r.out", GO)).format, "go")

    def test_malformed_after_comment_is_an_error_not_a_skip(self):
        self.put("base/web/l.info", lcov(1, "# c\n"))
        self.put("head/web/l.info", lcov(1, "# c\n")[:-15])
        self.assertEqual(self.run_cli("base", "head", "--max-drop-pp", "0").returncode, 2)


    def test_shards_joined_mid_line_are_rejected_or_flagged(self):
        tail = "SF:b\nDA:1,1\nLF:1\nLH:1\nend_of_record\n"
        for cut in ("SF:a\nDA", "SF:a\nDA:1,1"):
            with self.subTest(cut=cut), self.assertRaises(ValueError):
                coverwhy.read_profile(self.put("r.info", cut + tail))
        for cut in ("SF:a\nFN:1,fo", "SF:a"):
            with self.subTest(cut=cut):
                notes = coverwhy.read_profile(self.put("r.info", cut + tail)).notes
                self.assertTrue(any("joined mid-line" in n for n in notes), notes)
        clean = coverwhy.read_profile(self.put("r.info", "SF:a\nFN:1,NSF::run()\nDA:1,1\nend_of_record\n"))
        self.assertEqual(clean.notes, ())

    def test_real_producer_reports_are_never_called_incomplete(self):
        fixtures = sorted(p for p in (ROOT / "tests/fixtures").rglob("*") if p.suffix in (".info", ".xml"))
        self.assertGreater(len(fixtures), 25)
        for path in fixtures:
            with self.subTest(path=path.name):
                self.assertEqual(coverwhy.read_profile(path).incomplete, ())


class Gates(Case):
    def test_late_records_are_still_gated(self):
        for side, hits in (("base", 1), ("head", 0)):
            self.put(f"{side}/web/l.info", lcov(hits, "#" + "x" * 9000 + "\n"))
        self.assertEqual(self.run_cli("base", "head", "--max-drop-pp", "0").returncode, 1)

    def test_head_file_that_is_no_longer_a_report_fails(self):
        for name, junk in (("web/l.info", "nothing here\n"), ("web/c.xml", "<html/>"),
                           ("web/c.xml", '<coverage clover="3"><project/></coverage>')):
            with self.subTest(name=name, junk=junk):
                self.put("base/ok" + name[-5:], good_text(name))
                self.put("head/ok" + name[-5:], good_text(name))
                self.put("base/" + name, good_text(name))
                self.put("head/" + name, junk)
                result = self.run_cli("base", "head", "--max-drop-pp", "0")
                self.assertEqual(result.returncode, 1, result.stderr)
                (self.tmp / "base" / name).unlink()
                (self.tmp / "head" / name).unlink()

    def test_base_file_that_is_not_a_report_is_named(self):
        self.put("base/ok.info", lcov(1))
        self.put("head/ok.info", lcov(1))
        self.put("base/x.info", "nothing\n")
        self.put("head/x.info", lcov(0))
        result = self.run_cli("base", "head", "--max-drop-pp", "0")
        self.assertIn("could not compare 1 report(s) whose base file is not a coverage report: 'x.info'", result.stderr)

    def test_pair_gate_warns_when_files_are_missing_in_head(self):
        base = self.put("b.info", lcov(1, files=("a.js", "b.js")))
        head = self.put("h.info", lcov(1))
        result = self.run_cli(base, head, "--max-drop-pp", "0")
        self.assertEqual(result.returncode, 0)
        self.assertIn("1 file(s) that are only in the base report", result.stderr)
        self.assertEqual(self.run_cli(base, head).stderr, "")
        self.assertEqual(self.run_cli(base, head, "--max-drop-pp", "0", "--strict-scope").returncode, 1)

    def test_action_summary_says_what_a_passing_gate_did_not_check(self):
        base = self.put("b.info", lcov(1, files=("a.js", "b.js")))
        head = self.put("h.info", lcov(1))
        for before, expected in ((base, "1 file(s) that are only in the base report"),
                                 (head, "Matching file lists do not show that every CI shard or test ran")):
            env = {k: v for k, v in os.environ.items() if not k.startswith("COVER_")}
            summary = self.tmp / "s.md"
            summary.write_text("")
            env.update(COVER_BASE=str(before), COVER_HEAD=str(head), COVER_MAX_DROP_PP="0",
                       GITHUB_STEP_SUMMARY=str(summary), GITHUB_OUTPUT=str(self.tmp / "o"))
            result = subprocess.run([sys.executable, "-B", str(ROOT / "summary.py")], env=env,
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(expected, summary.read_text(encoding="utf-8"))

    def test_runner_commands_in_names_are_neutralised_in_logs(self):
        name = "##[set-output name=x;]1"
        base, head = self.put("b.info", lcov(1, files=(name,))), self.put("h.info", lcov(0, files=(name,)))
        for flags in ((), ("--explain",), ("--by-package",), ("--json",)):
            result = self.run_cli(base, head, *flags)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn("##[", result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["files"][0]["file"], name)

    def test_legacy_console_encoding_does_not_crash(self):
        base = self.put("b.info", lcov(1, files=("src/\u65e5\u672c.js",)))
        head = self.put("h.info", lcov(0, files=("src/\u65e5\u672c.js",)))
        result = subprocess.run([sys.executable, "-B", str(ROOT / "coverwhy.py"), str(base), str(head), "--explain"],
                                env=dict(os.environ, PYTHONIOENCODING="cp1252"), capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"src/\\u65e5\\u672c.js", result.stdout)


if __name__ == "__main__":
    unittest.main()
