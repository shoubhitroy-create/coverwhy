"""Go coverprofile count limits, including values with exactly 19 digits."""
import unittest

import coverwhy


class GoCounterBounds(unittest.TestCase):
    def test_reject_out_of_range_counts(self):
        # Go's profile reader uses strconv.Atoi, signed even on a 64-bit host.
        for mode in ("set", "count", "atomic"):
            for size, hits in ((2**63, 1), (1, 2**63), (1, 10**19 - 1)):
                with self.subTest(mode=mode, size=size, hits=hits):
                    with self.assertRaisesRegex(ValueError, "line 2.*signed 64-bit"):
                        coverwhy.parse_profile(f"mode: {mode}\na.go:1.1,1.2 {size} {hits}\n")

    def test_limit_is_per_field(self):
        largest = 2**63 - 1
        text = f"mode: count\na.go:1.1,1.2 {largest} {largest}\na.go:2.1,2.2 1 0\n"
        self.assertEqual(coverwhy.parse_profile(text).files, {"a.go": (largest, largest + 1)})
