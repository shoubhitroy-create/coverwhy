import unittest

from shop.billing import invoice_total


class TestBilling(unittest.TestCase):
    def test_invoice_total_with_tax(self) -> None:
        self.assertEqual(invoice_total(100, 10), 110)


if __name__ == "__main__":
    unittest.main()
