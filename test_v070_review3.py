"""Third independent review of v0.7.0. expectedFailure marks an open defect."""
import os
import random
import unittest

import coverwhy
from test_v070_review import DROP, GOOD, cobertura, lcov, py
import test_v070_review2 as second
from test_v070_review2 import JUNIT, Helpers, run_main


class OneSidedSameAsV063(second.SameAsV063):
    """One directory has native reports; the other has none and no LCOV or Cobertura."""
    test_exit_code_stdout_and_json = None
    test_unrelated_xml_does_not_stop_a_one_sided_comparison = None

    def test_one_sided_with_other_xml(self):
        rng = random.Random(64)
        noise = [("junit.xml", JUNIT), ("r/clover.xml", '<coverage clover="4"><project/></coverage>'),
                 ("pom.xml", "<project/>"), ("dir.info", "PKG-INFO"), ("package.json", '{"name": "x"}')]
        here = os.getcwd()
        self.addCleanup(os.chdir, here)
        compared = 0
        for trial in range(300):
            native = rng.choice(["base", "head"])
            for side in ("base", "head"):
                (self.tmp / str(trial) / side).mkdir(parents=True)
                for name, text in rng.sample(noise, rng.randint(0, 4)):
                    self.put(f"{trial}/{side}/{name}", text)
            for name in rng.sample(["c.json", "s/c.json", "t/c.out"], rng.randint(1, 2)):
                hit = rng.randint(0, 1)
                text = py(a=(hit, 2)) if name.endswith("json") else f"mode: set\nf.go:1.1,2.2 1 {hit}\nf.go:3.1,4.2 1 1\n"
                self.put(f"{trial}/{native}/{name}", text)
            if rng.random() < 0.3:  # one side may also hold LCOV beside its own native report
                self.put(f"{trial}/{native}/l.info", lcov(a=(1, 2)))
            args = ["base", "head"]
            for flag in (["--json"], ["--strict-scope"], ["--min-coverage", "50"], ["--max-drop-pp", "5"]):
                if rng.random() < 0.3:
                    args += flag
            os.chdir(self.tmp / str(trial))
            old, new = run_main(self.old, args), run_main(coverwhy, args)
            self.assertEqual(old[:2], new[:2], (trial, args, old[2], new[2]))
            compared += old[0] != 2
        os.chdir(here)
        self.assertGreater(compared, 100)


class OpenDefects(Helpers):
    @unittest.expectedFailure
    def test_unopenable_xml_beside_native_reports_is_ignored_as_in_v063(self):
        """v0.6.3 and 540fa33 exit 0; a dangling link (or unreadable file) named *.xml now exits 2."""
        self.dirs({"c.json": GOOD}, {"c.json": GOOD})
        try:
            (self.tmp / "head/old.xml").symlink_to("gone.xml")
        except OSError:
            self.fail("symlinks unavailable here")  # keeps the expected failure
        result = self.gate(*DROP)
        self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.expectedFailure
    def test_added_cobertura_report_with_summary_mismatch_warns(self):
        """The contract promises a warning and a Note. A report new in head passes --min-coverage at
        100% (1/1) although it declares 1/10, with neither."""
        short = cobertura(count=1, root='<coverage lines-valid="10" lines-covered="1">')
        self.dirs({"a.xml": cobertura()}, {"a.xml": cobertura(), "new.xml": short})
        result = self.gate("--min-coverage", "50")
        self.assertIn("disagrees", result.stdout + result.stderr)


class Changes(Helpers):
    def test_exclude_and_separators_with_incomplete_lcov(self):
        text = lcov(a=(9, 10)) + "SF:src\\gen.js\nDA:1,1\nLF:9\nend_of_record\n"
        for flags, code in (((), 1), (("--normalize-separators",), 1), (("--exclude", "src/gen.js"), 0),
                            (("--normalize-separators", "--exclude", "src/*"), 0), (("--exclude", "a.js"), 1)):
            with self.subTest(flags=flags):
                self.assertEqual(self.pair(text, text, *DROP, *flags).returncode, code)
                self.assertEqual(self.cli("h.txt", "--min-coverage", "0", *flags).returncode, code)


if __name__ == "__main__":
    unittest.main()
