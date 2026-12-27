"""Second independent review of v0.7.0: format selection, incomplete reports, warnings, document claims.

expectedFailure marks an open defect; the test states the wanted or documented behaviour.
"""
import contextlib
import importlib.util
import io
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import coverwhy
import testhealth
import test_v070_review as first
from test_v070_review import DROP, GO, GOOD, ROOT, cobertura, lcov, py

JUNIT = '<testsuites><testsuite name="s"/></testsuites>'
PATCH = "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-x\n+y\n"


def run_main(module, args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = module.main(args)
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


class Helpers(first.Case):
    def pair(self, base, head, *args):
        return self.cli(self.put("b.txt", base), self.put("h.txt", head), *args)


class SameAsV063(Helpers):
    """Randomised: both directories hold Go or coverage.py reports, with other files around them."""

    @classmethod
    def setUpClass(cls):
        shown = subprocess.run(["git", "-C", str(ROOT), "show", "v0.6.3:coverwhy.py"], capture_output=True)
        if shown.returncode:
            raise unittest.SkipTest("tag v0.6.3 is not available")
        cls.old_dir = tempfile.mkdtemp()
        cls.addClassCleanup(shutil.rmtree, cls.old_dir)
        path = Path(cls.old_dir) / "coverwhy_v063.py"
        path.write_bytes(shown.stdout)
        spec = importlib.util.spec_from_file_location("coverwhy_v063", path)
        cls.old = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.old)

    def test_exit_code_stdout_and_json(self):
        rng = random.Random(63)

        def content(name):
            if name.endswith(".xml"):
                return rng.choice([JUNIT, cobertura(), "<broken"])
            if name.endswith(".info"):
                return rng.choice([lcov(a=(1, 2)), "junk"])
            if name == "package.json":
                return '{"name": "x"}'
            if name.endswith(".json"):
                c = rng.randint(0, 5)
                return rng.choice([py(a=(c, 5), b=(1, 2)), py(a=(c, 5)), py(b=(2, 2), c=(0, 0)), GO])
            return "mode: set\n" + "".join(
                f"{f}.go:{i}.1,{i}.9 {rng.randint(1, 3)} {rng.randint(0, 1)}\n" for f in "ab" for i in (1, 2))

        names = ["c.json", "s/c.json", "c.out", "t/d.cov", "package.json", "c.xml", "s/j.xml", "l.info", "w/l.info"]
        here = os.getcwd()
        self.addCleanup(os.chdir, here)
        compared = 0
        for trial in range(400):
            root = self.tmp / str(trial)
            for side in ("base", "head"):
                chosen = set(rng.sample(names, rng.randint(1, 5))) | {rng.choice(["c.json", "c.out"])}
                for name in chosen:
                    self.put(f"{trial}/{side}/{name}", content(name))
            args = ["base", "head"]
            for flag in (["--json"], ["--strict-scope"], ["--by-package"], ["--max-drop-pp", "5"],
                         ["--min-coverage", "50"], ["--format", rng.choice(["go", "coverage-py"])], ["--exclude", "b*"]):
                if rng.random() < 0.3:
                    args += flag
            os.chdir(root)
            old, new = run_main(self.old, args), run_main(coverwhy, args)
            # Permit only the intentionally added exact equal-count line identity caveat.
            new_stdout = re.sub(
                r"^No net change in covered \(\d+\) or total measured \(\d+\) executable lines\. "
                r"Line identity is unknown without source/diff data\.\n", "", new[1], flags=re.M)
            self.assertEqual(old[:2], (new[0], new_stdout), (trial, args, old[2], new[2]))
            compared += old[0] != 2
        os.chdir(here)
        self.assertGreater(compared, 150)

    def test_unrelated_xml_does_not_stop_a_one_sided_comparison(self):
        """v0.6.3 exits 0 here. JUnit XML beside a report makes a new or emptied folder exit 2, and the
        message says the other directory has LCOV/XML files although it has none."""
        self.dirs({"readme.txt": "x"}, {"c.json": GOOD, "junit.xml": JUNIT})
        result = self.gate("--min-coverage", "50")
        self.assertEqual(result.returncode, 0, result.stderr)


class ContractTable(Helpers):
    """Each row of the threshold table in docs/design/v0.7.0-contract.md."""

    def test_rows(self):
        ok = lcov(a=(9, 10))
        two = lcov(a=(9, 10), b=(9, 10))
        rows = (  # name, base files, head files, exit, exit with --strict-scope, warning
            ("no longer a report", {"o.info": ok, "r.info": ok}, {"o.info": ok, "r.info": "TN:\n"}, 1, 1, ""),
            ("malformed", {"r.info": ok}, {"r.info": ok[:-8]}, 2, 2, ""),
            ("malformed xml", {"r.xml": cobertura()}, {"r.xml": cobertura()[:-30]}, 2, 2, ""),
            ("declares more", {"r.info": ok}, {"r.info": ok.replace("end_of", "LF:12\nend_of")}, 1, 1, ""),
            ("report absent", {"o.info": ok, "r.info": ok}, {"o.info": ok}, 0, 1, "1 report(s) missing in head"),
            ("file only in base", {"r.info": two}, {"r.info": ok}, 0, 1, "1 file(s) that are only in the base"),
            ("no measured lines", {"r.info": two}, {"r.info": lcov(a=(9, 10), b=(0, 0))}, 0, 0, "no measured lines"),
        )
        for name, base, head, plain, strict, warning in rows:
            for side in ("base", "head"):
                shutil.rmtree(self.tmp / side, ignore_errors=True)
            self.dirs(base, head)
            for flags in (DROP, ("--min-coverage", "0")):
                with self.subTest(name, flags=flags):
                    result = self.gate(*flags)
                    self.assertEqual(result.returncode, plain, result.stderr)
                    self.assertIn(warning, result.stderr)
                    self.assertEqual(self.gate(*flags, "--strict-scope").returncode, strict)

    def test_format_selection(self):
        good, bad = lcov(a=(9, 10)), lcov(a=(0, 10))
        self.dirs({"c.json": GOOD, "l.info": good, "x.xml": cobertura()},
                  {"c.json": GOOD, "l.info": bad, "x.xml": cobertura(hits=0)})
        self.assertEqual(self.gate(*DROP).returncode, 0)
        self.assertIn("4 LCOV/XML file(s)", self.gate(*DROP).stderr)
        for fmt, code in (("coverage-py", 0), ("lcov", 1), ("cobertura", 1)):
            result = self.gate(*DROP, "--format", fmt)
            self.assertEqual(result.returncode, code, result.stderr)
            self.assertNotIn("not compared", result.stderr)
        (self.tmp / "head/c.json").unlink()
        self.assertEqual(self.gate(*DROP).returncode, 2)

    def test_go_profile_cut_between_lines_is_documented_as_undetectable(self):
        full = "mode: set\nf.go:1.1,2.2 1 1\nf.go:3.1,4.2 1 0\n"
        self.assertEqual(self.pair(full, "\n".join(full.split("\n")[:2]) + "\n", *DROP).returncode, 0)
        self.assertIn("or a Go profile cut between two lines | Cannot be detected",
                      (ROOT / "docs/design/v0.7.0-contract.md").read_text(encoding="utf-8"))

    def test_repeated_cobertura_records_do_not_hide_missing_lines(self):
        """lines-valid=10 with five distinct lines in both method and class form still warns."""
        lines = "".join(f'<line number="{i}" hits="1"/>' for i in range(1, 6))
        head = ('<coverage lines-valid="10" lines-covered="1"><packages><package><classes><class filename="a.js">'
                f'<methods><method><lines>{lines}</lines></method></methods><lines>{lines}</lines>'
                "</class></classes></package></packages></coverage>")
        self.assertIn("disagrees with its line records", self.pair(cobertura(), head, *DROP).stderr)

    def test_coverage_py_summary_mismatch_is_exit_2(self):
        """Not exit 1 as the table's "own summary" row says; still loud, as in v0.6.3."""
        head = GOOD[:-1] + ', "totals": {"num_statements": 12}}'
        self.assertEqual(self.pair(GOOD, head, *DROP).returncode, 2)

    def test_class_directly_in_package_is_rejected(self):
        text = '<coverage><packages><package><class filename="a"/></package></packages></coverage>'
        self.assertEqual(self.pair(text, text).returncode, 2)


class IncompleteGate(Helpers):
    INCOMPLETE = "SF:gen.js\nDA:1,1\nLF:9\nend_of_record\n"

    def test_no_repository_report_is_called_incomplete(self):
        seen = 0
        for folder in ("tests", "examples"):
            for path in sorted((ROOT / folder).rglob("*")):
                if path.suffix not in (".info", ".xml", ".json", ".out") or "junit" in path.name:
                    continue
                try:
                    profile = coverwhy.read_profile(path)
                except ValueError:
                    continue
                seen += 1
                with self.subTest(path=str(path)):
                    if path.parent == ROOT / "tests/fixtures/diagnosis-integrity" and path.name in ("base.xml", "head.xml"):
                        self.assertTrue(profile.incomplete)
                    else:
                        self.assertEqual(profile.incomplete, ())
        self.assertGreater(seen, 40)

    def test_only_gates_use_it_and_only_for_the_checked_side(self):
        broken, good = self.INCOMPLETE, lcov(gen=(1, 1))
        self.assertEqual(self.pair(good, broken).returncode, 0)
        self.assertEqual(self.pair(broken, good, *DROP).returncode, 1)
        self.assertEqual(self.pair(broken, good, "--min-coverage", "0").returncode, 0)
        self.assertEqual(self.cli(self.put("h.info", broken), "--min-coverage", "0").returncode, 1)
        self.dirs({"o.info": good}, {"o.info": good, "n.info": broken})
        self.assertEqual(self.gate("--min-coverage", "0").returncode, 1)

    def test_excluded_file_does_not_fail_the_gate(self):
        """False positive: gen.js is excluded from measurement but still fails the threshold."""
        text = lcov(a=(9, 10)) + self.INCOMPLETE
        result = self.pair(text, text, "--exclude", "gen.js", *DROP)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_real_dotnet_report_with_inflated_lines_valid(self):
        """False positive on a real published report: ReportGenerator's Cobertura_dotnettest_old.xml
        (sha256 48493cb93657efd5..., named in the producers README) declares 14183 lines and holds
        412 records on its own, so every threshold on that producer fails. Reduced here."""
        text = cobertura(root='<coverage line-rate="0.2565" lines-covered="3639" lines-valid="14183">')
        self.assertEqual(self.pair(text, text, *DROP).returncode, 0)


class Warnings(Helpers):
    def test_diff_mode_and_escaping(self):
        self.put("p.diff", PATCH)
        for head, words in ((GOOD, "only in the base report"), (py(a=(9, 10), b=(0, 0)), "")):
            result = self.pair(py(a=(9, 10), b=(5, 10)), head, "--diff", "p.diff", *DROP)
            self.assertEqual(result.returncode, 0)
            self.assertIn(words, result.stderr)
        result = self.cli("a\n::error::\x1b[31m.json")
        self.assertEqual(result.returncode, 2)
        self.assertNotIn("\n::error::", result.stderr)
        self.assertNotIn("\x1b", result.stderr)

    def test_diff_mode_warns_about_an_emptied_file(self):
        """Pair mode warns; --diff neither warns nor lists b.py."""
        self.put("p.diff", PATCH)
        result = self.pair(py(a=(9, 10), b=(5, 10)), py(a=(9, 10), b=(0, 0)), "--diff", "p.diff", *DROP)
        self.assertIn("no measured lines", result.stderr)

    def test_action_shows_whole_warnings(self):
        for head, end in ((lcov(a=(9, 10)), "lists differ."), (lcov(a=(9, 10), b=(0, 0)), "does not detect this.")):
            env = {k: v for k, v in os.environ.items() if not k.startswith("COVER_")}
            env.update(COVER_BASE=str(self.put("b.info", lcov(a=(9, 10), b=(5, 10)))), COVER_MAX_DROP_PP="0",
                       COVER_HEAD=str(self.put("h.info", head)), GITHUB_OUTPUT=str(self.tmp / "o"),
                       GITHUB_STEP_SUMMARY=str(self.put("s.md", "")))
            done = subprocess.run([sys.executable, "-I", "-B", str(ROOT / "summary.py")], env=env, capture_output=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            lines = [x for x in (self.tmp / "s.md").read_text(encoding="utf-8").split("\n") if "**Warning:**" in x]
            self.assertEqual(len(lines), 1)
            self.assertTrue(lines[0].endswith(end), lines)


class JoinedShards(Helpers):
    TAIL = "SF:b.js\nDA:1,1\nLF:1\nLH:1\nend_of_record\n"

    def test_every_cut_of_a_simple_first_shard_is_loud(self):
        first_shard = "SF:a.js\nFN:1,run\nFNDA:1,run\nDA:1,1\nDA:2,0\nLF:2\nLH:1\nend_of_record\n"
        for cut in range(1, len(first_shard)):
            if first_shard[cut - 1] == "\n" and cut != len(first_shard):
                continue
            with self.subTest(text=first_shard[:cut][-12:]):
                try:
                    profile = coverwhy.parse_profile(first_shard[:cut] + self.TAIL, "lcov")
                except ValueError:
                    continue
                self.assertTrue(profile.notes or profile.incomplete)

    def test_joined_branch_record_is_at_least_noted(self):
        for record in ("BRF:0", "BRDA:1,0,0,1", "FNF:0"):
            profile = coverwhy.parse_profile(f"SF:a.js\nDA:9,1\n{record}{self.TAIL}", "lcov")
            self.assertEqual(list(profile.files), ["a.js"])  # b.js is lost and its line counted under a.js
            self.assertTrue(any("malformed" in note for note in profile.notes), profile.notes)


class Retries(Helpers):
    def statuses(self, *bodies):
        body = "".join(first.test_case(f"t{i}", b) for i, b in enumerate(bodies))
        report = testhealth.read_report(self.put("r.xml", f'<testsuite name="s">{body}</testsuite>'))
        return [c.status for c in report.cases]

    def test_status_rules(self):
        self.assertEqual(self.statuses(
            "<failure/><rerunFailure/>", "<rerunError/><error/>", "<failure/><flakyFailure/>",
            "<flakyError/>", "<rerunFailure/>", "<skipped/><rerunFailure/>"),
            ["failure", "error", "unknown", "unknown", "unknown", "unknown"])

    def test_guide_describes_the_rerun_rule(self):
        """docs/test-health.md still says every recognized rerun tag makes the record unknown."""
        text = re.sub(r"\s+", " ", (ROOT / "docs/test-health.md").read_text(encoding="utf-8"))
        self.assertIn("mark the record unknown, unless a `failure` or `error` child comes only with", text)


class DocumentClaims(unittest.TestCase):
    def read(self, name):
        return re.sub(r"\s+", " ", (ROOT / name).read_text(encoding="utf-8"))

    def test_flutter_report_count(self):
        """formats.md says 5 parsed Flutter reports; the evidence lists 5 not copied plus 1 copied."""
        rows = [x for x in (ROOT / "tests/fixtures/lcov/dart/README.md").read_text(encoding="utf-8").split("\n")
                if re.match(r"\| \S+/\S+ (\| [0-9a-f]{40}|\(Dart\))", x) and "(Dart)" not in x]
        self.assertIn(f"({len(rows) + 1} public reports)", self.read("docs/formats.md"))

    def test_changelog_directory_claim(self):
        """"unchanged" is untrue when only one directory has them: 0/1 in v0.6.3, exit 2 now."""
        self.assertNotIn("Directory comparisons that contain Go or coverage.py reports are unchanged;",
                         self.read("CHANGELOG.md"))

    def test_links_and_release_labels(self):
        for name in ("docs/formats.md", "docs/try-it.md", "docs/design/v0.7.0-release-plan.md"):
            text = (ROOT / name).read_text(encoding="utf-8")
            for link in re.findall(r"\]\((?!http|#)([^)#]+)", text):
                self.assertTrue((ROOT / name).parent.joinpath(link).exists(), (name, link))
        self.assertIn('RELEASED_VERSION="0.7.2"', self.read("docs/index.html"))
        self.assertIn("pip install coverwhy==0.7.2", self.read("README.md"))
        self.assertNotIn("Preview: not in the published CLI yet", self.read("README.md"))


if __name__ == "__main__":
    unittest.main()
