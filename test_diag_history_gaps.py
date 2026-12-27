"""history must not deny that a test is missing from a run between two runs that list it."""
import tempfile
import unittest
from pathlib import Path

import coverwhy_tests_cli as cli
import coverwhy_triage as triage

CLEAN = "No repeated failures or missing tests in"
BODY = {"P": "", "F": "<failure/>", "S": "<skipped/>", "?": ""}


class HistoryGaps(unittest.TestCase):
    def past(self, **rows):
        """One pattern per test, one character per run; "." is absent and "?" is listed twice."""
        with tempfile.TemporaryDirectory() as folder:
            runs = []
            for number in range(len(next(iter(rows.values())))):
                cases = "".join(f'<testcase classname="c" name="{name}">{BODY[row[number]]}</testcase>' * (1 + (row[number] == "?"))
                                for name, row in rows.items() if row[number] != ".")
                path = Path(folder, f"{number}.xml")
                path.write_text(f'<testsuite name="s" id="{number}">{cases}</testsuite>', encoding="utf-8")
                runs.append(triage.read_run(path))
            return triage.history(runs)

    def test_gap_is_reported_with_its_run(self):
        result = self.past(keep="PPPPP", a="P.P..", b="P..PP", c="P.PPP")
        self.assertNotIn(CLEAN, result["headline"])
        self.assertIn("3 tests are missing from a run in between", result["headline"])
        self.assertEqual({r["name"]: r["missing_from_runs"] for r in result["missing_in_between"]}, {"a": [2], "b": [2, 3], "c": [2]})
        texts = [n["text"] for n in result["notes"] if n["code"] == "missing_in_between"]
        self.assertEqual(texts, ["Run 2 does not list 3 tests that are listed before and after it, for example c::a.",
                                 "Run 3 does not list 1 test that is listed before and after it, for example c::b."])
        self.assertEqual([r["name"] for r in result["missing_from_last_run"]], ["a"])

    def test_equal_totals_do_not_hide_a_gap(self):
        result = self.past(keep="PPP", lost="P.P", other=".P.")
        self.assertEqual([run["tests"] for run in result["runs"]], [2, 2, 2])
        self.assertIn("1 test is missing from a run in between", result["headline"])

    def test_gap_of_a_failing_or_repeated_test(self):
        failing = self.past(keep="PPP", a="F.F")
        self.assertIn("missing from a run in between", failing["headline"])
        self.assertEqual([r["name"] for r in failing["always_failing"]], ["a"])
        repeated = self.past(keep="PPP", a="?.?")
        self.assertNotIn(CLEAN, repeated["headline"])
        self.assertEqual(repeated["missing_in_between"], [])

    def test_first_seen_later_is_not_missing(self):
        result = self.past(keep="PPP", new=".PP", newer="..P")
        self.assertEqual(result["headline"], "No repeated failures or missing tests in 3 runs; 2 tests first appear after run 1.")
        self.assertEqual((result["missing_in_between"], result["notes"]), ([], []))

    def test_complete_and_last_run_cases_are_unchanged(self):
        self.assertEqual(self.past(a="PPP", b="PSP")["headline"], "No repeated failures or missing tests in 3 runs.")
        ended = self.past(a="PPP", b="PP.")
        self.assertEqual(ended["headline"], "1 test is missing from the last run.")
        self.assertEqual(ended["missing_in_between"], [])

    def test_text_output_names_the_run(self):
        text = cli.render(self.past(keep="PPP", a="P.P"))
        self.assertIn("1 test is missing from a run in between", text)
        self.assertIn("Run 2 does not list 1 test", text)
        self.assertIn("c::a", text)


if __name__ == "__main__":
    unittest.main()
