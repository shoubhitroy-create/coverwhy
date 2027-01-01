"""Reports from real producers that 0.7.0 rejected or miscounted."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import cobertura
import coverwhy
import lcov

FIXTURES = Path(__file__).parent / "tests" / "fixtures" / "v071"


def counts(profile):
    return (sum(c for c, _ in profile.files.values()), sum(n for _, n in profile.files.values()))


def run(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = coverwhy.main([str(a) for a in args])
        except SystemExit as exit_:
            code = exit_.code
    return code, out.getvalue(), err.getvalue()


class FixtureTests(unittest.TestCase):
    def test_totals_match_the_producers(self):
        expected = {
            "coveragepy-6.5.0-empty-module.info": (4, 4),
            "coveragepy-7.6.1-empty-module.info": (4, 4),
            "coveragepy-7.13.0-empty-module.json": (4, 4),
            "coveragepy-7.18.0-two-roots-mask.xml": (4, 5),
            "coveragepy-7.18.0-two-roots-package-depth.xml": (10, 11),
            # Lists 6 of the 11 lines it totals; checked in ProducerGapTests.
            "coveragepy-7.17.0-two-roots-dropped.cobertura": (6, 6),
            "pytest-cov-7.1.0-two-roots-base.xml": (16, 19),
            "pytest-cov-7.1.0-two-roots-head.xml": (17, 23),
            "node-22.24.0-test.info": (20, 27),
        }
        self.assertEqual(sorted(p.name for p in FIXTURES.iterdir() if p.suffix != ".md"), sorted(expected))
        for name, pair in expected.items():
            with self.subTest(name):
                profile = coverwhy.read_profile(FIXTURES / name)
                self.assertEqual(counts(profile), pair)
                if "dropped" not in name:
                    self.assertEqual(profile.incomplete, ())

    def test_two_roots_gate_fails(self):
        path = FIXTURES / "coveragepy-7.18.0-two-roots-mask.xml"
        code, out, err = run(path, "--min-coverage", "100")
        self.assertEqual(code, 1)
        self.assertIn("2 files share the name 'util.py'", out)
        self.assertIn("80.00% (4/5)", err)

    def test_two_roots_pair(self):
        code, out, _ = run(FIXTURES / "pytest-cov-7.1.0-two-roots-base.xml",
                           FIXTURES / "pytest-cov-7.1.0-two-roots-head.xml", "--json", "--max-drop-pp", "1")
        report = json.loads(out)
        self.assertEqual((code, report["before"], report["after"]), (1, [16, 19], [17, 23]))


def coverage_json(version, executed=(0,), missing=(), excluded=()):
    entry = {"executed_lines": list(executed), "missing_lines": list(missing), "excluded_lines": list(excluded)}
    other = {"executed_lines": [1], "missing_lines": [], "excluded_lines": []}
    return json.dumps({"meta": {"format": 3, "version": version}, "files": {"e.py": entry, "m.py": other}})


class LineZeroJsonTests(unittest.TestCase):
    def test_legacy_executed_zero_is_dropped(self):
        for version in ("6.5.0", "7.13.0", "7.13.1b1"):
            with self.subTest(version):
                self.assertEqual(coverwhy.parse_coverage_py_json(coverage_json(version)).files["e.py"], (0, 0))

    def test_line_zero_stays_an_error_elsewhere(self):
        cases = [coverage_json("7.13.1"), coverage_json("7.18.0"),
                 coverage_json("7.13.0", executed=(), missing=(0,)),
                 coverage_json("7.13.0", executed=(), excluded=(0,)),
                 coverage_json("7.13.0", executed=(0, 0)),
                 coverage_json("7.13.0", executed=(-1,))]
        for text in cases:
            with self.subTest(text[:120]), self.assertRaisesRegex(ValueError, "line number"):
                coverwhy.parse_coverage_py_json(text)


SUM = "1B2M2Y8AsgTpgAmY7PhCfg"


def section(*records, path="e.py"):
    return "".join(f"{r}\n" for r in (f"SF:{path}", *records, "end_of_record"))


OTHER = section("DA:1,1", path="m.py")


class LineZeroLcovTests(unittest.TestCase):
    def test_skipped_with_consistent_summaries(self):
        for lf, lh in ((0, 0), (0, 1), (1, 1)):
            with self.subTest(lf=lf, lh=lh):
                profile = lcov.parse_lcov(section(f"DA:0,1,{SUM}", f"LF:{lf}", f"LH:{lh}") + OTHER)
                self.assertEqual(profile.files, {"e.py": (0, 0), "m.py": (1, 1)})
                self.assertEqual(profile.incomplete, ())
                self.assertEqual(len(profile.notes), 1)
                self.assertIn("DA:0", profile.notes[0])

    def test_other_shapes_stay_errors(self):
        for records in (["DA:0,1"], [f"DA:0,0,{SUM}"], ["DA:0,1,x"], [f"DA:00,1,{SUM}"], [f"DA:-1,1,{SUM}"],
                        [f"DA:0,1,{SUM}", "DA:1,1"], ["DA:1,1", f"DA:0,1,{SUM}"]):
            with self.subTest(records), self.assertRaisesRegex(ValueError, "DA"):
                lcov.parse_lcov(section(*records) + OTHER)

    def test_declared_lines_still_checked(self):
        with self.assertRaisesRegex(ValueError, "no DA records"):
            lcov.parse_lcov(section(f"DA:0,1,{SUM}", "LF:3", "LH:0") + OTHER)


def klass(lines, name="u.py", filename="u.py"):
    body = "".join(f'<line number="{n}" hits="{h}"/>' for n, h in lines)
    return f'<class name="{name}" filename="{filename}"><lines>{body}</lines></class>'


def report(classes, valid=None, covered=None, sources=2, sources_last=False):
    totals = "" if valid is None else f' lines-valid="{valid}" lines-covered="{covered}"'
    roots = "<sources>" + "".join(f"<source>/r{i}</source>" for i in range(sources)) + "</sources>"
    packages = f'<packages><package name="."><classes>{"".join(classes)}</classes></package></packages>'
    body = packages + roots if sources_last else roots + packages
    return f"<coverage{totals}>{body}</coverage>".encode()


TWO = [klass([(1, 1), (2, 1)]), klass([(1, 1), (2, 0)])]


class SharedNameTests(unittest.TestCase):
    def test_separate_totals_are_used_when_the_root_states_them(self):
        profile = cobertura.parse_cobertura(report(TWO, 4, 3))
        self.assertEqual((profile.files, profile.incomplete), ({"u.py": (3, 4)}, ()))

    def test_merge_is_kept_when_the_root_states_it(self):
        profile = cobertura.parse_cobertura(report(TWO, 2, 2))
        self.assertEqual((profile.files, profile.incomplete), ({"u.py": (2, 2)}, ()))

    def test_undecidable_totals_fail_closed(self):
        cases = [report(TWO), report(TWO, 9, 9), report(TWO, 4, 2), report(TWO, "x", "y"),
                 report(TWO, 4, 3, sources_last=True),
                 report([*TWO, klass([(7, 1)], name="Inner")], 5, 4)]
        for data in cases:
            with self.subTest(data[:80]):
                profile = cobertura.parse_cobertura(data)
                self.assertEqual([name for name, _ in profile.incomplete], ["u.py"])

    def test_disjoint_lines_are_exact_either_way(self):
        data = report([klass([(1, 1)]), klass([(5, 0)])])
        self.assertEqual(cobertura.parse_cobertura(data).incomplete, ())

    def test_one_root_and_consistent_type_named_classes_merge_as_before(self):
        typed = [klass([(1, 1), (2, 1)], "p.U", "p/U.java"), klass([(1, 1), (2, 0)], "p.U", "p/U.java")]
        inner = [klass([(1, 1)], "p.U", "p/U.java"), klass([(1, 1)], "p.U$1", "p/U.java")]
        for data in (report(TWO, 4, 3, sources=1), report(typed, 2, 2), report(inner, 1, 1)):
            with self.subTest(data[:80]):
                self.assertEqual(cobertura.parse_cobertura(data).incomplete, ())
        self.assertEqual(cobertura.parse_cobertura(report(typed, 2, 2)).files, {"p/U.java": (2, 2)})
        # Type names don't disambiguate a shared filename across roots. When
        # explicit summary counts conflict with the union, preserve the
        # observed records but never let them pass a strict threshold.
        for data, expected in ((report(typed, 4, 3), (2, 2)), (report(inner, 2, 2), (1, 1))):
            with self.subTest(data[:80]):
                profile = cobertura.parse_cobertura(data)
                self.assertEqual(profile.files, {"p/U.java": expected})
                self.assertEqual([name for name, _ in profile.incomplete], ["p/U.java"])

    def test_exclude_lifts_the_failure(self):
        other = klass([(1, 1)], "k.py", "k.py")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "c.xml"
            path.write_bytes(report([*TWO, other]))
            self.assertEqual(run(path, "--min-coverage", "50")[0], 1)
            self.assertEqual(run(path, path, "--max-drop-pp", "0")[0], 1)
            self.assertEqual(run(path, "--min-coverage", "50", "--exclude", "u.py")[0], 0)


class Utf16Tests(unittest.TestCase):
    def test_encoding_is_named(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, text, fmt in (("a.info", OTHER, "auto"), ("a.info", OTHER, "lcov"),
                                    ("a.json", "{}", "coverage-py"), ("a.out", "mode: set\n", "go")):
                path = Path(tmp) / name
                path.write_bytes(text.encode("utf-16"))
                with self.subTest(name=name, fmt=fmt), self.assertRaisesRegex(ValueError, "UTF-16"):
                    coverwhy.read_profile(path, fmt=fmt)

    def test_utf16_xml_is_still_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "c.xml"
            path.write_bytes(report(TWO, 4, 3).decode().encode("utf-16"))
            self.assertEqual(counts(coverwhy.read_profile(path)), (3, 4))


class ProducerGapTests(unittest.TestCase):
    def test_package_depth_gate(self):
        path = FIXTURES / "coveragepy-7.18.0-two-roots-package-depth.xml"
        code, _, err = run(path, "--min-coverage", "100")
        self.assertEqual(code, 1)
        self.assertIn("90.91% (10/11)", err)

    def test_dropped_class_fails_closed(self):
        path = FIXTURES / "coveragepy-7.17.0-two-roots-dropped.cobertura"
        code, _, err = run(path, "--min-coverage", "95")
        self.assertEqual(code, 1)
        self.assertEqual(err.count("report is incomplete"), 1)
        self.assertIn("coverage.py 7.18+", err)
        self.assertEqual(run(path, path, "--max-drop-pp", "0")[0], 1)
        self.assertEqual(run(path)[0], 0)

    def test_one_reason_for_many_files(self):
        classes = [klass([(1, 1)], f"{n}.py", f"{n}.py") for n in "abcdefg"]
        profile = cobertura.parse_cobertura(report(classes, 9, 8))
        self.assertEqual(len(profile.incomplete), 7)
        self.assertEqual(len({reason for _, reason in profile.incomplete}), 1)
        self.assertEqual(len(coverwhy.inspect_profile(profile)["incomplete"]["head"]), 1)
        late = cobertura.parse_cobertura(report(classes, 9, 8, sources_last=True))
        self.assertEqual(len(late.incomplete), 7)

    def test_what_does_not_count_as_loss(self):
        named = [klass([(1, 1)], "a.py", "a.py")]
        typed = [klass([(1, 1)], "p.A", "p/A.java")]
        for data in (report(named, 1, 0), report(named, 0, 0), report(named, 1, 9), report(named),
                     report(named, "x", "y"), report(named, 9, 8, sources=1), report(typed, 9, 8)):
            with self.subTest(data[:90]):
                self.assertEqual(cobertura.parse_cobertura(data).incomplete, ())

    def test_single_root_missing_rows_requires_corroborated_numerator(self):
        named = [klass([(1, 1)], "a.py", "a.py")]
        for source_count in (0, 1):
            for declared in (None, "x", "1.0", "-1", 0, 2, 8, 1):
                with self.subTest(sources=source_count, declared=declared):
                    data = report(named, 9, declared, sources=source_count)
                    if declared is None:
                        data = data.replace(b' lines-covered="None"', b'')
                    profile = cobertura.parse_cobertura(data)
                    self.assertEqual(counts(profile), (1, 1))
                    self.assertEqual(bool(profile.incomplete), declared == 1)
                    self.assertTrue(any("lines-valid" in note for note in profile.notes))
        # The corroborated count can legitimately be zero.
        missed = [klass([(1, 0)], "a.py", "a.py")]
        self.assertTrue(cobertura.parse_cobertura(report(missed, 2, 0, sources=1)).incomplete)

    def test_excluding_the_listed_file_lifts_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "c.xml"
            path.write_bytes(report([klass([(1, 1)], "a.py", "a.py"),
                                     klass([(1, 1)], "p.B", "p/B.java")], 5, 5))
            self.assertEqual(run(path, "--min-coverage", "50")[0], 1)
            self.assertEqual(run(path, "--min-coverage", "50", "--exclude", "a.py")[0], 0)


PIPED = {
    "go": ("go", "mode: set\na.go:1.1,2.2 1 1\n"),
    "py": ("coverage-py", '{"meta":{"format":3,"version":"7.18.0"},'
                          '"files":{"a":{"executed_lines":[1],"missing_lines":[]}}}'),
    "lcov": ("lcov", "SF:a\nDA:1,1\nend_of_record\n"),
    "cobertura": ("cobertura", '<coverage><packages><package><classes><class filename="a"><lines>'
                               '<line number="1" hits="1"/></lines></class></classes></package></packages></coverage>'),
}


@unittest.skipUnless(hasattr(os, "mkfifo"), "needs POSIX named pipes")
class PipeTests(unittest.TestCase):
    def read_fifo(self, data, fmt):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "pipe")
            os.mkfifo(path)

            def feed():
                with contextlib.suppress(BrokenPipeError), open(path, "wb") as stream:
                    stream.write(data)

            result = []

            def read():
                try:
                    result.append(coverwhy.read_profile(path, fmt=fmt))
                except ValueError as error:
                    result.append(error)

            # A second open of the pipe would block for ever, so give up on it after a while.
            writer = threading.Thread(target=feed, daemon=True)
            reader = threading.Thread(target=read, daemon=True)
            writer.start()
            reader.start()
            reader.join(10)
            self.assertTrue(result, "read_profile blocked on a pipe")
            writer.join(10)
            return result[0]

    def test_every_format_from_a_fifo(self):
        for name, (fmt, text) in PIPED.items():
            for chosen in ("auto", fmt):
                for encoding in ("utf-8", "utf-8-sig"):
                    with self.subTest(name=name, fmt=chosen, encoding=encoding):
                        profile = self.read_fifo(text.encode(encoding), chosen)
                        self.assertEqual(counts(profile), (1, 1))
                        self.assertEqual(profile.format, fmt)

    def test_large_report_and_utf16(self):
        text = "".join(f"SF:f{i}\nDA:1,1\nend_of_record\n" for i in range(20000))
        self.assertEqual(counts(self.read_fifo(text.encode(), "auto")), (20000, 20000))
        self.assertEqual(counts(self.read_fifo(PIPED["cobertura"][1].encode("utf-16"), "auto")), (1, 1))
        self.assertIn("UTF-16", str(self.read_fifo(PIPED["lcov"][1].encode("utf-16"), "auto")))

    def test_size_cap_only_where_files_have_one(self):
        with mock.patch.object(coverwhy, "MAX_REPORT_BYTES", 8), mock.patch.object(cobertura, "MAX_BYTES", 8):
            for name, (fmt, text) in PIPED.items():
                for chosen in ("auto", fmt):
                    with self.subTest(name=name, fmt=chosen):
                        result = self.read_fifo(text.encode(), chosen)
                        if name in ("lcov", "cobertura"):
                            self.assertRegex(str(result), "exceeds")
                        else:
                            self.assertEqual(counts(result), (1, 1))

    def test_dev_stdin(self):
        if not os.path.exists("/dev/stdin"):
            self.skipTest("no /dev/stdin")
        script = str(Path(coverwhy.__file__))
        for name, (fmt, text) in PIPED.items():
            for chosen in ("auto", fmt):
                with self.subTest(name=name, fmt=chosen):
                    done = subprocess.run([sys.executable, script, "/dev/stdin", "--format", chosen],
                                          input=text.encode(), capture_output=True, timeout=30)
                    self.assertEqual(done.returncode, 0, done.stderr)
                    self.assertIn(b"Total: 1/1", done.stdout)


class PipedInput(unittest.TestCase):
    @unittest.skipUnless(hasattr(os, "mkfifo"), "needs named pipes")
    def test_encoding_check_does_not_consume_a_pipe(self):
        with tempfile.TemporaryDirectory() as folder:
            pipe = os.path.join(folder, "report.out")
            os.mkfifo(pipe)
            data = (Path(__file__).parent / "examples" / "base.out").read_bytes()
            writer = threading.Thread(target=lambda: Path(pipe).write_bytes(data), daemon=True)
            writer.start()
            profile = coverwhy.read_profile(pipe, fmt="go")
            writer.join(10)
        self.assertEqual(profile, coverwhy.read_profile(Path(__file__).parent / "examples" / "base.out", fmt="go"))


if __name__ == "__main__":
    unittest.main()
