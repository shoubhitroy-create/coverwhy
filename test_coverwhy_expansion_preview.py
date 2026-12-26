"""End-to-end source preview routing and exact bundled input checks."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import unittest
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parent
CANARY = "PRIVATE_INVALID_PREVIEW_ARGUMENT_96"


class PreviewTests(unittest.TestCase):
    def run_preview(self, *argv: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, "-m", "coverwhy_expansion_preview", *argv],
                              cwd=ROOT, text=True, capture_output=True, timeout=30, check=False)

    def test_home_and_each_route_help(self) -> None:
        for route in ("config", "data", "database", "http", "i18n", "package", "profile", "telemetry", "web"):
            with self.subTest(route=route):
                home = self.run_preview("--help")
                self.assertEqual(home.returncode, 0, home.stderr)
                self.assertIn(route, home.stdout)
                result = self.run_preview(route, "--help")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("usage:", result.stdout.lower())

    def test_unknown_command_never_echoes_argument(self) -> None:
        for argv in ((CANARY,), ("demo", CANARY)):
            with self.subTest(argv=argv):
                result = self.run_preview(*argv)
                self.assertEqual(result.returncode, 2)
                self.assertNotIn(CANARY, result.stdout + result.stderr)

    def test_demo_uses_real_analyzers_not_a_handwritten_summary(self) -> None:
        result = self.run_preview("demo")
        self.assertEqual(result.returncode, 0, result.stderr)
        for evidence in ("matched 7/7", "30.000000 pp", "counter increment 20",
                         "2 schema review candidates", "net HTTP error count delta 0",
                         "2 newly observed violation nodes at matched targets", "1400 ms",
                         "1 required key missing", "1 duplicate key group", "1 untranslated new source key",
                         "1 new placeholder mismatch on a prior matching key"):
            with self.subTest(evidence=evidence):
                self.assertIn(evidence, result.stdout)
        self.assertIn("not real-user adoption", result.stdout)

    def test_package_route_preserves_exact_inventory_status(self) -> None:
        result = self.run_preview("package", "verify-inventory",
                                  "examples/package-artifacts/candidate.whl",
                                  "examples/package-artifacts/candidate.expected.json", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "exact_observed_match")
        self.assertEqual(report["verified_files"], 7)

    def test_profile_route_preserves_private_advisory_exit_status(self) -> None:
        result = self.run_preview("profile", "examples/profile-changes/base.folded",
                                  "examples/profile-changes/candidate.folded", "--metric", "samples",
                                  "--attest-comparable-scope", "--stack-share-increase-pp", "10", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["advisory"]["status"], "review_requested")
        self.assertFalse(report["advisory"]["gate"])
        self.assertEqual(report["frame_catalog"], [])

    def test_telemetry_route_preserves_report(self) -> None:
        result = self.run_preview("telemetry", "metrics", "examples/telemetry/base.prom",
                                  "examples/telemetry/candidate.prom", "--same-scope",
                                  "--same-counter-epoch", "--elapsed-seconds", "10", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        counter = next(row for row in json.loads(result.stdout)["series"] if row["kind"] == "counter")
        self.assertEqual(counter["observed_increment"], "20")
        self.assertEqual(counter["exact_increment_per_second"], {"numerator": "2", "denominator": "1"})

    def test_database_route_matches_native_saved_schema(self) -> None:
        result = self.run_preview("database", "schema", "examples/database-changes/schema-base.json",
                                  "examples/database-changes/schema-candidate.json", "--same-scope", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["base"]["producer"], "sqlite-pragma-v1")
        self.assertEqual(report["finding_counts"]["breaking_candidate"], 2)
        self.assertFalse(report["scope_verified"])

    def test_http_route_detects_hidden_status_transition(self) -> None:
        result = self.run_preview("http", "examples/http-changes/synthetic-before.har",
                                  "examples/http-changes/synthetic-after.har", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["http_error_count_delta"], 0)
        self.assertEqual(report["matched_status_transitions"]["http_error_appeared"], 1)
        self.assertEqual(report["matched_status_transitions"]["http_error_disappeared"], 1)

    def test_web_route_native_dom_only_and_synthetic_lab_metrics(self) -> None:
        axe = self.run_preview("web", "axe", "examples/web-quality/axe-native-before.json",
                               "examples/web-quality/axe-native-after.json", "--confirm-comparable", "--json")
        self.assertEqual(axe.returncode, 0, axe.stderr)
        report = json.loads(axe.stdout)
        self.assertEqual(report["base"]["recorded_environment_kind"], "dom_only_jsdom")
        self.assertEqual(report["counts"]["new_violation_at_matched_target"], 2)
        lighthouse = self.run_preview("web", "lighthouse", "examples/web-quality/lhr-synthetic-before.json",
                                      "examples/web-quality/lhr-synthetic-after.json",
                                      "--confirm-comparable", "--json")
        self.assertEqual(lighthouse.returncode, 0, lighthouse.stderr)
        report = json.loads(lighthouse.stdout)
        self.assertEqual(report["metrics"]["lcp"]["delta"], "400")
        self.assertEqual(report["new_reported_binary_a11y_failures"], 1)
        self.assertFalse(report["scope_verified"])

    def test_config_route_declared_contract_not_live_environment(self) -> None:
        result = self.run_preview("config", "check", "examples/config-contract/contract-before.json",
                                  "examples/config-contract/template.env.example", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        counts = json.loads(result.stdout)["counts"]
        self.assertEqual(counts["required_missing"], 1)
        self.assertEqual(counts["default_differs"], 2)
        self.assertEqual(counts["alias_collision"], 1)

    def test_data_route_ambiguous_duplicate_keys_not_guessed(self) -> None:
        result = self.run_preview("data", "examples/data-changes/before.csv", "examples/data-changes/after.csv",
                                  "--schema", "examples/data-changes/schema.json", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["after"]["primary_key"]["duplicate_key_groups"], 1)
        self.assertEqual(report["keyed_records"]["changed_on_shared_columns"], 3)
        self.assertEqual(report["keyed_records"]["completeness"], "partial_missing_invalid_or_duplicate_keys")

    def test_i18n_route_scope_and_placeholder_drift_are_separate(self) -> None:
        result = self.run_preview("i18n", "changes", "examples/i18n/en-before.json",
                                  "examples/i18n/en-after.json", "--source-label", "en",
                                  "--scope", "ui", "--before-target", "fr", "examples/i18n/fr-before.json",
                                  "--after-target", "fr", "examples/i18n/fr-after.json", "--plural-spec",
                                  "examples/i18n/plural-spec.json", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        locale = report["locale_comparisons"][0]
        self.assertEqual(locale["nonplural_completeness_changes"]["new_source_scope_missing"], 1)
        self.assertEqual(locale["new_placeholder_mismatches_after_previous_match"], 1)
        self.assertEqual(locale["plural_category_changes"]["state_transitions"]["missing_to_empty"], 1)
        self.assertFalse(report["scope_verified"])

    def test_fixture_archive_blobs_and_regularity(self) -> None:
        fixtures = ROOT / "examples/package-artifacts"
        digests = {
            "base.whl": "8ead1411d1669b5692e7b7b156b4528265fb39d13781642fbda58f3fffdd4483",
            "candidate.whl": "3de87af68ef802696cde0397d1bb06e071f48955c7e22638b71fd64f073fc0a4",
            "base.tgz": "49db4dc7be4f6e3fb8136e24d20fcb000b07f43a43bca3644f2079835a3b56e5",
            "candidate.tgz": "e3f13e4d7eeea97ca356d144954dd10c8537718af7738f58fb89ffe1d1f07d53",
        }
        for name, expected in digests.items():
            with self.subTest(name=name):
                path = fixtures / name
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), expected)
                if name.endswith(".whl"):
                    with ZipFile(path) as archive:
                        self.assertIsNone(archive.testzip())
                        self.assertTrue(all(not row.is_dir() and (row.external_attr >> 16) & 0o170000
                                            in (0, 0o100000) for row in archive.infolist()))
                else:
                    with tarfile.open(path, "r:gz") as archive_tar:
                        self.assertTrue(all(row.isfile() or row.isdir() for row in archive_tar.getmembers()))
        expected = {row["path"]: (row["size"], row["sha256"])
                    for row in json.loads((fixtures / "candidate.expected.json").read_text(encoding="utf-8"))["members"]}
        with ZipFile(fixtures / "candidate.whl") as archive:
            actual = {row.filename: (row.file_size, hashlib.sha256(archive.read(row)).hexdigest())
                      for row in archive.infolist() if not row.is_dir()}
        self.assertEqual(actual, expected)

    def test_native_stdout_closed_pipe_demo(self) -> None:
        with subprocess.Popen([sys.executable, "-m", "coverwhy_expansion_preview", "demo"], cwd=ROOT,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            assert proc.stdout is not None
            proc.stdout.close()
            proc.stdout = None
            _, err = proc.communicate(timeout=30)
            self.assertEqual(proc.returncode, 0, err)
            self.assertEqual(err, b"")
