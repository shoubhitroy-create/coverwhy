"""Runs examples/diagnosis-demos/verify.py (offline, standard library only)."""
import importlib.util
import json
import shutil
import tempfile
import unittest
from pathlib import Path

DEMOS = Path(__file__).resolve().parent / "examples" / "diagnosis-demos"


def load_verify():
    spec = importlib.util.spec_from_file_location("diagnosis_demos_verify", DEMOS / "verify.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@unittest.skipUnless(DEMOS.is_dir(), "examples are not shipped in this copy")
class DiagnosisDemos(unittest.TestCase):
    def test_all_demos_match_independent_counts(self):
        cases, problems = load_verify().verify()
        self.assertEqual(problems, [])
        self.assertGreaterEqual(cases, 7)

    def test_verify_notices_a_wrong_expected_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "demos"
            shutil.copytree(DEMOS, copy)
            target = copy / "04-real-regression" / "expected.json"
            data = json.loads(target.read_text(encoding="utf-8"))
            data["cases"][0]["after"][0] += 1
            target.write_text(json.dumps(data), encoding="utf-8")
            _, problems = load_verify().verify(copy)
        self.assertTrue(any("oracle head total" in p for p in problems), problems)
        self.assertTrue(any("CoverWhy after" in p for p in problems), problems)


if __name__ == "__main__":
    unittest.main()
