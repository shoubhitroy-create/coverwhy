"""Expose the imported interoperability suite to default root unittest discovery."""
from pathlib import Path
import sys
import unittest


def load_tests(loader, standard_tests, pattern):
    # Preserve the existing imported test sources and avoid changing the
    # discovery boundary for unrelated tests under tests/.
    suite_dir=Path(__file__).resolve().parent/"tests"/"interop_diagnostics"
    old_path=sys.path[:]
    try:
        imported=unittest.TestLoader().discover(str(suite_dir),pattern="test*.py",top_level_dir=str(suite_dir))
    finally:
        sys.path[:]=old_path
    return unittest.TestSuite((standard_tests,imported))
