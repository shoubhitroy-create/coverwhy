"""Actual paired ZIP and saved artifact acceptance, source or isolated wheel."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZIP_DEFLATED, ZipFile

import coverwhy_platform
from coverwhy_preview_resources import example_path

ROOT = Path(__file__).resolve().parent
MODULE_ROOT = Path(coverwhy_platform.__file__).resolve().parent
INSTALLED = ROOT != MODULE_ROOT
CANARY = "PRIVATE_FIFTH_SELECTED_INPUT_7841"
ROUTES = {"report-archive": "coverwhy_report_archive",
          "actions-artifact": "coverwhy_actions_artifact"}
JUNIT_BEFORE = b'<testsuite name="private" tests="1" failures="0" skipped="0"><testcase classname="C" name="x"/></testsuite>'
JUNIT_AFTER = b'<testsuite name="private" tests="1" failures="0" skipped="1"><testcase classname="C" name="x"><skipped/></testcase></testsuite>'


class FifthWavePlatform(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="cw-fifth-review-")
        self.addCleanup(temporary.cleanup)
        self.local = Path(temporary.name).resolve()
        self.cwd = self.local if INSTALLED else ROOT

    def command(self, module: str, args: list[str]) -> list[str]:
        if INSTALLED and module == "coverwhy_platform":
            launcher = Path(sys.executable).parent / ("coverwhy-platform.exe" if os.name == "nt" else "coverwhy-platform")
            return [str(launcher), *args]
        return [sys.executable, *(["-I"] if INSTALLED else []), "-B", "-m", module, *args]

    def call(self, module: str, args: list[str], rc: int = 0):
        p = subprocess.run(self.command(module, args), cwd=self.cwd, capture_output=True,
                           text=True, check=False, timeout=60)
        self.assertEqual(p.returncode, rc, p.stderr + p.stdout)
        self.assertNotIn("Traceback", p.stderr)
        self.assertNotIn(CANARY, p.stdout + p.stderr)
        return p

    def paired(self, family: str, args: list[str], rc: int = 0):
        a = self.call(ROUTES[family], args, rc)
        b = self.call("coverwhy_platform", [family, *args], rc)
        self.assertEqual((a.stdout, a.stderr), (b.stdout, b.stderr))
        return b

    def zip_pair(self):
        before = self.local / (CANARY + "-before.zip")
        after = self.local / (CANARY + "-after.zip")
        go_name, junit_name = CANARY + "/coverage.out", CANARY + "/tests.xml"
        for f, go, junit in ((before, "base.out", JUNIT_BEFORE), (after, "head.out", JUNIT_AFTER)):
            go_data = example_path(go).read_bytes()
            self.assertEqual(go_data, (ROOT / "examples" / go).read_bytes())
            items = [(go_name, go_data), (junit_name, junit)]
            with ZipFile(f, "w", compression=ZIP_DEFLATED) as z:
                for name, data in (items if f == before else reversed(items)):
                    z.writestr(name, data)
        return before, after

    def test_two_saved_zips_plan_exact_pairs_compare_and_refuse_stale_confirmation(self):
        before, after = self.zip_pair()
        paths = [str(before), str(after)]
        snapshot = (before.read_bytes(), after.read_bytes())
        existing = set(self.local.iterdir())
        planargs = ["plan", *paths, "--json"]
        plan = json.loads(self.paired("report-archive", planargs).stdout)
        self.assertEqual(plan["status"], "scope_confirmation_required")
        self.assertIsNone(plan["plan_digest"])
        plan = json.loads(self.paired("report-archive", planargs + ["--confirm-scope", "--local-view"]).stdout)
        token = plan["plan_digest"]
        self.assertRegex(token, r"^[a-f0-9]{64}$")
        self.assertEqual(plan["status"], "plan_ready")
        self.assertEqual(plan["counts"]["eligible_pairs"], 2)
        self.assertEqual([(p["baseline"]["slot"], p["candidate"]["slot"]) for p in plan["rows"]],
                         [(1, 2), (2, 1)])
        compareargs = ["compare", *paths, "--confirm-plan", token, "--json"]
        blocked = self.paired("report-archive", compareargs, rc=2)
        self.assertNotIn(token, blocked.stdout + blocked.stderr)
        result = self.paired("report-archive", compareargs + ["--confirm-scope"])
        self.assertNotIn(token, result.stdout + result.stderr)
        report = json.loads(result.stdout)
        self.assertTrue(report["advisory_only"])
        self.assertTrue(report["exact_archive_bytes_revalidated"])
        self.assertFalse(report["scope_verified"])
        self.assertFalse(report["aggregated_across_members"])
        self.assertEqual(report["counts"]["compared_pairs"], 2)
        metrics = {r["diagnostic"]["format"]: r["diagnostic"]["metrics"] for r in report["rows"]}
        self.assertEqual(metrics["go"]["baseline"], [8, 20])
        self.assertEqual(metrics["go"]["candidate"], [8, 10])
        self.assertEqual(metrics["go"]["diagnosis_code"], "pct_up_no_more_covered")
        self.assertEqual(metrics["junit"]["change_counts"]["newly_skipped"], 1)
        self.assertEqual((before.read_bytes(), after.read_bytes()), snapshot)
        self.assertEqual(set(self.local.iterdir()), existing)
        # Repacked fixture identity must be rejected even if the reports did not change.
        with ZipFile(after, "a") as z:
            z.comment = b"intentional ordinary repack for a stale-plan control"
        self.assertNotEqual(after.read_bytes(), snapshot[1])
        stale = self.paired("report-archive", compareargs + ["--confirm-scope"], rc=2)
        self.assertNotIn(token, stale.stdout + stale.stderr)
        self.assertEqual(set(self.local.iterdir()), existing)

    def artifact_files(self):
        # These reviewed controlled synthetic REST receipts are deliberately
        # source-only fixtures. Copy the fixed bytes into explicit temporary
        # inputs even when testing an installed wheel from a neutral CWD.
        sample = ROOT / "examples/actions-artifact"
        selected = []
        for name in ("artifacts.json", "expectation.json", "run.json", "example-download.zip"):
            new = self.local / (CANARY + "-" + name)
            new.write_bytes((sample / name).read_bytes())
            selected.append(new)
        return selected

    def test_artifact_metadata_and_independent_bytes_are_not_provenance(self):
        listing, expectation, run, binary = self.artifact_files()
        before = {p: p.read_bytes() for p in (listing, expectation, run, binary)}
        args = [str(listing), str(expectation), "--run", str(run), "--archive", str(binary), "--json"]
        withheld = json.loads(self.paired("actions-artifact", args).stdout)
        self.assertEqual(withheld["downloaded_file_sha256"], "independent_exact_byte_scope_confirmation_required")
        self.assertIsNone(withheld["downloaded_file_bytes_checked"])
        checked = self.paired("actions-artifact", [*args, "--confirm-independent-digest"])
        result = json.loads(checked.stdout)
        self.assertEqual(result["status"], "inconclusive")
        self.assertEqual(result["downloaded_file_sha256"], "matches_independent_expected_sha256")
        self.assertEqual(result["downloaded_file_bytes_checked"], 160)
        self.assertTrue(result["advisory_only"])
        self.assertEqual(result["artifact_attempt_binding"], "not_established_by_native_receipt")
        self.assertEqual(result["artifact_provenance"], "unverified")
        self.assertEqual(result["live_availability"], "unverified")
        self.assertEqual(result["whole_run_completeness"], "unverified")
        expected = json.loads(expectation.read_bytes())
        for secret in (expected["artifact_name"], expected["head_sha"], expected["download_digest"]["sha256"]):
            self.assertNotIn(secret, checked.stdout + checked.stderr)
        self.assertEqual({p: p.read_bytes() for p in before}, before)
        binary.write_bytes(b"changed exact selected fixture bytes")
        altered = json.loads(self.paired("actions-artifact", [*args, "--confirm-independent-digest"]).stdout)
        self.assertEqual(altered["status"], "review_needed")
        self.assertEqual(altered["downloaded_file_sha256"], "differs_from_independent_expected_sha256")
        self.assertEqual({p: p.read_bytes() for p in before if p != binary},
                         {p: b for p, b in before.items() if p != binary})

    def test_guide_templates_and_unavailable_bundled_samples(self):
        catalog = coverwhy_platform.catalog()
        commands = {row["command"] for row in catalog["workflows"]}
        self.assertEqual(len(commands), 45)
        self.assertTrue(set(ROUTES) <= commands)
        self.assertNotIn("guide", commands)
        self.assertFalse(catalog["published_release_claim"])
        guide = json.loads(self.call("coverwhy_platform", ["guide", "list", "--json"]).stdout)
        self.assertEqual(len(guide["routes"]), 16)
        self.assertEqual(sum(row["reviewed_bundled_sample"] for row in guide["routes"]), 4)
        for family, topic, first_arg in (("report-archive", "plan", "plan"),
                                         ("actions-artifact", "review", "ARTIFACTS.json")):
            with self.subTest(family=family):
                args = ["show", family, topic, "--sample-paths", "--json"]
                q = self.call("coverwhy_platform", ["guide", *args])
                self.assertEqual(q.stdout, self.call("coverwhy_first_use_guide", args).stdout)
                data = json.loads(q.stdout)
                self.assertEqual(data["command_template_argv"][:3], ["coverwhy-platform", family, first_arg])
                self.assertEqual(data["sample"]["status"], "no_bundled_sample")
                self.assertIsNone(data["sample"]["local_argv"])
                self.assertNotIn(str(MODULE_ROOT), q.stdout)
                self.paired(family, [CANARY], rc=2)

    def test_actual_help_closed_pipe(self):
        for family in ROUTES:
            with self.subTest(family=family):
                with subprocess.Popen(self.command("coverwhy_platform", [family, "--help"]), cwd=self.cwd,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
                    assert proc.stdout is not None
                    proc.stdout.close()
                    proc.stdout = None
                    _, error = proc.communicate(timeout=35)
                self.assertEqual(proc.returncode, 0, error)
                self.assertEqual(error, b"")


if __name__ == "__main__":
    unittest.main()
