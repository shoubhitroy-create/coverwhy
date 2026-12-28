"""Native type, shell and docstring checker artifacts and integrity checks."""
from __future__ import annotations

import json
from pathlib import Path
import unittest

from coverwhy_changed_quality import compare_changed_quality
from coverwhy_quality import QualityError
from coverwhy_quality_extra_adapters import parse_more_saved_quality

ROOT=Path(__file__).resolve().parent/"examples"/"changed-quality-extra"


class ExtraAdaptersTests(unittest.TestCase):
    def test_native_replay_all_six_dialects_and_gates(self):
        for fmt,report_name,patch,manifest in (
            ("mypy-json","mypy.json","typed.patch",b'["typed.py"]'),
            ("mypy-text","mypy.txt","typed.patch",b'["typed.py"]'),
            ("shellcheck-json","shellcheck.json","shell.patch",b'["example.sh"]'),
            ("shellcheck-json1","shellcheck-json1.json","shell.patch",b'["example.sh"]'),
            ("shellcheck-gcc","shellcheck-gcc.txt","shell.patch",b'["example.sh"]'),
            ("pydocstyle","pydocstyle.txt","docs.patch",b'["docs.py"]'),
        ):
            with self.subTest(fmt=fmt):
                report=parse_more_saved_quality((ROOT/report_name).read_bytes(),fmt)
                self.assertIsNone(report.inventory)
                for budget,status in ((0,"fail"),(1,"pass")):
                    result=compare_changed_quality(report,(ROOT/patch).read_bytes(),source_root=ROOT,
                        analyzed_files=manifest,attest_complete_scope=True,max_changed_findings=budget)
                    self.assertEqual(result["counts"],{"changed":1,"outside_changed_lines":1,"outside_patch":0,"unresolved":0})
                    self.assertEqual(result["changed_quality_gate"]["status"],status)
                    self.assertEqual(result["status"],"complete_attested")
                    self.assertNotIn("Double quote",json.dumps(result))
                    self.assertNotIn("Incompatible types",json.dumps(result))
                incomplete=compare_changed_quality(report,(ROOT/patch).read_bytes(),source_root=ROOT,max_changed_findings=1)
                self.assertEqual(incomplete["status"],"inconclusive")
                self.assertEqual(incomplete["changed_quality_gate"]["status"],"fail")

    def test_native_coordinates_and_rules(self):
        for fmt,name in (("mypy-json","mypy.json"),("mypy-text","mypy.txt")):
            f=parse_more_saved_quality((ROOT/name).read_bytes(),fmt).findings[0]
            self.assertEqual((f.line,f.column,f.rule,f.level),(2,10,"assignment","error"))
        for fmt,name in (("shellcheck-json","shellcheck.json"),("shellcheck-json1","shellcheck-json1.json"),("shellcheck-gcc","shellcheck-gcc.txt")):
            f=parse_more_saved_quality((ROOT/name).read_bytes(),fmt).findings[0]
            self.assertEqual((f.line,f.column,f.rule),(3,15,"SC2086"))
            self.assertEqual(f.level,"note" if fmt=="shellcheck-gcc" else "info")
        f=parse_more_saved_quality((ROOT/"pydocstyle.txt").read_bytes(),"pydocstyle").findings[0]
        self.assertEqual((f.line,f.column,f.rule,f.level),(2,None,"D103","unspecified"))

    def test_mypy_summary_conflict_and_uncoded_error(self):
        raw=(ROOT/"mypy.txt").read_bytes()
        report=parse_more_saved_quality(raw+b"Found 2 errors in 1 file (checked 1 source file)\n","mypy-text")
        self.assertEqual(len(report.findings),2)
        with self.assertRaises(QualityError):
            parse_more_saved_quality(raw+b"Found 1 error in 1 file (checked 1 source file)\n","mypy-text")
        report=parse_more_saved_quality(b"typed.py:2: error: invalid syntax\n","mypy-text")
        self.assertFalse(report.complete)
        self.assertIsNone(report.findings[0].column)
        row=json.loads((ROOT/"mypy.json").read_bytes().splitlines()[0])
        row["code"]="syntax"
        self.assertFalse(parse_more_saved_quality(json.dumps(row).encode(),"mypy-json").complete)

    def test_shellcheck_invalid_ranges_duplicate_keys_and_error_blocker(self):
        rows=json.loads((ROOT/"shellcheck.json").read_bytes())
        rows[0]["level"]="error"
        self.assertFalse(parse_more_saved_quality(json.dumps(rows).encode(),"shellcheck-json").complete)
        rows[0]["endLine"]=1
        with self.assertRaises(QualityError):
            parse_more_saved_quality(json.dumps(rows).encode(),"shellcheck-json")
        with self.assertRaises(QualityError):
            parse_more_saved_quality(b'{"comments":[],"comments":[]}',"shellcheck-json1")
        with self.assertRaises(QualityError):
            parse_more_saved_quality(b'{"comments":[],"other":"unexpected"}',"shellcheck-json1")

    def test_text_framing_fail_closed(self):
        for fmt,raw in (
            ("mypy-text",b"typed.py:2:10: error: x:3:10: error: y\n"),
            ("mypy-text",b"typed.py:2:10: error: x\ntraceback"),
            ("shellcheck-gcc",b"example.sh:3:15: note: x [NOT-SC]\n"),
            ("pydocstyle",b"docs.py:2 in public function x:\n"),
            ("pydocstyle",b"docs.py:2 in public function x:\n        junk\n"),
        ):
            with self.subTest(fmt=fmt,raw=raw),self.assertRaises(QualityError):
                parse_more_saved_quality(raw,fmt)

    def test_integrated_native_formats_cli_and_attested_union(self):
        from hashlib import sha256
        import subprocess
        import sys
        import tempfile
        cases = (
            ("mypy-json", "mypy.json", "typed.patch", "typed.py", "1.17.1"),
            ("mypy-text", "mypy.txt", "typed.patch", "typed.py", "1.17.1"),
            ("shellcheck-json", "shellcheck.json", "shell.patch", "example.sh", "0.10.0"),
            ("shellcheck-json1", "shellcheck-json1.json", "shell.patch", "example.sh", "0.10.0"),
            ("shellcheck-gcc", "shellcheck-gcc.txt", "shell.patch", "example.sh", "0.10.0"),
            ("pydocstyle", "pydocstyle.txt", "docs.patch", "docs.py", "6.3.0"),
        )
        with tempfile.TemporaryDirectory() as temp:
            inventory = Path(temp).resolve() / "inventory.json"
            receipts = Path(temp).resolve() / "receipts.json"
            for fmt, report, patch, source, version in cases:
                with self.subTest(fmt=fmt):
                    report_path = ROOT / report
                    inventory.write_text(json.dumps([source]), encoding="utf-8")
                    command = [sys.executable, "-B", "-m", "coverwhy_changed_quality", str(report_path),
                               str(ROOT/patch), "--format", fmt, "--source-root", str(ROOT),
                               "--analyzed-files", str(inventory), "--attest-complete-scope"]
                    for budget in (0, 1):
                        proc = subprocess.run(command + ["--max-changed-findings", str(budget)], capture_output=True, text=True, timeout=30)
                        self.assertEqual(proc.returncode, int(budget == 0), proc.stderr)
                        data = json.loads(proc.stdout)
                        self.assertEqual(data["counts"]["changed"], 1)
                        self.assertEqual(data["status"], "complete_attested")
                    receipt = dict(report_sha256=sha256(report_path.read_bytes()).hexdigest(), format=fmt,
                                   producer_version=version, configuration_sha256=sha256(version.encode()).hexdigest(),
                                   source_revision="a"*40, analyzed_files=[source], scope_complete=True, report_root=None)
                    receipts.write_text(json.dumps([receipt, receipt]), encoding="utf-8")
                    command = [sys.executable, "-B", "-m", "coverwhy_quality_union_cli", str(report_path), str(report_path),
                               "--receipts", str(receipts), "--attest-receipts", "--diff", str(ROOT/patch),
                               "--source-root", str(ROOT), "--max-changed-findings", "1"]
                    proc = subprocess.run(command, capture_output=True, text=True, timeout=30)
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    data = json.loads(proc.stdout)
                    self.assertEqual(data["status"], "complete_attested")
                    self.assertEqual(data["counts"]["changed"], 1)
                    self.assertEqual(data["duplicate_observations"], 2)
