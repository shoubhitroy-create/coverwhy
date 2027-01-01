"""Markdown projection of actual fixed-cohort checkpoint CLI fixtures."""
import json
import unittest

import coverwhy_portfolio_trend as trend
import test_portfolio_trend as fixture


class TrendMarkdownCLI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        helper = fixture.PortfolioTrendCLI
        helper.setUpClass()
        cls.addClassCleanup(helper.doClassCleanups)
        cls.helper = helper

    def invoke(self, *points, members=None, as_markdown=True, expected=0):
        helper = self.helper
        path = helper.root / "render-manifest.json"
        path.write_text(json.dumps({"members": members or helper.members,
                                    "checkpoints": list(points)}), encoding="utf-8")
        args = [path] + (["--markdown"] if as_markdown else [])
        result = helper.invoke("coverwhy_portfolio_trend", *args)
        self.assertEqual(result.returncode, expected, result.stderr)
        if expected:
            return result
        return result.stdout.decode("utf-8").replace("\r\n", "\n")

    def test_mixed_units_withheld_gap_and_exact_adjacent_delta_projection(self):
        h = self.helper
        before = h.db.read_bytes()
        points = [h.point(f"c{n}", f"r{n}", f"r{n}", f"r{n}") for n in range(1, 5)]
        raw = self.invoke(*points, as_markdown=False)
        text = self.invoke(*points)
        self.assertEqual(text, trend.render_markdown(json.loads(raw)) + "\n")
        self.assertIn("**Status:** evidence incomplete", text)
        self.assertIn("| 1. c1 | None | lines | observed checkpoint | 2/2 | "
                      "2026-01-01T00:00:00Z to 2026-01-01T00:00:00Z | "
                      "3/10 (30.000000%) | No prior checkpoint |", text)
        self.assertIn("| 2. c2 | c1 | lines | incomplete cohort | 1/2 | Unavailable | "
                      "Withheld | Withheld: adjacent checkpoint incomplete |", text)
        self.assertIn("c2 / lines unavailable members: large: expected run not recorded", text)
        self.assertIn("| 2. c2 | c1 | statements | observed checkpoint | 1/1 | "
                      "2026-01-02T00:00:00Z to 2026-01-02T00:00:00Z | "
                      "5/8 (62.500000%) | +2.500000 pp; covered -1, measured -2 |", text)
        self.assertIn("| 3. c3 | c2 | lines | observed checkpoint | 2/2 | "
                      "2026-01-03T00:00:00Z to 2026-01-03T00:00:00Z | "
                      "6/10 (60.000000%) | Withheld: adjacent checkpoint incomplete |", text)
        self.assertIn("5/10 (50.000000%) | -10.000000 pp; covered -1, measured +0 |", text)
        self.assertIn("## Independent JUnit checkpoint records", text)
        self.assertIn("6 records; 6 passed, 0 failed", text)
        self.assertIn("c2 / JUnit unavailable members: large: expected run not recorded", text)
        self.assertIn("Withheld JUnit totals are unavailable evidence, not zero test records", text)
        self.assertIn("## Explicit member selections", text)
        self.assertIn("| 2. c2 | large | r2 | No saved observation | expected run not recorded |", text)
        self.assertIn("No combined score, interpolation, carried observation or gap-bridging delta", text)
        self.assertNotIn(str(h.root), text)
        self.assertEqual(text, self.invoke(*points, members=list(reversed(h.members))))
        self.assertEqual(h.db.read_bytes(), before)

    def test_overlapping_windows_keep_current_totals_and_withhold_delta(self):
        h = self.helper
        text = self.invoke(h.point("first", "r1", "r3", "r1"),
                           h.point("second", "r2", "r4", "r2"))
        self.assertIn("| 2. second | first | lines | observed checkpoint | 2/2 | "
                      "2026-01-02T00:00:00Z to 2026-01-04T00:00:00Z | "
                      "6/10 (60.000000%) | Withheld: overlapping endpoint windows |", text)
        self.assertIn("| 2. second | first | statements | observed checkpoint | 1/1 |", text)
        self.assertIn("Checkpoint order is caller-declared; observation windows are not synchronized", text)

    def test_unknown_selection_and_limited_export_are_not_assigned_observations(self):
        h = self.helper
        limited = h.export("render-truncated.json", "trend", "small", None, "--limit", 1)
        members = [dict(m, history=limited.name) if m["project"] == "small" else m for m in h.members]
        text = self.invoke(h.point("first", "r1", "not-listed", "r1"),
                           h.point("second", "r5", None, "r2"), members=members)
        self.assertIn("small / main / unit-linux / unflagged | lcov | lines | trend; limited", text)
        self.assertIn("first / lines unavailable members: large: run not in export; small: run not in export", text)
        self.assertIn("| 2. second | large | Not selected | No saved observation | not selected |", text)
        self.assertIn("second / lines unavailable members: large: not selected; small: incomplete", text)

    def test_invalid_selection_keeps_exit_code_and_stderr_only(self):
        h = self.helper
        points = [h.point("first", "r1", "r1", "r1"),
                  h.point("second", "r2", "r2", "r1")]
        md = self.invoke(*points, expected=2)
        default = self.invoke(*points, expected=2, as_markdown=False)
        self.assertFalse(md.stdout)
        self.assertEqual(md.stderr, default.stderr)
        self.assertIn(b"invalid, incompatible or over-limit checkpoint selection", md.stderr)


if __name__ == "__main__":
    unittest.main()
