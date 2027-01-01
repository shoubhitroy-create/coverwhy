"""Formal unittest suite for scripts/w28_codecov_migration_report.py and W28 migration parity."""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import coverwhy_codecov_migrate  # noqa: E402
import coverwhy_policy  # noqa: E402
import w28_codecov_migration_report as w28_report  # noqa: E402

FIXTURES = REPO_ROOT / "tests" / "fixtures" / "w28-migration"
PY_FIXTURE = FIXTURES / "native-python-control"
GO_FIXTURE = FIXTURES / "native-go-control"

EXPECTED_TEN_DOCS_URLS = {
    "https://docs.codecov.com/docs/quick-start",
    "https://docs.codecov.com/docs/commit-status",
    "https://docs.codecov.com/docs/pull-request-comments",
    "https://docs.codecov.com/docs/merging-reports",
    "https://docs.codecov.com/docs/flags",
    "https://docs.codecov.com/docs/components",
    "https://docs.codecov.com/docs/carryforward-flags",
    "https://docs.codecov.com/docs/test-analytics",
    "https://docs.codecov.com/docs/organization-analytics",
    "https://docs.codecov.com/docs/supported-report-formats",
}

SYNTHETIC_BASE_SHA = "1" * 40
SYNTHETIC_HEAD_SHA = "2" * 40


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _run_cli(*args: str) -> tuple[int, str, str]:
    stdout_buf = io.StringIO()
    stderr_buf = io.StringIO()
    with redirect_stdout(stdout_buf), redirect_stderr(stderr_buf):
        code = w28_report.main(list(args))
    return code, stdout_buf.getvalue(), stderr_buf.getvalue()


def _run_policy(config_path: Path, extra_args: list[str]) -> tuple[int, dict]:
    """Run W28's real coverwhy_policy CLI in-process and return (exit_code, json_report)."""
    stdout_buf = io.StringIO()
    stderr_buf = io.StringIO()
    argv = ["--config", str(config_path), "--json"] + extra_args
    with redirect_stdout(stdout_buf), redirect_stderr(stderr_buf):
        code = coverwhy_policy.main(argv)
    payload = json.loads(stdout_buf.getvalue()) if stdout_buf.getvalue().strip() else {}
    return code, payload


def _naive_pct_gate(coverage_json_path: Path, min_pct: float) -> tuple[bool, float]:
    """Ordinary percentage-only Codecov-style check on a coverage.py JSON report."""
    data = json.loads(coverage_json_path.read_text(encoding="utf-8"))
    totals = data["totals"]
    covered = int(totals["covered_lines"])
    statements = int(totals["num_statements"])
    pct = (covered * 100.0 / statements) if statements else 0.0
    return pct >= min_pct, pct


class TestW28MigrationReportWrapper(unittest.TestCase):
    """Tests for wrapper delegation, schema, determinism, safety, redaction, and parity mapping."""

    def test_calls_real_coverwhy_codecov_migrate_directly(self) -> None:
        cfg = FIXTURES / "codecov-clean-lcov.yml"
        with mock.patch.object(
            coverwhy_codecov_migrate,
            "load_source",
            wraps=coverwhy_codecov_migrate.load_source,
        ) as spy_load, mock.patch.object(
            coverwhy_codecov_migrate,
            "migrate",
            wraps=coverwhy_codecov_migrate.migrate,
        ) as spy_migrate:
            report = w28_report.generate_report(
                cfg,
                ["default=lcov:lcov.info"],
                [],
                assert_no_partials=False,
            )
        self.assertEqual(spy_load.call_count, 1)
        self.assertEqual(spy_load.call_args[0][0], cfg)
        self.assertEqual(spy_migrate.call_count, 1)
        self.assertEqual(report["delegate"]["module"], "coverwhy_codecov_migrate")

    def test_output_config_matches_migrate_byte_for_byte(self) -> None:
        cfg = FIXTURES / "codecov-clean-lcov.yml"
        source = coverwhy_codecov_migrate.load_source(cfg)
        direct = coverwhy_codecov_migrate.migrate(
            source,
            {"default": ("lcov", ["lcov.info"])},
            expected={},
            assert_no_partials=False,
        )
        wrapped = w28_report.generate_report(cfg, ["default=lcov:lcov.info"], [])
        self.assertEqual(wrapped["migrate_exit_code"], 0)
        self.assertEqual(direct["exit_code"], 0)
        self.assertEqual(wrapped["status"], "fully_translated")
        self.assertEqual(
            json.dumps(wrapped["after_preview"], sort_keys=True),
            json.dumps(direct["config"], sort_keys=True),
        )

    def test_enterprise_fixture_classification_and_exit_1(self) -> None:
        code, out, err = _run_cli(
            str(FIXTURES / "codecov-enterprise.yml"),
            "--flag-report",
            "backend=lcov:backend.info",
            "--flag-report",
            "integration=lcov:int-*.info",
            "--expected-reports",
            "integration=2",
            "--json",
        )
        self.assertEqual(err, "")
        self.assertEqual(code, 1)
        data = json.loads(out)
        self.assertEqual(data["schema_version"], "coverwhy-codecov-migration-report-v1")
        self.assertEqual(data["status"], "translated_with_review_items")
        self.assertEqual(set(data["category_summary"].keys()), set(w28_report.CATEGORIES))
        for cat in (
            "flags",
            "components",
            "project_status",
            "patch_status",
            "ignore",
            "fixes",
            "carryforward",
            "after_n_builds",
            "comment",
            "codecov",
            "test_analytics",
            "org_analytics",
        ):
            self.assertGreater(data["category_summary"][cat]["count"], 0, f"expected items for {cat}")

    def test_all_ten_official_docs_urls_present_in_report(self) -> None:
        report = w28_report.generate_report(
            FIXTURES / "codecov-clean-lcov.yml",
            ["default=lcov:lcov.info"],
            [],
        )
        found = {row["docs_url"] for row in report["official_docs_matrix"]}
        self.assertEqual(found, EXPECTED_TEN_DOCS_URLS)
        # Also verify the docs guide carries every single contract URL.
        guide_text = (REPO_ROOT / "docs" / "w28-codecov-migration-guide.md").read_text(encoding="utf-8")
        for url in EXPECTED_TEN_DOCS_URLS:
            self.assertIn(url, guide_text)

    def test_disposition_enum_strictly_bounded(self) -> None:
        report = w28_report.generate_report(
            FIXTURES / "codecov-enterprise.yml",
            ["backend=lcov:backend.info", "integration=lcov:int-*.info"],
            ["integration=2"],
        )
        allowed = set(w28_report.DISPOSITIONS)
        for item in report["classified_items"]:
            self.assertIn(item["disposition"], allowed)
        self.assertEqual(
            sum(report["disposition_totals"].values()),
            len(report["classified_items"]),
        )

    def test_deterministic_json_output_identical_across_runs(self) -> None:
        args = (
            str(FIXTURES / "codecov-enterprise.yml"),
            "--flag-report",
            "backend=lcov:backend.info",
            "--flag-report",
            "integration=lcov:int-*.info",
            "--expected-reports",
            "integration=2",
            "--json",
        )
        code1, out1, _ = _run_cli(*args)
        code2, out2, _ = _run_cli(*args)
        self.assertEqual(code1, code2)
        self.assertEqual(out1, out2)

    def test_json_output_ascii_safe_no_nan_and_schema_version(self) -> None:
        code, out, _ = _run_cli(
            str(FIXTURES / "codecov-enterprise.yml"),
            "--flag-report",
            "backend=lcov:backend.info",
            "--flag-report",
            "integration=lcov:int-*.info",
            "--expected-reports",
            "integration=2",
            "--json",
        )
        self.assertEqual(code, 1)
        self.assertTrue(all(ord(ch) < 128 for ch in out))
        parsed = json.loads(out, parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)))
        self.assertEqual(parsed["schema_version"], "coverwhy-codecov-migration-report-v1")

    def test_zero_mutation_input_fixture_sha256_unchanged(self) -> None:
        cfg = FIXTURES / "codecov-enterprise.yml"
        before = _sha256_file(cfg)
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "bundle"
            code, _, _ = _run_cli(
                str(cfg),
                "--flag-report",
                "backend=lcov:backend.info",
                "--flag-report",
                "integration=lcov:int-*.info",
                "--expected-reports",
                "integration=2",
                "--out-dir",
                str(out_dir),
            )
            self.assertEqual(code, 1)
            self.assertTrue((out_dir / "migration-report.json").is_file())
        self.assertEqual(_sha256_file(cfg), before)

    def test_dry_run_creates_no_files_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = tmp_path / "codecov.yml"
            shutil.copyfile(FIXTURES / "codecov-clean-lcov.yml", cfg)
            before_files = sorted(p.name for p in tmp_path.iterdir())
            code, out, err = _run_cli(str(cfg), "--flag-report", "default=lcov:lcov.info")
            self.assertEqual(code, 0)
            self.assertEqual(err, "")
            self.assertIn("# W28 Codecov Migration Assessment Report", out)
            self.assertEqual(sorted(p.name for p in tmp_path.iterdir()), before_files)

    def test_out_dir_creates_exclusive_bundle_with_valid_sha256sums(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "review-bundle"
            code, _, err = _run_cli(
                str(FIXTURES / "codecov-enterprise.yml"),
                "--flag-report",
                "backend=lcov:backend.info",
                "--flag-report",
                "integration=lcov:int-*.info",
                "--expected-reports",
                "integration=2",
                "--out-dir",
                str(out_dir),
            )
            self.assertEqual(code, 1)
            self.assertEqual(err, "")
            expected_files = {
                "migration-report.json",
                "migration-report.md",
                "before-codecov.redacted.json",
                "suggested-coverwhy.json",
                "sha256sums.txt",
            }
            self.assertEqual({p.name for p in out_dir.iterdir()}, expected_files)
            sums_lines = [
                ln.strip()
                for ln in (out_dir / "sha256sums.txt").read_text(encoding="utf-8").splitlines()
                if ln.strip()
            ]
            self.assertEqual(len(sums_lines), 4)
            for line in sums_lines:
                digest, name = line.split("  ", 1)
                self.assertEqual(_sha256_file(out_dir / name), digest)

    def test_out_dir_refuses_existing_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            existing = Path(tmp) / "already-here"
            existing.mkdir()
            sentinel = existing / "keep.txt"
            sentinel.write_text("unchanged", encoding="utf-8")
            code, _, err = _run_cli(
                str(FIXTURES / "codecov-clean-lcov.yml"),
                "--flag-report",
                "default=lcov:lcov.info",
                "--out-dir",
                str(existing),
            )
            self.assertEqual(code, 2)
            self.assertIn("refusing", err)
            self.assertEqual(sentinel.read_text(encoding="utf-8"), "unchanged")

    def test_out_dir_refuses_existing_file_and_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            existing_file = Path(tmp) / "file.txt"
            existing_file.write_text("keep", encoding="utf-8")
            code_f, _, _ = _run_cli(
                str(FIXTURES / "codecov-clean-lcov.yml"),
                "--flag-report",
                "default=lcov:lcov.info",
                "--out-dir",
                str(existing_file),
            )
            self.assertEqual(code_f, 2)

            real_dir = Path(tmp) / "real"
            real_dir.mkdir()
            link = Path(tmp) / "link-dir"
            os.symlink(real_dir, link)
            code_s, _, err_s = _run_cli(
                str(FIXTURES / "codecov-clean-lcov.yml"),
                "--flag-report",
                "default=lcov:lcov.info",
                "--out-dir",
                str(link),
            )
            self.assertEqual(code_s, 2)
            self.assertIn("symlink", err_s)

    def test_input_symlink_and_directory_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            link = Path(tmp) / "linked.yml"
            os.symlink(FIXTURES / "codecov-clean-lcov.yml", link)
            code_s, _, err_s = _run_cli(str(link), "--flag-report", "default=lcov:lcov.info")
            self.assertEqual(code_s, 2)
            self.assertIn("symlink", err_s)

            code_d, _, err_d = _run_cli(str(tmp), "--flag-report", "default=lcov:lcov.info")
            self.assertEqual(code_d, 2)
            self.assertIn("non-regular", err_d)

    def test_secret_token_redacted_in_json_markdown_and_bundle(self) -> None:
        synthetic_pat = "ghp_" + ("A1b2" * 6)
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "secret.yml"
            cfg.write_text(
                "\n".join(
                    [
                        "codecov:",
                        f'  token: "{synthetic_pat}"',
                        "coverage:",
                        "  status:",
                        "    project:",
                        "      default:",
                        "        target: 80%",
                        "        name_prefix: " + f'"note-{synthetic_pat}"',
                        "    patch:",
                        "      default: off",
                        "parsers:",
                        "  lcov:",
                        "    partials_as_hits: true",
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            out_dir = Path(tmp) / "out"
            code, out_json, _ = _run_cli(
                str(cfg),
                "--flag-report",
                "default=lcov:lcov.info",
                "--out-dir",
                str(out_dir),
                "--json",
            )
            self.assertEqual(code, 1)
            self.assertNotIn(synthetic_pat, out_json)
            self.assertIn("[REDACTED]", out_json)
            for fname in ("migration-report.json", "migration-report.md", "before-codecov.redacted.json"):
                text = (out_dir / fname).read_text(encoding="utf-8")
                self.assertNotIn(synthetic_pat, text)
            parsed = json.loads(out_json)
            token_items = [i for i in parsed["classified_items"] if i["yaml_path"] == "codecov.token"]
            self.assertEqual(len(token_items), 1)
            self.assertEqual(token_items[0]["disposition"], "rejected_unsafe")

    def test_control_chars_ansi_and_workflow_commands_escaped(self) -> None:
        evil = "bad\x1b[31m##[error]pwn::set-output::x"
        cleaned_cell = w28_report._md_cell(evil)
        self.assertNotIn("\x1b", cleaned_cell)
        self.assertNotIn("##[", cleaned_cell)
        self.assertNotIn("::", cleaned_cell)
        self.assertIn("#\\u0023[", cleaned_cell)
        self.assertIn(":\\u003a", cleaned_cell)

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "inject.json"
            cfg.write_text(
                json.dumps(
                    {
                        "coverage": {
                            "status": {
                                "project": {"default": {"target": "80%"}},
                                "patch": {"default": False},
                            }
                        },
                        "comment": {"layout": "##[error]injected::value\nline2"},
                        "parsers": {"lcov": {"partials_as_hits": True}},
                    }
                ),
                encoding="utf-8",
            )
            code, md, _ = _run_cli(str(cfg), "--flag-report", "default=lcov:lcov.info", "--markdown")
            self.assertEqual(code, 1)
            self.assertNotIn("##[error]", md)
            self.assertNotIn("::value", md)

    def test_cli_invalid_flag_report_exits_2(self) -> None:
        code, _, err = _run_cli(
            str(FIXTURES / "codecov-clean-lcov.yml"),
            "--flag-report",
            "bad-spec-without-equals",
        )
        self.assertEqual(code, 2)
        self.assertIn("error", err.lower())

    def test_no_config_emitted_when_all_blocking_gates_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "refused.yml"
            cfg.write_text(
                "\n".join(
                    [
                        "coverage:",
                        "  status:",
                        "    project:",
                        "      default:",
                        "        target: auto",
                        "    patch:",
                        "      default:",
                        "        target: auto",
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            out_dir = Path(tmp) / "bundle"
            code, out_json, _ = _run_cli(
                str(cfg),
                "--flag-report",
                "default=lcov:lcov.info",
                "--out-dir",
                str(out_dir),
                "--json",
            )
            self.assertEqual(code, 1)
            parsed = json.loads(out_json)
            self.assertIsNone(parsed["after_preview"])
            self.assertEqual(parsed["status"], "nothing_runnable")
            self.assertTrue((out_dir / "no-suggested-config.txt").is_file())
            self.assertFalse((out_dir / "suggested-coverwhy.json").exists())

    def test_carryforward_classified_manual_review_semantic_diff(self) -> None:
        report = w28_report.generate_report(
            FIXTURES / "codecov-carryforward-trap.yml",
            ["unit=coverage-py:pricing.json", "integration=coverage-py:billing.json"],
            [],
            assert_no_partials=True,
        )
        cf_items = [i for i in report["classified_items"] if i["category"] == "carryforward"]
        self.assertGreaterEqual(len(cf_items), 1)
        for item in cf_items:
            self.assertEqual(item["disposition"], "manual_review_semantic_diff")
        self.assertTrue(report["carryforward_review"]["detected_in_source"])
        self.assertEqual(report["carryforward_review"]["carried_flags_in_suggested_config"], ["integration"])
        self.assertIn("STALE", report["carryforward_review"]["semantic_difference"])

    def test_after_n_builds_maps_to_expected_reports_and_ci_contract(self) -> None:
        report = w28_report.generate_report(
            FIXTURES / "codecov-enterprise.yml",
            ["backend=lcov:backend.info", "integration=lcov:int-*.info"],
            ["integration=2"],
        )
        anb_items = [i for i in report["classified_items"] if i["yaml_path"] == "codecov.notify.after_n_builds"]
        self.assertEqual(len(anb_items), 1)
        self.assertEqual(anb_items[0]["category"], "after_n_builds")
        self.assertEqual(anb_items[0]["disposition"], "manual_review_semantic_diff")
        self.assertIn("--expected-reports", anb_items[0]["action_required"])

    def test_pr_workflow_mapping_references_existing_local_only_modules(self) -> None:
        report = w28_report.generate_report(
            FIXTURES / "codecov-enterprise.yml",
            ["backend=lcov:backend.info", "integration=lcov:int-*.info"],
            ["integration=2"],
        )
        self.assertTrue((REPO_ROOT / "coverwhy_policy.py").is_file())
        self.assertTrue((REPO_ROOT / "coverwhy_pr_local_summary.py").is_file())
        self.assertTrue((REPO_ROOT / "examples" / "local-pr-review" / "README.md").is_file())
        self.assertTrue((REPO_ROOT / "coverwhy_ci.py").is_file())
        targets = " ".join(r["coverwhy_local_target"] for r in report["pr_workflow_mapping"])
        self.assertIn("coverwhy_pr_local_summary.py", targets)
        self.assertIn("examples/local-pr-review/", targets)
        self.assertIn("coverwhy_policy.py", targets)
        self.assertIn("coverwhy_ci.py", targets)

    def test_ignore_and_path_fixes_translation_and_blockers(self) -> None:
        clean = w28_report.generate_report(
            FIXTURES / "codecov-clean-lcov.yml",
            ["default=lcov:lcov.info"],
            [],
        )
        self.assertEqual(clean["after_preview"]["ignore"], ["gen/**", "**/*.pb.py"])
        self.assertEqual(clean["after_preview"]["path_fixes"], [{"from": "/build/agent/", "to": ""}])
        self.assertEqual(clean["category_summary"]["ignore"]["count"], 1)
        self.assertEqual(clean["category_summary"]["fixes"]["count"], 1)

        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "regex-ignore.yml"
            bad.write_text(
                "\n".join(
                    [
                        "coverage:",
                        "  status:",
                        "    project:",
                        "      default:",
                        "        target: 80%",
                        "    patch:",
                        "      default: off",
                        "parsers:",
                        "  lcov:",
                        "    partials_as_hits: true",
                        "ignore:",
                        '  - "^src/(foo|bar)/"',
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            res = w28_report.generate_report(bad, ["default=lcov:lcov.info"], [])
            self.assertIsNone(res["after_preview"])
            ign_items = [i for i in res["classified_items"] if i["category"] == "ignore"]
            self.assertTrue(any(i["disposition"] == "manual_review_semantic_diff" for i in ign_items))

    def test_component_flag_regexes_and_subset_flags_surfaced(self) -> None:
        ent = w28_report.generate_report(
            FIXTURES / "codecov-enterprise.yml",
            ["backend=lcov:backend.info", "integration=lcov:int-*.info"],
            ["integration=2"],
        )
        comp_items = [i for i in ent["classified_items"] if i["category"] == "components"]
        self.assertTrue(
            any("flag_regexes" in i["yaml_path"] and i["disposition"] == "manual_review_semantic_diff" for i in comp_items)
        )
        self.assertIn("pricing", ent["after_preview"]["components"])
        self.assertNotIn("legacy-regex", ent["after_preview"]["components"])

        with tempfile.TemporaryDirectory() as tmp:
            sub = Path(tmp) / "subset.yml"
            sub.write_text(
                "\n".join(
                    [
                        "coverage:",
                        "  status:",
                        "    project:",
                        "      default: off",
                        "      pair:",
                        "        flags: [a, b]",
                        "        target: 80%",
                        "    patch:",
                        "      default: off",
                        "parsers:",
                        "  lcov:",
                        "    partials_as_hits: true",
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            res = w28_report.generate_report(
                sub,
                ["a=lcov:a.info", "b=lcov:b.info", "c=lcov:c.info"],
                [],
            )
            self.assertTrue(
                any(
                    i["disposition"] == "manual_review_semantic_diff" and "subset" in i["message"].lower()
                    for i in res["classified_items"]
                )
            )

    def test_unsupported_hosted_only_options_surfaced(self) -> None:
        report = w28_report.generate_report(
            FIXTURES / "codecov-enterprise.yml",
            ["backend=lcov:backend.info", "integration=lcov:int-*.info"],
            ["integration=2"],
        )
        hosted_paths = {
            i["yaml_path"]
            for i in report["classified_items"]
            if i["disposition"] == "unsupported_hosted_only"
        }
        for expected_path in (
            "comment",
            "slack_app",
            "github_checks",
            "coverage.notify",
            "coverage.range",
            "(not_present:test_analytics)",
            "(not_present:org_analytics)",
        ):
            self.assertIn(expected_path, hosted_paths)


class TestW28NativeBeforeAfterControls(unittest.TestCase):
    """Real before/after native local project controls comparing naive % gates vs W28 CoverWhy."""

    def _copy_py_project(self, dest: Path) -> Path:
        target = dest / "pyproj"
        shutil.copytree(PY_FIXTURE, target)
        return target

    def test_control_dropped_scope_headline_illusion(self) -> None:
        # Full baseline covers pricing (10/10) + billing (5/14) = 15/24 = 62.50%.
        base_ok, base_pct = _naive_pct_gate(PY_FIXTURE / "reports" / "combined-base.json", 60.0)
        self.assertTrue(base_ok)
        self.assertAlmostEqual(base_pct, 62.5, places=1)

        # Dropping billing jumps headline to 10/10 = 100.0%! Naive % gate says PASS.
        dropped_ok, dropped_pct = _naive_pct_gate(PY_FIXTURE / "reports" / "pricing.json", 80.0)
        self.assertTrue(dropped_ok)
        self.assertEqual(dropped_pct, 100.0)

        with tempfile.TemporaryDirectory() as tmp:
            proj = self._copy_py_project(Path(tmp))
            cfg = proj / "coverwhy.json"
            cfg.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "flags": {
                            "unit": {"format": "coverage-py", "reports": ["reports/pricing.json"]},
                            "integration": {"format": "coverage-py", "reports": ["reports/billing.json"]},
                        },
                        "project": {"min": "60"},
                    }
                ),
                encoding="utf-8",
            )
            # Baseline capture succeeds with both reports present.
            snap = proj / "base.snapshot.json"
            base_exit, base_rep = _run_policy(
                cfg,
                ["--advisory", "--commit", SYNTHETIC_BASE_SHA, "--save-snapshot", str(snap)],
            )
            self.assertEqual(base_exit, 0)
            self.assertEqual(base_rep["verdict"], "pass")
            self.assertTrue(json.loads(snap.read_text(encoding="utf-8"))["complete"])

            # Now simulate dropped billing report (headline jumps to 100% if only pricing is checked).
            (proj / "reports" / "billing.json").unlink()
            head_exit, head_rep = _run_policy(
                cfg,
                ["--baseline", str(snap), "--expect-baseline-commit", SYNTHETIC_BASE_SHA],
            )
            self.assertEqual(head_exit, 1)
            self.assertEqual(head_rep["verdict"], "inconclusive")

    def test_control_missing_flag_shard_never_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj = self._copy_py_project(Path(tmp))
            # Create one shard only; declare expected_reports = 2 (replaces after_n_builds).
            shutil.copyfile(proj / "reports" / "pricing.json", proj / "reports" / "shard-1.json")
            naive_ok, naive_pct = _naive_pct_gate(proj / "reports" / "shard-1.json", 80.0)
            self.assertTrue(naive_ok)
            self.assertEqual(naive_pct, 100.0)

            cfg = proj / "coverwhy.json"
            cfg.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "flags": {
                            "unit": {
                                "format": "coverage-py",
                                "reports": ["reports/shard-*.json"],
                                "expected_reports": 2,
                            }
                        },
                        "project": {"min": "80"},
                    }
                ),
                encoding="utf-8",
            )
            exit_code, rep = _run_policy(cfg, [])
            self.assertEqual(exit_code, 1)
            self.assertEqual(rep["verdict"], "inconclusive")
            self.assertTrue(any("expected" in p["reason"].lower() for p in rep["problems"]))

    def test_control_patch_regression_caught_despite_high_project_pct(self) -> None:
        # Modify a copy of pricing.py with 2 new uncovered lines while project stays >= 80%.
        with tempfile.TemporaryDirectory() as tmp:
            proj = self._copy_py_project(Path(tmp))
            pricing = proj / "shop" / "pricing.py"
            # Older coverage.py on Python 3.9 can list the module docstring
            # as executed although it is not a measured statement. Strict
            # policy must not infer line identity from inconsistent totals.
            # This control specifically tests a genuine uncovered changed
            # statement, so use an equivalent comment before creating base.
            original = pricing.read_text(encoding="utf-8")
            docstring = '"""Minimal pricing module for W28 migration control tests."""'
            self.assertTrue(original.startswith(docstring + "\n"))
            pricing.write_text("# Minimal pricing module for W28 migration control tests." +
                               original[len(docstring):], encoding="utf-8")
            subprocess.run(["git", "init", "-q"], cwd=proj, check=True)
            subprocess.run(["git", "config", "user.email", "test@example.invalid"], cwd=proj, check=True)
            subprocess.run(["git", "config", "user.name", "Test User"], cwd=proj, check=True)
            subprocess.run(["git", "add", "shop"], cwd=proj, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=proj, check=True)

            pricing = proj / "shop" / "pricing.py"
            pricing.write_text(
                pricing.read_text(encoding="utf-8")
                + "\n\ndef untested_surcharge(amount: int) -> int:\n    return amount + 5\n",
                encoding="utf-8",
            )
            diff_text = subprocess.check_output(["git", "diff"], cwd=proj, text=True)
            diff_file = proj / "change.diff"
            diff_file.write_text(diff_text, encoding="utf-8")

            # Generate authentic updated coverage.py JSON on the modified file.
            cov_bin = shutil.which("coverage") or "/opt/pipx/bin/coverage"
            if not Path(cov_bin).exists():
                self.skipTest("coverage CLI not available")
            env = dict(os.environ, PYTHONPATH=str(proj))
            subprocess.run(
                [
                    cov_bin,
                    "run",
                    "--data-file=.cov-head",
                    "--source=shop",
                    "-m",
                    "unittest",
                    "discover",
                    "-s",
                    "tests",
                    "-p",
                    "test_pricing.py",
                ],
                cwd=proj,
                env=env,
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            head_cov = proj / "reports" / "pricing-head.json"
            subprocess.run(
                [cov_bin, "json", "--data-file=.cov-head", "-o", str(head_cov), "--include=shop/pricing.py"],
                cwd=proj,
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

            # Naive project-only percentage gate (>= 80%) PASSES (~91.67%)!
            naive_ok, naive_pct = _naive_pct_gate(head_cov, 80.0)
            self.assertTrue(naive_ok)
            self.assertGreaterEqual(naive_pct, 80.0)

            cfg = proj / "coverwhy.json"
            cfg.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "flags": {"unit": {"format": "coverage-py", "reports": ["reports/pricing-head.json"]}},
                        "project": {"min": "80"},
                        "patch": {"min": "90"},
                    }
                ),
                encoding="utf-8",
            )
            exit_code, rep = _run_policy(cfg, ["--diff", str(diff_file)])
            self.assertEqual(exit_code, 1)
            self.assertEqual(rep["verdict"], "fail")
            self.assertEqual(rep["problems"], [])
            project_checks = [c for c in rep["checks"] if c["kind"] == "project"]
            self.assertEqual(len(project_checks), 1)
            self.assertEqual(project_checks[0]["status"], "pass")
            patch_checks = [c for c in rep["checks"] if c["kind"] == "patch"]
            self.assertEqual(len(patch_checks), 1)
            self.assertEqual(patch_checks[0]["status"], "fail")
            self.assertEqual(patch_checks[0]["actual"], "50.00")

    def test_control_carryforward_semantic_trap_stale_not_fresh_green(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj = self._copy_py_project(Path(tmp))
            # Translate real carryforward fixture through W28 wrapper first.
            translated = w28_report.generate_report(
                FIXTURES / "codecov-carryforward-trap.yml",
                [
                    "unit=coverage-py:reports/pricing.json",
                    "integration=coverage-py:reports/billing.json",
                ],
                [],
                assert_no_partials=True,
            )
            self.assertIsNotNone(translated["after_preview"])
            # Policy adapted for line-only project threshold check (no diff for base snapshot).
            cfg = proj / "coverwhy.json"
            cfg.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "flags": {
                            "unit": {"format": "coverage-py", "reports": ["reports/pricing.json"]},
                            "integration": {
                                "format": "coverage-py",
                                "reports": ["reports/billing.json"],
                                "carryforward": True,
                            },
                        },
                        "project": {"min": "60"},
                    }
                ),
                encoding="utf-8",
            )
            snap = proj / "base.snapshot.json"
            base_exit, base_rep = _run_policy(
                cfg,
                ["--advisory", "--commit", SYNTHETIC_BASE_SHA, "--save-snapshot", str(snap)],
            )
            self.assertEqual(base_exit, 0)
            self.assertEqual(base_rep["verdict"], "pass")

            # Omit integration report in head: Codecov carryforward would reuse old green.
            (proj / "reports" / "billing.json").unlink()
            stale_snap = proj / "stale.snapshot.json"
            head_exit, head_rep = _run_policy(
                cfg,
                [
                    "--baseline",
                    str(snap),
                    "--expect-baseline-commit",
                    SYNTHETIC_BASE_SHA,
                    "--commit",
                    SYNTHETIC_HEAD_SHA,
                    "--save-snapshot",
                    str(stale_snap),
                ],
            )
            self.assertEqual(head_exit, 1)
            self.assertEqual(head_rep["verdict"], "inconclusive")
            integ = head_rep["flags"]["integration"]
            self.assertTrue(integ["carried"])
            self.assertEqual(integ["reports"], [])
            self.assertIsNotNone(integ["historical_reference_only"])
            self.assertFalse(json.loads(stale_snap.read_text(encoding="utf-8"))["complete"])

            # Verify the stale snapshot CANNOT be reused as a complete baseline.
            reuse_exit, reuse_rep = _run_policy(
                cfg,
                ["--baseline", str(stale_snap), "--expect-baseline-commit", SYNTHETIC_HEAD_SHA],
            )
            self.assertEqual(reuse_exit, 1)
            self.assertEqual(reuse_rep["verdict"], "inconclusive")
            self.assertTrue(
                any("stale" in p["reason"].lower() or "incomplete" in p["reason"].lower() for p in reuse_rep["problems"])
            )

    def test_control_mixed_go_python_baseline_null_and_never_summed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "mixed"
            root.mkdir()
            shutil.copytree(PY_FIXTURE / "shop", root / "shop")
            shutil.copytree(GO_FIXTURE / "calc", root / "calc")
            shutil.copyfile(GO_FIXTURE / "go.mod", root / "go.mod")
            (root / "reports").mkdir()
            shutil.copyfile(PY_FIXTURE / "reports" / "pricing.json", root / "reports" / "pricing.json")
            shutil.copyfile(GO_FIXTURE / "reports" / "go-calc.out", root / "reports" / "go-calc.out")

            cfg = root / "coverwhy.json"
            cfg.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "flags": {
                            "py-shop": {"format": "coverage-py", "reports": ["reports/pricing.json"]},
                            "go-calc": {"format": "go", "reports": ["reports/go-calc.out"]},
                        },
                        "project": {"max_drop_pp": "0"},
                    }
                ),
                encoding="utf-8",
            )

            # Confirm our wrapper flags mixed units honestly too.
            wrapped = w28_report.generate_report(
                FIXTURES / "codecov-mixed-go-py.yml",
                ["go-calc=go:reports/go-calc.out", "py-shop=coverage-py:reports/pricing.json"],
                [],
                assert_no_partials=True,
            )
            self.assertTrue(wrapped["mixed_units"]["mixed_go_and_line_formats"])

            snap = root / "base.snapshot.json"
            _run_policy(
                cfg,
                ["--advisory", "--commit", SYNTHETIC_BASE_SHA, "--save-snapshot", str(snap)],
            )
            head_exit, head_rep = _run_policy(
                cfg,
                ["--baseline", str(snap), "--expect-baseline-commit", SYNTHETIC_BASE_SHA],
            )
            self.assertEqual(head_exit, 1)
            self.assertEqual(head_rep["verdict"], "inconclusive")
            total_scope = head_rep["scopes"]["total"]
            self.assertIsNone(total_scope["unit"])
            self.assertIsNone(total_scope["percent"])
            drop_checks = [c for c in head_rep["checks"] if c["rule"] == "max_drop_pp" and c["scope"] == "total"]
            self.assertEqual(len(drop_checks), 1)
            self.assertIsNone(drop_checks[0]["baseline"])
            self.assertEqual(drop_checks[0]["status"], "inconclusive")

    def test_control_clean_python_baseline_and_head_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj = self._copy_py_project(Path(tmp))
            cfg = proj / "coverwhy.json"
            cfg.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "flags": {
                            "unit": {"format": "coverage-py", "reports": ["reports/pricing.json"]},
                            "integration": {"format": "coverage-py", "reports": ["reports/billing.json"]},
                        },
                        "project": {"min": "60", "max_drop_pp": "0"},
                    }
                ),
                encoding="utf-8",
            )
            snap = proj / "base.snapshot.json"
            _run_policy(
                cfg,
                ["--advisory", "--commit", SYNTHETIC_BASE_SHA, "--save-snapshot", str(snap)],
            )
            head_exit, head_rep = _run_policy(
                cfg,
                [
                    "--baseline",
                    str(snap),
                    "--expect-baseline-commit",
                    SYNTHETIC_BASE_SHA,
                    "--commit",
                    SYNTHETIC_HEAD_SHA,
                ],
            )
            self.assertEqual(head_exit, 0)
            self.assertEqual(head_rep["verdict"], "pass")


if __name__ == "__main__":
    unittest.main()
