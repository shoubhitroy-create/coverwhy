"""Unit tests for py-pricing; zero external runtime dependencies."""

import os
import unittest

from pricing import calculate_price


class PricingTests(unittest.TestCase):
    def test_plain_subtotal(self) -> None:
        self.assertEqual(calculate_price(250, 4), 1000)

    def test_discount_applied(self) -> None:
        self.assertEqual(calculate_price(1000, 2, discount_pct=10), 1800)

    def test_negative_rejected(self) -> None:
        with self.assertRaises(ValueError):
            calculate_price(-1, 2)

    def test_optional_native_failure_probe(self) -> None:
        if os.environ.get("COVERWHY_MONOREPO_FAIL_JOB") == "py-pricing":
            self.fail("intentional native test failure probe for py-pricing")


if __name__ == "__main__":
    unittest.main()
