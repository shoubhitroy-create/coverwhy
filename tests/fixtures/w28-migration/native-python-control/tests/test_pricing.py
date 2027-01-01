import unittest

from shop.pricing import apply_discount, subtotal


class TestPricing(unittest.TestCase):
    def test_subtotal_positive(self) -> None:
        self.assertEqual(subtotal(100, 3), 300)

    def test_subtotal_negative_raises(self) -> None:
        with self.assertRaises(ValueError):
            subtotal(100, -1)

    def test_discount_cases(self) -> None:
        self.assertEqual(apply_discount(100, 0), 100)
        self.assertEqual(apply_discount(100, 100), 0)
        self.assertEqual(apply_discount(100, 20), 80)


if __name__ == "__main__":
    unittest.main()
