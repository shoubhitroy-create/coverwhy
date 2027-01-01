"""Stdlib unittest suite for py-pricing."""
import unittest

from pricing import apply_discount, tax_cents


class PricingTests(unittest.TestCase):
    def test_discount_normal(self) -> None:
        self.assertEqual(apply_discount(1000, 15), 850)

    def test_discount_zero(self) -> None:
        self.assertEqual(apply_discount(500, 0), 500)

    def test_tax_positive(self) -> None:
        self.assertEqual(tax_cents(1000, 10), 100)


if __name__ == "__main__":
    unittest.main()
