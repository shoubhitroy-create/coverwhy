"""Regression: marking unlisted source scopes must preserve selector uncertainty."""
import unittest

from coverwhy_source_review.core import compare, parse_source
from coverwhy_source_review.runtime_markers import subprocess_shell, timeout_arguments


class UnlistedDynamicMarkerTests(unittest.TestCase):
    def test_dynamic_arguments_in_unlisted_scopes_are_uncertain(self):
        for source in (b"def outer():\n def inner():\n  subprocess.run(*args)\n",
                       b"f=lambda: subprocess.run(*args)\n",
                       b"def outer(x=subprocess.run(*args)):\n pass\n"):
            for selector in (timeout_arguments, subprocess_shell):
                with self.subTest(source=source, selector=selector.__name__):
                    after = selector(parse_source(source))
                    self.assertEqual(after.unknown, 1)
                    self.assertEqual(after.records, {})
                    result = compare("marker", "marker", "marker", selector(parse_source(b"")), after, True)
                    self.assertEqual(result["status"], "limited_evidence")
                    self.assertEqual(result["unresolved_after"], 1)


if __name__ == "__main__":
    unittest.main()
