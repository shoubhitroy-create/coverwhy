"""Windows-compatible Cobertura end-to-end checks. Run from the v0.7.0 checkout.
Set COVERWHY_EXE to the installed launcher for wheel-level checks.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path.cwd()
PRODUCER = ROOT / "tests" / "fixtures" / "cobertura" / "producers"
CLI = [os.environ["COVERWHY_EXE"]] if os.environ.get("COVERWHY_EXE") else [sys.executable, str(ROOT / "coverwhy.py")]


def win_xml(xml):
    return ("\ufeff" + xml.replace("\r\n", "\n").replace("\n", "\r\n")).encode("utf-8")


class CoberturaWindowsCLITests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="cw xml ")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name) / "référence Δ.xml"
        self.head = Path(tmp.name) / "rapport après.xml"

    def compare(self, base, head, code, before, after, *extra):
        self.base.write_bytes(base)
        self.head.write_bytes(head)
        p = subprocess.run(CLI + [str(self.base), str(self.head), "--json", "--strict-scope", *extra],
                           capture_output=True, timeout=30, check=False, cwd=self.base.parent)
        self.assertEqual(p.returncode, code, (p.stderr, p.stdout))
        out = json.loads(p.stdout)
        self.assertEqual((out["format"], out["unit"]), ("cobertura", "lines"))
        self.assertEqual((out["before"], out["after"]), (before, after))
        return out

    def test_real_coverlet_reports_from_spaced_unicode_paths(self):
        # Counts are from independently marked C# sources shipped with the upstream fixtures.
        base = (PRODUCER / "coverlet-tests-b.xml").read_bytes()
        head = (PRODUCER / "coverlet-merged.xml").read_text(encoding="utf-8-sig")
        out = self.compare(base, win_xml(head), 0, [25, 51], [39, 51])
        self.assertFalse(out["scope_changed"])
        self.assertAlmostEqual(out["delta_pp"], 1400 / 51)

    def test_windows_path_identity_survives_xml_escaping(self):
        src = (PRODUCER / "coverlet-one-file.xml").read_text(encoding="utf-8-sig")
        wire = r"C:\build\café &amp; thé\Solo.cs"
        base = win_xml(src.replace("work/linked/solo/Solo.cs", wire))
        head = win_xml(src.replace("work/linked/solo/Solo.cs", wire.replace("\\", "/")))
        out = self.compare(base, head, 1, [1, 2], [1, 2])
        name = wire.replace("&amp;", "&")
        rows = {r["file"]: r["scope"] for r in out["files"]}
        self.assertEqual(rows, {name: "base-only", name.replace("\\", "/"): "head-only"})
        matched = self.compare(base, head, 0, [1, 2], [1, 2], "--normalize-separators")
        self.assertFalse(matched["scope_changed"])
        self.assertEqual(matched["files"], [])

    def test_separator_normalization_does_not_strip_drive_or_guess_suffix(self):
        src = (PRODUCER / "coverlet-one-file.xml").read_text(encoding="utf-8-sig")
        absolute = r"C:\build\日\Solo.cs"
        relative = "日/Solo.cs"
        base = win_xml(src.replace("work/linked/solo/Solo.cs", absolute))
        head = win_xml(src.replace("work/linked/solo/Solo.cs", relative))
        out = self.compare(base, head, 1, [1, 2], [1, 2], "--normalize-separators")
        self.assertTrue(out["scope_changed"])
        self.assertEqual({r["file"]: r["scope"] for r in out["files"]},
                         {absolute.replace("\\", "/"): "base-only", relative: "head-only"})


if __name__ == "__main__":
    unittest.main()
