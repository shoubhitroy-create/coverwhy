import os
import unittest

from billing import invoice_status, prorate


class TestBilling(unittest.TestCase):
    def test_prorate_boundaries(self) -> None:
        self.assertEqual(prorate(3000, 15, 30), 1500)
        self.assertEqual(prorate(3000, 0, 30), 0)
        self.assertEqual(prorate(3000, 35, 30), 3000)

    def test_prorate_invalid_month(self) -> None:
        with self.assertRaises(ValueError):
            prorate(3000, 10, 0)

    def test_invoice_status(self) -> None:
        self.assertEqual(invoice_status(-10), "credit")
        self.assertEqual(invoice_status(0), "paid")
        self.assertEqual(invoice_status(250), "due")

    def test_optional_controls(self) -> None:
        if os.environ.get("CW_SAMPLE_SKIP") == "1":
            self.skipTest("controlled skip for CoverWhy CI test")
        if os.environ.get("CW_SAMPLE_FAIL_NATIVE") == "1":
            self.fail("controlled native test failure")
        self.assertEqual(prorate(1000, 3, 10), 300)


if __name__ == "__main__":
    unittest.main()
