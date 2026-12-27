"""PHPUnit preflight is advisory only; report identity uses validated bytes."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from coverwhy_workspace.preflight import analyze, supported

HERE = Path(__file__).resolve().parent
CI = ".github/workflows/test.yml"


class PHPUnitWorkspaceTests(unittest.TestCase):
    def test_native_cli_options_and_config_names(self):
        for name in ("phpunit.xml", "phpunit.xml.dist", "phpunit.dist.xml", "composer.json"):
            self.assertTrue(supported(name))
        for name in ("auth.json", "../phpunit.xml", "composer.lock"):
            self.assertFalse(supported(name))
        report = analyze(CI, b"run: vendor/bin/phpunit --log-junit=results.xml --coverage-cobertura coverage.xml")
        self.assertEqual(report["commands"], ["PHPUnit"])
        self.assertEqual(report["outputs"], ["cobertura", "junit"])
        self.assertIn("includeUncoveredFiles", " ".join(report["guidance"]))

    def test_config_does_not_echo_secret_or_invent_exports(self):
        report = analyze("phpunit.xml.dist", b"""<phpunit>
          <!-- <junit outputFile="secret.xml"/> -->
          <coverage><report><clover outputFile="secret.xml"/></report></coverage>
          </phpunit>""")
        self.assertEqual(report["commands"], ["PHPUnit"])
        self.assertEqual(report["outputs"], [])
        self.assertIn("Clover is not Cobertura", " ".join(report["guidance"]))
        self.assertNotIn("secret.xml", json.dumps(report))
        report = analyze("phpunit.xml", b"""<phpunit><logging><junit
          outputFile="secret.xml"/></logging><coverage><report>
          <cobertura outputFile="secret2.xml"/></report></coverage></phpunit>""")
        self.assertEqual(report["outputs"], ["cobertura", "junit"])
        self.assertNotIn("secret", json.dumps(report))

    def test_composer_scripts_not_dependencies(self):
        config = {
            "description": "phpunit --log-junit x --coverage-cobertura y",
            "require-dev": {"phpunit/phpunit": "*"},
            "scripts": {"test": ["@setup", "phpunit --log-junit RESULTS.xml"]},
        }
        report = analyze("composer.json", json.dumps(config).encode())
        self.assertEqual(report["commands"], ["PHPUnit"])
        self.assertEqual(report["outputs"], ["junit"])
        self.assertNotIn("RESULTS.xml", json.dumps(report))
        config["scripts"] = {}
        report = analyze("composer.json", json.dumps(config).encode())
        self.assertFalse(report["commands"])
        self.assertFalse(report["outputs"])
        self.assertFalse(analyze("composer.json", b"{invalid")["commands"])

    def test_cli_preflight_scan_and_pair_native_fixture(self):
        def run(*args):
            result = subprocess.run(
                [sys.executable, "-B", "-m", "coverwhy_workspace", *map(str, args), "--json"],
                cwd=HERE, check=True, capture_output=True, text=True,
            )
            return json.loads(result.stdout)

        with tempfile.TemporaryDirectory() as directory:
            base, head = Path(directory)/"base", Path(directory)/"head"
            fixture = (HERE/"tests/fixtures/cobertura/phpunit.xml").read_bytes()
            for snapshot in (base, head):
                snapshot.mkdir()
                (snapshot/"coverage.cobertura.xml").write_bytes(fixture)
                (snapshot/"phpunit.xml.dist").write_text(
                    '<phpunit><logging><junit outputFile="report.xml"/></logging>'
                    '</phpunit>', encoding="utf-8"
                )
                (snapshot/"composer.json").write_text(
                    '{"scripts":{"test":"phpunit --log-junit report.xml"}}', encoding="utf-8"
                )
            actual = run("preflight", base, "--config", "phpunit.xml.dist", "--config", "composer.json")
            self.assertEqual(len(actual["configs"]), 2)
            self.assertTrue(all("PHPUnit" in c["commands"] for c in actual["configs"]))
            discovered = run("scan", base)
            self.assertEqual([(x["path"], x["format"]) for x in discovered["reports"]], [("coverage.cobertura.xml", "cobertura")])
            paired = run("pair", base, head)
            self.assertFalse(paired["partial"])
            self.assertEqual(paired["matches"][0]["status"], "exact")
            self.assertIsNone(paired["matches"][0]["argv"])
            self.assertIn("identical bytes", paired["matches"][0]["reason"])


if __name__ == "__main__":
    unittest.main()
