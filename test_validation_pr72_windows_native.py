"""Automated unittest wrapper for CoverWhy PR #72 native Windows validation (Batch 4)."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from validation.pr72_windows_native import batch4_genuine_and_novice

RESULTS_DIR = Path(__file__).resolve().parent / "validation" / "pr72_windows_native" / "results"


class PR72WindowsNativeValidationTests(unittest.TestCase):
    def test_batch4_genuine_and_novice_workflows(self) -> None:
        rc = batch4_genuine_and_novice.main()
        self.assertEqual(rc, 0)
        data = json.loads((RESULTS_DIR / "batch4_genuine_and_novice.json").read_text(encoding="utf-8"))
        self.assertEqual(data["passed"], 12)
        self.assertEqual(data["total"], 12)

    def test_saved_native_evidence_ledgers_present_and_passing(self) -> None:
        uv_ledger = json.loads((RESULTS_DIR / "batch1_uv_install.json").read_text(encoding="utf-8"))
        self.assertEqual(len(uv_ledger["checks"]), 2)
        for row in uv_ledger["checks"]:
            self.assertEqual(row["demo_rc"], 0)
            self.assertTrue(row["user_hardlink_guard_preserved"])

        chrome_ledger = json.loads((RESULTS_DIR / "batch2_native_chrome.json").read_text(encoding="utf-8"))
        self.assertEqual(chrome_ledger["passed"], 10)
        self.assertEqual(chrome_ledger["total"], 10)

        vscode_ledger = json.loads((RESULTS_DIR / "batch3_native_vscode.json").read_text(encoding="utf-8"))
        self.assertEqual(vscode_ledger["passed"], 10)
        self.assertEqual(vscode_ledger["total"], 10)


if __name__ == "__main__":
    unittest.main()
