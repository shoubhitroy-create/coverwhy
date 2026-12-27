"""Independent checks of the v0.7.0 LCOV, Cobertura, diagnosis and --tests behaviour.

Expected values come from hand calculation, the producers' own summaries or the
small oracle below, never from the parsers under test. Tests marked
expectedFailure reproduce open defects.
"""
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

from coverwhy import __version__

ROOT = Path(__file__).resolve().parent
SCENARIOS = ROOT / "tests" / "scenarios"


def run(*args, script=ROOT / "coverwhy.py", cwd=None, seed="0"):
    env = dict(os.environ, PYTHONHASHSEED=seed, PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run([sys.executable, str(script), *map(str, args)], cwd=cwd,
                          env=env, capture_output=True)


def oracle_lcov(text):
    lines, path = {}, None
    for row in text.splitlines():
        if row.startswith("SF:"):
            path = row[3:]
            lines.setdefault(path, {})
        elif row.startswith("DA:"):
            number, hits = row[3:].split(",")[:2]
            lines[path][int(number)] = lines[path].get(int(number), False) or int(hits) > 0
    return {k: (sum(v.values()), len(v)) for k, v in lines.items()}


def oracle_cobertura(path):
    lines = {}
    for cls in ET.parse(path).getroot().iter("class"):
        records = cls.findall("lines/line") or cls.findall("methods/method/lines/line")
        seen = lines.setdefault(cls.get("filename"), {})
        for line in records:
            number = int(line.get("number"))
            seen[number] = seen.get(number, False) or int(line.get("hits")) > 0
    return {k: (sum(v.values()), len(v)) for k, v in lines.items()}


def lcov(files):
    """files: {path: {line: hits}}"""
    out = []
    for path, lines in files.items():
        out.append(f"SF:{path}")
        out += [f"DA:{n},{h}" for n, h in lines.items()]
        out.append("end_of_record")
    return "\n".join(out) + "\n"


def cobertura(files):
    body = "".join(
        f'<class filename="{path}"><lines>'
        + "".join(f'<line number="{n}" hits="{h}"/>' for n, h in lines.items())
        + "</lines></class>"
        for path, lines in files.items())
    return f"<coverage><packages><package><classes>{body}</classes></package></packages></coverage>"


FORMATS = {"lcov": (lcov, "info"), "cobertura": (cobertura, "xml")}


def junit(cases):
    return "<testsuite name='s'>" + "".join(
        f"<testcase classname='c' name='{name}'>{'<skipped/>' if state == 'skip' else ''}"
        f"{'<failure/>' if state == 'fail' else ''}</testcase>"
        for name, state in cases) + "</testsuite>"


class Base(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)

    def write(self, name, text):
        path = self.tmp / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def report(self, *args, code=0):
        result = run(*args, "--json")
        self.assertEqual(result.returncode, code, result.stderr.decode())
        return json.loads(result.stdout)

    def check_pair(self, report, base, head):
        """Compare a pair report with oracle counts, exactly."""
        x = sum(c for c, _ in base.values())
        n = sum(t for _, t in base.values())
        y = sum(c for c, _ in head.values())
        m = sum(t for _, t in head.values())
        self.assertEqual(report["before"], [x, n])
        self.assertEqual(report["after"], [y, m])
        delta = 100 * (Fraction(y, m) - Fraction(x, n))
        self.assertEqual(report["delta_pp"], float(delta))
        exact, rows = Fraction(0), {r["file"]: r for r in report["files"]}
        for name in base.keys() | head.keys():
            a, b = base.get(name, (0, 0))
            c, d = head.get(name, (0, 0))
            impact = 100 * ((c - a) - Fraction(x, n) * (d - b)) / m
            exact += impact
            if name in rows:
                self.assertEqual(rows[name]["impact_pp"], float(impact), name)
                self.assertEqual((rows[name]["before"], rows[name]["after"]), ([a, b], [c, d]))
            else:
                self.assertEqual((name in base, a, b), (name in head, c, d), name)
        self.assertEqual(exact, delta)
        self.assertAlmostEqual(math.fsum(r["impact_pp"] for r in rows.values()), float(delta), places=9)


class Scenarios(Base):
    def test_scenarios(self):
        for name in ("runner-upgrade", "missing-shard"):
            folder = SCENARIOS / name
            want = json.loads((folder / "expected.json").read_text(encoding="utf-8"))
            tests = ("--tests", folder / "base.junit.xml", folder / "head.junit.xml")
            for suffix, oracle in (("lcov.info", lambda p: oracle_lcov(p.read_text())),
                                   ("cobertura.xml", oracle_cobertura)):
                with self.subTest(name=name, format=suffix):
                    base, head = folder / f"base.{suffix}", folder / f"head.{suffix}"
                    report = self.report(base, head, *tests)
                    self.check_pair(report, oracle(base), oracle(head))
                    self.assertEqual(report["before"], want["before"])
                    self.assertEqual(report["after"], want["after"])
                    self.assertEqual(report["scope_changed"], want["scope_changed"])
                    rows = {r["file"]: [r["before"], r["after"]] for r in report["files"]}
                    self.assertEqual({k: rows[k] for k in want["files"]}, want["files"])
                    self.assertEqual(report["diagnosis"]["code"], want["code"])
                    self.assertEqual(report["diagnosis"]["severity"], want["severity"])
                    self.assertEqual(run(base, head, *tests).returncode, want["exit_default"])
                    self.assertEqual(run(base, head, "--strict-scope").returncode, want["exit_strict_scope"])
                    self.assertEqual(run(base, head, "--max-drop-pp", "1").returncode, want["exit_max_drop_1"])
        shard = SCENARIOS / "missing-shard"
        report = self.report(shard / "base.lcov.info", shard / "head.lcov.info", "--tests",
                             shard / "base.junit.xml", shard / "head.junit.xml")
        self.assertIn("2 tests from the older report are not in the newer one.",
                      report["diagnosis"]["headline"])


class Counts(Base):
    def test_random_pairs_and_determinism(self):
        rng = random.Random(70)
        for trial in range(30):
            def side():
                names = rng.sample(["a.py", "p/b.py", "p/c.py", "q/d.py", "e.py"], rng.randint(1, 5))
                files = {k: {i: rng.choice([0, 0, 1, 7]) for i in rng.sample(range(1, 40), rng.randint(1, 20))}
                         for k in names}
                counts = {k: (sum(h > 0 for h in v.values()), len(v)) for k, v in files.items()}
                return files, counts
            (bf, bc), (hf, hc) = side(), side()
            for fmt, (make, ext) in FORMATS.items():
                with self.subTest(trial=trial, fmt=fmt):
                    base = self.write(f"b.{ext}", make(bf))
                    head = self.write(f"h.{ext}", make(hf))
                    report = self.report(base, head, "--by-package", "--explain")
                    self.check_pair(report, bc, hc)
                    delta = Fraction(*report["after"]) - Fraction(*report["before"])
                    self.assertAlmostEqual(math.fsum(r["impact_pp"] for r in report["packages"]),
                                           float(100 * delta), places=9)
                    diagnosis = report["diagnosis"]
                    if report["scope_changed"] or report["before"][1] != report["after"][1]:
                        self.assertNotIn(diagnosis["severity"], ("better", "worse"))
                    text = json.dumps([diagnosis[k] for k in ("headline", "facts", "checks")]).lower()
                    for word in ("delet", "safe to", "caused", "because you", "same lines"):
                        self.assertNotIn(word, text)
                    first = run(base, head, "--json", "--explain", seed="1").stdout
                    self.assertEqual(first, run(base, head, "--json", "--explain", seed="2").stdout)

    def test_duplicates_merge_without_double_counting(self):
        info = self.write("d.info", "TN:a\nSF:f\nDA:1,0\nDA:2,0\nDA:1,0\nend_of_record\n"
                                    "TN:b\nSF:f\nDA:1,3\nDA:3,0\nend_of_record\n")
        xml = self.write("d.xml", "<coverage><packages><package><classes>"
                         '<class filename="f"><methods><method><lines><line number="2" hits="1"/>'
                         '<line number="9" hits="1"/></lines></method></methods><lines>'
                         '<line number="1" hits="0"/><line number="2" hits="0"/></lines></class>'
                         '<class filename="f"><lines><line number="1" hits="3"/><line number="3" hits="0"/>'
                         "</lines></class></classes></package></packages></coverage>")
        self.assertEqual(self.report(info)["total"], [1, 3])
        self.assertEqual(self.report(xml)["total"], [2, 3])

    def test_large_counts(self):
        def write(name, covered):
            return self.write(name, lcov({f"f{i}": {n: int(n <= covered) for n in range(1, 100_001)}
                                          for i in range(3)}))
        report = self.report(write("b.info", 99_999), write("h.info", 100_000), "--explain")
        self.assertEqual(report["before"], [299_997, 300_000])
        self.assertEqual(report["after"], [300_000, 300_000])
        self.assertIn("99.999% -> 100.000%", report["diagnosis"]["facts"][0])

    def test_zero_cases(self):
        for fmt, (make, ext) in FORMATS.items():
            with self.subTest(fmt=fmt):
                zero = self.write(f"z.{ext}", make({"f": {1: 0, 2: 0}}))
                full = self.write(f"f.{ext}", make({"f": {1: 1, 2: 1}}))
                self.assertEqual(self.report(zero, zero, "--explain")["diagnosis"]["code"], "unchanged")
                self.assertEqual(self.report(zero, full)["delta_pp"], 100.0)
                self.assertEqual(self.report(full, zero)["delta_pp"], -100.0)
                empty = self.write(f"e.{ext}", make({"f": {}}))
                self.assertEqual(run(empty).returncode, 2)
                self.assertEqual(run(full, full, "--exclude", "*").returncode, 2)
                both = self.write(f"m.{ext}", make({"f": {1: 1}, "none": {}}))
                self.assertEqual(self.report(both)["total"], [1, 1])


class Flags(Base):
    def test_mixed_formats_exit_2(self):
        files = {
            "g": self.write("g/r.out", "mode: set\nf:1.1,2.2 1 1\n"),
            "l": self.write("l/r.out", lcov({"f": {1: 1}})),
            "c": self.write("c/r.out", cobertura({"f": {1: 1}})),
            "p": self.write("p/r.out", json.dumps({"meta": {"format": 3}, "files": {"f": {
                "executed_lines": [1], "missing_lines": []}}})),
        }
        for a, first in files.items():
            for b, second in files.items():
                if a == b:
                    continue
                with self.subTest(a=a, b=b):
                    self.assertEqual(run(first, second).returncode, 2)
                    self.assertEqual(run(first.parent, second.parent).returncode, 2)
        lc = self.write("x.info", lcov({"f": {1: 1}}))
        xc = self.write("x.xml", cobertura({"f": {1: 1}}))
        py = self.write("x.json", files["p"].read_text())
        for first, second in ((lc, xc), (xc, py), (py, lc)):
            self.assertEqual(run(first, second).returncode, 2)

    def test_exclude_separators_packages_thresholds_strict_html(self):
        for fmt, (make, ext) in FORMATS.items():
            with self.subTest(fmt=fmt):
                base = self.write(f"b.{ext}", make({"p\\a.js": {1: 1, 2: 0}, "gen/x.js": {1: 0}}))
                markup = "p/<i>.js" if fmt == "lcov" else "p/&" + "lt;i&" + "gt;.js"
                head = self.write(f"h.{ext}", make({"p/a.js": {1: 1, 2: 1}, markup: {1: 0}}))
                common = ("--exclude", "gen/*", "--normalize-separators")
                report = self.report(base, head, *common, "--by-package")
                self.check_pair(report, {"p/a.js": (1, 2)}, {"p/a.js": (2, 2), "p/<i>.js": (0, 1)})
                self.assertEqual([p["package"] for p in report["packages"]], ["p"])
                self.assertEqual(run(base, head, *common).returncode, 0)
                self.assertEqual(run(base, head, *common, "--strict-scope").returncode, 1)
                self.assertEqual(run(base, head, *common, "--min-coverage", "66.6").returncode, 0)
                self.assertEqual(run(base, head, *common, "--min-coverage", "66.7").returncode, 1)
                self.assertEqual(run(head, base, *common, "--max-drop-pp", "1").returncode, 1)
                out = self.tmp / f"{fmt}.html"
                self.assertEqual(run(base, head, "--html", out, "--explain").returncode, 0)
                page = out.read_text(encoding="utf-8")
                self.assertNotIn("<i>", page)
                self.assertIn("Diagnosis [", page)
                self.assertEqual(run(head, "--html", out).returncode, 0)

    def test_tests_flag_is_advisory(self):
        cov = self.write("c.info", lcov({"f": {1: 1, 2: 0}}))
        old = self.write("old.xml", junit([("a", "pass"), ("b", "pass")]))
        new = self.write("new.xml", junit([("a", "fail")]))
        for extra, code in (((), 0), (("--min-coverage", "60"), 1)):
            report = self.report(cov, cov, "--tests", old, new, *extra, code=code)
            self.assertEqual(report["diagnosis"]["code"], "tests_changed_only")
            self.assertEqual(report["diagnosis"]["severity"], "caution")
            self.assertEqual(report["test_health"]["change_counts"]["regression"], 1)


class DirectoryMode(Base):
    CLOVER = ('<?xml version="1.0"?><coverage generated="1" clover="3.2.0"><project><metrics/>'
              '<file name="f"><line num="1" count="1" type="stmt"/></file></project></coverage>')

    def pair(self):
        for side in ("b", "h"):
            self.write(f"{side}/lcov.info", lcov({"f": {1: 1}}))
        return self.tmp / "b", self.tmp / "h"

    def test_unrelated_files_are_skipped(self):
        base, head = self.pair()
        self.write("h/junit.xml", junit([("a", "pass")]))
        self.write("h/pom.xml", "<project/>")
        self.write("h/notes.info", "hello")
        self.write("h/pkg.json", "{}")
        report = self.report(base, head, "--strict-scope")
        self.assertEqual(list(report["profiles"]), ["lcov.info"])

    def test_stray_clover_xml_is_skipped(self):
        base, head = self.pair()
        self.write("b/clover.xml", self.CLOVER)
        self.write("h/clover.xml", self.CLOVER)
        self.report(base, head)


def _without_new_identity_notice(stdout: bytes) -> bytes:
    """Only the new exact line identity sentence, with native LF or CRLF."""
    return re.sub(
        rb"^No net change in covered \(\d+\) or total measured \(\d+\) executable lines\. "
        rb"Line identity is unknown without source/diff data\.\r?\n", b"", stdout, flags=re.M)


class Compatibility(Base):
    """Go and coverage.py output must be byte-identical to tag v0.6.4 except the two explicitly documented presentation changes."""

    def setUp(self):
        super().setUp()
        self.old = self.tmp / "old"
        self.old.mkdir()
        for name in ("coverwhy.py", "pydiff.py"):
            shown = subprocess.run(["git", "-C", str(ROOT), "show", f"v0.6.4:{name}"], capture_output=True)
            if shown.returncode:
                self.skipTest("tag v0.6.4 is not available")
            (self.old / name).write_bytes(shown.stdout)

    def same(self, args, cwd=ROOT, stderr=True):
        results = []
        for script in (self.old / "coverwhy.py", ROOT / "coverwhy.py"):
            out = self.tmp / "report.html"
            out.unlink(missing_ok=True)
            extra = ["--html", out] if "HTML" in args else []
            done = run(*[a for a in args if a != "HTML"], *extra, script=script, cwd=cwd)
            # Threshold runs may add advisory warnings on stderr; nothing else may change.
            kept = b"".join(row for row in done.stderr.splitlines(True)
                            if not row.startswith(b"Warning: thresholds "))
            html = out.read_bytes() if out.exists() else None
            if html is not None and script == ROOT / "coverwhy.py":
                # Rendered numbers, text, rows, labels and layout must still match stable.
                # Only the generator version and colour of the headline delta can differ.
                html = html.replace(f"<footer>Generated by CoverWhy v{__version__} ".encode("ascii"),
                                    b"<footer>Generated by CoverWhy v0.6.4 ")
                html = html.replace(b".neg{color:#b34b33}.warn{color:#764210}", b".neg{color:#b34b33}")
                html = re.sub(
                    rb'(<div class="kpi"><small>Delta</small><strong class=")(?:warn|neutral)(">)([+-])',
                    lambda m: m[1] + (b"neg" if m[3] == b"-" else b"pos") + m[2] + m[3],
                    html,
                )
            stdout = done.stdout
            if script == ROOT / "coverwhy.py":
                # Permit only the new exact equal-count line identity caveat. All other
                # stdout bytes, HTML, stderr and exit codes must still match the old CLI.
                stdout = _without_new_identity_notice(stdout)
            results.append((done.returncode, stdout, html,
                            kept if stderr and done.returncode < 2 else None))
        self.assertEqual(results[0], results[1], args)

    def test_identity_notice_normalizer_preserves_every_other_byte(self):
        notice = (b"No net change in covered (3) or total measured (7) executable lines. "
                  b"Line identity is unknown without source/diff data.")
        for newline in (b"\n", b"\r\n"):
            before = b"unchanged header" + newline
            after = b"Warning: some other warning" + newline
            self.assertEqual(_without_new_identity_notice(before + notice + newline + after), before + after)
            self.assertEqual(_without_new_identity_notice(before + notice + b" unexpected" + newline + after),
                             before + notice + b" unexpected" + newline + after)

    def test_examples_byte_identical(self):
        examples = ROOT / "examples"
        pairs = [(examples / "base.out", examples / "head.out"),
                 (examples / "python-base.json", examples / "python-head.json")]
        walk = examples / "walkthrough"
        for folder in sorted(p for p in walk.iterdir() if p.is_dir()):
            files = {p.name.split(".")[0].split("-")[0]: p for p in folder.iterdir()
                     if p.suffix in (".out", ".json")}
            if "base" in files and "head" in files:
                pairs.append((files["base"], files["head"]))
        self.assertGreater(len(pairs), 2)
        for base, head in pairs:
            for flags in ((), ("--json",), ("--by-package",), ("--by-package", "--json", "HTML"),
                          ("--strict-scope",), ("--min-coverage", "99"), ("--max-drop-pp", "0"),
                          ("--exclude", "*db*"), ("--normalize-separators",), ("HTML",)):
                with self.subTest(base=str(base.relative_to(ROOT)), flags=flags):
                    self.same([base, head, *flags])
            for single in (base, head):
                for flags in ((), ("--json",), ("HTML",)):
                    self.same([single, *flags])

    def test_directory_byte_identical(self):
        for side in ("base", "head"):
            self.write(f"{side}/go.out", (ROOT / "examples" / f"{side}.out").read_text())
            self.write(f"{side}/py.json", (ROOT / "examples" / f"python-{side}.json").read_text())
        for flags in ((), ("--json",), ("--strict-scope", "HTML")):
            self.same(["base", "head", *flags], cwd=self.tmp)

    def test_directory_with_extra_coverage_xml_unchanged(self):
        for side in ("base", "head"):
            self.write(f"{side}/py.json", (ROOT / "examples" / "python-head.json").read_text())
        self.write("head/coverage.xml", cobertura({"f": {1: 1}}))
        # stderr differs on purpose: the skipped file is named in a warning.
        self.same(["base", "head", "--strict-scope"], cwd=self.tmp, stderr=False)


class Diagnosis(Base):
    def test_ambiguous_tests_are_not_called_unchanged(self):
        cov = self.write("c.info", lcov({"f": {1: 1}}))
        old = self.write("old.xml", junit([("t", "pass"), ("t", "skip")]))
        new = self.write("new.xml", junit([("t", "skip"), ("t", "pass")]))
        report = self.report(cov, cov, "--tests", old, new)
        self.assertEqual(report["test_health"]["change_counts"]["ambiguous_identity"], 1)
        self.assertNotIn("no changes seen", " ".join(report["diagnosis"]["facts"]))


if __name__ == "__main__":
    unittest.main()
