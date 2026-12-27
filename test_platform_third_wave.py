"""Acceptance of the four new and two extended preview family routes."""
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
CANARY = "PRIVATE_THIRD_WAVE_CANARY_8346"

CASES: dict[str, tuple[str, tuple[str, ...], tuple[str, ...], tuple[str, ...], Any]] = {
    "native-supply": ("pkg-config", ("supply-evidence-next/pkg-config-before.json", "supply-evidence-next/pkg-config-after.json"),
                      ("--same-scope", "--json"), ("counts", "recorded_static_link_flags_changed_while_normal_unchanged"), 1),
    "native-interop": ("openapi-auth", ("native-interop-next/api-policy-before.json", "native-interop-next/api-policy-after.json"),
                       ("--same-scope", "--json"), ("counts", "declared_auth_alternatives_narrowed_in_literal_presence_model"), 1),
    "artifact-quality": ("pcm-signal-evidence", ("artifact-quality/signal-rails.wav",), ("--json",),
                         ("metrics", "all_channels_digital_zero_frames"), 5),
    "native-source": ("effective-macro-drift", ("native-source-later/macros-before.txt", "native-source-later/macros-after.txt"),
                      ("--scope-attested",), ("counts", "recorded_declaration_changed"), 1),
    "native-runtime-events": ("native-inotify-event-stream", ("native-runtime-events/inotify-le.bin",),
                              ("--byte-order", "little", "--complete-stream"), ("capture_has_observed_overflow",), True),
    "python-qa": ("emitted-warning-drift", ("python-qa-evidence/warnings-before-native-receipts.json",
                                           "python-qa-evidence/warnings-after-native-receipts.json"),
                  ("--same-scope", "--json"), ("metrics", "warning_families_first_observed_in_second"), 1),
}


class ThirdWavePlatformTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cw-third-wave-smoke-")
        self.addCleanup(temp.cleanup)
        self.neutral = Path(temp.name).resolve()

    def command(self, module: str, args: list[str]) -> list[str]:
        if INSTALLED and module == "coverwhy_platform":
            launch = Path(sys.executable).parent / ("coverwhy-platform.exe" if os.name == "nt" else "coverwhy-platform")
            return [str(launch), *args]
        return [sys.executable, *(["-I"] if INSTALLED else []), "-B", "-m", module, *args]

    def call(self, module: str, args: list[str]):
        return subprocess.run(self.command(module, args), cwd=self.neutral if INSTALLED else SOURCE,
                              capture_output=True, text=True, check=False, timeout=35)

    def args(self, route: str) -> list[str]:
        workflow, paths, flags, _, _ = CASES[route]
        selected = []
        for i, rel in enumerate(paths):
            # Only fixed reviewed assets, copied exact bytes for an ordinary
            # single-link fixture. No arbitrary user evidence bypass.
            data = example_path(rel).read_bytes()
            self.assertEqual(data, (SOURCE / "examples" / rel).read_bytes())
            target = self.neutral / (route + "-" + str(i) + Path(rel).suffix)
            target.write_bytes(data)
            selected.append(str(target))
        return [workflow, *selected, *flags]

    @staticmethod
    def module(route: str) -> str:
        return coverwhy_platform.WORKFLOWS[route].module.removesuffix(".__main__")

    def test_actual_direct_routed_third_wave_reports(self):
        catalog = coverwhy_platform.catalog()
        rows = {row["command"]: row for row in catalog["workflows"]}
        self.assertFalse(catalog["published_release_claim"])
        self.assertNotIn("guide", rows)
        for route, (_, _, _, key, expected) in CASES.items():
            with self.subTest(route=route):
                self.assertEqual(rows[route]["availability"], "experimental source and local preview wheel")
                self.assertTrue(rows[route]["decision"].startswith("Advisory;"))
                args = self.args(route)
                direct = self.call(self.module(route), args)
                routed = self.call("coverwhy_platform", [route, *args])
                self.assertEqual((direct.returncode, routed.returncode), (0, 0), direct.stderr + routed.stderr)
                self.assertEqual((direct.stdout, direct.stderr), (routed.stdout, routed.stderr))
                result = json.loads(routed.stdout)
                self.assertTrue(result["advisory_only"])
                self.assertNotIn("PRIVATE_CANARY", routed.stdout + routed.stderr)
                for part in key:
                    result = result[part]
                self.assertEqual(result, expected)
        # Confirm text renderer's meaningful sentence and parity separate from
        # the stable JSON shape; don't count display mode as another selector.
        args = [x for x in self.args("native-supply") if x != "--json"]
        direct = self.call(self.module("native-supply"), args)
        routed = self.call("coverwhy_platform", ["native-supply", *args])
        self.assertEqual((direct.returncode, routed.returncode), (0, 0))
        self.assertEqual(direct.stdout, routed.stdout)
        self.assertIn("Static link flags changed while normal flags stayed the same.", routed.stdout)

    def test_rejection_privacy_and_guide_non_diagnostic(self):
        for route in CASES:
            args = self.args(route)
            malformed = self.neutral / (route + "-" + CANARY + ".dat")
            malformed.write_bytes(b"\0" + CANARY.encode())
            private = self.neutral / ".env"
            private.write_bytes(Path(args[1]).read_bytes())
            for bad in ([args[0], str(malformed), *args[2:]],
                        [args[0], str(private), *args[2:]], [CANARY]):
                with self.subTest(route=route, case=len(bad)):
                    direct = self.call(self.module(route), bad)
                    routed = self.call("coverwhy_platform", [route, *bad])
                    self.assertEqual((direct.returncode, routed.returncode), (2, 2), direct.stderr + routed.stderr)
                    self.assertEqual((direct.stdout, routed.stdout), ("", ""))
                    self.assertNotIn(CANARY, direct.stderr + routed.stderr)
                    self.assertNotIn("Traceback", direct.stderr + routed.stderr)
        output = self.call("coverwhy_platform", ["guide", "list", "--json"])
        self.assertEqual(output.returncode, 0, output.stderr)
        self.assertTrue(json.loads(output.stdout)["curated_only"])
        self.assertNotIn("guide", coverwhy_platform.WORKFLOWS)

    def test_third_wave_actual_closed_report_and_help_pipe(self):
        for route in CASES:
            for args in (self.args(route), ["--help"]):
                with self.subTest(route=route, help=args == ["--help"]):
                    with subprocess.Popen(self.command("coverwhy_platform", [route, *args]),
                                          cwd=self.neutral if INSTALLED else SOURCE,
                                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
                        assert process.stdout is not None
                        process.stdout.close()
                        process.stdout = None
                        _, err = process.communicate(timeout=35)
                    self.assertEqual(process.returncode, 0, err)
                    self.assertEqual(err, b"")


if __name__ == "__main__":
    unittest.main()
