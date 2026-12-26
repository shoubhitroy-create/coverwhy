"""Exercise the twelve additional saved-evidence routes from source or a local wheel.

Run this file with an installed preview's isolated Python (`python -I -B FILE`)
to verify the actual console dispatch and packaged example data without relying
on a repository checkout on sys.path.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from typing import Any

import coverwhy_platform
from coverwhy_preview_resources import example_path


SOURCE = Path(__file__).resolve().parent
INSTALLED = Path(coverwhy_platform.__file__).resolve().parent != SOURCE

# Fixed reviewed sample paths only (the leading @ denotes a bundled data file).
# Every case includes a substantive expected observation, not merely exit 0.
CASES: dict[str, tuple[tuple[str, ...], tuple[str, ...], Any]] = {
    "command-behavior": (
        ("@command-changes/before.json", "@command-changes/after.json",
         "--contract", "@command-changes/contract.json"),
        ("counts", "exit_zero_to_nonzero"), 1),
    "environment": (
        ("compare", "@environment-changes/base.synthetic.json", "@environment-changes/head.synthetic.json"),
        ("counts", "provenance", "missing-candidate"), 1),
    "timeline": (
        ("@evidence-timeline/receipts.json",),
        ("baseline_candidate", "selected_prior_run"), 1),
    "response-contract": (
        ("compare", "@response-contract/contract-base.json", "@response-contract/base.json",
         "@response-contract/candidate.json"),
        ("violation_counts", "only_in_candidate_observations"), 4),
    "documentation": (
        ("links", "@doc-evidence/links-before.json", "@doc-evidence/links-after.json",
         "--confirm-comparable"),
        ("comparison_counts", "reachable_to_broken_observed"), 3),
    "build-evidence": (
        ("@build-changes/before.ninja_log", "@build-changes/after.ninja_log",
         "--before-meta", "@build-changes/before.json", "--after-meta", "@build-changes/after.json"),
        ("append_evidence", "appended_records"), 2),
    "architecture": (
        ("compare", "@source-architecture/base.synthetic.json", "@source-architecture/head.synthetic.json",
         "--policy", "@source-architecture/policy.synthetic.json"),
        ("cycles", "newly_observed_cyclic_modules"), 3),
    "eval": (
        ("@eval-changes/base.json", "@eval-changes/candidate.jsonl",
         "--candidate-format", "jsonl", "--same-scope", "--contract", "@eval-changes/contract.json"),
        ("candidate", "unique_mean_score"), {"numerator": "11", "denominator": "20"}),
    "context": (
        ("@context-changes/change.patch", "@context-changes/context.json"),
        ("relationship_counts", "changed_lines_overlap"), 5),
    "crash": (
        ("compare", "@crash-changes/base.json", "@crash-changes/candidate.json",
         "--same-scope", "--same-population-definition"),
        ("severity_count_changes", "fatal"), 2),
    "compatibility": (
        ("@compatibility-matrix/contract.json", "@compatibility-matrix/after.json",
         "--before", "@compatibility-matrix/before.json"),
        ("transition_counts", "native_pass_newly_unverified"), 2),
    "lineage": (
        ("compare", "@pipeline-lineage/before.synthetic.json", "@pipeline-lineage/filter.synthetic.json"),
        ("metadata_changes", "changed_input_equal_output_digest_observations", "count"), 1),
}


class AdditionalPlatformTests(unittest.TestCase):
    def command(self, module: str, args: list[str]) -> list[str]:
        if INSTALLED and module == "coverwhy_platform":
            script = "coverwhy-platform.exe" if os.name == "nt" else "coverwhy-platform"
            return [str(Path(sys.executable).parent / script), *args]
        return [sys.executable, "-B"] + (["-I"] if INSTALLED else []) + ["-m", module, *args]

    def run_module(self, module: str, args: list[str]) -> dict[str, Any]:
        invocation = self.command(module, [*args, "--json"])
        result = subprocess.run(invocation, cwd=None if INSTALLED else SOURCE,
                                capture_output=True, text=True, encoding="utf-8", errors="replace",
                                timeout=30, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        data = json.loads(result.stdout)
        self.assertIsInstance(data, dict)
        self.assertTrue(data["advisory_only"])
        return data

    def test_all_new_routes_replay_exact_static_examples(self) -> None:
        for route, (parts, keys, expected) in CASES.items():
            with self.subTest(route=route):
                args = [str(example_path(part[1:])) if part.startswith("@") else part for part in parts]
                data = self.run_module("coverwhy_platform", [route, *args])
                direct = self.run_module(coverwhy_platform.WORKFLOWS[route].module, args)
                self.assertEqual(data, direct, "The launcher must preserve direct specialist semantics.")
                actual: Any = data
                for name in keys:
                    actual = actual[name]
                self.assertEqual(actual, expected)

    def test_primary_advisory_routes_handle_a_closed_output_pipe(self) -> None:
        # A genuine closed read end, not a mocked exception. Keep this narrow
        # to the selected new advisory paths; older explicit gate semantics
        # are tested separately. The Windows regression harness must not ask
        # communicate() to start a reader thread on the already-closed stream.
        cases: list[tuple[str, ...]] = [
            ("doctor", str(example_path("workspace-kits/go/head")), "--json"),
            ("ci", "--manifest", str(example_path("ci-doctor/after.json")), "--support"),
            ("pr-health", "--expect", "tests", "--report", "tests",
             str(example_path("pr-health/tests.json")), "--json"),
        ]
        for name in ("context", "command-behavior"):
            parts = CASES[name][0]
            paths = [str(example_path(part[1:])) if part.startswith("@") else part for part in parts]
            cases.append(tuple([name, *paths, "--json"]))
        for case in cases:
            with self.subTest(route=case[0]):
                with subprocess.Popen(self.command("coverwhy_platform", list(case)),
                                      cwd=None if INSTALLED else SOURCE, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE) as process:
                    assert process.stdout is not None
                    process.stdout.close()
                    process.stdout = None
                    try:
                        _, stderr = process.communicate(timeout=30)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.communicate(timeout=5)
                        raise
                    self.assertEqual(process.returncode, 0, stderr)
                    self.assertEqual(stderr, b"")

    def test_all_new_routes_are_in_static_catalog(self) -> None:
        listed = {item["command"]: item for item in coverwhy_platform.catalog()["workflows"]}
        for route in CASES:
            with self.subTest(route=route):
                self.assertIn(route, listed)
                self.assertTrue(listed[route]["decision"].startswith("Advisory;"))
                self.assertEqual(listed[route]["availability"], "source and local preview wheel")
                self.assertEqual(coverwhy_platform.WORKFLOWS[route].module.startswith("coverwhy_"), True)


if __name__ == "__main__":
    unittest.main()
