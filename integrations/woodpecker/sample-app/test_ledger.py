import os
import unittest

from ledger import apply_discount, compute_tax


class TestLedgerCore(unittest.TestCase):
    def test_apply_discount_standard(self) -> None:
        self.assertEqual(apply_discount(1000, 10), 900)
        self.assertEqual(apply_discount(1000, 0), 1000)
        self.assertEqual(apply_discount(1000, 100), 0)

    def test_apply_discount_negative_raises(self) -> None:
        with self.assertRaises(ValueError):
            apply_discount(-5, 10)

    def test_compute_tax_basic(self) -> None:
        self.assertEqual(compute_tax(1000, 8), 80)
        self.assertEqual(compute_tax(0, 8), 0)

    def test_optional_skip_control(self) -> None:
        if os.environ.get("CW_SAMPLE_SKIP") == "1":
            self.skipTest("controlled skip for CoverWhy CI test")
        self.assertEqual(compute_tax(500, 10), 50)

    def test_optional_native_failure_control(self) -> None:
        if os.environ.get("CW_SAMPLE_FAIL_NATIVE") == "1":
            self.fail("controlled native test failure")
        self.assertEqual(apply_discount(200, 50), 100)


if __name__ == "__main__":
    unittest.main()
