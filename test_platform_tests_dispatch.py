"""Regression for explicit advisory subcommand dispatch and legacy gate parity."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from coverwhy_preview_resources import example_path

ROOT = Path(__file__).resolve().parent
# Simulate the trusted installed-console entrypoint, with the user's cwd
# deliberately distinct from the source. No project import or shell.
BOOT = (
    "import sys,importlib; sys.path.insert(0,sys.argv[1]); module=sys.argv[2]; "
    "sys.argv=[module]+sys.argv[3:]; sys.exit(importlib.import_module(module).main())"
)


class PlatformExplicitTestDispatchTests(unittest.TestCase):
    def run_cli(self, module: str, args: list[str], cwd: Path = ROOT) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, "-I", "-B", "-S", "-c", BOOT, str(ROOT), module, *args],
                              cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=40, check=False)

    def fixture_paths(self) -> tuple[str, str, str, str]:
        nested = "diagnosis-demos/05-tests-changed-too/reports/"
        return (str(example_path(nested + "failing-base.junit.xml")),
                str(example_path(nested + "failing-head.junit.xml")),
                str(example_path(nested + "skipped-base.junit.xml")),
                str(example_path(nested + "skipped-head.junit.xml")))

    def same_result(self, direct: subprocess.CompletedProcess[str],
                    routed: subprocess.CompletedProcess[str], expected: int) -> None:
        self.assertEqual(direct.returncode, expected, direct.stderr)
        self.assertEqual(routed.returncode, expected, routed.stderr)
        self.assertEqual(direct.stdout, routed.stdout)
        self.assertEqual(direct.stderr, routed.stderr)

    def test_explicit_compare_and_diagnose_ignore_unrelated_files_in_cwd(self) -> None:
        old, new, _, _ = self.fixture_paths()
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            # The unrelated files are not JUnit and must not determine dispatch.
            (folder / "compare").write_text("unrelated file", encoding="utf-8")
            (folder / "diagnose").write_text("unrelated file", encoding="utf-8")
            (folder / "demo").write_text("unrelated file", encoding="utf-8")
            for args in (["compare", old, new, "--json"], ["diagnose", new, "--json"],
                         ["demo", "compare", "--json"]):
                with self.subTest(command=args[0]):
                    direct = self.run_cli("coverwhy_tests_cli", args, folder)
                    routed = self.run_cli("coverwhy_platform", ["tests", *args], folder)
                    self.same_result(direct, routed, 0)
                    self.assertTrue(json.loads(routed.stdout)["schema"].startswith("coverwhy.tests."))
            result = self.run_cli("coverwhy_platform", ["tests", "compare", old, new, "--json"], folder)
            self.assertEqual(json.loads(result.stdout)["counts"]["newly_failing"], 1)

    def test_direct_legacy_file_named_compare_and_explicit_platform_escape(self) -> None:
        old, new, _, _ = self.fixture_paths()
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / "compare").write_bytes(Path(old).read_bytes())
            (folder / "candidate.xml").write_bytes(Path(new).read_bytes())
            for args, routed_args, exit_code in (
                (["compare", "candidate.xml", "--json"],
                 ["tests", "--json", "--", "compare", "candidate.xml"], 0),
                (["compare", "candidate.xml", "--comparable", "--fail-on-regression", "--json"],
                 ["tests", "--comparable", "--fail-on-regression", "--json", "--", "compare", "candidate.xml"], 1),
                (["compare", "candidate.xml"],
                 ["tests", "--", "compare", "candidate.xml"], 0),
            ):
                direct = self.run_cli("testhealth", args, folder)
                routed = self.run_cli("coverwhy_platform", routed_args, folder)
                self.same_result(direct, routed, exit_code)
            # A direct legacy explicit two-file comparison remains strict, not
            # an advisory comparison; a platform compare subcommand is always advisory.
            advisory = self.run_cli("coverwhy_platform", ["tests", "compare", old, new, "--json"], folder)
            self.assertEqual(advisory.returncode, 0)
            self.assertEqual(json.loads(advisory.stdout)["schema"], "coverwhy.tests.compare")

    def test_sixteen_legacy_route_and_gate_parity_cases(self) -> None:
        # Expected exit statuses were verified against the unchanged v0.7.1
        # console implementation on these controlled bundled fixtures.
        go = [str(example_path("base.out")), str(example_path("head.out"))]
        py = [str(example_path("python-base.json")), str(example_path("python-head.json"))]
        lcov = [str(example_path("diagnosis-demos/04-real-regression/reports/" + f)) for f in ("base.lcov.info", "head.lcov.info")]
        cob = [str(example_path("diagnosis-demos/05-tests-changed-too/reports/" + f)) for f in ("failing-base.cobertura.xml", "failing-head.cobertura.xml")]
        original, newer, sb, sh = self.fixture_paths()
        junit = [original, newer]
        cases = [
            ("go coverage", "coverwhy", "coverage", go + ["--json"], 0),
            ("go weighted", "coverwhy", "coverage", go + ["--by-package", "--json"], 0),
            ("scope gate", "coverwhy", "coverage", go + ["--strict-scope", "--json"], 1),
            ("threshold pass", "coverwhy", "coverage", go + ["--min-coverage", "80", "--json"], 0),
            ("threshold fail", "coverwhy", "coverage", go + ["--min-coverage", "81", "--json"], 1),
            ("go explanation", "coverwhy", "coverage", go + ["--explain", "--json"], 0),
            ("reverse drop gate", "coverwhy", "coverage", go[::-1] + ["--max-drop-pp", "5", "--json"], 1),
            ("Python coverage", "coverwhy", "coverage", py + ["--json"], 0),
            ("LCOV coverage", "coverwhy", "coverage", lcov + ["--json"], 0),
            ("Cobertura coverage", "coverwhy", "coverage", cob + ["--json"], 0),
            ("coverage plus JUnit", "coverwhy", "coverage", cob + ["--tests", *junit, "--json"], 0),
            ("strict JUnit comparison", "testhealth", "tests", junit + ["--json"], 0),
            ("strict regression gate", "testhealth", "tests", junit + ["--comparable", "--fail-on-regression", "--json"], 1),
            ("strict skip gate", "testhealth", "tests", [sb, sh, "--comparable", "--fail-on-skip", "--json"], 1),
            ("strict inconclusive gate", "testhealth", "tests", junit + ["--fail-on-regression", "--json"], 2),
            ("baseline config hash", "baseline", "baseline",
             ["config-hash", "--format", "go", "--toolchain", "go1.23.12", "--test-command", "go test ./...",
              "--commit-sha", "a" * 40, "--json"], 0),
        ]
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            for name, module, route, args, code in cases:
                with self.subTest(case=name):
                    self.same_result(self.run_cli(module, args, folder),
                                     self.run_cli("coverwhy_platform", [route, *args], folder), code)


if __name__ == "__main__":
    unittest.main()
