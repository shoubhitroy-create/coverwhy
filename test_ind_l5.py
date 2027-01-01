"""Keep line-level serialization work out of the text gate."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import coverwhy_multi_report as merge


class MergeCost(unittest.TestCase):
    def test_text_gate_does_not_sort_line_identities(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = (Path(tmp) / name for name in ("a.info", "b.info"))
            a.write_text("SF:f\nDA:2,1\nDA:1,0\nend_of_record\n")
            cmd = [str(a), str(b), "--format", "lcov", "--same-revision-and-config",
                   "--min-coverage", "100"]
            for extra, status in [("DA:2,0\n", 0), ("", 1)]:
                b.write_text("SF:f\nDA:1,1\n" + extra + "end_of_record\n")
                text, machine = io.StringIO(), io.StringIO()
                with redirect_stderr(io.StringIO()):
                    with patch.object(merge, "sorted", wraps=sorted, create=True) as order:
                        with redirect_stdout(text):
                            self.assertEqual(merge.main(cmd), status)
                        for call in order.call_args_list:
                            self.assertFalse(any(isinstance(v, tuple) for v in call.args[0]))
                    with redirect_stdout(machine):
                        self.assertEqual(merge.main(cmd + ["--json"]), status)
                self.assertIn("N/A exact coverage" if status else "2/2", text.getvalue())
                result = json.loads(machine.getvalue())
                self.assertEqual(result["covered_ids"], [["f", 1], ["f", 2]])
                self.assertEqual(result["scope_disagreement_ids"], [["f", 2]] if status else [])
                self.assertEqual(result["line_hits"], {"f": {"1": True, "2": True}})

    def test_flag_checksum_and_missing_inventory_summary_matches_details(self):
        # A missing flag and conflicting checksums independently prevent an
        # exact gate, even if the per-flag literal coverage is favorable.
        a = ("SF:/unit/src/a.py\nDA:1,1,checksum-a\nDA:2,0\nend_of_record\n"
             "SF:/unit/src/b.py\nDA:1,1\nend_of_record\n")
        b = ("SF:/integration/src/a.py\nDA:1,0,checksum-b\nDA:2,1\nDA:3,1\nend_of_record\n"
             "SF:/integration/src/b.py\nDA:1,0\nend_of_record\n")
        options = dict(report_roots=["/unit", "/integration"], same_revision_and_config=True,
                       report_flags=["unit", "integration"], expected_flags=["unit", "integration", "browser"])
        full = merge.merge_line_reports([a,b], "lcov", **options)
        with patch.object(merge, "sorted", wraps=sorted, create=True) as order:
            summary = merge.merge_line_reports([a,b], "lcov", include_identities=False, **options)
            for call in order.call_args_list:
                self.assertFalse(any(isinstance(v, tuple) for v in call.args[0]))
        details = {"covered_ids", "scope_disagreement_ids", "line_hits"}
        self.assertEqual(summary, {k:v for k,v in full.items() if k not in details})
        self.assertFalse(summary["complete"])
        self.assertIsNone(summary["exact_covered"])
        self.assertEqual(summary["withheld_files"], ["src/a.py"])
        self.assertEqual(summary["observed_distinct_lines"], 1)
        self.assertEqual(summary["observed_covered_lower_bound"], 1)
        self.assertEqual(summary["scope_disagreement_lines"], 0)
        self.assertIn("shards have different measured line universes", summary["reasons"])
        self.assertEqual(summary["flag_inventory"]["missing_flags"], ["browser"])
        per_flag = {row["flag"]:row for row in summary["flag_inventory"]["per_flag"]}
        self.assertIsNone(per_flag["browser"]["observed_covered_lines"])
        self.assertEqual([per_flag[n]["observed_covered_lines"] for n in ("unit", "integration")], [2,2])

    def test_complete_expected_labels_not_proof_of_complete_line_evidence(self):
        a = "SF:f\nDA:1,1,checksum-a\nend_of_record\n"
        b = "SF:f\nDA:1,1,checksum-b\nend_of_record\n"
        result = merge.merge_line_reports([a,b], "lcov", same_revision_and_config=True,
                                          report_flags=["a", "b"], expected_flags=["a", "b"],
                                          include_identities=False)
        self.assertTrue(result["flag_inventory"]["complete"])
        self.assertFalse(result["complete"])
        self.assertIsNone(result["exact_measured"])
        self.assertEqual(result["observed_distinct_lines"], 0)
        self.assertIn("f", result["withheld_files"])
