"""Native AddressSanitizer invalid-free and double-free reports (gcc 13.3, stacks shortened)."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
INVALID_FREE = """\
=================================================================
==31169==ERROR: AddressSanitizer: attempting free on address which was not malloc()-ed: 0x502000000011 in thread T0
    #0 0x7f2112cfc4d8 in free src/libsanitizer/asan/asan_malloc_linux.cpp:52
    #1 0x56516f3c31ff in main inv.c:3

0x502000000011 is located 1 bytes inside of 8-byte region [0x502000000010,0x502000000018)
allocated by thread T0 here:
    #0 0x7f2112cfd9c7 in malloc src/libsanitizer/asan/asan_malloc_linux.cpp:69
    #1 0x56516f3c31e5 in main inv.c:3

SUMMARY: AddressSanitizer: bad-free src/libsanitizer/asan/asan_malloc_linux.cpp:52 in free
==31169==ABORTING
"""
DOUBLE_FREE = """\
=================================================================
==31179==ERROR: AddressSanitizer: attempting double-free on 0x502000000010 in thread T0:
    #0 0x7f032e0fc4d8 in free src/libsanitizer/asan/asan_malloc_linux.cpp:52
    #1 0x55f2b996a21f in main inv.c:3

0x502000000010 is located 0 bytes inside of 8-byte region [0x502000000010,0x502000000018)
freed by thread T0 here:
    #0 0x7f032e0fc4d8 in free src/libsanitizer/asan/asan_malloc_linux.cpp:52
    #1 0x55f2b996a213 in main inv.c:3

previously allocated by thread T0 here:
    #0 0x7f032e0fd9c7 in malloc src/libsanitizer/asan/asan_malloc_linux.cpp:69
    #1 0x55f2b996a1e5 in main inv.c:3

SUMMARY: AddressSanitizer: double-free src/libsanitizer/asan/asan_malloc_linux.cpp:52 in free
==31179==ABORTING
"""


class NativeFreeReports(unittest.TestCase):
    def record(self, text):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "report.txt"
            path.write_text(text, encoding="utf-8")
            out = subprocess.run([sys.executable, "-B", "-m", "coverwhy_test_quality_later", "invalid-memory-access-evidence",
                                  str(path), "--complete", "--json"], cwd=ROOT, capture_output=True, text=True, check=True)
        result = json.loads(out.stdout)
        return result, result["metrics"]["records"][0]

    def test_invalid_free_is_reported(self):
        result, row = self.record(INVALID_FREE)
        self.assertEqual((result["status"], result["review_count"], result["uncertainty_count"]), ("review_observations", 1, 0))
        self.assertEqual((row["reported_category"], row["supported_structure_complete"]), ("invalid_free", True))

    def test_double_free_is_complete(self):
        result, row = self.record(DOUBLE_FREE)
        self.assertEqual((result["review_count"], result["uncertainty_count"]), (1, 0))
        self.assertEqual((row["reported_category"], row["matching_summary_observed"]), ("double_free", True))

    def test_disagreeing_or_missing_summary_stays_uncertain(self):
        for text in (DOUBLE_FREE.replace("Sanitizer: double-free", "Sanitizer: bad-free"),
                     INVALID_FREE.replace("Sanitizer: bad-free", "Sanitizer: heap-use-after-free"),
                     "".join(line for line in DOUBLE_FREE.splitlines(True) if "SUMMARY" not in line)):
            with self.subTest(text[-60:]):
                result, row = self.record(text)
                self.assertFalse(row["supported_structure_complete"])
                self.assertGreater(result["uncertainty_count"], 0)

    def test_unlisted_category_stays_unsupported(self):
        result, row = self.record("==1==ERROR: AddressSanitizer: stack-overflow on address 0x1\nSUMMARY: AddressSanitizer: stack-overflow\n")
        self.assertEqual((row["reported_category"], result["review_count"]), ("unsupported_address_sanitizer_category", 0))


if __name__ == "__main__":
    unittest.main()
