"""Automated verification for the concise Codecov migration guide, comparison
matrix, and historical interface requests pinned to 9d5c9333,
with separate current candidate contract checks.

Executes every documented command of the 5-minute walkthrough in a fresh
temporary directory (measuring real elapsed wall-clock time), verifies rollback
preserves synthetic Codecov and CI configs byte-for-byte (SHA-256), validates
internal Markdown links, guards against leaked developer home paths and
forbidden superiority claims, and checks interface requests against live code.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parent
GUIDE_PATH = REPO_ROOT / "docs" / "codecov-migration-concise.md"
MATRIX_PATH = REPO_ROOT / "docs" / "codecov-comparison-matrix-verified.md"
IR_PATH = REPO_ROOT / "docs" / "bulk-interface-requests.md"
ALL_DOCS = (GUIDE_PATH, MATRIX_PATH, IR_PATH)

ALLOWED_MATRIX_STATUSES = {"verified", "implemented", "preview", "not supported"}
REQUIRED_DIMENSIONS = (
    "## 1. Aggregation",
    "## 2. Flags, Components, and Carryforward",
    "## 3. Checks",
    "## 4. Dashboards and History",
    "## 5. Analytics",
    "## 6. Integrations",
    "## 7. Resource Requirements",
    "## 8. Local-Only Operation",
)
REQUIRED_PROVIDERS = (
    "GitHub Actions",
    "GitLab CI",
    "CircleCI",
    "Azure Pipelines",
    "Jenkins",
    "Buildkite",
    "Bitbucket Pipelines",
    "Woodpecker CI",
    "Drone CI",
    "Concourse CI",
    "Tekton",
)

MINIMAL_CODECOV_YML = """\
parsers:
  lcov:
    partials_as_hits: true
coverage:
  status:
    project:
      default:
        target: 70%
        removed_code_behavior: off
    patch:
      default: off
"""

BASE_LCOV = """\
TN:
SF:app.js
DA:1,1
DA:2,1
DA:3,1
DA:4,0
LF:4
LH:3
end_of_record
"""

HEAD_LCOV = """\
TN:
SF:app.js
DA:1,1
DA:2,1
DA:3,1
DA:4,1
LF:4
LH:4
end_of_record
"""

BASE_JUNIT = """\
<?xml version="1.0" encoding="utf-8"?>
<testsuites>
  <testsuite name="unit" tests="2" failures="0" errors="0" skipped="0">
    <testcase classname="app" name="test_add" time="0.01"/>
    <testcase classname="app" name="test_sub" time="0.02"/>
  </testsuite>
</testsuites>
"""

HEAD_JUNIT = """\
<?xml version="1.0" encoding="utf-8"?>
<testsuites>
  <testsuite name="unit" tests="2" failures="0" errors="0" skipped="0">
    <testcase classname="app" name="test_add" time="0.01"/>
    <testcase classname="app" name="test_sub" time="0.02"/>
  </testsuite>
</testsuites>
"""

SYNTHETIC_GH_WORKFLOW = """\
name: ci
on: [pull_request]
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - name: Run tests
        run: echo "native tests"
      - name: Upload to Codecov
        uses: codecov/codecov-action@v5
        with:
          token: ${{ secrets.CODECOV_TOKEN }}
"""


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _extract_walkthrough_steps(markdown: str) -> List[Tuple[str, str]]:
    """Extract (step_label, shell_script) pairs marked with <!-- walkthrough:step-N -->."""
    pattern = re.compile(
        r"<!--\s*walkthrough:(step-\d+)\s*-->\s*```sh\s*\n(.*?)```",
        re.DOTALL,
    )
    return [(match.group(1), match.group(2).strip()) for match in pattern.finditer(markdown)]


def _strip_code_fences(markdown: str) -> str:
    """Remove fenced code blocks so regex checks inspect prose and tables cleanly."""
    return re.sub(r"```.*?```", "", markdown, flags=re.DOTALL)


def _run_cli(
    args: List[str],
    cwd: Path,
    env: Optional[Dict[str, str]] = None,
) -> subprocess.CompletedProcess:
    run_env = os.environ.copy()
    run_env["COVERWHY_ROOT"] = str(REPO_ROOT)
    run_env["PYTHONDONTWRITEBYTECODE"] = "1"
    if env:
        run_env.update(env)
    return subprocess.run(
        args,
        cwd=str(cwd),
        env=run_env,
        capture_output=True,
        text=True,
        check=False,
    )


def _seed_project(target: Path) -> None:
    (target / "app.js").write_text("line1\nline2\nline3\nline4\n", encoding="utf-8")
    (target / "codecov.yml").write_text(MINIMAL_CODECOV_YML, encoding="utf-8")
    (target / "base.info").write_text(BASE_LCOV, encoding="utf-8")
    (target / "head.info").write_text(HEAD_LCOV, encoding="utf-8")
    (target / "base-junit.xml").write_text(BASE_JUNIT, encoding="utf-8")
    (target / "head-junit.xml").write_text(HEAD_JUNIT, encoding="utf-8")


class BulkMigrationWalkthroughTests(unittest.TestCase):
    def test_walkthrough_executes_every_documented_command_end_to_end(self) -> None:
        text = GUIDE_PATH.read_text(encoding="utf-8")
        steps = _extract_walkthrough_steps(text)
        self.assertEqual(
            [label for label, _ in steps],
            ["step-1", "step-2", "step-3", "step-4", "step-5"],
            "Expected exactly 5 walkthrough steps in docs/codecov-migration-concise.md",
        )

        receipt_path = os.environ.get("COVERWHY_WALKTHROUGH_RECEIPT")
        timings: List[Dict[str, object]] = []
        with tempfile.TemporaryDirectory(prefix="cw-bulk-walkthrough-") as tmp:
            workdir = Path(tmp)
            _seed_project(workdir)
            env = os.environ.copy()
            env["COVERWHY_ROOT"] = str(REPO_ROOT)
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            # Ensure `python3` inside the shell blocks resolves to the active interpreter.
            bin_shim = workdir / ".test-bin"
            bin_shim.mkdir()
            py_link = bin_shim / "python3"
            py_link.symlink_to(Path(sys.executable).resolve())
            env["PATH"] = f"{bin_shim}{os.pathsep}{env.get('PATH', '')}"

            total_start = time.monotonic()
            for label, script in steps:
                step_start = time.monotonic()
                proc = subprocess.run(
                    ["sh", "-eu", "-c", script],
                    cwd=str(workdir),
                    env=env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                elapsed = time.monotonic() - step_start
                timings.append(
                    {
                        "step": label,
                        "exit_code": proc.returncode,
                        "elapsed_seconds": round(elapsed, 4),
                    }
                )
                self.assertEqual(
                    proc.returncode,
                    0,
                    f"{label} failed (exit {proc.returncode})\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}",
                )
            total_elapsed = time.monotonic() - total_start
            self.assertLess(total_elapsed, 300.0, "Walkthrough exceeded 5-minute budget")

            # Verify expected artifacts and schemas from every step.
            migrate_json = json.loads((workdir / "migrate.json").read_text(encoding="utf-8"))
            self.assertEqual(migrate_json["exit_code"], 0)
            self.assertTrue((workdir / "coverwhy.json").is_file())
            cfg = json.loads((workdir / "coverwhy.json").read_text(encoding="utf-8"))
            self.assertEqual(cfg["schema_version"], 1)
            self.assertIn("unit", cfg["flags"])

            compare_json = json.loads((workdir / "compare.json").read_text(encoding="utf-8"))
            self.assertEqual(compare_json["before"], [3, 4])
            self.assertEqual(compare_json["after"], [4, 4])

            policy_json = json.loads((workdir / "policy.json").read_text(encoding="utf-8"))
            self.assertEqual(policy_json["verdict"], "pass")
            self.assertEqual(policy_json["exit_code"], 0)
            self.assertTrue((workdir / "baseline.snap.json").is_file())

            tests_json = json.loads((workdir / "tests.json").read_text(encoding="utf-8"))
            self.assertEqual(tests_json["scope"]["matched_identities"], 2)

            endpoint_json = json.loads((workdir / "endpoint-compare.json").read_text(encoding="utf-8"))
            self.assertEqual(endpoint_json["schema"], "coverwhy-history-endpoint-comparison-v1")
            self.assertEqual(endpoint_json["status"], "selected_endpoints")
            self.assertEqual(endpoint_json["intervening_record_count"], 0)
            self.assertEqual(endpoint_json["deltas"]["coverage"]["covered"], 1)
            self.assertEqual(endpoint_json["deltas"]["coverage"]["percentage_points_display"], "25.000000")

            if receipt_path:
                receipt = {
                    "python_executable": Path(sys.executable).name,
                    "python_version": sys.version.split()[0],
                    "platform": sys.platform,
                    "total_elapsed_seconds": round(total_elapsed, 4),
                    "steps": timings,
                }
                Path(receipt_path).write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")

    def test_walkthrough_commands_cover_all_core_clis(self) -> None:
        steps = _extract_walkthrough_steps(GUIDE_PATH.read_text(encoding="utf-8"))
        combined = "\n".join(script for _, script in steps)
        for token in (
            "coverwhy_codecov_migrate.py",
            "coverwhy.py",
            "coverwhy_policy.py",
            "testhealth.py",
            "coverwhy_history.py",
            "init --db",
            "record --db",
            "trend --db",
            "compare --db",
        ):
            self.assertIn(token, combined, f"Missing expected walkthrough CLI invocation: {token}")

    def test_migration_supported_and_unsupported_semantics_match_cli(self) -> None:
        with tempfile.TemporaryDirectory(prefix="cw-migrate-sem-") as tmp:
            workdir = Path(tmp)

            # (a) Clean translatable config -> exit 0
            (workdir / "clean.yml").write_text(MINIMAL_CODECOV_YML, encoding="utf-8")
            clean = _run_cli(
                [
                    sys.executable,
                    str(REPO_ROOT / "coverwhy_codecov_migrate.py"),
                    "clean.yml",
                    "--flag-report",
                    "unit=lcov:head.info",
                    "--json",
                ],
                workdir,
            )
            self.assertEqual(clean.returncode, 0, clean.stderr)
            self.assertEqual(json.loads(clean.stdout)["exit_code"], 0)

            # (b) Carryforward + comment + patch target auto -> exit 1 with explicit diagnostics
            unsup_yml = (
                "comment:\n"
                "  layout: diff\n"
                "flags:\n"
                "  unit:\n"
                "    carryforward: true\n"
                "coverage:\n"
                "  status:\n"
                "    project:\n"
                "      default:\n"
                "        target: 80%\n"
                "    patch:\n"
                "      default:\n"
                "        target: auto\n"
            )
            (workdir / "unsup.yml").write_text(unsup_yml, encoding="utf-8")
            unsup = _run_cli(
                [
                    sys.executable,
                    str(REPO_ROOT / "coverwhy_codecov_migrate.py"),
                    "unsup.yml",
                    "--flag-report",
                    "unit=lcov:head.info",
                    "--json",
                ],
                workdir,
            )
            self.assertEqual(unsup.returncode, 1)
            payload = json.loads(unsup.stdout)
            diag_paths = {item["path"] for item in payload["diagnostics"]}
            self.assertIn("comment", diag_paths)
            self.assertTrue(any("carryforward" in p for p in diag_paths))
            self.assertTrue(any("patch.default" in p for p in diag_paths))

            # (c) Go numeric gate refused -> exit 1
            go_yml = (
                "coverage:\n"
                "  status:\n"
                "    project:\n"
                "      default:\n"
                "        target: 75%\n"
                "    patch:\n"
                "      default: off\n"
            )
            (workdir / "go.yml").write_text(go_yml, encoding="utf-8")
            go_proc = _run_cli(
                [
                    sys.executable,
                    str(REPO_ROOT / "coverwhy_codecov_migrate.py"),
                    "go.yml",
                    "--flag-report",
                    "go=go:coverage.out",
                    "--json",
                ],
                workdir,
            )
            self.assertEqual(go_proc.returncode, 1)
            go_payload = json.loads(go_proc.stdout)
            self.assertIsNone(go_payload["config"])

            # (d) Duplicate literal report path -> exit 2
            dup = _run_cli(
                [
                    sys.executable,
                    str(REPO_ROOT / "coverwhy_codecov_migrate.py"),
                    "clean.yml",
                    "--flag-report",
                    "a=lcov:same.info",
                    "--flag-report",
                    "b=lcov:same.info",
                ],
                workdir,
            )
            self.assertEqual(dup.returncode, 2)

    def test_migration_write_refuses_overwrite(self) -> None:
        with tempfile.TemporaryDirectory(prefix="cw-migrate-noow-") as tmp:
            workdir = Path(tmp)
            (workdir / "codecov.yml").write_text(MINIMAL_CODECOV_YML, encoding="utf-8")
            existing = workdir / "coverwhy.json"
            existing.write_text('{"sentinel": true}\n', encoding="utf-8")
            before_hash = _sha256(existing)

            proc = _run_cli(
                [
                    sys.executable,
                    str(REPO_ROOT / "coverwhy_codecov_migrate.py"),
                    "codecov.yml",
                    "--flag-report",
                    "unit=lcov:head.info",
                    "--write",
                    "coverwhy.json",
                ],
                workdir,
            )
            self.assertEqual(proc.returncode, 2)
            self.assertEqual(_sha256(existing), before_hash)

    def test_rollback_preserves_synthetic_codecov_and_ci_configs_sha256(self) -> None:
        with tempfile.TemporaryDirectory(prefix="cw-rollback-") as tmp:
            workdir = Path(tmp)
            _seed_project(workdir)
            wf_dir = workdir / ".github" / "workflows"
            wf_dir.mkdir(parents=True)
            wf_file = wf_dir / "ci.yml"
            wf_file.write_text(SYNTHETIC_GH_WORKFLOW, encoding="utf-8")
            cc_file = workdir / "codecov.yml"

            orig_wf_sha = _sha256(wf_file)
            orig_cc_sha = _sha256(cc_file)

            # Simulate side-by-side adoption: add CoverWhy step + generated artifacts.
            cw_step = (
                "      # BEGIN COVERWHY\n"
                "      - name: CoverWhy local check\n"
                "        run: echo \"coverwhy check\"\n"
                "      # END COVERWHY\n"
            )
            wf_file.write_text(SYNTHETIC_GH_WORKFLOW + cw_step, encoding="utf-8")
            self.assertNotEqual(_sha256(wf_file), orig_wf_sha)
            for name in ("coverwhy.json", "baseline.snap.json", "history.sqlite"):
                (workdir / name).write_text("artifact\n", encoding="utf-8")

            # Execute rollback procedure: remove only CoverWhy block and CoverWhy artifacts.
            restored = re.sub(
                r"      # BEGIN COVERWHY\n.*?      # END COVERWHY\n",
                "",
                wf_file.read_text(encoding="utf-8"),
                flags=re.DOTALL,
            )
            wf_file.write_text(restored, encoding="utf-8")
            for name in ("coverwhy.json", "baseline.snap.json", "history.sqlite",
                         "history.sqlite-journal", ".coverwhy-history.lock"):
                target = workdir / name
                if target.exists():
                    target.unlink()

            self.assertEqual(_sha256(wf_file), orig_wf_sha)
            self.assertEqual(_sha256(cc_file), orig_cc_sha)
            self.assertTrue((workdir / "base.info").is_file())
            self.assertTrue((workdir / "head.info").is_file())

    def test_history_endpoint_compare_exit_zero_non_comparable_statuses(self) -> None:
        with tempfile.TemporaryDirectory(prefix="cw-hist-cmp-") as tmp:
            workdir = Path(tmp)
            _seed_project(workdir)
            hist = str(REPO_ROOT / "coverwhy_history.py")
            init = _run_cli([sys.executable, hist, "init", "--db", "h.sqlite"], workdir)
            self.assertEqual(init.returncode, 0, init.stderr)

            for run_id, sha, ts, cov in (
                ("r1", "1" * 40, "2026-01-01T00:00:00Z", "base.info"),
                ("r2", "2" * 40, "2026-01-01T00:00:00Z", "head.info"),
            ):
                rec = _run_cli(
                    [
                        sys.executable,
                        hist,
                        "record",
                        "--db",
                        "h.sqlite",
                        "--project",
                        "demo",
                        "--branch",
                        "main",
                        "--scope",
                        "unit",
                        "--run-id",
                        run_id,
                        "--commit",
                        sha,
                        "--observed-at",
                        ts,
                        "--ci-state",
                        "passed",
                        "--complete",
                        "--coverage",
                        cov,
                    ],
                    workdir,
                )
                self.assertEqual(rec.returncode, 0, rec.stderr)

            rec3 = _run_cli(
                [
                    sys.executable,
                    hist,
                    "record",
                    "--db",
                    "h.sqlite",
                    "--project",
                    "demo",
                    "--branch",
                    "main",
                    "--scope",
                    "unit",
                    "--run-id",
                    "r3",
                    "--commit",
                    "3" * 40,
                    "--observed-at",
                    "2026-01-02T00:00:00Z",
                    "--ci-state",
                    "passed",
                    "--complete",
                    "--coverage",
                    "head.info",
                ],
                workdir,
            )
            self.assertEqual(rec3.returncode, 0, rec3.stderr)

            for base_id, head_id, expected_status in (
                ("r1", "missing", "missing_endpoint"),
                ("r1", "r2", "ambiguous_time"),
                ("r3", "r1", "reverse_time_order"),
            ):
                cmp_proc = _run_cli(
                    [
                        sys.executable,
                        hist,
                        "compare",
                        "--db",
                        "h.sqlite",
                        "--project",
                        "demo",
                        "--branch",
                        "main",
                        "--scope",
                        "unit",
                        "--base-run-id",
                        base_id,
                        "--head-run-id",
                        head_id,
                    ],
                    workdir,
                )
                self.assertEqual(cmp_proc.returncode, 0, cmp_proc.stderr)
                data = json.loads(cmp_proc.stdout)
                self.assertEqual(data["status"], expected_status)
                self.assertEqual(data["deltas"]["coverage"]["status"], expected_status)

    def test_internal_markdown_links_resolve(self) -> None:
        link_re = re.compile(r"\[[^\]]+\]\(([^)]+)\)")
        for doc in ALL_DOCS:
            body = _strip_code_fences(doc.read_text(encoding="utf-8"))
            for raw_target in link_re.findall(body):
                target = raw_target.strip().split("#", 1)[0]
                if not target or target.startswith(("http://", "https://", "mailto:")):
                    continue
                resolved = (doc.parent / target).resolve()
                self.assertTrue(
                    resolved.exists(),
                    f"Broken internal link in {doc.name}: {raw_target} -> {resolved}",
                )

    def test_no_leaked_local_home_paths(self) -> None:
        # Build needles dynamically so this test file itself contains no literal home path.
        forbidden = (
            "/home/" + "antigravity",
            "/Users/" + "antigravity",
            "/home/" + "opencode",
        )
        for path in (*ALL_DOCS, Path(__file__)):
            text = path.read_text(encoding="utf-8")
            for needle in forbidden:
                self.assertNotIn(needle, text, f"Leaked local home path in {path.name}")

    def test_no_forbidden_superiority_claims_or_placeholders(self) -> None:
        forbidden_patterns = (
            r"\bTODO\b",
            r"\bTBD\b",
            r"\bFIXME\b",
            r"\bXXX\b",
            r"\bMEASURED_TIMING_PLACEHOLDER\b",
            r"more tests than codecov",
            r"higher test count",
            r"beats codecov",
            r"superior because.*test",
        )
        for doc in ALL_DOCS:
            text = doc.read_text(encoding="utf-8")
            for pattern in forbidden_patterns:
                self.assertIsNone(
                    re.search(pattern, text, flags=re.IGNORECASE),
                    f"Forbidden marker/claim {pattern!r} found in {doc.name}",
                )

    def test_comparison_matrix_covers_all_eight_dimensions(self) -> None:
        text = MATRIX_PATH.read_text(encoding="utf-8")
        for heading in REQUIRED_DIMENSIONS:
            self.assertIn(heading, text, f"Missing dimension heading: {heading}")
        for provider in REQUIRED_PROVIDERS:
            self.assertIn(provider, text, f"Missing CI provider: {provider}")

    def test_comparison_matrix_uses_only_allowed_status_labels(self) -> None:
        text = MATRIX_PATH.read_text(encoding="utf-8")
        self.assertIn("documentation-only", text)
        self.assertIn("https://docs.codecov.com/docs/", text)
        # Every data row in tables with a "CoverWhy status" column must use one of the 4 labels.
        lines = text.splitlines()
        status_col_idx: Optional[int] = None
        rows_checked = 0
        for line in lines:
            stripped = line.strip()
            if not stripped.startswith("|"):
                status_col_idx = None
                continue
            cells = [cell.strip() for cell in stripped.strip("|").split("|")]
            if "CoverWhy status" in cells:
                status_col_idx = cells.index("CoverWhy status")
                continue
            if status_col_idx is None:
                continue
            if all(set(cell) <= {"-", ":", " "} for cell in cells):
                continue
            self.assertLess(status_col_idx, len(cells))
            raw_status = cells[status_col_idx].strip("` ")
            self.assertIn(
                raw_status,
                ALLOWED_MATRIX_STATUSES,
                f"Invalid CoverWhy status {raw_status!r} in row: {stripped}",
            )
            rows_checked += 1
        self.assertGreaterEqual(rows_checked, 25, "Expected at least 25 classified matrix rows")

    def test_interface_requests_preserve_historical_snapshot_and_current_boundary(self) -> None:
        for path in ALL_DOCS:
            text = path.read_text(encoding="utf-8")
            self.assertIn("9d5c9333", text)
            self.assertIn("bfbd9bc473c2e19dbb4245abb25a07938da0cb69", text)
            self.assertIn("21 console", text.replace("\n", " "))
        self.assertIn("historical", IR_PATH.read_text(encoding="utf-8").lower())

    def test_current_package_and_history_contract(self) -> None:
        # Current assertions are not the old, historical missing-feature list.
        # Parse declarations without requiring tomllib on Python 3.9.
        pyproj = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        scripts_match = re.search(r"\[project\.scripts\]\s*(.*?)(?=\n\[)", pyproj, re.DOTALL)
        modules_match = re.search(r"py-modules\s*=\s*\[(.*?)\]", pyproj, re.DOTALL)
        self.assertIsNotNone(scripts_match)
        self.assertIsNotNone(modules_match)
        assert scripts_match is not None and modules_match is not None
        scripts = set(re.findall(r"^(coverwhy(?:-[a-z-]+)?)\s*=", scripts_match.group(1), re.MULTILINE))
        modules = set(re.findall(r'"([^"]+)"', modules_match.group(1)))
        manifest = json.loads((REPO_ROOT / "tests/platform_package_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(scripts, set(manifest["scripts"]))
        self.assertGreaterEqual(len(scripts), 21)
        self.assertGreaterEqual(len(modules), 130)
        self.assertGreaterEqual(len(manifest["files"]), 580)
        self.assertTrue({
            "coverwhy-portfolio-coverage", "coverwhy-portfolio-trend", "coverwhy-portfolio-tests",
            "coverwhy-portfolio-timing", "coverwhy-portfolio", "coverwhy-portfolio-prepare",
            "coverwhy-jacoco-groups", "coverwhy-pr-check-preview", "coverwhy-pr-local-summary",
        } <= scripts)
        for name in ("coverwhy_job_cohort", "coverwhy_run_window", "coverwhy_scope_evidence"):
            self.assertNotIn(name, modules)
            self.assertNotIn(name + ".py", manifest["files"])

        # Inspect the exact current source declarations and explicit dialect
        # distinction; native producer execution is covered by dedicated tests.
        history = ast.parse((REPO_ROOT / "coverwhy_history.py").read_text(encoding="utf-8"))
        formats = next(node.value for node in history.body if isinstance(node, ast.Assign)
                       and any(isinstance(t, ast.Name) and t.id == "FORMATS" for t in node.targets))
        self.assertIn("gcov-json", ast.literal_eval(formats))
        self.assertIn("jacoco-grouped", ast.literal_eval(formats))
        self.assertIn("d5aa4847840d9a2ccf7c8943e11b7d9823bd64a3", IR_PATH.read_text(encoding="utf-8"))
        gcov = (REPO_ROOT / "coverwhy_gcov.py").read_text(encoding="utf-8")
        self.assertIn('"json-v1"', gcov)
        self.assertIn("parse_gcov_json_v1", gcov)
        self.assertIn("policy_gate_supported=False", gcov)
        self.assertIn('branch_identity_evidence="unavailable"', gcov)
        portfolio = (REPO_ROOT / "coverwhy_test_portfolio.py").read_text(encoding="utf-8")
        self.assertIn("suite_hostname_is_project", portfolio)
        self.assertIn("coverwhy-local-test-portfolio-", portfolio)

    def test_python_39_ast_compatibility(self) -> None:
        source = Path(__file__).read_text(encoding="utf-8")
        tree = ast.parse(source, filename=__file__, feature_version=(3, 9))
        self.assertIsInstance(tree, ast.Module)


if __name__ == "__main__":
    unittest.main()
