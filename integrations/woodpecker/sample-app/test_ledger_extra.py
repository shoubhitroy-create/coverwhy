import unittest

from ledger import format_total


class TestLedgerExtra(unittest.TestCase):
    def test_format_total_positive(self) -> None:
        self.assertEqual(format_total(1234, "USD"), "USD 12.34")

    def test_format_total_negative(self) -> None:
        self.assertEqual(format_total(-50, "EUR"), "-EUR 0.50")


if __name__ == "__main__":
    unittest.main()
