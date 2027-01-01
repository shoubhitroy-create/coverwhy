"""Incomplete reports must not pass a gate silently, and LCOV must be recognised by content."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
import xml.etree.ElementTree as ET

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
        checked = 0
        for path in fixtures:
            with self.subTest(path=path.relative_to(ROOT).as_posix()):
                # The mixed fixture corpus now also includes native JaCoCo
                # XML. Its report root is not Cobertura's coverage root.
                # It is checked separately through its explicit native reader.
                if path.suffix == ".xml":
                    producer = ET.parse(path).getroot().tag
                    if producer == "report":
                        continue
                    self.assertEqual(producer, "coverage")
                profile = coverwhy.read_profile(path)
                self.assertEqual(profile.format, "lcov" if path.suffix == ".info" else "cobertura")
                checked += 1
                if path.parent == ROOT / "tests/fixtures/diagnosis-integrity" and path.name in ("base.xml", "head.xml"):
                    # These genuine old-producer reports intentionally omit a same-named file.
                    self.assertTrue(profile.incomplete)
                else:
                    self.assertEqual(profile.incomplete, ())
        self.assertGreater(checked, 25)

    def test_native_jacoco_xml_fixtures_follow_explicit_report_routes(self):
        from coverwhy_java_line_profiles import parse_java_line_profile
        from coverwhy_jacoco_group_aliases import analyze

        fixtures = ROOT / "tests/fixtures"
        native = {p.relative_to(fixtures).as_posix(): p
                  for p in fixtures.rglob("*.xml") if ET.parse(p).getroot().tag == "report"}
        # Independently known native report-level line counts. The grouped
        # display labels with spaces use the checked-in caller alias map.
        expected = {
            "ingest-native-extensions/native-jacoco-grouped.xml": (10, 14),
            "jacoco-display-aliases/native-display-groups.xml": (8, 12),
            "jacoco-display-aliases/native-display-groups-head.xml": (10, 12),
            "jacoco-display-aliases/native-display-groups-expanded.xml": (10, 13),
            "jacoco-display-aliases/native-display-groups-one.xml": (5, 6),
            "jacoco-portfolio-shipping/base.xml": (9, 13),
            "jacoco-portfolio-shipping/head.xml": (11, 13),
        }
        self.assertEqual(set(native), set(expected))
        for relative, path in sorted(native.items()):
            with self.subTest(path=relative):
                raw = path.read_bytes()
                line_counter = ET.fromstring(raw).find("counter[@type='LINE']")
                self.assertIsNotNone(line_counter)
                covered = int(line_counter.attrib["covered"])
                measured = covered + int(line_counter.attrib["missed"])
                self.assertEqual((covered, measured), expected[relative])
                if path.parent.name == "jacoco-display-aliases":
                    mapping = json.loads((path.parent / "mapping.json").read_bytes())
                    if path.name == "native-display-groups-one.xml":
                        mapping["groups"] = [g for g in mapping["groups"] if g["display"][0] == "Billing Core"]
                    result = analyze(raw, json.dumps(mapping).encode("utf-8"))
                    self.assertEqual(result["totals"]["lines"],
                                     {"covered": covered, "measured": measured, "status": "observed"})
                    self.assertTrue(result["advisory_only"])
                    self.assertFalse(result["policy_evaluated"])
                else:
                    result = parse_java_line_profile(raw, "jacoco", grouped_paths=True)
                    self.assertEqual(result.profile.format, "jacoco")
                    self.assertEqual(result.profile.incomplete, ())
                    self.assertEqual(result.profile.notes, ())
                    self.assertFalse(result.uncertain)
                    self.assertEqual((sum(c for c, _ in result.profile.files.values()),
                                      sum(n for _, n in result.profile.files.values())), expected[relative])


class Gates(Case):
    def test_unique_file_named_single_root_report_cannot_hide_declared_missing_lines(self):
        native = ROOT / "tests/fixtures/cobertura/coveragepy.xml"
        original = coverwhy.read_profile(native)
        self.assertEqual(sum(n for _, n in original.files.values()), 10)
        self.assertEqual(original.incomplete, ())
        xml = ET.fromstring(native.read_bytes())
        self.assertEqual(xml.get("lines-valid"), "10")
        dropped = []
        for lines in xml.findall(".//class/lines"):
            for row in list(lines):
                if row.get("hits") == "0":
                    dropped.append(row.get("number"))
                    lines.remove(row)
        self.assertEqual(dropped, ["8", "12"])
        head = self.tmp / "reduced.xml"
        head.write_bytes(ET.tostring(xml, encoding="utf-8"))
        profile = coverwhy.read_profile(head)
        self.assertEqual(sum(n for _, n in profile.files.values()), 8)
        self.assertEqual(sum(c for c, _ in profile.files.values()), 8)
        self.assertTrue(profile.incomplete)
        self.assertIn("lines-valid declares 10 lines but only 8", profile.incomplete[0][1])
        for args in ((head, "--min-coverage", "100"),
                     (native, head, "--strict-scope", "--min-coverage", "100", "--max-drop-pp", "0")):
            result = self.run_cli(*args, "--json")
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn("coverage records may be missing", result.stderr)
            data = json.loads(result.stdout)
            self.assertEqual(data.get("total", data.get("after")), [8, 8])
            self.assertTrue(data.get("incomplete"))
        # A producer with several classes/instances per physical source line
        # can legitimately declare a different root denominator. Do not
        # apply the file-named, unique class assumption to linked Coverlet.
        linked = ROOT / "tests/fixtures/cobertura/producers/coverlet-linked.xml"
        self.assertEqual(coverwhy.read_profile(linked).incomplete, ())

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
        for encoding, expected in (
            ("cp1252", b"src/\\u65e5\\u672c.js"),
            ("cp1252:surrogateescape", b"src/\\u65e5\\u672c.js"),
            ("cp1252:replace", b"src/??.js"),
            ("cp1252:ignore", b"src/.js"),
            ("utf-8:surrogateescape", "src/日本.js".encode("utf-8")),
        ):
            with self.subTest(encoding=encoding):
                result = subprocess.run([sys.executable, "-B", str(ROOT / "coverwhy.py"),
                                         str(base), str(head), "--explain"],
                                        env=dict(os.environ, PYTHONIOENCODING=encoding), capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(expected, result.stdout)

    def test_combined_diagnosis_on_legacy_pipe_preserves_outputs_and_gate(self):
        base = self.put("base report.out", GO.replace(" 1 1", " 2 1") + "f.go:3.1,4.2 2 0\n")
        head = self.put("head report.out", base.read_text(encoding="utf-8"))
        before = self.put("base tests.xml",
                          '<testsuite name="suite"><testcase classname="test" name="café 東京"/></testsuite>')
        after = self.put("head tests.xml", '<testsuite name="suite"><testcase classname="test" '
                         'name="café 東京"><failure/></testcase></testsuite>')
        page = self.tmp / "verdict.html"
        args = [sys.executable, "-B", str(ROOT / "coverwhy.py"), str(base), str(head), "--tests",
                str(before), str(after), "--explain"]

        def invoke(encoding, *flags):
            return subprocess.run([*args, *flags], env=dict(os.environ, PYTHONIOENCODING=encoding),
                                  capture_output=True, timeout=30)

        legacy = "cp1252:surrogateescape"
        for encoding, identity in (
            (legacy, b"caf\xe9 \\u6771\\u4eac"),
            ("utf-8:surrogateescape", "café 東京".encode("utf-8")),
        ):
            with self.subTest(encoding=encoding):
                for threshold, expected in (("50", 0), ("50.01", 1)):
                    with self.subTest(threshold=threshold):
                        result = invoke(encoding, "--min-coverage", threshold)
                        self.assertEqual(result.returncode, expected, result.stderr)
                        self.assertIn(b"Diagnosis [caution]:", result.stdout)
                        self.assertIn(identity, result.stdout)
                        self.assertEqual(b"Threshold failed:" in result.stderr, bool(expected))
                        self.assertNotIn(b"Traceback", result.stderr)

        outputs = []
        for encoding in (legacy, "utf-8:surrogateescape"):
            result = invoke(encoding, "--json", "--html", str(page))
            self.assertEqual(result.returncode, 0, result.stderr)
            data = json.loads(result.stdout)
            self.assertEqual(data["before"], data["after"])
            self.assertEqual(data["before"], [2, 4])
            self.assertEqual(data["test_health"]["changes"][0]["identity"]["name"], "café 東京")
            self.assertIn("do not show what caused", data["diagnosis"]["limits"])
            html = page.read_bytes()
            self.assertIn("café 東京".encode("utf-8"), html)
            outputs.append((result.stdout, html))
        self.assertEqual(*outputs)


if __name__ == "__main__":
    unittest.main()
