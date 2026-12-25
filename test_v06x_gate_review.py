"""Independent review of directory gates."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).parent
REPORT = (ROOT / "examples/python-base.json").read_text(encoding="utf-8")
FULL = "mode: set\na.go:1.1,2.1 10 1\n"
NONE = "mode: set\na.go:1.1,2.1 10 0\n"


class GateReviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.base, self.head = self.root / "base", self.root / "head"
        for side in (self.base, self.head):
            side.mkdir()
            (side / "ok.json").write_text(REPORT, encoding="utf-8")

    def run_cli(self, *flags):
        return subprocess.run([sys.executable, str(ROOT / "coverwhy.py"), str(self.base), str(self.head), *flags],
                              capture_output=True, text=True)

    def test_unrelated_json_never_trips_the_gate(self):
        for sides in ((self.base,), (self.head,), (self.base, self.head)):
            for side in sides:
                (side / "package.json").write_text('{"name":"app"}')
            result = self.run_cli("--max-drop-pp", "0", "--strict-scope", "--json")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn("unusable_in_head", json.loads(result.stdout))
            for side in sides:
                (side / "package.json").unlink()

    def test_unusable_key_is_a_subset_of_missing_in_head(self):
        for name in ("gone.json", "bad.json"):
            (self.base / name).write_text(REPORT, encoding="utf-8")
        (self.head / "bad.json").write_text("[]")
        result = self.run_cli("--max-drop-pp", "0", "--json", "--html", str(self.root / "o.html"))
        report = json.loads(result.stdout)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(report["missing_in_head"], ["bad.json", "gone.json"])
        self.assertEqual(report["unusable_in_head"], ["bad.json"])

    @unittest.skipIf(os.name == "nt", "Windows file names cannot hold control characters")
    def test_failure_message_escapes_control_characters(self):
        name = "x\n::error::forged\x1b[31m.json"
        (self.base / name).write_text(REPORT, encoding="utf-8")
        (self.head / name).write_text("{}")
        self.assertNotIn("\n::error::", self.run_cli("--max-drop-pp", "0").stderr)

    @unittest.skipIf(os.name == "nt", "needs symlinks")
    def test_symlinked_module_folders_are_not_silently_skipped(self):
        for side, text in ((self.base, FULL), (self.head, NONE)):
            real = self.root / ("real-" + side.name)
            real.mkdir()
            (real / "cover.out").write_text(text)
            (side / "module").symlink_to(real, target_is_directory=True)
        result = self.run_cli("--max-drop-pp", "0", "--strict-scope")
        self.assertTrue(result.returncode or "module" in result.stderr)


if __name__ == "__main__":
    unittest.main()
