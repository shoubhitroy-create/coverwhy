import unittest
from app import format_endpoint


class EndpointTests(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(format_endpoint("localhost", "8080"), "localhost:8080")


if __name__ == "__main__":
    unittest.main()
