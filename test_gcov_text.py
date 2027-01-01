"""Offline plain gcov adapter regression and native producer oracles."""
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

import coverwhy_gcov as raw

ROOT = Path(__file__).resolve().parent
SECRET = "PRIVATE_SOURCE_SENTINEL"


def fixture(source="src/demo.cpp", data="demo.gcda", runs="2"):
    return (f"        -:    0:Source:{source}\n"
            f"        -:    0:Data:{data}\n"
            f"        -:    0:Runs:{runs}\n"
            "        -:    0:Graph:demo.gcno\n"
            f"        -:    0:Working directory:/tmp/{SECRET}\n"
            "        -:    0:Programs:1\n"
            f"        -:    1:// {SECRET}: a colon in source text\n"
            "       1*:    2:int x = condition ? 1 : 2;\n"
            "    #####:    3:missed();\n"
            "    =====:    4:exception_only();\n"
            "        2:    5:std::cout << x;\n").encode()


class GcovCLI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, name, content):
        file = self.root / name
        file.write_bytes(content)
        return str(file)

    def cli(self, base, head, expected=0):
        args = [sys.executable, "-B", "-m", "coverwhy_gcov"]
        for side, paths in (("--base", base), ("--head", head)):
            for path in paths:
                args.extend((side, str(path)))
        result = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        self.assertNotIn(SECRET, result.stdout + result.stderr)
        self.assertNotIn("##[", result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        if expected == 0:
            return json.loads(result.stdout)
        self.assertEqual(result.stdout, "")
        return result.stderr

    def test_source_workflow_marker_is_escaped_without_changing_identity(self):
        source = "src/##[warning]COVERWHY_LOCAL_ONLY_GCOV_PROBE.c"
        before = self.write("base.gcov", fixture(source=source))
        after = self.write("head.gcov", fixture(source=source).replace(b"#####", b"    1"))
        result = self.cli([before], [after])
        self.assertEqual(result["line_execution_detail"][0]["source"], source)
        self.assertEqual(result["files"][0]["file"], source)

    def test_plain_marker_semantics_and_crlf(self):
        observed = raw.parse_gcov(fixture().replace(b"\n", b"\r\n"))
        self.assertEqual(observed, raw.Observation("src/demo.cpp", 2, 4, 1, 1, 5, True))
        # Preserve source metadata literally, including Windows drive colons.
        self.assertEqual(raw.parse_gcov(fixture(source=r"C:\work\demo.cpp")).source, r"C:\work\demo.cpp")

    def test_source_only_native_multi_object_metadata_remains_unattested(self):
        data = b"\n".join(line for line in fixture().split(b"\n")
                          if b":    0:" not in line or b"Source:" in line)
        self.assertFalse(raw.parse_gcov(data).run_metadata_present)
        base = self.write("combined.gcov", data)
        head = self.write("single.gcov", fixture())
        report = self.cli([base], [head])
        self.assertEqual(report["before"], report["after"])
        self.assertEqual((report["source_only_reports_before"], report["source_only_reports_after"]), (1, 0))
        self.assertFalse(report["line_execution_detail"][0]["before"]["run_metadata_present"])
        self.assertFalse(report["report_completeness_verified"])

    def test_changed_partial_evidence_does_not_invent_coverage_change(self):
        base = self.write("base.gcov", fixture())
        head = self.write("head.gcov", fixture().replace(b"1*:    2", b" 1:    2"))
        result = self.cli([base], [head])
        self.assertEqual(result["format"], "gcov-text")
        self.assertEqual(result["status"], "observed_only")
        self.assertEqual(result["unit"], "observed physical source-line rows")
        self.assertEqual(result["metric"], "Observed plain GNU gcov text executed physical source-line rows")
        self.assertFalse(result["native_summary_parity_established"])
        self.assertEqual(result["before"], [2, 4])
        self.assertEqual(result["after"], [2, 4])
        self.assertEqual(result["delta_pp"], 0)
        self.assertEqual((result["partial_lines_before"], result["partial_lines_after"]), (1, 0))
        self.assertEqual(result["line_execution_detail"][0]["before"]["exceptional_unexecuted"], 1)
        self.assertFalse(result["report_completeness_verified"] or result["report_provenance_verified"])
        self.assertNotIn("gate", result)

    def test_explicit_collection_missing_source_is_not_observed_zero(self):
        a = self.write("a.gcov", fixture(source="a.c"))
        b = self.write("b.gcov", fixture(source="b.c").replace(b"1*:    2", b"#####:    2"))
        head = self.write("head.gcov", fixture(source="a.c"))
        result = self.cli([a, b], [head])
        self.assertEqual(result["before"], [3, 8])
        self.assertEqual(result["after"], [2, 4])
        self.assertTrue(result["denominator_shrank"] and result["scope_changed"])
        self.assertEqual(result["coverage_fraction_direction"], "up")
        self.assertEqual(result["covered_line_delta"], -1)
        missing = next(row for row in result["line_execution_detail"] if row["source"] == "b.c")
        self.assertIsNone(missing["after"])

    def test_reject_missing_data_malformed_counts_and_detail_dialects(self):
        original = fixture()
        valid = self.write("valid.gcov", original)
        samples = (
            b"", original[:-1], original.replace(b"Runs:2", b"Runs:0"),
            original.replace(b"Data:demo.gcda", b"Data:-"),
            original.replace(b"Graph:demo.gcno", b"Graph:-"),
            original.replace(b"        -:    0:Graph:demo.gcno\n", b""),
            original.replace(b"        -:    0:Runs:2\n", b""),
            original.replace(b"Source:src/demo.cpp", b"Source:../"),
            original.replace(b"        -:    0:Source:src/demo.cpp\n", b""),
            original.replace(b"Runs:2", b"Runs:2\n        -: 0:Runs:2"),
            original.replace(b"Programs:1", b"FutureHeader:1"),
            original.replace(b"Runs:2", b"Runs:two"),
            original.replace(b"1*:    2", b"0*:    2"),
            original.replace(b"1*:    2", b"1k:    2"),
            original.replace(b"1*:    2", b"-1:    2"),
            original.replace(b"1*:    2", b"18446744073709551616:    2"),
            original.replace(b"1*:    2", b"$$$$$:    2"),
            original.replace(b"1*:    2", b"\x1b[31m1:    2"),
            original.replace(b"=====", b"===="),
            original.replace(b"3:missed", b"2:missed"),
            original.replace(b"3:missed", b"4:missed"),
            original.replace(b"3:missed", b"500001:missed"),
            original + b"        -: 0:Source:other.c\n",
            original + b"branch 1 taken 50%\n",
            original + b"        1:    5-block  0\n",
            original + b"------------------\ntemplate<int>::f():\n        1:    2:detail\n",
            original.replace(b"Source:src/demo.cpp", b"Source:\xff"),
            original.replace(b"Source:src/demo.cpp", b"Source:\x1b[31m"),
            b"-:0:Source:x.c\n-:0:Graph:x.gcno\n-:0:Data:x.gcda\n-:0:Runs:1\n",
        )
        for index, data in enumerate(samples):
            with self.subTest(index=index):
                bad = self.write(f"invalid-{index}.gcov", data)
                self.cli([valid], [bad], expected=2)

    def test_duplicate_source_and_lexical_alias_fail_closed(self):
        a = self.write("a.gcov", fixture(source="src/a.c"))
        alias = self.write("alias.gcov", fixture(source="./src/a.c"))
        b = self.write("b.gcov", fixture(source="src/a.c"))
        for duplicate in (a, alias, b):
            self.assertIn("duplicate or lexically aliased", self.cli([a, duplicate], [a], expected=2))
        # Different source name in the two observations is never inferred to match.
        result = self.cli([a], [alias])
        self.assertTrue(result["scope_changed"])
        self.assertEqual({row["scope"] for row in result["files"]}, {"base-only", "head-only"})

    def test_unmeasured_collection_invalid_and_oversized_input_rejected(self):
        valid = self.write("valid.gcov", fixture())
        unmeasured = self.write("noncode.gcov", fixture().replace(b"1*:    2", b" -:    2")
                                .replace(b"#####", b"    -").replace(b"=====", b"    -")
                                .replace(b"2:    5", b"-:    5"))
        self.assertIn("no measured", self.cli([valid], [unmeasured], expected=2))
        large = self.root / "oversized.gcov"
        with large.open("wb") as stream:
            stream.truncate(raw.MAX_FILE_BYTES + 1)
        self.cli([valid], [large], expected=2)
        self.cli([valid] * (raw.MAX_FILES+1), [valid], expected=2)

    def test_linked_and_missing_input_rejected(self):
        valid = self.write("valid.gcov", fixture())
        self.cli([valid], [self.root / (SECRET + ".gcov")], expected=2)
        link = self.root / "link.gcov"
        try:
            link.symlink_to(valid)
        except (OSError, NotImplementedError):
            return
        self.cli([valid], [link], expected=2)

    def test_completeness_never_inferred_from_cleanly_truncated_tail(self):
        valid = self.write("valid.gcov", fixture())
        truncated = self.write("truncated.gcov", fixture().rsplit(b"\n", 2)[0] + b"\n")
        result = self.cli([valid], [truncated])
        self.assertFalse(result["report_completeness_verified"])
        self.assertEqual(result["status"], "observed_only")


@unittest.skipUnless(all(shutil.which(command) for command in ("gcc", "g++", "gcov")), "native GCC/gcov tools unavailable")
class NativeGcov(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        version = self.run_tool("gcov", "--version")
        if not version.startswith("gcov"):
            self.skipTest("GNU gcov unavailable")

    def run_tool(self, *args):
        env = {**os.environ, "LC_ALL": "C"}
        result = subprocess.run(args, cwd=self.root, env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, f"{args}: {result.stderr}")
        return result.stdout

    @staticmethod
    def native_summary(stdout):
        # Independent oracle: gcov reports executed percentage and exact number
        # of lines. Our small fixtures have unique integer numerator at 2dp.
        match = re.findall(r"^Lines executed:([0-9.]+)% of ([0-9]+)$", stdout, re.MULTILINE)
        if not match:
            raise AssertionError("missing native line summary")
        return [(int(round(Decimal(pct) * int(total) / 100)), int(total)) for pct, total in match]

    def save_run(self, side, *sources):
        native = self.run_tool("gcov", *sources)
        paths = []
        actual = []
        for name in sources:
            report = self.root / (name + ".gcov")
            obs = raw.parse_gcov(report.read_bytes())
            actual.append((obs.executed, obs.measured))
            saved = self.root / (side + "-" + name + ".gcov")
            shutil.copyfile(report, saved)
            paths.append(str(saved))
        expected = self.native_summary(native)
        self.assertEqual(sorted(actual), sorted(expected[:-1]))
        self.assertEqual((sum(x for x, _ in actual), sum(n for _, n in actual)), expected[-1])
        return raw.read_collection(paths), expected[-1]

    def test_real_gcc_two_source_native_line_totals(self):
        (self.root / "helper.c").write_text("int choose(int x) {\n    if (x) {\n        return 2;\n    }\n    return 1;\n}\n")
        (self.root / "main.c").write_text("int choose(int);\nint main(int argc, char **argv) {\n    int n = choose(argc > 1);\n    return n == (argc > 1 ? 2 : 1) ? 0 : 1;\n}\n")
        self.run_tool("gcc", "--coverage", "-O0", "-c", "main.c", "helper.c")
        self.run_tool("gcc", "--coverage", "main.o", "helper.o", "-o", "demo")
        self.run_tool(str(self.root / "demo"))
        baseline, expected_base = self.save_run("base", "main.c", "helper.c")
        self.run_tool(str(self.root / "demo"), "other")
        head, expected_head = self.save_run("head", "main.c", "helper.c")
        report = raw.compare_collections(baseline, head)
        self.assertEqual(tuple(report["before"]), expected_base)
        self.assertEqual(tuple(report["after"]), expected_head)
        if "14.2.0" in self.run_tool("gcov", "--version"):
            self.assertEqual((expected_base, expected_head), ((6, 7), (7, 7)))
            self.assertEqual((report["source_only_reports_before"], report["source_only_reports_after"]), (2, 2))
        self.assertGreater(expected_head[0], expected_base[0])
        self.assertEqual(expected_head[1], expected_base[1])

    def test_real_gcov_partial_and_exceptional_marker_and_unsupported_detail(self):
        (self.root / "demo.cpp").write_text('''#include <cstdlib>
#include <stdexcept>
int pick(bool yes) {
    if (yes) return 3; else return 4;
}
int main(int argc, char**) {
    try {
        if (argc > 1) throw std::runtime_error("skip");
        return pick(true) == 3 ? 0 : 1;
    } catch (const std::exception&) {
        return 0;
    }
}
''')
        self.run_tool("g++", "--coverage", "-O0", "-g", "demo.cpp", "-o", "demo")
        self.run_tool(str(self.root / "demo"))
        baseline, expected_base = self.save_run("base", "demo.cpp")
        self.run_tool(str(self.root / "demo"), "exception")
        head, expected_head = self.save_run("head", "demo.cpp")
        report = raw.compare_collections(baseline, head)
        self.assertEqual(tuple(report["before"]), expected_base)
        self.assertEqual(tuple(report["after"]), expected_head)
        version = self.run_tool("gcov", "--version")
        # Exact GCC 14.2 native acceptance oracle; other GCC versions may
        # instrument a different physical line set while retaining semantics.
        if "14.2.0" in version:
            self.assertEqual((expected_base, expected_head), ((5, 8), (8, 8)))
            self.assertEqual((report["exceptional_unexecuted_before"], report["exceptional_unexecuted_after"]), (3, 0))
            self.assertEqual((report["partial_lines_before"], report["partial_lines_after"]), (2, 1))
        self.assertGreater(expected_head[0], expected_base[0])
        self.assertGreater(report["partial_lines_before"], 0)
        for flag in ("-a", "-b"):
            self.run_tool("gcov", flag, "demo.cpp")
            with self.assertRaises(raw.GcovError):
                raw.parse_gcov((self.root / "demo.cpp.gcov").read_bytes())

    def test_real_shared_inline_header_native_summary_may_count_more_than_text_rows(self):
        self.check_shared_inline_header(close_on_measured_line=False)

    def test_real_shared_inline_header_grouped_output_rejected(self):
        self.check_shared_inline_header(close_on_measured_line=True)

    def check_shared_inline_header(self, *, close_on_measured_line):
        # GCC 14.2 omits the per-instance group when the closing brace is
        # beyond the last measured row; moving only that brace produces a
        # real default-text group. GCC 15's gcov.cc output_lines bounds the
        # group end to the last represented line, so even the first layout
        # may produce details. Inspect the actual native artifact, not a
        # guessed version range, and keep both paths as real assertions.
        closing = " }\n" if close_on_measured_line else "\n}\n"
        (self.root / "common.hpp").write_text(
            "#pragma once\ninline int choose(int x) {\n    if (x > 0) return 4; else return 2;" + closing
        )
        (self.root / "helper.cpp").write_text('#include "common.hpp"\nint helper(int v) {\n    return choose(v) + 1;\n}\n')
        (self.root / "main.cpp").write_text('''#include <stdexcept>
#include "common.hpp"
int helper(int);
int main(int argc, char**) {
    try {
        int v = argc > 1 ? 1 : -1;
        int x = helper(v) + choose(v);
        if (argc > 1) throw std::runtime_error("local");
        return x == 5 ? 0 : 1;
    } catch (const std::exception&) {
        return 0;
    }
}
''')
        self.run_tool("g++", "--coverage", "-O0", "-c", "main.cpp", "helper.cpp")
        self.run_tool("g++", "--coverage", "main.o", "helper.o", "-o", "demo")
        datasets = []
        native_totals = []
        native_header_counts = []
        grouped_runs = []
        for args in ((), ("positive",)):
            # Separate independent runs, not an accumulated candidate. Only
            # disposable coverage files generated in this test are removed.
            for generated in self.root.glob("*.gcda"):
                generated.unlink()
            self.run_tool(str(self.root / "demo"), *args)
            native_stdout = self.run_tool("gcov", "main.cpp", "helper.cpp")
            paths = [str(self.root / (source + ".gcov")) for source in ("main.cpp", "helper.cpp", "common.hpp")]
            native_totals.append(self.native_summary(native_stdout)[-1])
            for source in ("main.cpp", "helper.cpp", "common.hpp"):
                native_file = re.search(
                    rf"^File '{re.escape(source)}'\n(Lines executed:[0-9.]+% of [0-9]+)$",
                    native_stdout, re.MULTILINE,
                )
                self.assertIsNotNone(native_file)
                native_counts = self.native_summary(native_file.group(1))[-1]
                if source == "common.hpp":
                    native_header_counts.append(native_counts)
                else:
                    # Keep native positive controls on every producer, even
                    # when the shared header has unsupported instance rows.
                    observation = raw.parse_gcov((self.root / (source + ".gcov")).read_bytes())
                    self.assertEqual((observation.executed, observation.measured), native_counts)
            artifact = Path(paths[-1]).read_bytes()
            rows = artifact.splitlines()
            separators = [i for i, row in enumerate(rows) if row == b"------------------"]
            grouped = bool(separators)
            grouped_runs.append(grouped)
            if grouped:
                # This ordinary C++ fixture yields two emitted functions for
                # the same header. Verify actual producer structure, not any
                # parse exception or arbitrary malformed row.
                self.assertEqual(len(separators), 3)
                for i in separators[:-1]:
                    self.assertTrue(rows[i + 1].endswith(b"choosei:"))
                refusal = "unsupported gcov detail or malformed text row"
                with self.assertRaisesRegex(raw.GcovError, refusal):
                    raw.parse_gcov(artifact)
                with self.assertRaisesRegex(raw.GcovError, refusal):
                    raw.read_collection(paths)
            else:
                datasets.append(raw.read_collection(paths))
        version = self.run_tool("gcov", "--version")
        self.assertEqual(grouped_runs[0], grouped_runs[1])
        if "14.2.0" in version:
            self.assertEqual(grouped_runs, [close_on_measured_line, close_on_measured_line])
            self.assertEqual(native_header_counts, [(4, 6), (4, 6)])
            self.assertEqual(native_totals, [(11, 16), (13, 16)])
        if grouped_runs[0]:
            self.assertEqual(datasets, [])
            return  # Asserted both real native rejections above; not a skip.
        report = raw.compare_collections(*datasets)
        self.assertFalse(report["native_summary_parity_established"])
        self.assertEqual(report["status"], "observed_only")
        self.assertEqual(report["unit"], "observed physical source-line rows")
        if "14.2.0" in version:
            self.assertEqual((report["before"], report["after"]), ([9, 12], [11, 12]))
            common = next(row for row in report["line_execution_detail"] if row["source"] == "common.hpp")
            self.assertEqual((common["before"]["executed"], common["before"]["measured"], common["before"]["partial"]), (2, 2, 2))
            self.assertEqual((common["after"]["executed"], common["after"]["measured"], common["after"]["partial"]), (2, 2, 2))
            self.assertNotEqual(native_totals[0], tuple(report["before"]))
            self.assertNotEqual(native_totals[1], tuple(report["after"]))

    def test_real_default_template_instantiation_detail_rejected(self):
        (self.root / "template.cpp").write_text('''template<class T> T add(T a, T b) {
    return a+b;
}
int main() {
    return add<int>(1, 2) == 3 && add<long>(2, 3) == 5 ? 0 : 1;
}
''')
        self.run_tool("g++", "--coverage", "-O0", "template.cpp", "-o", "template")
        self.run_tool(str(self.root / "template"))
        self.run_tool("gcov", "template.cpp")
        artifact = (self.root / "template.cpp.gcov").read_bytes()
        if b"------------------" not in artifact:
            self.skipTest("producer emits no instantiation-detail group in this version")
        with self.assertRaises(raw.GcovError):
            raw.parse_gcov(artifact)


if __name__ == "__main__":
    unittest.main()
