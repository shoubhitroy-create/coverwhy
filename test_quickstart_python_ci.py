"""End-to-end verification tests for examples/quickstart-python-ci/."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SAMPLE_DIR = ROOT / "examples" / "quickstart-python-ci"
REPORTS_DIR = SAMPLE_DIR / "reports"
DOC_PATHS = (
    ROOT / "docs" / "quickstart-real-project.md",
    SAMPLE_DIR / "README.md",
)

LINK_RE = re.compile(r"\[[^\]]+\]\(([^)]+)\)")
NATIVE_TOOLS = all(importlib.util.find_spec(name) is not None for name in ("coverage", "pytest"))


def _run_py(script: str, *args: str, cwd: Path = ROOT) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(ROOT / script), *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _junit_cases(xml_path: Path) -> list[tuple[str, str, str]]:
    """Return sorted (classname, name, outcome) tuples from a JUnit XML file."""
    tree = ET.parse(xml_path)
    cases: list[tuple[str, str, str]] = []
    for tc in tree.iter("testcase"):
        classname = tc.attrib.get("classname", "")
        name = tc.attrib.get("name", "")
        if tc.find("failure") is not None:
            outcome = "failure"
        elif tc.find("error") is not None:
            outcome = "error"
        elif tc.find("skipped") is not None:
            outcome = "skipped"
        else:
            outcome = "passed"
        cases.append((classname, name, outcome))
    return sorted(cases)


def _coverage_observation(path: Path) -> dict:
    """Compare stable native measurements, not timestamps or version-specific metadata."""
    data = json.loads(path.read_text(encoding="utf-8"))
    fields = ("executed_lines", "missing_lines", "excluded_lines", "executed_branches", "missing_branches")
    counts = ("covered_lines", "num_statements", "missing_lines", "excluded_lines",
              "num_branches", "num_partial_branches", "covered_branches", "missing_branches")
    return {
        "branch_coverage": data["meta"]["branch_coverage"],
        "totals": {k: data["totals"][k] for k in counts},
        "files": {filename: {
            **{key: sorted(entry[key]) for key in fields},
            "summary": {k: entry["summary"][k] for k in counts},
        } for filename, entry in data["files"].items()},
    }


def _expected_regenerated_coverage(path: Path, *, python_version: str,
                                   coverage_version: str) -> dict:
    """Pin the raw native observation for the known older producer.

    Python 3.9 + coverage.py 7.10.7 records the module docstring's first
    line in executed_lines, but excludes it from covered_lines and
    num_statements.  The two sample modules have single-line docstrings,
    are imported in every scenario where they appear, and the retained
    reports were generated on Python 3.12.  Do not rewrite native evidence
    or change the strict reader: only the expected regeneration observation
    for this exact producer differs.
    """
    expected = _coverage_observation(path)
    if python_version.split(".")[:2] == ["3", "9"] and coverage_version == "7.10.7":
        for filename, entry in expected["files"].items():
            assert filename in ("pricing.py", "shipping.py")
            assert 1 not in entry["executed_lines"]
            assert len(entry["executed_lines"]) == entry["summary"]["covered_lines"]
            entry["executed_lines"] = [1, *entry["executed_lines"]]
    return expected


def _actual_toolchain() -> dict:
    """Independent probes of precisely the interpreter used by the generator."""
    return {
        "python": platform.python_version(),
        "platform": f"{platform.system()} {platform.machine()}",
        **{name: subprocess.run([sys.executable, "-m", name, "--version"], capture_output=True,
                                text=True, check=True).stdout.splitlines()[0].strip()
           for name in ("coverage", "pytest")},
    }


class TestQuickstartPythonCI(unittest.TestCase):
    """Run >= 5 genuine report comparisons and integrity checks on the sample project."""

    def test_00_provenance_and_markdown_links(self) -> None:
        prov_path = REPORTS_DIR / "PROVENANCE.json"
        self.assertTrue(prov_path.is_file(), f"Missing {prov_path}")
        prov = json.loads(prov_path.read_text(encoding="utf-8"))
        self.assertEqual(prov["provenance"], "native")
        self.assertIn("coverage", prov["toolchain"])
        self.assertIn("pytest", prov["toolchain"])

        # Verify every committed report digest matches PROVENANCE.json.
        expected_digests: dict[str, str] = prov["sha256"]
        actual_files = sorted(
            p.relative_to(REPORTS_DIR).as_posix()
            for p in REPORTS_DIR.rglob("*")
            if p.is_file() and p.name != "PROVENANCE.json"
        )
        self.assertEqual(sorted(expected_digests.keys()), actual_files)
        for rel, digest in expected_digests.items():
            self.assertEqual(_sha256(REPORTS_DIR / rel), digest, f"SHA-256 mismatch for {rel}")

        # Verify all local relative markdown links resolve cleanly.
        for doc in DOC_PATHS:
            text = doc.read_text(encoding="utf-8")
            for target in LINK_RE.findall(text):
                if target.startswith(("http://", "https://", "mailto:", "#")):
                    continue
                rel = target.split("#", 1)[0]
                resolved = (doc.parent / rel).resolve()
                self.assertTrue(
                    resolved.exists(),
                    f"Broken relative link in {doc.relative_to(ROOT)}: {target!r} -> {resolved}",
                )

    def test_01_clean_improvement_coverwhy_080_compatible(self) -> None:
        base_cov = str(REPORTS_DIR / "base" / "coverage.json")
        head_cov = str(REPORTS_DIR / "head-improved" / "coverage.json")
        base_xml = str(REPORTS_DIR / "base" / "junit.xml")
        head_xml = str(REPORTS_DIR / "head-improved" / "junit.xml")

        proc = _run_py(
            "coverwhy.py",
            base_cov,
            head_cov,
            "--format",
            "coverage-py",
            "--explain",
            "--tests",
            base_xml,
            head_xml,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertIn("Diagnosis [better]:", proc.stdout)
        self.assertIn("54/67 (80.60%) -> 67/67 (100.00%) executable lines  +19.403 pp", proc.stdout)
        self.assertIn("Test records: 13 -> 17 (+4).", proc.stdout)
        self.assertIn("17 passed, 0 failing, 0 skipped, 0 unknown.", proc.stdout)

        proc_json = _run_py(
            "coverwhy.py",
            base_cov,
            head_cov,
            "--format",
            "coverage-py",
            "--explain",
            "--tests",
            base_xml,
            head_xml,
            "--json",
        )
        self.assertEqual(proc_json.returncode, 0, proc_json.stderr + proc_json.stdout)
        payload = json.loads(proc_json.stdout)
        self.assertEqual(payload["before"], [54, 67])
        self.assertEqual(payload["after"], [67, 67])
        self.assertFalse(payload["scope_changed"])

    def test_02_changed_denominator_trap_strict_scope_and_w7_policy(self) -> None:
        base_cov = REPORTS_DIR / "base" / "coverage.json"
        drop_cov = REPORTS_DIR / "head-scope-drop" / "coverage.json"

        # Published 0.8.0-compatible CLI catches the +19.403 pp denominator trap.
        proc = _run_py(
            "coverwhy.py",
            str(base_cov),
            str(drop_cov),
            "--format",
            "coverage-py",
            "--explain",
            "--strict-scope",
        )
        self.assertEqual(proc.returncode, 1, proc.stderr + proc.stdout)
        self.assertIn("Diagnosis [caution]:", proc.stdout)
        self.assertIn("54/67 (80.60%) -> 39/39 (100.00%) executable lines  +19.403 pp", proc.stdout)
        self.assertIn("Covered executable lines: 54 -> 39 (-15).", proc.stdout)
        self.assertIn("Measured executable lines: 67 -> 39 (-28).", proc.stdout)
        self.assertIn("shipping.py", proc.stdout)

        # Private W7 candidate coverwhy-check flags missing file against base snapshot.
        with tempfile.TemporaryDirectory(prefix="coverwhy-qs-policy-") as tmp:
            work = Path(tmp)
            for name in ("pricing.py", "shipping.py"):
                shutil.copy2(SAMPLE_DIR / name, work / name)
            rep = work / "reports" / "coverage.json"
            rep.parent.mkdir(parents=True)
            shutil.copy2(base_cov, rep)
            cfg = work / "coverwhy.json"
            cfg.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "flags": {
                            "unit": {
                                "format": "coverage-py",
                                "reports": ["reports/coverage.json"],
                                "project": {"min": "80"},
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            snap = work / "base-snapshot.json"
            base_run = _run_py(
                "coverwhy_policy.py",
                "--config",
                str(cfg),
                "--commit",
                "a" * 40,
                "--save-snapshot",
                str(snap),
                "--json",
            )
            self.assertEqual(base_run.returncode, 0, base_run.stderr + base_run.stdout)
            self.assertEqual(json.loads(base_run.stdout)["verdict"], "pass")

            shutil.copy2(drop_cov, rep)
            drop_run = _run_py(
                "coverwhy_policy.py",
                "--config",
                str(cfg),
                "--baseline",
                str(snap),
                "--expect-baseline-commit",
                "a" * 40,
                "--commit",
                "b" * 40,
                "--json",
            )
            self.assertEqual(drop_run.returncode, 1, drop_run.stderr + drop_run.stdout)
            drop_payload = json.loads(drop_run.stdout)
            self.assertEqual(drop_payload["verdict"], "inconclusive")
            problem_paths = [item.get("path") for item in drop_payload.get("problems", [])]
            self.assertIn("shipping.py", problem_paths)

    def test_03_regression_with_green_coverage_preserves_native_failure(self) -> None:
        base_cov = str(REPORTS_DIR / "base" / "coverage.json")
        reg_cov = str(REPORTS_DIR / "head-regression" / "coverage.json")
        base_xml = str(REPORTS_DIR / "base" / "junit.xml")
        reg_xml = str(REPORTS_DIR / "head-regression" / "junit.xml")

        # 0.8.0-compatible coverwhy-tests catches all 3 SAVE10 regressions.
        th = _run_py(
            "testhealth.py",
            base_xml,
            reg_xml,
            "--comparable",
            "--fail-on-regression",
            "--json",
        )
        self.assertEqual(th.returncode, 1, th.stderr + th.stdout)
        th_payload = json.loads(th.stdout)
        self.assertEqual(th_payload["change_counts"]["regression"], 3)
        self.assertEqual(th_payload["candidate"]["outcomes"]["failure"], 3)

        # Private W7 coverwhy-ci preserves native pytest failure even at 100% coverage.
        ci = _run_py(
            "coverwhy_ci.py",
            "--coverage-base",
            base_cov,
            "--junit-base",
            base_xml,
            "--coverage-head",
            reg_cov,
            "--junit-head",
            reg_xml,
            "--mode",
            "strict",
            "--native-exit-code",
            "1",
            "--native-test-status",
            "failed",
            "--min-coverage",
            "80",
            "--json",
        )
        self.assertEqual(ci.returncode, 1, ci.stderr + ci.stdout)
        ci_payload = json.loads(ci.stdout)
        self.assertFalse(ci_payload["gate_passed"])
        self.assertEqual(ci_payload["gate_status"], "native_failed")
        self.assertEqual(ci_payload["native_exit_code"], 1)
        self.assertEqual(ci_payload["junit"]["diff_counts"]["newly_failing"], 3)

    def test_04_missing_shard_caught_by_strict_scope_and_w7_ci(self) -> None:
        base_shards = str(REPORTS_DIR / "shards-base")
        missing_shards = str(REPORTS_DIR / "shards-missing")

        # Published 0.8.0-compatible coverwhy --strict-scope rejects missing shard.
        cw = _run_py(
            "coverwhy.py",
            base_shards,
            missing_shards,
            "--format",
            "coverage-py",
            "--strict-scope",
        )
        self.assertEqual(cw.returncode, 1, cw.stderr + cw.stdout)
        self.assertIn("Missing in head:", cw.stdout)
        self.assertIn("shard-shipping.json", cw.stdout)

        # Private W7 coverwhy-ci --expect rejects missing shard with exit 2.
        ci = _run_py(
            "coverwhy_ci.py",
            "--base",
            base_shards,
            "--head",
            missing_shards,
            "--expect",
            "shard-pricing.json",
            "--expect",
            "shard-shipping.json",
            "--mode",
            "strict",
            "--json",
        )
        self.assertEqual(ci.returncode, 2, ci.stderr + ci.stdout)
        payload = json.loads(ci.stdout)
        self.assertEqual(payload["diagnostic_status"], "missing_artifact")
        self.assertEqual(payload["expected_reports"]["missing"], ["shard-shipping.json"])
        self.assertEqual(payload["expected_reports"]["present"], ["shard-pricing.json"])

    @unittest.skipUnless(NATIVE_TOOLS, "native coverage.py and pytest needed for report regeneration")
    def test_05_reproducibility_committed_policy_and_w7_history(self) -> None:
        # Regenerate native reports and verify semantics; the committed provenance
        # describes the historical generator, not the current Python toolchain.
        committed_prov = json.loads((REPORTS_DIR / "PROVENANCE.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory(prefix="coverwhy-qs-regen-") as tmp:
            regen_dir = Path(tmp) / "reports"
            gen = _run_py(
                "examples/quickstart-python-ci/generate_reports.py",
                "--out-dir",
                str(regen_dir),
            )
            self.assertEqual(gen.returncode, 0, gen.stderr + gen.stdout)
            regen_prov = json.loads((regen_dir / "PROVENANCE.json").read_text(encoding="utf-8"))

            self.assertEqual(regen_prov["provenance"], "native")
            self.assertEqual(regen_prov["toolchain"], _actual_toolchain())
            self.assertEqual(regen_prov["scenarios"], committed_prov["scenarios"])
            self.assertEqual(regen_prov["schema_version"], committed_prov["schema_version"])
            self.assertEqual(regen_prov["generator"], committed_prov["generator"])
            actual_files = sorted(p.relative_to(regen_dir).as_posix() for p in regen_dir.rglob("*")
                                  if p.is_file() and p.name != "PROVENANCE.json")
            self.assertEqual(sorted(regen_prov["sha256"]), actual_files)
            self.assertEqual(sorted(committed_prov["sha256"]), actual_files)
            for rel in actual_files:
                self.assertEqual(_sha256(regen_dir / rel), regen_prov["sha256"][rel], rel)
                if rel.endswith(".json"):
                    native = regen_dir / rel
                    native_meta = json.loads(native.read_text(encoding="utf-8"))["meta"]
                    self.assertEqual(
                        _coverage_observation(native),
                        _expected_regenerated_coverage(
                            REPORTS_DIR / rel,
                            python_version=regen_prov["toolchain"]["python"],
                            coverage_version=native_meta["version"],
                        ),
                        rel,
                    )
            for scenario in ("base", "head-improved", "head-scope-drop", "head-regression"):
                self.assertEqual(
                    _junit_cases(regen_dir / scenario / "junit.xml"),
                    _junit_cases(REPORTS_DIR / scenario / "junit.xml"),
                    f"JUnit testcase mismatch after regeneration for {scenario}",
                )

    def test_06_committed_policy_and_w7_history(self) -> None:
        # Always verify the committed reports with the policy/history tools,
        # even when optional native report-generator dependencies are absent.
        # Verify committed private W7 coverwhy.json passes cleanly against head-improved.
        policy = _run_py(
            "coverwhy_policy.py",
            "--config",
            str(SAMPLE_DIR / "coverwhy.json"),
            "--json",
        )
        self.assertEqual(policy.returncode, 0, policy.stderr + policy.stdout)
        pol_payload = json.loads(policy.stdout)
        self.assertEqual(pol_payload["verdict"], "pass")

        # 3. Verify private W7 coverwhy-history local aggregate trend & gap handling.
        with tempfile.TemporaryDirectory(prefix="coverwhy-qs-hist-") as tmp:
            db = str(Path(tmp) / "history.sqlite")
            steps = [
                ["init", "--db", db],
                [
                    "record",
                    "--db",
                    db,
                    "--project",
                    "quickstart-python-ci",
                    "--branch",
                    "main",
                    "--scope",
                    "unit-py312",
                    "--run-id",
                    "run-1-base",
                    "--commit",
                    "1" * 40,
                    "--observed-at",
                    "2026-12-01T00:00:00Z",
                    "--ci-state",
                    "passed",
                    "--complete",
                    "--reference",
                    "--coverage",
                    str(REPORTS_DIR / "base" / "coverage.json"),
                    "--tests",
                    str(REPORTS_DIR / "base" / "junit.xml"),
                ],
                [
                    "record",
                    "--db",
                    db,
                    "--project",
                    "quickstart-python-ci",
                    "--branch",
                    "main",
                    "--scope",
                    "unit-py312",
                    "--run-id",
                    "run-2-improved",
                    "--commit",
                    "2" * 40,
                    "--observed-at",
                    "2026-12-02T00:00:00Z",
                    "--ci-state",
                    "passed",
                    "--complete",
                    "--coverage",
                    str(REPORTS_DIR / "head-improved" / "coverage.json"),
                    "--tests",
                    str(REPORTS_DIR / "head-improved" / "junit.xml"),
                ],
                [
                    "record",
                    "--db",
                    db,
                    "--project",
                    "quickstart-python-ci",
                    "--branch",
                    "main",
                    "--scope",
                    "unit-py312",
                    "--run-id",
                    "run-3-scope-drop",
                    "--commit",
                    "3" * 40,
                    "--observed-at",
                    "2026-12-03T00:00:00Z",
                    "--ci-state",
                    "passed",
                    "--coverage",
                    str(REPORTS_DIR / "head-scope-drop" / "coverage.json"),
                    "--tests",
                    str(REPORTS_DIR / "head-scope-drop" / "junit.xml"),
                ],
                [
                    "record",
                    "--db",
                    db,
                    "--project",
                    "quickstart-python-ci",
                    "--branch",
                    "main",
                    "--scope",
                    "unit-py312",
                    "--run-id",
                    "run-4-regression",
                    "--commit",
                    "4" * 40,
                    "--observed-at",
                    "2026-12-04T00:00:00Z",
                    "--ci-state",
                    "failed",
                    "--complete",
                    "--coverage",
                    str(REPORTS_DIR / "head-regression" / "coverage.json"),
                    "--tests",
                    str(REPORTS_DIR / "head-regression" / "junit.xml"),
                ],
            ]
            for args in steps:
                res = _run_py("coverwhy_history.py", *args)
                self.assertEqual(res.returncode, 0, f"{args[0]} failed: {res.stderr}{res.stdout}")

            trend = _run_py(
                "coverwhy_history.py",
                "trend",
                "--db",
                db,
                "--project",
                "quickstart-python-ci",
                "--branch",
                "main",
                "--scope",
                "unit-py312",
            )
            self.assertEqual(trend.returncode, 0, trend.stderr + trend.stdout)
            rows = json.loads(trend.stdout)["rows"]
            self.assertEqual(len(rows), 4)
            # Clean improvement delta is computed.
            cov_delta = rows[1]["deltas"]["coverage"]
            self.assertEqual(cov_delta["status"], "observed_delta")
            self.assertEqual(cov_delta["covered"], 13)
            self.assertFalse(cov_delta["denominator_shrank"])
            self.assertFalse(cov_delta["file_count_changed"])
            # Unattested scope-drop run suppresses delta rather than reporting a fake gain.
            self.assertNotEqual(rows[2]["deltas"]["coverage"]["status"], "observed_delta")
            self.assertNotEqual(rows[3]["deltas"]["coverage"]["status"], "observed_delta")


    def test_07_generator_rejects_existing_output_without_modification(self) -> None:
        with tempfile.TemporaryDirectory(prefix="coverwhy-qs-safe-output-") as tmp:
            root = Path(tmp)
            occupied = root / "occupied"
            occupied.mkdir()
            sentinel = occupied / "sentinel.txt"
            sentinel.write_bytes(b"keep original")
            empty = root / "empty"
            empty.mkdir()
            ordinary_file = root / "file"
            ordinary_file.write_bytes(b"not a directory")
            for target in (occupied, empty, ordinary_file):
                with self.subTest(target=target.name):
                    got = _run_py("examples/quickstart-python-ci/generate_reports.py", "--out-dir", str(target))
                    self.assertEqual(got.returncode, 2, got.stderr + got.stdout)
                    self.assertIn("must not already exist", got.stderr)
            self.assertEqual(sentinel.read_bytes(), b"keep original")
            self.assertEqual(list(occupied.iterdir()), [sentinel])
            self.assertEqual(list(empty.iterdir()), [])
            self.assertEqual(ordinary_file.read_bytes(), b"not a directory")

    def test_08_generator_rejects_symlinks_without_touching_target(self) -> None:
        with tempfile.TemporaryDirectory(prefix="coverwhy-qs-links-") as tmp:
            root = Path(tmp)
            actual = root / "target"
            actual.mkdir()
            sentinel = actual / "sentinel.txt"
            sentinel.write_text("keep", encoding="utf-8")
            alias = root / "alias"
            dangling = root / "dangling"
            try:
                alias.symlink_to(actual, target_is_directory=True)
                dangling.symlink_to(root / "not-created", target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("creation of symlinks not available on this machine")
            for target in (alias, dangling, alias / "new-child"):
                with self.subTest(target=target.name):
                    got = _run_py("examples/quickstart-python-ci/generate_reports.py", "--out-dir", str(target))
                    self.assertEqual(got.returncode, 2, got.stderr + got.stdout)
            self.assertEqual(sentinel.read_text(encoding="utf-8"), "keep")
            self.assertTrue(alias.is_symlink())
            self.assertTrue(dangling.is_symlink())
            self.assertFalse((root / "not-created").exists())
            self.assertEqual(list(actual.iterdir()), [sentinel])

    @unittest.skipUnless(NATIVE_TOOLS, "native coverage.py and pytest needed for report regeneration")
    def test_09_default_generation_is_fresh_and_preserves_historical_reports(self) -> None:
        with tempfile.TemporaryDirectory(prefix="coverwhy-qs-default-") as tmp:
            root = Path(tmp).resolve()
            sentinel = root / "sentinel.txt"
            sentinel.write_bytes(b"keep")
            historical = (REPORTS_DIR / "PROVENANCE.json").read_bytes()
            env = {**os.environ, "TMPDIR": str(root), "TEMP": str(root), "TMP": str(root)}
            result = subprocess.run([sys.executable, str(SAMPLE_DIR / "generate_reports.py")],
                                    cwd=root, env=env, capture_output=True, text=True, check=False)
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            prefix = "Generated native reports in "
            first = result.stdout.splitlines()[0]
            self.assertTrue(first.startswith(prefix), first)
            generated = Path(first[len(prefix):])
            self.assertEqual(generated.parent.parent, root)
            self.assertEqual(generated.name, "reports")
            self.assertTrue(generated.parent.name.startswith("coverwhy-quickstart-reports-"))
            self.assertEqual(json.loads((generated / "PROVENANCE.json").read_bytes())["toolchain"], _actual_toolchain())
            self.assertEqual(sentinel.read_bytes(), b"keep")
            self.assertEqual((REPORTS_DIR / "PROVENANCE.json").read_bytes(), historical)


if __name__ == "__main__":
    unittest.main()
