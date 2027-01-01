"""Keep strict-policy snapshot serialization within its existing read limit."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import coverwhy
import coverwhy_policy as policy


class SnapshotSizeTests(unittest.TestCase):
    COMMIT = "a" * 40
    REDUCED_LIMIT = 640

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.report_name = "unit résumé.info"
        self.source = self.root / "app.py"
        self.source.write_text("x = 1\n" * 48, encoding="utf-8")
        self.report = self.root / self.report_name
        self.report.write_text("TN:probe\nSF:app.py\n" +
                               "".join(f"DA:{n},1\n" for n in range(1, 49)) +
                               "LF:48\nLH:48\nend_of_record\n", encoding="utf-8")
        self.config = self.root / "coverwhy.json"
        self.config.write_text(json.dumps({"schema_version": 1,
                                          "flags": {"u": {"format": "lcov", "reports": [self.report_name]}},
                                          "project": {"min": "100"}}), encoding="utf-8")
        self.assertLess(max(p.stat().st_size for p in (self.config, self.report, self.source)),
                        self.REDUCED_LIMIT)

    @contextlib.contextmanager
    def contract(self, limit):
        # Exercise the same existing reader contract at a tiny bound to avoid
        # a 32 MiB file. _read captures its default limit at module definition.
        with patch.object(coverwhy, "MAX_REPORT_BYTES", limit), \
             patch.object(policy, "MAX_REPORT_BYTES", limit), \
             patch.object(policy._read, "__defaults__", (limit,)):
            yield

    def call(self, expected, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = policy.main(["--config", str(self.config), "--json", *map(str, args)])
        self.assertEqual(rc, expected, out.getvalue() + err.getvalue())
        self.assertNotIn("Traceback", err.getvalue())
        return out.getvalue(), err.getvalue()

    def save_normal(self):
        target = self.root / "normal.snapshot"
        self.call(0, "--commit", self.COMMIT, "--save-snapshot", target)
        raw = target.read_bytes()
        data = json.loads(raw)
        self.assertTrue(data["complete"])
        self.assertEqual(data["flags"]["u"]["reports"][0]["file"], self.report_name)
        self.assertGreater(len(raw), self.REDUCED_LIMIT)
        self.assertEqual(raw, json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8"))
        return raw

    def test_oversize_save_refused_before_open_no_save_preserved(self):
        before, _ = self.call(0, "--commit", self.COMMIT)
        target = self.root / "too-large.snapshot"
        with self.contract(self.REDUCED_LIMIT):
            current, _ = self.call(0, "--commit", self.COMMIT)
            self.assertEqual(current, before)
            self.assertEqual(json.loads(current)["verdict"], "pass")
            out, err = self.call(2, "--commit", self.COMMIT, "--advisory", "--save-snapshot", target)
            self.assertFalse(out)
            self.assertIn("snapshot", err)
            self.assertIn(f"{self.REDUCED_LIMIT} bytes", err)
            self.assertFalse(target.exists())

    def test_exact_encoded_boundary_roundtrip_and_one_byte_lower(self):
        raw = self.save_normal()
        target = self.root / "exact.snapshot"
        with self.contract(len(raw)):
            self.call(0, "--commit", self.COMMIT, "--save-snapshot", target)
            self.assertEqual(target.read_bytes(), raw)
            out, _ = self.call(0, "--baseline", target, "--expect-baseline-commit", self.COMMIT)
            self.assertEqual(json.loads(out)["verdict"], "pass")
        rejected = self.root / "under.snapshot"
        with self.contract(len(raw) - 1):
            self.call(2, "--baseline", target)
            _, err = self.call(2, "--commit", self.COMMIT, "--save-snapshot", rejected)
            self.assertIn(f"{len(raw) - 1} bytes", err)
            self.assertFalse(rejected.exists())
            self.assertEqual(target.read_bytes(), raw)

    def test_existing_target_never_replaced_at_either_limit(self):
        raw = self.save_normal()
        target = self.root / "existing.snapshot"
        original = b"existing artifact sentinel"
        target.write_bytes(original)
        for limit in (len(raw), self.REDUCED_LIMIT):
            with self.subTest(limit=limit), self.contract(limit):
                self.call(2, "--commit", self.COMMIT, "--save-snapshot", target)
                self.assertEqual(target.read_bytes(), original)
