"""Numeric correctness: seeded differential checks and regressions found in v0.7.0."""
import contextlib
import io
import json
import os
import random
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path
from unittest import mock
from xml.sax.saxutils import quoteattr

import coverwhy
import diagnose
import pydiff
import summary


# Reference parsers and arithmetic. They share no code with CoverWhy.
def ref_go(text):
    blocks = {}
    for line in text.splitlines()[1:]:
        location, size, hits = line.rsplit(" ", 2)
        key = tuple(location.rsplit(":", 1))
        blocks[key] = (int(size), blocks.get(key, (0, False))[1] or int(hits) > 0)
    files = {}
    for (name, _), (size, hit) in blocks.items():
        covered, total = files.get(name, (0, 0))
        files[name] = (covered + size * hit, total + size)
    return files


def _counts(lines):
    return {name: (sum(seen.values()), len(seen)) for name, seen in lines.items()}


def _mark(seen, number, hits):
    seen[int(number)] = seen.get(int(number), False) or int(hits) > 0


def ref_lcov(text):
    files, name = {}, None
    for line in text.splitlines():
        if line.startswith("SF:"):
            name = line[3:]
            files.setdefault(name, {})
        elif line.startswith("DA:"):
            _mark(files[name], *line[3:].split(",")[:2])
    return _counts(files)


def ref_cobertura(text):
    files = {}
    for node in ET.fromstring(text).iter("class"):
        own = {}
        for line in node.findall("lines/line"):
            _mark(own, line.get("number"), line.get("hits"))
        method = {}
        for line in node.findall("methods/method/lines/line"):
            _mark(method, line.get("number"), line.get("hits"))
        seen = files.setdefault(node.get("filename"), {})
        for number, hit in (own or method).items():
            _mark(seen, number, hit or method.get(number, False))
    return _counts(files)


def ref_coverage_py(text):
    return {name: (len(e["executed_lines"]), len(e["executed_lines"]) + len(e["missing_lines"]))
            for name, e in json.loads(text)["files"].items()}


def write_go(model, rng):
    records = []
    for name, lines in model.items():
        for number, hit in lines.items() or [(1000, False)]:
            size = number % 3 + 1 if lines else 0
            records += [f"{name}:{number}.1,{number}.9 {size} {int(hit)}"]
            records += [f"{name}:{number}.1,{number}.9 {size} 0"] * rng.randrange(2)
    rng.shuffle(records)
    return "mode: count\n" + "\n".join(records) + "\n"


def _split(model, rng):
    """Each file as one or two parts, in random order."""
    parts = []
    for name, lines in model.items():
        items = list(lines.items())
        rng.shuffle(items)
        cut = rng.randrange(len(items) + 1)
        parts += [(name, items[:cut]), (name, items[cut:])] if rng.random() < .5 else [(name, items)]
    rng.shuffle(parts)
    return parts


def write_lcov(model, rng):
    out = []
    for name, items in _split(model, rng):
        out.append(f"SF:{name}")
        out += [f"DA:{n},{int(hit)}" for n, hit in items]
        out += [f"DA:{n},0" for n, _ in items if rng.random() < .3]
        out.append("end_of_record")
    return "\n".join(out) + "\n"


def write_cobertura(model, rng):
    def lines(items, zero=False):
        return "<lines>" + "".join(
            f'<line number="{n}" hits="{0 if zero else int(hit)}"/>' for n, hit in items) + "</lines>"

    classes = []
    for name, items in _split(model, rng):
        methods = f"<methods><method>{lines(items)}</method></methods>"
        body = rng.choice([lines(items), methods, methods + lines(items, zero=True)])
        classes.append(f'<class name="c" filename={quoteattr(name)}>{body}</class>')
    return f"<coverage><packages><package><classes>{''.join(classes)}</classes></package></packages></coverage>"


def write_coverage_py(model, rng):
    files = [(name, {"executed_lines": [n for n, hit in lines.items() if hit],
                     "missing_lines": [n for n, hit in lines.items() if not hit]})
             for name, lines in model.items()]
    rng.shuffle(files)
    return json.dumps({"meta": {"format": 3}, "files": dict(files)})


FORMATS = {
    "go": (write_go, ref_go),
    "lcov": (write_lcov, ref_lcov),
    "cobertura": (write_cobertura, ref_cobertura),
    "coverage-py": (write_coverage_py, ref_coverage_py),
}
NAMES = ["a.go", "p/a.go", "p/b.go", "q/r/c.go", "/x.go", "d\\e.go", "p/α b.go"]


def total(files):
    return [sum(v[i] for v in files.values()) for i in (0, 1)]


def package(name):
    name = name.replace("\\", "/")
    return "." if "/" not in name else name.rsplit("/", 1)[0] or "/"


class Differential(unittest.TestCase):
    def test_all_formats_against_reference_accounting(self):
        rng = random.Random(71001)

        def model():
            while True:
                made = {name: {n: rng.random() < .6 for n in rng.sample(range(1, 40), rng.randrange(8))}
                        for name in rng.sample(NAMES, rng.randrange(1, 6))}
                if any(made.values()):
                    return made

        for case in range(600):
            fmt = list(FORMATS)[case % 4]
            write, read = FORMATS[fmt]
            texts = [write(model(), rng) for _ in range(2)]
            with self.subTest(case=case, fmt=fmt):
                expected = [read(text) for text in texts]
                profiles = [coverwhy.parse_profile(text, fmt=fmt) for text in texts]
                self.assertEqual([p.files for p in profiles], expected)
                report = coverwhy.compare(*profiles, by_package=True)
                self.check(report, *expected)

    def check(self, report, base, head):
        before, after = total(base), total(head)
        self.assertEqual((report["before"], report["after"]), (before, after))
        rate = Fraction(*before)
        delta = 100 * (Fraction(*after) - rate)
        self.assertEqual(report["delta_pp"], float(delta))
        self.assertEqual(report["scope_changed"], base.keys() != head.keys())
        for key, field, group in (("files", "file", str), ("packages", "package", package)):
            grouped = []
            for side in (base, head):
                sums = {}
                for name, (c, n) in side.items():
                    old = sums.get(group(name), (0, 0))
                    sums[group(name)] = (old[0] + c, old[1] + n)
                grouped.append(sums)
            impact = {}
            for name in grouped[0].keys() | grouped[1].keys():
                (a, b), (c, d) = (side.get(name, (0, 0)) for side in grouped)
                impact[name] = 100 * ((c - a) - rate * (d - b)) / after[1]
            self.assertEqual(sum(impact.values()), delta)
            rows = {row[field]: row["impact_pp"] for row in report[key]}
            self.assertEqual(rows, {name: float(impact[name]) for name in rows})
            self.assertFalse(any(impact[name] for name in impact.keys() - rows.keys()))
            self.assertAlmostEqual(sum(rows.values()), report["delta_pp"], delta=1e-9)

        percent = 100 * Fraction(*after)
        step = Fraction(1, 10 ** 20)

        def fails(**limits):
            return bool(coverwhy.evaluate_thresholds(report, **limits))

        self.assertFalse(fails(min_coverage=str(percent)))
        if percent + step <= 100:
            self.assertTrue(fails(min_coverage=str(percent + step)))
        self.assertFalse(fails(max_drop_pp=str(max(-delta, 0))))
        if -delta >= step:
            self.assertTrue(fails(max_drop_pp=str(-delta - step)))
        headline = diagnose.diagnose(report)["headline"]
        (x, n), (y, m) = before, after
        if "both raised" in headline:
            self.assertTrue(y > x and m < n)
        if "both lowered" in headline:
            self.assertTrue(y < x and m > n)
        self.assertEqual(headline.startswith(("Coverage increased", "The percentage increased")), delta > 0)
        self.assertEqual(headline.startswith(("Coverage decreased", "The percentage decreased")), delta < 0)


def python_report(executed, missing=()):
    return json.dumps({"meta": {"format": 3}, "files": {
        "m.py": {"executed_lines": list(executed), "missing_lines": list(missing)}}})


def python_diff(patch, source=None, lines=(1, 2, 3)):
    profile = pydiff.parse_coverage_py_lines(python_report(lines))
    entries = pydiff.parse_git_diff(patch)
    if source is None:
        return pydiff.compare_python_diff(profile, profile, entries)
    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp, "m.py").write_bytes(source)
        return pydiff.compare_python_diff(profile, profile, entries, source_root=Path(tmp).resolve())


def patch_of(body, old="m.py", new="m.py", prefixes=("a/", "b/")):
    a, b = prefixes
    return f"diff --git {a}{old} {b}{new}\n--- {a}{old}\n+++ {b}{new}\n{body}"


def run_cli(files, *args):
    with tempfile.TemporaryDirectory() as tmp:
        for name, content in files.items():
            Path(tmp, name).write_bytes(content.encode("utf-8"))
        script = str(Path(coverwhy.__file__).resolve())
        return subprocess.run([sys.executable, script, *args], cwd=tmp, capture_output=True, text=True, timeout=60)


class SourceAwareDiff(unittest.TestCase):
    def test_bom_on_line_one_matches_the_source(self):
        for body in ("@@ -1,3 +1,3 @@\n \ufeffa = 1\n b = 2\n-c = 3\n+c = 4\n",
                     "@@ -1 +1 @@\n-\ufeffa = 0\n+\ufeffa = 1\n"):
            with self.subTest(body=body):
                report = python_diff(patch_of(body), "\ufeffa = 1\nb = 2\nc = 4\n".encode("utf-8"))
                self.assertEqual(report["summary"]["changed_covered"], 1)
                self.assertEqual(report["source_warnings"], [])

    def test_bare_cr_in_the_patch_parses_and_is_not_guessed(self):
        # git counts two lines before "z"; Python counts three.
        patch = patch_of('@@ -1,2 +1,2 @@\n x = """a\rb"""\n-z = 1\n+z = 2\n')
        report = python_report([1, 3])
        result = run_cli({"b.json": report, "h.json": report, "p.diff": patch},
                         "b.json", "h.json", "--diff", "p.diff", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        parsed = json.loads(result.stdout)
        self.assertEqual(parsed["summary"]["changed_unmapped"], 1)
        self.assertEqual(parsed["summary"]["changed_covered"], 0)
        self.assertEqual(parsed["summary"]["deleted_covered"], 0)
        self.assertIn("carriage return", parsed["source_warnings"][0])

    def test_bare_cr_outside_the_hunks_is_found_in_the_source(self):
        body = "@@ -3 +3 @@\n-z = 1\n+z = 2\n"
        source = b'x = """a\rb"""\ny = 1\nz = 2\n'
        report = python_diff(patch_of(body), source, lines=(1, 3, 4))
        self.assertEqual(report["summary"]["changed_unmapped"], 1)
        self.assertEqual(report["summary"]["changed_covered"], 0)

    def test_crlf_source_and_patch_still_map(self):
        report = python_diff(patch_of("@@ -3 +3 @@\n-c = 0\r\n+c = 3\r\n"), b"a = 1\r\nb = 2\r\nc = 3\r\n")
        self.assertEqual(report["summary"]["changed_covered"], 1)
        self.assertEqual(report["source_warnings"], [])

    def test_mnemonic_prefixes_are_rejected_with_the_fix(self):
        body = "@@ -1 +1 @@\n-a = 0\n+a = 1\n"
        pairs = ("i/ w/", "w/ i/", "c/ w/", "w/ c/", "c/ i/", "i/ c/", "o/ w/", "w/ o/", "1/ 2/", "2/ 1/")
        patches = [patch_of(body, prefixes=pair.split()) for pair in pairs]
        patches.append(patch_of(body, "my m.py", "my m.py", ("i/", "w/")))
        patches.append("diff --git c/m.py i/n.py\nsimilarity index 100%\nrename from m.py\nrename to n.py\n")
        for patch in patches:
            with self.subTest(patch=patch.splitlines()[0]), self.assertRaisesRegex(ValueError, "mnemonicPrefix=false"):
                pydiff.parse_git_diff(patch)

    def test_real_folders_named_like_mnemonic_prefixes_still_work(self):
        body = "@@ -1 +1 @@\n-a = 0\n+a = 1\n"
        for folder in ("i", "w", "c", "o"):
            name = f"{folder}/m.py"
            for prefixes in (("a/", "b/"), ("", "")):
                with self.subTest(name=name, prefixes=prefixes):
                    entry = pydiff.parse_git_diff(patch_of(body, name, name, prefixes))[0]
                    self.assertEqual((entry.old_path, entry.new_path), (name, name))
        for old, new, prefixes in (("i/m.py", "w/m.py", ("", "")), ("i/m.py", "w/m.py", ("a/", "b/"))):
            with self.subTest(rename=prefixes):
                patch = (f"diff --git {prefixes[0]}{old} {prefixes[1]}{new}\nsimilarity index 100%\n"
                         f"rename from {old}\nrename to {new}\n")
                self.assertEqual(pydiff.parse_git_diff(patch)[0].status, "renamed")
        # git diff --no-index between folders 1 and 2 keeps its a/ b/ prefixes.
        self.assertEqual(len(pydiff.parse_git_diff(patch_of(body, "1/m.py", "2/m.py"))), 1)

    def test_deeply_nested_json_is_an_input_error(self):
        deep = '{"meta":{"format":3},"files":' + "[" * 100000 + "]" * 100000 + "}"
        result = run_cli({"b.json": deep, "h.json": python_report([1]), "p.diff": ""},
                         "b.json", "h.json", "--diff", "p.diff")
        self.assertEqual(result.returncode, 2, result.stderr[-500:])
        self.assertNotIn("Traceback", result.stderr)
        # Python 3.14 can parse this depth, and the value is then rejected for its type.
        self.assertRegex(result.stderr, "nested too deeply|missing or invalid 'files' object")


class PathPrefixes(unittest.TestCase):
    """Only git's a/ b/ prefixes, or none, can be read without guessing names."""

    BODY = "@@ -1 +1 @@\n-x = 1\n+x = 2\n"

    def names(self, patch):
        return [(e.status, e.old_path, e.new_path) for e in pydiff.parse_git_diff(patch)]

    def test_no_prefix_folders_called_a_or_b_keep_their_names(self):
        for name in ("a/m.py", "b/m.py"):
            with self.subTest(name=name):
                patch = patch_of(self.BODY, name, name, ("", ""))
                self.assertEqual(self.names(patch), [("modified", name, name)])
                added = f"diff --git {name} {name}\nnew file mode 100644\n--- /dev/null\n+++ {name}\n@@ -0,0 +1 @@\n+x\n"
                self.assertEqual(self.names(added), [("added", None, name)])
                gone = f"diff --git {name} {name}\ndeleted file mode 100644\n--- {name}\n+++ /dev/null\n@@ -1 +0,0 @@\n-x\n"
                self.assertEqual(self.names(gone), [("deleted", name, None)])
                mode = f"diff --git {name} {name}\nold mode 100644\nnew mode 100755\n"
                self.assertEqual(self.names(mode), [("mode-only", name, name)])

    def test_rename_lines_prove_the_prefixes(self):
        for prefixes in (("", ""), ("a/", "b/")):
            for kind, status in (("rename", "renamed"), ("copy", "copied")):
                with self.subTest(prefixes=prefixes, kind=kind):
                    patch = (f"diff --git {prefixes[0]}a/m.py {prefixes[1]}b/n.py\nsimilarity index 100%\n"
                             f"{kind} from a/m.py\n{kind} to b/n.py\n")
                    self.assertEqual(self.names(patch), [(status, "a/m.py", "b/n.py")])

    def test_custom_and_reversed_prefixes_are_refused_with_the_command(self):
        patches = [patch_of(self.BODY, prefixes=pair) for pair in
                   (("old/", "new/"), ("b/", "a/"), ("a/", ""), ("", "b/"), ("src/a/", "dst/b/"))]
        patches.append("diff --git x/m.py y/n.py\nsimilarity index 100%\nrename from m.py\nrename to n.py\n")
        patches.append('diff --git "old/\\303\\251.py" "new/\\303\\251.py"\nold mode 100644\nnew mode 100755\n')
        for patch in patches:
            with self.subTest(patch=patch.splitlines()[0]):
                with self.assertRaisesRegex(ValueError, "git diff --default-prefix"):
                    pydiff.parse_git_diff(patch)

    def test_default_prefixes_are_unchanged(self):
        for name in ("m.py", "a/m.py", "b/m.py", "my m.py"):
            with self.subTest(name=name):
                self.assertEqual(self.names(patch_of(self.BODY, name, name)), [("modified", name, name)])
        # git diff --no-index compares two different names.
        self.assertEqual(self.names(patch_of(self.BODY, "d/m.py", "e/m.py")), [("modified", "d/m.py", "e/m.py")])


class DisplayedPercentages(unittest.TestCase):
    def test_single_report_html_and_threshold_message(self):
        report = coverwhy.inspect_profile({"a.go": (99999, 100000)})
        self.assertIn("<strong>99.999%</strong>", coverwhy.render_html(report))
        self.assertNotIn("100.00%", coverwhy.render_html(report))
        failures = coverwhy.evaluate_thresholds(coverwhy.inspect_profile({"a.go": (1, 100000)}), min_coverage="100")
        self.assertEqual(failures, ["coverage 0.001% (1/100000) is below minimum 100.000%"])
        failures = coverwhy.evaluate_thresholds(coverwhy.inspect_profile({"a.go": (0, 3)}), min_coverage="50")
        self.assertEqual(failures, ["coverage 0.00% (0/3) is below minimum 50.00%"])

    CASES = (
        ((99999, 100000), "99.999"),
        ((1, 100000), "0.001"),
        ((19999, 20000), "99.995"),
        ((10 ** 15 - 1, 10 ** 15), "99.999999999999"),
        ((1, 10 ** 16), "0.000000000001"),
        ((100000, 100000), "100.00"),
        ((0, 7), "0.00"),
        ((2, 3), "66.67"),
        ((9999, 10000), "99.99"),
    )

    def test_only_exact_zero_or_hundred_reads_as_such(self):
        for (covered, measured), text in self.CASES:
            with self.subTest(counts=(covered, measured)):
                self.assertEqual(coverwhy._format_score((covered, measured)), f"{covered}/{measured} ({text}%)")
                self.assertEqual(summary._pct_str((covered, measured)), text)
                if measured <= 10 ** 9:
                    self.assertEqual(coverwhy.format_pct(float(Fraction(100 * covered, measured))), text + "%")

    def test_html_and_action_outputs(self):
        base, head = {"a": (100000, 100000)}, {"a": (99999, 100000)}
        page = coverwhy.render_html(coverwhy.compare(base, head))
        self.assertIn("<strong>99.999%</strong>", page)
        with tempfile.TemporaryDirectory() as tmp:
            lcov = "SF:a\n" + "".join(f"DA:{n},{int(n > 1)}\n" for n in range(1, 30001)) + "end_of_record\n"
            Path(tmp, "h.info").write_text(lcov, encoding="utf-8")
            env = {"COVER_HEAD": str(Path(tmp, "h.info")), "GITHUB_OUTPUT": str(Path(tmp, "out")),
                   "GITHUB_STEP_SUMMARY": str(Path(tmp, "summary"))}
            with mock.patch.dict(os.environ, env), contextlib.redirect_stderr(io.StringIO()):
                for name in ("COVER_BASE", "COVER_MIN_COVERAGE", "COVER_MAX_DROP_PP"):
                    os.environ.pop(name, None)
                self.assertEqual(summary.main(), 0)
            self.assertIn("after_pct=99.997\n", Path(tmp, "out").read_text(encoding="utf-8"))

    def test_source_aware_html(self):
        base = pydiff.parse_coverage_py_lines(python_report(range(1, 30001)))
        head = pydiff.parse_coverage_py_lines(python_report(range(2, 30001), [1]))
        page = pydiff.render_python_diff_html(pydiff.compare_python_diff(base, head, []))
        self.assertIn("<strong>99.997%</strong>", page)


class Limits(unittest.TestCase):
    def test_go_counts_wider_than_64_bits_are_rejected(self):
        for record in (f"{'9' * 20} 1", f"1 {'9' * 20}"):
            with self.subTest(record=record), self.assertRaisesRegex(ValueError, "more than 19 digits"):
                coverwhy.parse_profile(f"mode: count\na:1.1,2.2 {record}\n")
        widest = 2 ** 63 - 1
        profile = coverwhy.parse_profile(f"mode: count\na:1.1,2.2 {widest} {widest}\n")
        self.assertEqual(profile.files, {"a": (widest, widest)})

    def test_go_sums_past_the_int_print_limit_exit_two(self):
        huge = "9" + "0" * 4299
        text = f"mode: set\na:1.1,2.2 {huge} 1\na:3.1,4.2 {huge} 0\n"
        result = run_cli({"c.out": text}, "c.out", "c.out")
        self.assertEqual(result.returncode, 2, result.stderr[-500:])
        self.assertNotIn("Traceback", result.stderr)

    def test_thresholds_that_would_hang_are_rejected(self):
        for raw in ("1e-101", "1E+101", "1e-100000", "0." + "0" * 99 + "1"):
            with self.subTest(raw=raw[:30]), self.assertRaisesRegex(ValueError, "at most 100 characters"):
                coverwhy.parse_threshold(raw, name="--max-drop-pp")
        for raw, value in (("80", 80), ("99.999999999999", Fraction("99.999999999999")), ("1e-100", Fraction(1, 10 ** 100)),
                           ("1/3", Fraction(1, 3)), (".5", Fraction(1, 2)), (" 8e1 ", 80), (80.5, Fraction(161, 2))):
            with self.subTest(raw=raw):
                self.assertEqual(coverwhy.parse_threshold(raw, name="--max-drop-pp"), value)


if __name__ == "__main__":
    unittest.main()
