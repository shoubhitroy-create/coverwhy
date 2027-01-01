"""Comprehensive tests for scripts/migrate_ci_config.py (W16 Agent 2)."""
from __future__ import annotations

import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent
SCRIPT = REPO_ROOT / "scripts" / "migrate_ci_config.py"
FIXTURES = REPO_ROOT / "tests" / "fixtures" / "w16-config-migrate"
CODECOV_FIXTURES = REPO_ROOT / "tests" / "fixtures" / "codecov-migration"

if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))

import coverwhy_codecov_migrate  # noqa: E402
import coverwhy_policy  # noqa: E402
import migrate_ci_config as adapter  # noqa: E402


def sha256_tree(directory: Path) -> dict:
    """Return {rel_posix: sha256_hex} for every regular file in directory."""
    digests = {}
    for p in sorted(directory.rglob("*")):
        if p.is_file() and not p.is_symlink():
            digests[p.relative_to(directory).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return digests


def run_cli(*args: str, cwd: Path = REPO_ROOT) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=False,
    )


class TestCodecovDelegation(unittest.TestCase):
    def test_delegates_strict_golden_fixture_exact_match(self):
        strict_yml = CODECOV_FIXTURES / "strict.yml"
        expected_cfg = json.loads((CODECOV_FIXTURES / "strict.coverwhy.json").read_text(encoding="utf-8"))
        direct = coverwhy_codecov_migrate.migrate(
            coverwhy_codecov_migrate.load_source(strict_yml),
            {"unit": ("lcov", ["lcov.info"])},
        )
        proc = run_cli(str(strict_yml), "--adapter", "codecov", "--flag-report", "unit=lcov:lcov.info", "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        payload = json.loads(proc.stdout)
        res = payload["results"][0]
        self.assertEqual(res["adapter"], "codecov")
        self.assertEqual(res["delegated_to"], "coverwhy_codecov_migrate")
        self.assertEqual(res["status"], "migrated")
        self.assertEqual(res["proposed_config"], expected_cfg)
        self.assertEqual(res["proposed_config"], direct["config"])
        self.assertEqual(res["extracted"]["delegation_exit_code"], direct["exit_code"])

    def test_codecov_secret_token_never_leaked(self):
        src = FIXTURES / "codecov" / "codecov.yml"
        proc = run_cli(str(src), "--flag-report", "unit=lcov:lcov.info", "--json")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertNotIn("secret-should-never-appear", proc.stdout)
        self.assertNotIn("secret-should-never-appear", proc.stderr)
        payload = json.loads(proc.stdout)
        res = payload["results"][0]
        self.assertEqual(res["delegated_to"], "coverwhy_codecov_migrate")
        cats = {u["category"] for u in res["unsupported_features"]}
        self.assertIn("hosted_only", cats)

    def test_codecov_delegation_actually_invokes_module(self):
        strict_yml = CODECOV_FIXTURES / "strict.yml"
        with mock.patch.object(
            coverwhy_codecov_migrate,
            "migrate",
            wraps=coverwhy_codecov_migrate.migrate,
        ) as spy:
            report = adapter.run_migration(
                config_path=strict_yml,
                adapter_override="codecov",
                flag_reports=["unit=lcov:lcov.info"],
            )
            self.assertEqual(spy.call_count, 1)
            self.assertEqual(report["results"][0]["delegated_to"], "coverwhy_codecov_migrate")

    def test_codecov_without_flag_report_reports_unsupported(self):
        src = FIXTURES / "codecov" / "codecov.yml"
        proc = run_cli(str(src), "--json")
        self.assertEqual(proc.returncode, 1)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["results"][0]["status"], "unsupported")
        self.assertIsNone(payload["results"][0]["proposed_config"])

    def test_codecov_anchored_yaml_rejected_honestly_via_delegation(self):
        src = FIXTURES / "codecov" / "anchored.yml"
        proc = run_cli(str(src), "--adapter", "codecov", "--flag-report", "unit=lcov:lcov.info", "--json")
        self.assertEqual(proc.returncode, 2)
        payload = json.loads(proc.stdout)
        res = payload["results"][0]
        self.assertEqual(res["delegated_to"], "coverwhy_codecov_migrate")
        self.assertEqual(res["status"], "error")
        self.assertTrue(any("anchor" in u["message"].lower() for u in res["unsupported_features"]))


class TestGitLabCI(unittest.TestCase):
    def test_gitlab_extracts_regex_cobertura_junit_rules_allow_failure_and_anchors(self):
        src = FIXTURES / "gitlab-ci" / ".gitlab-ci.yml"
        proc = run_cli(str(src), "--json")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertNotIn("gl-secret-token-value", proc.stdout)
        payload = json.loads(proc.stdout)
        res = payload["results"][0]
        self.assertEqual(res["adapter"], "gitlab-ci")
        jobs = {j["name"]: j for j in res["extracted"]["jobs"]}
        self.assertIn("unit_tests", jobs)
        self.assertIn("regex_job", jobs)
        self.assertEqual(jobs["unit_tests"]["check_class"], "artifact_plus_regex")
        self.assertEqual(jobs["regex_job"]["check_class"], "percentage_only_regex")
        self.assertTrue(jobs["unit_tests"]["allow_failure"])
        self.assertEqual(jobs["unit_tests"]["coverage_reports"][0]["format"], "cobertura")
        self.assertEqual(jobs["unit_tests"]["coverage_reports"][0]["path"], "coverage/cobertura.xml")
        self.assertEqual(jobs["unit_tests"]["junit_reports"], ["reports/junit.xml"])
        self.assertIn("rules", jobs["unit_tests"]["filters"])
        self.assertIn("only", jobs["regex_job"]["filters"])
        # Anchor warning emitted
        self.assertTrue(any("anchor" in w["message"].lower() for w in res["warnings"]))
        # Secret variable redacted
        self.assertTrue(any("CODECOV_TOKEN" in w["path"] for w in res["warnings"]))
        # Proposed config validates cleanly with coverwhy_policy
        coverwhy_policy.parse_config(res["proposed_config"])

    def test_gitlab_regex_only_emits_no_invented_threshold(self):
        src = FIXTURES / "gitlab-ci-regex-only" / ".gitlab-ci.yml"
        proc = run_cli(str(src), "--json")
        self.assertEqual(proc.returncode, 1)
        res = json.loads(proc.stdout)["results"][0]
        self.assertEqual(res["status"], "unsupported")
        self.assertIsNone(res["proposed_config"])
        self.assertTrue(res["extracted"]["has_regex_only"])
        self.assertTrue(any(u["category"] == "metric_semantics" for u in res["unsupported_features"]))

    def test_gitlab_quoting_and_nonstandard_3space_indentation(self):
        src = FIXTURES / "gitlab-ci-quoted-indent" / ".gitlab-ci.yml"
        proc = run_cli(str(src), "--json")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        res = json.loads(proc.stdout)["results"][0]
        jobs = {j["name"]: j for j in res["extracted"]["jobs"]}
        self.assertIn("quoted#job", jobs)
        self.assertEqual(jobs["quoted#job"]["coverage_reports"][0]["path"], "out/cobertura.xml")

    def test_gitlab_yaml_rejects_recursive_undefined_tags_and_billion_laughs(self):
        cases = {
            "recursive.yml": "recursive",
            "undefined-alias.yml": "undefined",
            "tag.yml": "tag",
            "billion-laughs.yml": "limit",
        }
        for fname, expected in cases.items():
            with self.subTest(fixture=fname):
                p = FIXTURES / "yaml-aliases" / fname
                with self.assertRaisesRegex(adapter.ConfigParseError, expected):
                    adapter.parse_gitlab_yaml(p.read_text(encoding="utf-8"))

    def test_gitlab_yaml_env_vars_and_abs_paths_never_resolved_from_host_env(self):
        src = FIXTURES / "relative-paths" / ".gitlab-ci.yml"
        with mock.patch.dict(os.environ, {"CI_PROJECT_DIR": "/secret-host-path"}):
            proc = run_cli(str(src), "--json")
        self.assertNotIn("/secret-host-path", proc.stdout)
        res = json.loads(proc.stdout)["results"][0]
        cats = {w["category"] for w in res["warnings"]}
        self.assertIn("env_var", cats)
        self.assertIn("path_pattern", cats)
        self.assertIsNone(res["proposed_config"])

    def test_gitlab_block_scalar_detects_coverwhy_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / ".gitlab-ci.yml"
            p.write_text(
                "stages: [test]\n"
                "cov:\n"
                "  stage: test\n"
                "  script: |\n"
                "    echo starting\n"
                "    coverwhy-check --config coverwhy.json --json\n",
                encoding="utf-8",
            )
            report = adapter.run_migration(config_path=p)
            res = report["results"][0]
            self.assertEqual(res["status"], "already_migrated")
            self.assertTrue(res["extracted"]["detected_coverwhy_commands"])


class TestJestAndVitest(unittest.TestCase):
    def test_jest_json_global_and_per_path_thresholds(self):
        src = FIXTURES / "jest" / "jest.config.json"
        proc = run_cli(str(src), "--json")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        res = json.loads(proc.stdout)["results"][0]
        self.assertEqual(res["adapter"], "jest")
        self.assertEqual(res["status"], "partial")
        cfg = res["proposed_config"]
        coverwhy_policy.parse_config(cfg)
        self.assertEqual(cfg["project"], {"min": "80"})
        self.assertEqual(cfg["branches"], {"project": {"min": "70"}})
        self.assertEqual(cfg["flags"]["unit"]["format"], "lcov")
        # Per-path trailing slash preserved as dir/**
        comps = cfg["components"]
        auth_comps = [c for c in comps.values() if c["paths"] == ["src/auth/**"]]
        self.assertEqual(len(auth_comps), 1)
        self.assertEqual(auth_comps[0]["project"], {"min": "95"})
        self.assertEqual(auth_comps[0]["branches"], {"project": {"min": "90"}})
        # Statements & functions explicitly classified (NOT translated)
        u_paths = {u["path"]: u["level"] for u in res["unsupported_features"]}
        self.assertEqual(u_paths.get("coverageThreshold.global.statements"), "unsupported")
        self.assertEqual(u_paths.get("coverageThreshold.global.functions"), "partial")
        self.assertTrue(any("--min-coverage 80" in cmd for cmd in res["proposed_cli"]))

    def test_jest_package_json_negative_threshold_rejected(self):
        src = FIXTURES / "jest" / "package.json"
        proc = run_cli(str(src), "--json")
        self.assertEqual(proc.returncode, 1)
        res = json.loads(proc.stdout)["results"][0]
        self.assertEqual(res["adapter"], "jest")
        cfg = res["proposed_config"]
        self.assertNotIn("project", cfg)
        self.assertEqual(cfg["branches"], {"project": {"min": "85"}})
        self.assertTrue(
            any("negative threshold" in u["message"].lower() for u in res["unsupported_features"])
        )

    def test_jest_js_conservative_static_parse_handles_dynamic_and_spread(self):
        src = FIXTURES / "jest" / "jest.config.js"
        proc = run_cli(str(src), "--json")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        res = json.loads(proc.stdout)["results"][0]
        self.assertEqual(res["proposed_config"]["project"], {"min": "78"})
        self.assertNotIn("branches", res["proposed_config"])
        cats = {u["category"] for u in res["unsupported_features"]}
        self.assertIn("dynamic_js", cats)
        self.assertIn("metric_semantics", cats)

    def test_jest_ts_static_binding_and_template_literal_rejected(self):
        src = FIXTURES / "jest" / "jest.config.ts"
        proc = run_cli(str(src), "--json")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        res = json.loads(proc.stdout)["results"][0]
        self.assertEqual(res["proposed_config"]["project"], {"min": "88"})
        self.assertTrue(any("template literal" in u["message"].lower() for u in res["unsupported_features"]))

    def test_jest_js_never_executes_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / "pwned"
            js = Path(tmp) / "jest.config.js"
            js.write_text(
                f"require('fs').writeFileSync({str(marker)!r}, 'boom');\n"
                "module.exports = { coverageThreshold: { global: { lines: 80 } } };\n",
                encoding="utf-8",
            )
            adapter.run_migration(config_path=js)
            self.assertFalse(marker.exists())

    def test_vitest_v1_config_extracts_lines_branches_per_glob_and_flags_v8(self):
        src = FIXTURES / "vitest" / "vitest.config.ts"
        proc = run_cli(str(src), "--json")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        res = json.loads(proc.stdout)["results"][0]
        self.assertEqual(res["adapter"], "vitest")
        cfg = res["proposed_config"]
        coverwhy_policy.parse_config(cfg)
        self.assertEqual(cfg["project"], {"min": "85"})
        self.assertEqual(cfg["branches"], {"project": {"min": "75"}})
        self.assertEqual(cfg["flags"]["unit"]["reports"], ["cov-out/lcov.info"])
        self.assertTrue(any("v8" in w["message"].lower() for w in res["warnings"]))
        u_paths = {u["path"] for u in res["unsupported_features"]}
        self.assertIn("test.coverage.thresholds.statements", u_paths)
        self.assertIn("test.coverage.thresholds.functions", u_paths)
        self.assertIn("test.coverage.thresholds.autoUpdate", u_paths)
        self.assertIn("test.coverage.thresholds.perFile", u_paths)

    def test_vitest_legacy_flat_thresholds_and_cobertura(self):
        src = FIXTURES / "vitest" / "vitest-legacy.config.js"
        proc = run_cli(str(src), "--adapter", "vitest", "--json")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        res = json.loads(proc.stdout)["results"][0]
        cfg = res["proposed_config"]
        self.assertEqual(cfg["project"], {"min": "70"})
        self.assertEqual(cfg["branches"], {"project": {"min": "60"}})
        self.assertEqual(cfg["flags"]["unit"]["format"], "cobertura")

    def test_vitest_dynamic_merge_config_rejected(self):
        src = FIXTURES / "vitest" / "vitest-dynamic.config.ts"
        proc = run_cli(str(src), "--adapter", "vitest", "--json")
        self.assertEqual(proc.returncode, 1)
        res = json.loads(proc.stdout)["results"][0]
        self.assertEqual(res["status"], "unsupported")
        self.assertIsNone(res["proposed_config"])
        self.assertTrue(any("mergeConfig" in u["message"] for u in res["unsupported_features"]))


class TestCoveragePy(unittest.TestCase):
    def test_pyproject_toml_extracts_fail_under_branch_omit_source_exclude_lines(self):
        src = FIXTURES / "coverage-py" / "pyproject.toml"
        proc = run_cli(str(src), "--json")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        res = json.loads(proc.stdout)["results"][0]
        self.assertEqual(res["adapter"], "coverage-py")
        self.assertEqual(res["proposed_config"]["project"], {"min": "82.5"})
        self.assertEqual(res["proposed_config"]["flags"]["python"]["format"], "coverage-py")
        self.assertTrue(res["extracted"]["branch"])
        self.assertEqual(res["extracted"]["exclude_lines_count"], 2)
        self.assertTrue(any("ALT_SRC" in w["message"] for w in res["warnings"]))
        coverwhy_policy.parse_config(res["proposed_config"])

    def test_toml_fallback_parser_python39_compat(self):
        src = (FIXTURES / "coverage-py" / "pyproject.toml").read_text(encoding="utf-8")
        parsed = adapter._parse_toml_fallback(src)
        self.assertEqual(parsed["tool"]["coverage"]["report"]["fail_under"], 82.5)
        self.assertTrue(parsed["tool"]["coverage"]["run"]["branch"])
        self.assertEqual(parsed["tool"]["coverage"]["run"]["omit"], ["*/tests/*", "*/migrations/*"])
        with self.assertRaises(adapter.ConfigParseError):
            adapter._parse_toml_fallback("[a]\nx = 1\nx = 2\n")
        with self.assertRaises(adapter.ConfigParseError):
            adapter._parse_toml_fallback("[a]\nx = 1\n[a]\ny = 2\n")

    def test_coveragerc_parsing(self):
        src = FIXTURES / "coverage-py" / ".coveragerc"
        proc = run_cli(str(src), "--json")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        res = json.loads(proc.stdout)["results"][0]
        self.assertEqual(res["proposed_config"]["project"], {"min": "75"})
        self.assertFalse(res["extracted"]["branch"])

    def test_setup_cfg_parsing(self):
        src = FIXTURES / "coverage-py" / "setup.cfg"
        proc = run_cli(str(src), "--json")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        res = json.loads(proc.stdout)["results"][0]
        self.assertEqual(res["proposed_config"]["project"], {"min": "90"})
        self.assertTrue(res["extracted"]["branch"])


class TestMonorepoSafetyAndWriteDir(unittest.TestCase):
    def test_monorepo_discovery_is_deterministic_and_covers_all_projects(self):
        root = FIXTURES / "monorepo"
        first = run_cli("--root", str(root), "--json")
        second = run_cli("--root", str(root), "--json")
        self.assertEqual(first.stdout, second.stdout)
        payload = json.loads(first.stdout)
        self.assertEqual(payload["mode"], "monorepo")
        self.assertEqual(payload["changed_files"], [])
        self.assertEqual(
            sorted(payload["projects"].keys()),
            [".", "packages/shared", "services/api", "services/web", "services/worker"],
        )
        adapters = {r["source_path"]: r["adapter"] for r in payload["results"]}
        self.assertEqual(adapters[".gitlab-ci.yml"], "gitlab-ci")
        self.assertEqual(adapters["packages/shared/codecov.yml"], "codecov")
        self.assertEqual(adapters["services/api/pyproject.toml"], "coverage-py")
        self.assertEqual(adapters["services/web/jest.config.json"], "jest")
        self.assertEqual(adapters["services/worker/vitest.config.ts"], "vitest")

    def test_already_migrated_detection(self):
        root = FIXTURES / "already-migrated"
        proc = run_cli("--root", str(root), "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["already_migrated"]["already_migrated"])
        self.assertTrue(payload["already_migrated"]["coverwhy_json_valid"])
        self.assertIn("coverwhy.json", payload["already_migrated"]["policy_files"])
        self.assertIn(".github/workflows/ci.yml", payload["already_migrated"]["ci_references"])

    def test_ambiguous_duplicate_configs_flagged(self):
        root = FIXTURES / "ambiguous"
        proc = run_cli("--root", str(root), "--json")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        payload = json.loads(proc.stdout)
        amb = [w for w in payload["warnings"] if w["category"] == "ambiguous_config"]
        self.assertEqual(len(amb), 2)
        msgs = " ".join(w["message"] for w in amb)
        self.assertIn("jest", msgs)
        self.assertIn("coverage-py", msgs)

    def test_malformed_configs_fail_cleanly(self):
        for fname in ("jest.config.json", "pyproject.toml", ".gitlab-ci.yml", ".coveragerc"):
            with self.subTest(fixture=fname):
                p = FIXTURES / "malformed" / fname
                proc = run_cli(str(p), "--json")
                self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
                res = json.loads(proc.stdout)["results"][0]
                self.assertEqual(res["status"], "error")

    def test_relative_path_escape_refused(self):
        src = FIXTURES / "relative-paths" / "jest.config.json"
        proc = run_cli(str(src), "--json")
        self.assertEqual(proc.returncode, 1)
        res = json.loads(proc.stdout)["results"][0]
        self.assertIsNone(res["proposed_config"])
        self.assertTrue(
            any("escapes repository root" in w["message"] for w in res["warnings"])
        )
        self.assertTrue(
            any("escapes repository root" in u["message"] for u in res["unsupported_features"])
        )

    def test_write_dir_creates_preview_files_and_refuses_overwrite(self):
        src = FIXTURES / "jest" / "jest.config.json"
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "preview"
            proc = run_cli(str(src), "--write-dir", str(out_dir), "--json")
            self.assertEqual(proc.returncode, 1, proc.stderr)
            self.assertTrue((out_dir / "migration-report.json").is_file())
            self.assertTrue((out_dir / "coverwhy.migration-preview.json").is_file())
            self.assertTrue((out_dir / "MIGRATION_SUMMARY.md").is_file())
            # Validate written preview file is valid coverwhy.json
            preview_cfg = json.loads((out_dir / "coverwhy.migration-preview.json").read_text(encoding="utf-8"))
            coverwhy_policy.parse_config(preview_cfg)
            # Re-running into same dir MUST refuse overwrite with exit 2
            again = run_cli(str(src), "--write-dir", str(out_dir), "--json")
            self.assertEqual(again.returncode, 2)
            self.assertIn("refusing to overwrite", again.stderr)

    def test_write_dir_refuses_symlink_directory(self):
        src = FIXTURES / "jest" / "jest.config.json"
        with tempfile.TemporaryDirectory() as tmp:
            real_dir = Path(tmp) / "real"
            real_dir.mkdir()
            link_dir = Path(tmp) / "link"
            link_dir.symlink_to(real_dir)
            proc = run_cli(str(src), "--write-dir", str(link_dir), "--json")
            self.assertEqual(proc.returncode, 2)
            self.assertIn("symlink", proc.stderr.lower())
            self.assertEqual(list(real_dir.iterdir()), [])

    def test_non_mutation_sha256_proof(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "fixtures"
            shutil.copytree(FIXTURES, work)
            before = sha256_tree(work)
            # Run monorepo dry-run AND single-file --write-dir into a sibling dir
            run_cli("--root", str(work / "monorepo"), "--json")
            out_dir = Path(tmp) / "out"
            run_cli(str(work / "jest" / "jest.config.json"), "--write-dir", str(out_dir), "--json")
            after = sha256_tree(work)
            self.assertEqual(before, after)

    def test_python39_ast_compatibility_of_adapter(self):
        import ast

        source = SCRIPT.read_text(encoding="utf-8")
        ast.parse(source, filename=str(SCRIPT), feature_version=(3, 9))

    def test_no_args_returns_exit_2(self):
        proc = run_cli()
        self.assertEqual(proc.returncode, 2)


class TestEndToEndSubprocessValidation(unittest.TestCase):
    def _env(self) -> dict:
        env = dict(os.environ)
        env["PYTHONPATH"] = str(REPO_ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        return env

    def test_emitted_jest_cli_executes_against_real_lcov_fixture(self):
        real_lcov = REPO_ROOT / "tests" / "fixtures" / "lcov" / "jest.info"
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp)
            cov = proj / "coverage"
            cov.mkdir()
            shutil.copy2(real_lcov, cov / "lcov.info")
            jest_cfg = proj / "jest.config.json"
            jest_cfg.write_text(
                json.dumps({
                    "coverageReporters": ["lcov"],
                    "coverageThreshold": {"global": {"lines": 50}},
                }),
                encoding="utf-8",
            )
            mig = run_cli(str(jest_cfg), "--root", str(proj), "--json")
            self.assertEqual(mig.returncode, 0, mig.stdout + mig.stderr)
            res = json.loads(mig.stdout)["results"][0]
            cli_cmd = next(c for c in res["proposed_cli"] if c.startswith("coverwhy "))
            tokens = shlex.split(cli_cmd)
            # Verify real coverwhy CLI rejects 42.86% (3/7) against 50% threshold
            cw_fail = subprocess.run(
                [sys.executable, "-m", "coverwhy", *tokens[1:]],
                cwd=str(proj),
                env=self._env(),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(cw_fail.returncode, 1, cw_fail.stdout + cw_fail.stderr)
            self.assertIn("below minimum 50.00%", cw_fail.stdout + cw_fail.stderr)

            # Verify emitted CLI passes at 40% threshold
            jest_cfg.write_text(
                json.dumps({
                    "coverageReporters": ["lcov"],
                    "coverageThreshold": {"global": {"lines": 40}},
                }),
                encoding="utf-8",
            )
            mig_pass = run_cli(str(jest_cfg), "--root", str(proj), "--json")
            self.assertEqual(mig_pass.returncode, 0, mig_pass.stdout + mig_pass.stderr)
            pass_cmd = next(c for c in json.loads(mig_pass.stdout)["results"][0]["proposed_cli"] if c.startswith("coverwhy "))
            cw_pass = subprocess.run(
                [sys.executable, "-m", "coverwhy", *shlex.split(pass_cmd)[1:]],
                cwd=str(proj),
                env=self._env(),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(cw_pass.returncode, 0, cw_pass.stdout + cw_pass.stderr)

            # Also verify emitted coverwhy.migration-preview.json runs through coverwhy-check
            out_dir = proj / "preview"
            run_cli(str(jest_cfg), "--root", str(proj), "--write-dir", str(out_dir))
            shutil.copy2(out_dir / "coverwhy.migration-preview.json", proj / "coverwhy.migration-preview.json")
            check_proc = subprocess.run(
                [sys.executable, "-m", "coverwhy_policy", "--config", str(proj / "coverwhy.migration-preview.json"), "--json"],
                cwd=str(proj),
                env=self._env(),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertIn(check_proc.returncode, (0, 1), check_proc.stderr)
            parsed = json.loads(check_proc.stdout)
            self.assertEqual(parsed["schema_version"], 1)

    def test_emitted_gitlab_cobertura_cli_executes_against_real_fixture(self):
        real_cob = REPO_ROOT / "tests" / "fixtures" / "cobertura" / "coveragepy.xml"
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp)
            cov = proj / "coverage"
            cov.mkdir()
            shutil.copy2(real_cob, cov / "cobertura.xml")
            gl = proj / ".gitlab-ci.yml"
            gl.write_text(
                "stages: [test]\n"
                "unit:\n"
                "  stage: test\n"
                "  script: [pytest]\n"
                "  artifacts:\n"
                "    reports:\n"
                "      coverage_report:\n"
                "        coverage_format: cobertura\n"
                "        path: coverage/cobertura.xml\n",
                encoding="utf-8",
            )
            mig = run_cli(str(gl), "--root", str(proj), "--json")
            self.assertEqual(mig.returncode, 0, mig.stdout + mig.stderr)
            res = json.loads(mig.stdout)["results"][0]
            cli_cmd = next(c for c in res["proposed_cli"] if c.startswith("coverwhy "))
            tokens = shlex.split(cli_cmd)
            cw_proc = subprocess.run(
                [sys.executable, "-m", "coverwhy", *tokens[1:]],
                cwd=str(proj),
                env=self._env(),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(cw_proc.returncode, 0, cw_proc.stdout + cw_proc.stderr)

    def test_emitted_codecov_config_executes_against_real_codecov_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "project"
            shutil.copytree(CODECOV_FIXTURES / "project", proj)
            strict_yml = proj / "codecov.yml"
            shutil.copy2(CODECOV_FIXTURES / "strict.yml", strict_yml)
            out_dir = Path(tmp) / "preview"
            mig = run_cli(
                str(strict_yml),
                "--root",
                str(proj),
                "--flag-report",
                "unit=lcov:lcov.info",
                "--write-dir",
                str(out_dir),
                "--json",
            )
            self.assertEqual(mig.returncode, 0, mig.stdout + mig.stderr)
            preview = out_dir / "coverwhy.migration-preview.json"
            shutil.copy2(preview, proj / "coverwhy.json")
            check_proc = subprocess.run(
                [sys.executable, "-m", "coverwhy_policy", "--config", str(proj / "coverwhy.json"), "--json"],
                cwd=str(proj),
                env=self._env(),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(check_proc.returncode, 1, check_proc.stdout + check_proc.stderr)
            report = json.loads(check_proc.stdout)
            got = {(c["scope"], c["kind"], c["rule"]): c["status"] for c in report["checks"]}
            self.assertEqual(got[("total", "project", "min")], "fail")
            self.assertEqual(report["scopes"]["total"]["measured"], 4)


if __name__ == "__main__":
    unittest.main()
