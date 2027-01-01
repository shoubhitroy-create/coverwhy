"""Local direct-command discovery remains separate from static route catalog."""
from importlib import metadata
from pathlib import Path
from types import SimpleNamespace
import contextlib
import io
import json
import unittest
from unittest import mock

import coverwhy_platform as platform


class InstalledInventoryTests(unittest.TestCase):
    def test_reviewed_inventory_matches_package_manifest(self):
        manifest = json.loads((Path(__file__).resolve().parent / "tests/platform_package_manifest.json").read_text())
        self.assertEqual({k: v[0] for k, v in platform.DIRECT_COMMANDS.items()}, manifest["scripts"])
        self.assertEqual(len(platform.DIRECT_COMMANDS), 21)

    def test_exact_metadata_registrations_are_not_execution_claim(self):
        dist = SimpleNamespace(version="0.8.0", entry_points=[
            metadata.EntryPoint(name, target, "console_scripts")
            for name, (target, _, _) in platform.DIRECT_COMMANDS.items()
        ])
        with mock.patch.object(metadata, "distribution", return_value=dist) as get:
            result = platform.installed_inventory()
        get.assert_called_once_with("coverwhy")
        self.assertEqual(result["registered"], 21)
        self.assertEqual(result["status"], "metadata_read")
        self.assertFalse(result["published_release_claim"])
        self.assertTrue(all(row["help"] == [row["command"], "--help"] for row in result["commands"]))
        self.assertEqual(next(row["maturity"] for row in result["commands"] if row["command"] == "coverwhy-portfolio-prepare"), "candidate_preview")
        self.assertIn("does not establish", result["limitations"])

    def test_missing_preview_and_unavailable_distribution(self):
        dist = SimpleNamespace(version="0.8.0", entry_points=[
            metadata.EntryPoint("coverwhy", "coverwhy:main", "console_scripts"),
            metadata.EntryPoint("coverwhy-portfolio", "coverwhy_portfolio_review:main", "other"),
        ])
        with mock.patch.object(metadata, "distribution", return_value=dist):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(platform.main(["installed", "--json"]), 0)
            result = json.loads(out.getvalue())
        self.assertEqual(result["registered"], 1)
        self.assertEqual(next(row["registration"] for row in result["commands"] if row["command"] == "coverwhy-portfolio"), "not_registered")
        with mock.patch.object(metadata, "distribution", side_effect=metadata.PackageNotFoundError("coverwhy")):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(platform.main(["installed", "--json"]), 2)
            result = json.loads(out.getvalue())
        self.assertEqual(result["status"], "metadata_unavailable")
        self.assertIsNone(result["distribution_version"])
        self.assertTrue(all(row["registration"] == "metadata_unavailable" and row["help"] is None for row in result["commands"]))

    def test_catalog_static_help_and_inventory_distinct(self):
        with mock.patch.object(metadata, "distribution", side_effect=AssertionError):
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(platform.main(["catalog", "--json"]), 0)
                data = json.loads(out.getvalue())
            self.assertEqual(data, platform.catalog())
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(platform.main(["installed", "--help"]), 0)
                self.assertIn("registered", out.getvalue())


if __name__ == "__main__":
    unittest.main()
