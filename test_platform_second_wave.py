"""Check reviewed later-wave source and installed route, privacy and pipe contracts."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from typing import Any

import coverwhy_platform
from coverwhy_preview_resources import example_path

SOURCE = Path(__file__).resolve().parent
INSTALLED = Path(coverwhy_platform.__file__).resolve().parent != SOURCE
CANARY = "PRIVATE_LATER_WAVE_CANARY_5267"
# Nonexecuting fixed reviewed assets, copied byte-for-byte into fresh ordinary
# files only for smoke. The analyzer never reads arbitrary paths from evidence.
CASES: dict[str, tuple[str, tuple[str, ...], tuple[str, ...], tuple[str, ...], Any]] = {
    "native-supply": ("elf-dynamic", ("supply-evidence-next/elf-before.txt", "supply-evidence-next/elf-after.txt"),
                      ("--same-scope", "--json"), ("counts", "recorded_needed_library_entry_not_in_prior"), 2),
    "test-quality": ("screenshot-diff", ("test-quality-later/pixels-base.png", "test-quality-later/pixels-changed.png"),
                     ("--same-scope", "--json"), ("metrics", "changed_pixels"), 2),
    "native-runtime": ("signal-delivery-evidence", ("native-runtime/status.txt",), (),
                       ("private_pending_blocked_here",), [10]),
    "native-runtime-contracts": ("native-sqlite-structural-integrity", ("native-runtime-contracts/sqlite-integrity.json",),
                                 ("--method", "integrity_check", "--complete-result"), ("recorded_result_category",), "recorded_issue_rows"),
    "native-interop": ("openapi-ids", ("native-interop/openapi-before.json", "native-interop/openapi-after.json"),
                       ("--same-scope", "--json"), ("counts", "matched_operation_exact_operation_id_changed"), 1),
    "repository-review": ("range-series-review", ("repo-review-later/range-series.txt",),
                          ("--scope-attested",), ("counts", "paired_changed_patch"), 1),
}


class PlatformSecondWaveTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cw-later-wave-smoke-")
        self.addCleanup(temp.cleanup)
        self.neutral = Path(temp.name).resolve()

    def command(self, module: str, args: list[str]) -> list[str]:
        if INSTALLED and module == "coverwhy_platform":
            launch = Path(sys.executable).parent / ("coverwhy-platform.exe" if os.name == "nt" else "coverwhy-platform")
            return [str(launch), *args]
        return [sys.executable, *(["-I"] if INSTALLED else []), "-B", "-m", module, *args]

    def run_cli(self, module: str, args: list[str]):
        return subprocess.run(self.command(module, args), cwd=self.neutral if INSTALLED else SOURCE,
                              capture_output=True, text=True, check=False, timeout=35)

    def args(self, route: str) -> list[str]:
        workflow, paths, flags, _, _ = CASES[route]
        selected = []
        for i, rel in enumerate(paths):
            data = example_path(rel).read_bytes()
            self.assertEqual(data, (SOURCE / "examples" / rel).read_bytes())
            target = self.neutral / (route + "-" + str(i) + Path(rel).suffix)
            target.write_bytes(data)
            selected.append(str(target))
        return [workflow, *selected, *flags]

    def module(self, route: str) -> str:
        return coverwhy_platform.WORKFLOWS[route].module.removesuffix(".__main__")

    def test_direct_routed_actual_evidence(self):
        catalog = coverwhy_platform.catalog()
        self.assertFalse(catalog["published_release_claim"])
        rows = {row["command"]: row for row in catalog["workflows"]}
        for route, (_, _, _, key, expected) in CASES.items():
            with self.subTest(route=route):
                self.assertEqual(rows[route]["availability"], "experimental source and local preview wheel")
                self.assertTrue(rows[route]["decision"].startswith("Advisory;"))
                args = self.args(route)
                direct = self.run_cli(self.module(route), args)
                routed = self.run_cli("coverwhy_platform", [route, *args])
                self.assertEqual((direct.returncode, routed.returncode), (0, 0), direct.stderr + routed.stderr)
                self.assertEqual((direct.stdout, direct.stderr), (routed.stdout, routed.stderr))
                result = json.loads(routed.stdout)
                self.assertTrue(result["advisory_only"])
                self.assertNotIn("PRIVATE_CANARY", routed.stdout + routed.stderr)
                for part in key:
                    result = result[part]
                self.assertEqual(result, expected)

    def test_invalid_input_and_private_argument_parity(self):
        for route in CASES:
            args = self.args(route)
            invalid = self.neutral / (route + "-" + CANARY + ".dat")
            invalid.write_bytes(b"\0" + CANARY.encode())
            private = self.neutral / ".env"
            private.write_bytes(Path(args[1]).read_bytes())
            for bad in ([args[0], str(invalid), *args[2:]],
                        [args[0], str(private), *args[2:]],
                        [args[0], str(self.neutral / "unavailable.dat"), *args[2:]],
                        [CANARY]):
                with self.subTest(route=route, case=len(bad)):
                    direct = self.run_cli(self.module(route), bad)
                    routed = self.run_cli("coverwhy_platform", [route, *bad])
                    self.assertEqual((direct.returncode, routed.returncode), (2, 2), direct.stderr + routed.stderr)
                    self.assertEqual((direct.stdout, routed.stdout), ("", ""))
                    self.assertNotIn(CANARY, direct.stderr + routed.stderr)
                    self.assertNotIn("Traceback", direct.stderr + routed.stderr)

    def test_routed_report_and_help_closed_pipe(self):
        for route in CASES:
            for args in (self.args(route), ["--help"]):
                with self.subTest(route=route, help=args == ["--help"]):
                    command = self.command("coverwhy_platform", [route, *args])
                    with subprocess.Popen(command, cwd=self.neutral if INSTALLED else SOURCE,
                                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
                        assert process.stdout is not None
                        process.stdout.close()
                        process.stdout = None
                        _, err = process.communicate(timeout=35)
                    self.assertEqual(process.returncode, 0, err)
                    self.assertEqual(err, b"")


if __name__ == "__main__":
    unittest.main()
