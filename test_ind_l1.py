"""An LF declaration cannot be erased by another LF in the same section."""
import unittest

import lcov


class RepeatedFound(unittest.TestCase):
    def test_any_unaccounted_line_blocks_the_gate(self):
        for rows in ("LF:2\nLF:1", "LF:1\nLF:2", "LF:02\nLF:0\nLF:1"):
            with self.subTest(rows=rows):
                profile = lcov.parse_lcov(f"SF:a\nDA:1,1\n{rows}\nend_of_record\n")
                self.assertEqual(profile.incomplete, (
                    ("a", "a: LF declares 2 lines but only 1 DA records are present"),
                ))

    def test_redundant_equal_counts_and_separate_sections(self):
        profile = lcov.parse_lcov(
            "SF:a\nDA:1,1\nLF:1\nLF:01\nend_of_record\n"
            "SF:a\nDA:1,1\nDA:2,0\nLF:2\nend_of_record\n")
        self.assertFalse(profile.incomplete)
        self.assertEqual(profile.files, {"a": (1, 2)})
