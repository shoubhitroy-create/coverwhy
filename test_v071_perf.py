"""Exclude matching, position limits, statement mapping and the benchmark script.

Speed is asserted by counting work, never by wall-clock time.
"""
import ast
import fnmatch
import json
import os
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import coverwhy
import pydiff

ROOT = Path(__file__).resolve().parent
LIMIT = 2**32 - 1


def reference_excluded(name, patterns):
    slash = chr(92)
    return any(fnmatch.fnmatchcase(name, p)
               or fnmatch.fnmatchcase(name.replace(slash, "/"), p.replace(slash, "/"))
               for p in patterns)


class Exclude(unittest.TestCase):
    def test_matches_fnmatch_reference(self):
        rng = random.Random(71)
        for case in range(3000):
            files = {"".join(rng.choice("abA/\\.[]-!^") for _ in range(rng.randint(1, 6))): (1, 1)
                     for _ in range(5)}
            patterns = ["".join(rng.choice("abA/\\*?[]-!^.") for _ in range(rng.randint(0, 5)))
                        for _ in range(rng.randint(1, 3))]
            used = [p for p in patterns if p]
            expected = [n for n in files if not reference_excluded(n, used)]
            with self.subTest(case=case, patterns=patterns, files=list(files)):
                if expected:
                    self.assertEqual(list(coverwhy.filter_files(files, patterns)), expected)
                else:
                    with self.assertRaisesRegex(ValueError, "after exclusions"):
                        coverwhy.filter_files(files, patterns)

    def _translations(self, run):
        # Without fnmatch's own cache (256 entries before Python 3.11), every
        # fnmatchcase call would compile again. The count must not depend on it.
        uncached = fnmatch._compile_pattern.__wrapped__
        with mock.patch.object(fnmatch, "_compile_pattern", uncached), \
                mock.patch.object(fnmatch, "translate", wraps=fnmatch.translate) as translate:
            run()
        return translate.call_count

    def test_each_pattern_is_compiled_once_per_run(self):
        patterns = [f"gen{i}_*.py" for i in range(300)]
        files = {f"pkg/f{i}.py": (1, 1) for i in range(40)}
        self.assertLessEqual(self._translations(lambda: coverwhy.filter_files(files, patterns)), 600)

    def test_diff_entries_compile_each_pattern_once(self):
        patch = "".join(f"diff --git a/f{i}.py b/f{i}.py\n--- a/f{i}.py\n+++ b/f{i}.py\n@@ -1 +1 @@\n-a\n+b\n"
                        for i in range(40))
        entries = pydiff.parse_git_diff(patch)
        patterns = tuple(f"gen{i}_*.py" for i in range(300)) + ("f1.py",)
        kept = []
        count = self._translations(lambda: kept.extend(pydiff._normalized_entries(entries, False, patterns)))
        self.assertEqual(len(kept), 39)
        self.assertLessEqual(count, 602)


class PositionLimit(unittest.TestCase):
    def go(self, location):
        return coverwhy.parse(["mode: set", f"a.go:{location} 1 1"])

    def covpy(self, field, number):
        entry = {"executed_lines": [1], "missing_lines": [], "excluded_lines": []}
        entry[field] = entry[field] + [number]
        return json.dumps({"meta": {"format": 3}, "files": {"a.py": entry}})

    def test_go_accepts_the_largest_position_go_can_write(self):
        # internal/coverage.CoverableUnit holds lines and columns as uint32.
        for location in (f"{LIMIT}.1,{LIMIT}.2", f"1.{LIMIT},2.{LIMIT}", f"1.1,{LIMIT}.{LIMIT}"):
            with self.subTest(location=location):
                self.assertEqual(self.go(location), {"a.go": (1, 1)})

    def test_go_rejects_positions_above_the_limit_and_names_it(self):
        over = LIMIT + 1
        for location in (f"{over}.1,{over}.2", f"1.{over},2.1", f"1.1,{over}.1", f"1.1,2.{over}",
                         f"{2**61 - 1}.1,{2**61 - 1}.2"):
            with self.subTest(location=location), \
                    self.assertRaisesRegex(ValueError, f"line 2 .*above the limit of {LIMIT}"):
                self.go(location)

    def test_coverage_py_line_limit(self):
        for field in ("executed_lines", "missing_lines", "excluded_lines"):
            for parse in (coverwhy.parse_coverage_py_json, pydiff.parse_coverage_py_lines):
                with self.subTest(field=field, parser=parse.__name__):
                    parse(self.covpy(field, LIMIT))
                    with self.assertRaisesRegex(ValueError, f"a.py.*{field}.*above the limit of {LIMIT}"):
                        parse(self.covpy(field, LIMIT + 1))

    def test_cli_reports_the_limit_without_a_traceback(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp, "a.out")
            report.write_text(f"mode: set\na.go:{LIMIT + 1}.1,{LIMIT + 1}.2 1 1\n", encoding="utf-8")
            run = subprocess.run([sys.executable, str(ROOT / "coverwhy.py"), str(report)],
                                 capture_output=True, text=True)
        self.assertEqual(run.returncode, 2, run.stderr)
        self.assertIn(f"above the limit of {LIMIT}", run.stderr)
        self.assertNotIn("Traceback", run.stderr)


def reference_mapping(source, targets, known, covered):
    """The direct definition: the shortest, latest-starting statement holding the line."""
    non_code = pydiff._non_code_lines(source)
    spans = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.stmt) or node.lineno not in known:
            continue
        end = node.end_lineno
        if isinstance(node, pydiff._COMPOUND_WITH_HEADER):
            body = pydiff._first_body_lineno(node)
            if body is not None:
                if body - 1 >= node.lineno:
                    spans.append((node.lineno, body - 1, node))
                continue
        spans.append((node.lineno, end, node))
    mapping = {}
    for line in targets:
        holding = [s for s in spans if s[0] <= line <= s[1]]
        if line in non_code or line in known or not holding:
            continue
        start, _, node = min(holding, key=lambda s: (s[1] - s[0], -s[0]))
        if start not in covered or pydiff._covered_continuation_is_syntax(node, line):
            mapping[line] = start
    return mapping


def random_source(rng, depth=0, indent=""):
    inner = indent + "    "
    out = []
    for _ in range(rng.randint(1, 4)):
        kind = rng.randrange(8 if depth < 3 else 4)
        if kind == 0:
            out.append(f"{indent}x = 1; y = (2,\n{indent}  3); z = 4")
        elif kind == 1:
            out.append(f"{indent}v = f(\n{indent}  a,\n\n{indent}  # c\n{indent}  b)")
        elif kind == 2:
            out.append(f'{indent}s = """\n\n# t\n"""')
        elif kind == 3:
            out.append(f"{indent}v = [\n{indent} 1]")
        elif kind == 4:
            out.append(f"{indent}@d(\n{indent} 1)\n{indent}def g(\n{indent} a,\n{indent} b=1,\n{indent}):\n"
                       + random_source(rng, depth + 1, inner))
        elif kind == 5:
            out.append(f"{indent}if (a and\n{indent}    b):\n" + random_source(rng, depth + 1, inner)
                       + f"\n{indent}else:\n" + random_source(rng, depth + 1, inner))
        elif kind == 6:
            out.append(f"{indent}class C(\n{indent} B):\n" + random_source(rng, depth + 1, inner))
        else:
            out.append(f"{indent}try:\n" + random_source(rng, depth + 1, inner)
                       + f"\n{indent}except (E,\n{indent} F):\n" + random_source(rng, depth + 1, inner))
    return "\n".join(out)


def interpreter_events(run):
    """Count trace events inside pydiff: a deterministic measure of work done."""
    count = 0

    def local(frame, event, arg):
        nonlocal count
        count += 1
        return local

    def start(frame, event, arg):
        return local(frame, event, arg) if frame.f_code.co_filename == pydiff.__file__ else None

    previous = sys.gettrace()
    sys.settrace(start)
    try:
        run()
    finally:
        sys.settrace(previous)
    return count


class StatementMapping(unittest.TestCase):
    def test_matches_direct_definition(self):
        rng = random.Random(72)
        mapped = 0
        for case in range(600):
            source = random_source(rng) + "\n"
            last = source.count("\n")
            known = frozenset(i for i in range(1, last + 1) if rng.random() < .4)
            covered = frozenset(i for i in known if rng.random() < .5)
            targets = [i for i in range(1, last + 2) if rng.random() < .7]
            rng.shuffle(targets)
            targets += targets[:2]
            actual, _ = pydiff.map_multiline_statements(source, targets, known, covered_lines=covered)
            expected = reference_mapping(source, targets, known, covered)
            with self.subTest(case=case):
                self.assertEqual(list(actual.items()), list(expected.items()))
            mapped += len(actual)
        self.assertGreater(mapped, 1000)

    def test_work_grows_with_the_file_not_with_lines_times_statements(self):
        def events(statements):
            source = "".join(f"v{i} = call(\n    a,\n    b,\n)\n" for i in range(statements))
            last = 4 * statements
            known = frozenset(range(1, last + 1, 4))
            return interpreter_events(lambda: pydiff.map_multiline_statements(
                source, list(range(1, last + 1)), known, covered_lines=frozenset()))

        small, large = events(100), events(400)
        self.assertLess(large, 6 * small, (small, large))  # linear is 4x, quadratic about 16x


class Benchmark(unittest.TestCase):
    @unittest.skipUnless(hasattr(os, "wait4"), "peak memory needs os.wait4, which Windows does not have")
    def test_small_run_prints_one_row_per_format_without_writing_into_the_repository(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = subprocess.run([sys.executable, str(ROOT / "scripts/benchmark.py"), "--sizes", "small",
                                  "--runs", "1", "--work-dir", tmp], capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        for name in ("go", "coverage-py", "lcov", "cobertura", "junit"):
            self.assertIn(f"| {name} | small |", run.stdout)


if __name__ == "__main__":
    unittest.main()
