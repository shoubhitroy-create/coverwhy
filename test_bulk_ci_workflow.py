"""Formal unittest suite for the provider-independent CI workflow CLI and fixture."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parent
CLI = REPO_ROOT / "scripts" / "coverwhy_ci_workflow.py"
FIXTURE_DIR = REPO_ROOT / "examples" / "bulk-ci-workflow"
PROVIDERS_DIR = FIXTURE_DIR / "providers"
SAMPLE_LCOV = (
    "TN:\n"
    "SF:app.py\n"
    "DA:1,1\n"
    "DA:2,1\n"
    "DA:3,0\n"
    "LF:3\n"
    "LH:2\n"
    "end_of_record\n"
)
SAMPLE_LCOV_CHANGED = (
    "TN:\n"
    "SF:app.py\n"
    "DA:1,1\n"
    "DA:2,1\n"
    "DA:3,1\n"
    "LF:3\n"
    "LH:3\n"
    "end_of_record\n"
)
SAMPLE_GO = (
    "mode: set\n"
    "example.com/demo/main.go:3.1,4.1 2 1\n"
    "example.com/demo/main.go:5.1,6.1 1 0\n"
)
SAMPLE_GCOV_TEXT = (
    "        -:    0:Source:calc.c\n"
    "        -:    0:Graph:calc.gcno\n"
    "        -:    0:Data:calc.gcda\n"
    "        -:    0:Runs:1\n"
    "        1:    1:int calc(int x) {\n"
    "        1:    2:    if (x > 0)\n"
    "        1:    3:        return x;\n"
    "    #####:    4:    return 0;\n"
    "        -:    5:}\n"
)


def _offline_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONPATH"] = str(REPO_ROOT)
    env["GOTOOLCHAIN"] = "local"
    env["GOPROXY"] = "off"
    env["GOSUMDB"] = "off"
    # Strip common CI/cloud token vars to guarantee zero credential reliance.
    for key in ("GITHUB_TOKEN", "GH_TOKEN", "GITLAB_TOKEN", "CODECOV_TOKEN", "CIRCLE_TOKEN"):
        env.pop(key, None)
    if extra:
        env.update(extra)
    return env


def _run_cli(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-B", str(CLI), *args],
        cwd=str(cwd or REPO_ROOT),
        env=_offline_env(),
        capture_output=True,
        text=True,
        check=False,
        timeout=90,
    )


def _write_json(path: Path, data: object) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def _make_basic_project(
    root: Path,
    *,
    job_status: str = "succeeded",
    native_exit: int | None = 0,
    required: bool = True,
    lcov_text: str = SAMPLE_LCOV,
    baseline_text: str | None = None,
    include_policy: bool = False,
    policy_min: str = "50",
    thresholds: dict[str, str] | None = None,
    extra_jobs: list[dict[str, object]] | None = None,
    job_id: str = "py-unit",
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
    (root / "app.py").write_text("def f(x):\n    if x:\n        return 1\n    return 0\n", encoding="utf-8")
    report = root / "artifacts" / "py" / "coverage.info"
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(lcov_text, encoding="utf-8")

    job_entry: dict[str, object] = {
        "id": job_id,
        "language": "python",
        "format": "lcov",
        "unit": "lines",
        "required": required,
        "status": job_status,
        "native_exit": native_exit,
        "report": "artifacts/py/coverage.info",
    }
    if baseline_text is not None:
        base_file = root / "baselines" / "py" / "coverage.info"
        base_file.parent.mkdir(parents=True, exist_ok=True)
        base_file.write_text(baseline_text, encoding="utf-8")
        job_entry["baseline_report"] = "baselines/py/coverage.info"

    jobs = [job_entry]
    if extra_jobs:
        jobs.extend(extra_jobs)

    cfg: dict[str, object] = {
        "schema_version": 1,
        "source_root": ".",
        "artifact_dirs": ["artifacts"],
        "expected_jobs": jobs,
    }
    if thresholds is not None:
        cfg["thresholds"] = thresholds
    if include_policy:
        _write_json(
            root / "coverwhy.json",
            {
                "schema_version": 1,
                "source_root": ".",
                "flags": {
                    job_id: {
                        "format": "lcov",
                        "reports": ["artifacts/py/coverage.info"],
                        "project": {"min": policy_min},
                    }
                },
            },
        )
        cfg["policy_config"] = "coverwhy.json"
    return _write_json(root / "workflow-config.json", cfg)


class WorkflowDiscoveryTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def _check_single(self, rel_file: str, content: str, expected_lang: str) -> None:
        proj = self.tmp / expected_lang
        target = proj / rel_file
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        proc = _run_cli("discover", "--root", str(proj), "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["schema"], "coverwhy-ci-workflow-discovery-v1")
        self.assertEqual(data["layout_kind"], "single-package")
        self.assertEqual(data["languages"], [expected_lang])

    def test_discover_single_package_python(self) -> None:
        self._check_single("pyproject.toml", "[project]\nname='p'\n", "python")

    def test_discover_single_package_go(self) -> None:
        self._check_single("go.mod", "module example.com/p\n", "go")

    def test_discover_single_package_js(self) -> None:
        self._check_single("package.json", '{"name":"p"}\n', "javascript")

    def test_discover_single_package_cpp(self) -> None:
        self._check_single("Makefile", "all:\n\t@true\n", "c_cpp")

    def test_discover_single_package_java(self) -> None:
        self._check_single("pom.xml", "<project/>", "java")

    def test_discover_single_package_dotnet(self) -> None:
        self._check_single("App.csproj", "<Project/>", "dotnet")

    def test_discover_monorepo_fixture(self) -> None:
        proc = _run_cli("discover", "--root", str(FIXTURE_DIR), "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["layout_kind"], "monorepo")
        self.assertEqual(
            data["languages"],
            ["c_cpp", "dotnet", "go", "java", "javascript", "python"],
        )
        self.assertEqual(data["selected_config"], "workflow-config.json")
        self.assertEqual(data["config_selection"], "unique_candidate")

    def test_discover_refuses_ambiguous_configs_without_flag(self) -> None:
        proj = self.tmp / "ambig"
        _make_basic_project(proj)
        _write_json(proj / "coverwhy-workflow.json", {"schema_version": 1, "expected_jobs": []})
        proc = _run_cli("discover", "--root", str(proj), "--json")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("ambiguous layout", proc.stderr)

    def test_discover_explicit_config_resolves_ambiguity(self) -> None:
        proj = self.tmp / "ambig_ok"
        _make_basic_project(proj)
        _write_json(proj / "coverwhy-workflow.json", {"schema_version": 1, "expected_jobs": []})
        proc = _run_cli("discover", "--root", str(proj), "--config", "workflow-config.json", "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["selected_config"], "workflow-config.json")
        self.assertEqual(data["config_selection"], "explicit")

    def test_discover_refuses_missing_root(self) -> None:
        proc = _run_cli("discover", "--root", str(self.tmp / "nope"))
        self.assertEqual(proc.returncode, 2)

    def test_discover_refuses_missing_config(self) -> None:
        proj = self.tmp / "missing_cfg"
        proj.mkdir()
        proc = _run_cli("discover", "--root", str(proj), "--config", "missing.json")
        self.assertEqual(proc.returncode, 2)

    def test_discover_refuses_path_traversal_config(self) -> None:
        proj = self.tmp / "trav"
        proj.mkdir()
        outside = self.tmp / "outside.json"
        _write_json(outside, {"schema_version": 1})
        proc = _run_cli("discover", "--root", str(proj), "--config", "../outside.json")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("escapes root", proc.stderr)

    def test_discover_refuses_symlink_config_escape(self) -> None:
        proj = self.tmp / "symcfg"
        proj.mkdir()
        outside = self.tmp / "outside.json"
        _write_json(outside, {"schema_version": 1})
        (proj / "workflow-config.json").symlink_to(outside)
        proc = _run_cli("discover", "--root", str(proj))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("symlink escapes root", proc.stderr)

    def test_discover_refuses_empty_artifact_dir(self) -> None:
        proj = self.tmp / "empty_art"
        proj.mkdir()
        (proj / "empty").mkdir()
        proc = _run_cli("discover", "--root", str(proj), "--artifacts-dir", "empty")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("no coverage reports", proc.stderr)

    def test_discover_refuses_symlink_report_escape(self) -> None:
        proj = self.tmp / "symrep"
        (proj / "artifacts").mkdir(parents=True)
        outside = self.tmp / "evil.info"
        outside.write_text(SAMPLE_LCOV, encoding="utf-8")
        (proj / "artifacts" / "evil.info").symlink_to(outside)
        proc = _run_cli("discover", "--root", str(proj), "--artifacts-dir", "artifacts")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("escapes root", proc.stderr)

    def test_discover_sorted_deterministic_artifacts(self) -> None:
        proj = self.tmp / "sorted"
        (proj / "artifacts" / "b").mkdir(parents=True)
        (proj / "artifacts" / "a").mkdir(parents=True)
        (proj / "artifacts" / "b" / "z.info").write_text(SAMPLE_LCOV, encoding="utf-8")
        (proj / "artifacts" / "a" / "m.out").write_text(SAMPLE_GO, encoding="utf-8")
        proc = _run_cli("discover", "--root", str(proj), "--artifacts-dir", "artifacts", "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        paths = [r["path"] for r in json.loads(proc.stdout)["discovered_reports"]]
        self.assertEqual(paths, ["artifacts/a/m.out", "artifacts/b/z.info"])


class WorkflowCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def test_cache_miss_then_hit_byte_identical_policy_and_summary(self) -> None:
        proj = self.tmp / "proj"
        _make_basic_project(proj, include_policy=True, baseline_text=SAMPLE_LCOV)
        cache = self.tmp / "cache"
        out1, out2 = self.tmp / "out1", self.tmp / "out2"

        p1 = _run_cli("run", "--root", str(proj), "--cache-dir", str(cache), "--out-dir", str(out1), "--json")
        self.assertEqual(p1.returncode, 0, p1.stderr)
        r1 = json.loads(p1.stdout)
        self.assertEqual(r1["cache"]["cache_status"], "miss")
        self.assertIn("no_prior_cache_entry", r1["cache"]["invalidation_reasons"])

        p2 = _run_cli("run", "--root", str(proj), "--cache-dir", str(cache), "--out-dir", str(out2), "--json")
        self.assertEqual(p2.returncode, 0, p2.stderr)
        r2 = json.loads(p2.stdout)
        self.assertEqual(r2["cache"]["cache_status"], "hit")
        self.assertTrue(r2["cache"]["reused_from_cache"])
        self.assertFalse(r2["cache"]["tests_executed_in_this_invocation"])
        self.assertEqual(r1["cache"]["cache_key"], r2["cache"]["cache_key"])

        self.assertEqual((out1 / "policy-summary.json").read_bytes(), (out2 / "policy-summary.json").read_bytes())
        self.assertEqual((out1 / "summary.md").read_bytes(), (out2 / "summary.md").read_bytes())

    def test_cache_hit_never_pretends_test_executed(self) -> None:
        proj = self.tmp / "proj"
        _make_basic_project(proj)
        cache = self.tmp / "cache"
        _run_cli("run", "--root", str(proj), "--cache-dir", str(cache), "--out-dir", str(self.tmp / "o1"))
        p2 = _run_cli("run", "--root", str(proj), "--cache-dir", str(cache), "--out-dir", str(self.tmp / "o2"), "--json")
        self.assertEqual(p2.returncode, 0, p2.stderr)
        prov = json.loads((self.tmp / "o2" / "cache-provenance.json").read_text(encoding="utf-8"))
        self.assertEqual(prov["cache_status"], "hit")
        self.assertFalse(prov["tests_executed_in_this_invocation"])

    def test_cache_invalidates_on_report_byte_change(self) -> None:
        proj = self.tmp / "proj"
        _make_basic_project(proj)
        cache = self.tmp / "cache"
        _run_cli("run", "--root", str(proj), "--cache-dir", str(cache), "--out-dir", str(self.tmp / "o1"))
        (proj / "artifacts" / "py" / "coverage.info").write_text(SAMPLE_LCOV_CHANGED, encoding="utf-8")
        p2 = _run_cli("run", "--root", str(proj), "--cache-dir", str(cache), "--out-dir", str(self.tmp / "o2"), "--json")
        r2 = json.loads(p2.stdout)
        self.assertEqual(r2["cache"]["cache_status"], "miss")
        self.assertIn("report_bytes_changed:py-unit", r2["cache"]["invalidation_reasons"])

    def test_cache_invalidates_on_config_threshold_change(self) -> None:
        proj = self.tmp / "proj"
        _make_basic_project(proj, thresholds={"min": "50"})
        cache = self.tmp / "cache"
        _run_cli("run", "--root", str(proj), "--cache-dir", str(cache), "--out-dir", str(self.tmp / "o1"))
        _make_basic_project(proj, thresholds={"min": "80"})
        p2 = _run_cli("run", "--root", str(proj), "--cache-dir", str(cache), "--out-dir", str(self.tmp / "o2"), "--json")
        r2 = json.loads(p2.stdout)
        self.assertEqual(r2["cache"]["cache_status"], "miss")
        self.assertIn("config_sha256_changed", r2["cache"]["invalidation_reasons"])

    def test_cache_invalidates_on_baseline_report_change(self) -> None:
        proj = self.tmp / "proj"
        _make_basic_project(proj, baseline_text=SAMPLE_LCOV)
        cache = self.tmp / "cache"
        _run_cli("run", "--root", str(proj), "--cache-dir", str(cache), "--out-dir", str(self.tmp / "o1"))
        (proj / "baselines" / "py" / "coverage.info").write_text(SAMPLE_LCOV_CHANGED, encoding="utf-8")
        p2 = _run_cli("run", "--root", str(proj), "--cache-dir", str(cache), "--out-dir", str(self.tmp / "o2"), "--json")
        r2 = json.loads(p2.stdout)
        self.assertEqual(r2["cache"]["cache_status"], "miss")
        self.assertIn("baseline_report_bytes_changed:py-unit", r2["cache"]["invalidation_reasons"])

    def test_cache_invalidates_on_expected_job_inventory_change(self) -> None:
        proj = self.tmp / "proj"
        _make_basic_project(proj)
        cache = self.tmp / "cache"
        _run_cli("run", "--root", str(proj), "--cache-dir", str(cache), "--out-dir", str(self.tmp / "o1"))
        _make_basic_project(proj, extra_jobs=[{
            "id": "go-extra", "language": "go", "format": "go", "unit": "statements",
            "required": False, "status": "skipped", "native_exit": None,
        }])
        p2 = _run_cli("run", "--root", str(proj), "--cache-dir", str(cache), "--out-dir", str(self.tmp / "o2"), "--json")
        r2 = json.loads(p2.stdout)
        self.assertEqual(r2["cache"]["cache_status"], "miss")
        self.assertIn("expected_job_inventory_changed", r2["cache"]["invalidation_reasons"])

    def test_cache_invalidates_on_policy_config_change(self) -> None:
        proj = self.tmp / "proj"
        _make_basic_project(proj, include_policy=True, policy_min="50")
        cache = self.tmp / "cache"
        _run_cli("run", "--root", str(proj), "--cache-dir", str(cache), "--out-dir", str(self.tmp / "o1"))
        _make_basic_project(proj, include_policy=True, policy_min="90")
        p2 = _run_cli("run", "--root", str(proj), "--cache-dir", str(cache), "--out-dir", str(self.tmp / "o2"), "--json")
        self.assertEqual(p2.returncode, 1)
        r2 = json.loads(p2.stdout)
        self.assertEqual(r2["cache"]["cache_status"], "miss")
        self.assertIn("policy_config_sha256_changed", r2["cache"]["invalidation_reasons"])

    def test_cache_recovers_from_corrupted_json_entry(self) -> None:
        proj = self.tmp / "proj"
        _make_basic_project(proj)
        cache = self.tmp / "cache"
        p1 = _run_cli("run", "--root", str(proj), "--cache-dir", str(cache), "--out-dir", str(self.tmp / "o1"), "--json")
        key = json.loads(p1.stdout)["cache"]["cache_key"]
        (cache / f"{key}.json").write_text("{corrupt-json", encoding="utf-8")
        p2 = _run_cli("run", "--root", str(proj), "--cache-dir", str(cache), "--out-dir", str(self.tmp / "o2"), "--json")
        self.assertEqual(p2.returncode, 0, p2.stderr)
        r2 = json.loads(p2.stdout)
        self.assertEqual(r2["cache"]["cache_status"], "miss")
        self.assertIn("corrupted_cache_entry", r2["cache"]["invalidation_reasons"])
        self.assertIn("warning:", p2.stderr)

    def test_cache_recovers_from_tampered_payload_digest(self) -> None:
        proj = self.tmp / "proj"
        _make_basic_project(proj)
        cache = self.tmp / "cache"
        p1 = _run_cli("run", "--root", str(proj), "--cache-dir", str(cache), "--out-dir", str(self.tmp / "o1"), "--json")
        key = json.loads(p1.stdout)["cache"]["cache_key"]
        entry_path = cache / f"{key}.json"
        obj = json.loads(entry_path.read_text(encoding="utf-8"))
        obj["summary_md"] = "# TAMPERED\n"
        entry_path.write_text(json.dumps(obj), encoding="utf-8")
        p2 = _run_cli("run", "--root", str(proj), "--cache-dir", str(cache), "--out-dir", str(self.tmp / "o2"), "--json")
        self.assertEqual(p2.returncode, 0, p2.stderr)
        r2 = json.loads(p2.stdout)
        self.assertEqual(r2["cache"]["cache_status"], "miss")
        self.assertIn("corrupted_cache_entry", r2["cache"]["invalidation_reasons"])
        self.assertNotIn("TAMPERED", (self.tmp / "o2" / "summary.md").read_text(encoding="utf-8"))

    def test_cache_atomic_write_leaves_no_tmp_files(self) -> None:
        proj = self.tmp / "proj"
        _make_basic_project(proj)
        cache = self.tmp / "cache"
        _run_cli("run", "--root", str(proj), "--cache-dir", str(cache), "--out-dir", str(self.tmp / "o1"))
        tmp_files = [p.name for p in cache.iterdir() if p.name.startswith(".tmp-")]
        self.assertEqual(tmp_files, [])


class WorkflowJobStatesAndUnitsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def test_job_state_succeeded_passes(self) -> None:
        proj = self.tmp / "ok"
        _make_basic_project(proj, job_status="succeeded", native_exit=0, include_policy=True, policy_min="60")
        p = _run_cli("run", "--root", str(proj), "--out-dir", str(self.tmp / "out"), "--json")
        self.assertEqual(p.returncode, 0, p.stderr)
        r = json.loads(p.stdout)
        self.assertEqual(r["stages"]["quality_gate"]["verdict"], "passed")
        self.assertEqual((r["native_exit"], r["coverage_gate_exit"], r["workflow_exit"]), (0, 0, 0))

    def test_job_state_failed_not_masked_by_passing_coverage(self) -> None:
        proj = self.tmp / "fail"
        _make_basic_project(proj, job_status="failed", native_exit=1, lcov_text=SAMPLE_LCOV_CHANGED, include_policy=True, policy_min="100")
        p = _run_cli("run", "--root", str(proj), "--out-dir", str(self.tmp / "out"), "--json")
        self.assertEqual(p.returncode, 1)
        r = json.loads(p.stdout)
        self.assertEqual(r["native_exit"], 1)
        self.assertEqual(r["coverage_gate_exit"], 0)
        self.assertEqual(r["workflow_exit"], 1)
        self.assertEqual(r["stages"]["quality_gate"]["verdict"], "native_failed")

    def test_job_state_canceled_not_masked_by_passing_coverage(self) -> None:
        proj = self.tmp / "cancel"
        _make_basic_project(proj, job_status="canceled", native_exit=None, lcov_text=SAMPLE_LCOV_CHANGED, include_policy=True, policy_min="100")
        p = _run_cli("run", "--root", str(proj), "--out-dir", str(self.tmp / "out"), "--json")
        self.assertEqual(p.returncode, 1)
        r = json.loads(p.stdout)
        self.assertEqual(r["native_exit"], 1)
        self.assertEqual(r["coverage_gate_exit"], 0)
        self.assertEqual(r["stages"]["quality_gate"]["verdict"], "native_canceled")

    def test_job_state_skipped_required_never_passes_or_zero_pct(self) -> None:
        proj = self.tmp / "skip"
        _make_basic_project(proj, job_status="skipped", native_exit=None)
        p = _run_cli("run", "--root", str(proj), "--out-dir", str(self.tmp / "out"), "--json")
        self.assertEqual(p.returncode, 1)
        r = json.loads(p.stdout)
        self.assertEqual(r["stages"]["quality_gate"]["verdict"], "inconclusive_incomplete_jobs")
        job_agg = r["stages"]["multi_job_aggregation"]["by_job"]["py-unit"]
        self.assertIsNone(job_agg["percent"])
        self.assertEqual(job_agg["coverage_status"], "job_skipped")

    def test_job_state_unavailable_required_never_passes_or_zero_pct(self) -> None:
        proj = self.tmp / "unavail"
        _make_basic_project(proj, job_status="unavailable", native_exit=None)
        p = _run_cli("run", "--root", str(proj), "--out-dir", str(self.tmp / "out"), "--json")
        self.assertEqual(p.returncode, 1)
        r = json.loads(p.stdout)
        self.assertEqual(r["stages"]["quality_gate"]["verdict"], "inconclusive_incomplete_jobs")
        job_agg = r["stages"]["multi_job_aggregation"]["by_job"]["py-unit"]
        self.assertIsNone(job_agg["percent"])
        self.assertEqual(job_agg["coverage_status"], "job_unavailable")

    def test_coverage_gate_failure_with_native_exit_zero(self) -> None:
        proj = self.tmp / "covfail"
        _make_basic_project(proj, job_status="succeeded", native_exit=0, include_policy=True, policy_min="90")
        p = _run_cli("run", "--root", str(proj), "--out-dir", str(self.tmp / "out"), "--json")
        self.assertEqual(p.returncode, 1)
        r = json.loads(p.stdout)
        self.assertEqual(r["native_exit"], 0)
        self.assertEqual(r["coverage_gate_exit"], 1)
        self.assertEqual(r["stages"]["quality_gate"]["verdict"], "coverage_gate_failed")

    def test_missing_report_on_succeeded_required_job_inconclusive(self) -> None:
        proj = self.tmp / "missrep"
        _make_basic_project(proj, job_status="succeeded", native_exit=0)
        (proj / "artifacts" / "py" / "coverage.info").unlink()
        (proj / "artifacts" / "other.info").write_text(SAMPLE_LCOV, encoding="utf-8")
        p = _run_cli("run", "--root", str(proj), "--out-dir", str(self.tmp / "out"), "--json")
        self.assertEqual(p.returncode, 1, p.stderr)
        r = json.loads(p.stdout)
        self.assertEqual(r["stages"]["quality_gate"]["verdict"], "inconclusive_incomplete_jobs")
        self.assertIn("py-unit", r["stages"]["quality_gate"]["missing_report_jobs"])

    def test_mixed_units_never_blended_and_mixed_baseline_null(self) -> None:
        proj = self.tmp / "mixed"
        (proj / "artifacts" / "go").mkdir(parents=True, exist_ok=True)
        (proj / "artifacts" / "go" / "coverage.out").write_text(SAMPLE_GO, encoding="utf-8")
        (proj / "artifacts" / "c").mkdir(parents=True, exist_ok=True)
        (proj / "artifacts" / "c" / "calc.c.gcov").write_text(SAMPLE_GCOV_TEXT, encoding="utf-8")
        _make_basic_project(
            proj,
            extra_jobs=[
                {
                    "id": "go-unit", "language": "go", "format": "go", "unit": "statements",
                    "required": True, "status": "succeeded", "native_exit": 0,
                    "report": "artifacts/go/coverage.out",
                },
                {
                    "id": "c-unit", "language": "c_cpp", "format": "gcov-text", "unit": "physical_lines",
                    "required": True, "status": "succeeded", "native_exit": 0,
                    "report": "artifacts/c/calc.c.gcov",
                },
            ],
        )
        p = _run_cli("run", "--root", str(proj), "--out-dir", str(self.tmp / "out"), "--json")
        self.assertEqual(p.returncode, 0, p.stderr)
        agg = json.loads(p.stdout)["stages"]["multi_job_aggregation"]
        self.assertTrue(agg["mixed_units_detected"])
        self.assertEqual(agg["mixed_unit_status"], "incompatible_units_kept_separate")
        self.assertIsNone(agg["combined_percent"])
        self.assertIsNone(agg["combined_mixed_baseline"])
        self.assertEqual(sorted(agg["by_unit"].keys()), ["lines", "physical_lines", "statements"])

    def test_shared_unit_jobs_keep_counts_but_do_not_invent_union(self) -> None:
        proj = self.tmp / "overlapping"
        (proj / "artifacts" / "second").mkdir(parents=True)
        (proj / "artifacts" / "second" / "coverage.info").write_text(
            SAMPLE_LCOV.replace("DA:1,1", "DA:1,0").replace("DA:3,0", "DA:3,1"), encoding="utf-8")
        _make_basic_project(proj, extra_jobs=[{
            "id": "second", "language": "python", "format": "lcov", "unit": "lines",
            "required": True, "status": "succeeded", "native_exit": 0,
            "report": "artifacts/second/coverage.info",
        }])
        p = _run_cli("run", "--root", str(proj), "--out-dir", str(self.tmp / "out"), "--json")
        self.assertEqual(p.returncode, 0, p.stderr)
        agg = json.loads(p.stdout)["stages"]["multi_job_aggregation"]
        for job in ("py-unit", "second"):
            self.assertEqual((agg["by_job"][job]["covered"], agg["by_job"][job]["measured"]), (2, 3))
        self.assertEqual(agg["by_unit"]["lines"]["status"], "multiple_jobs_without_source_union")
        self.assertIsNone(agg["by_unit"]["lines"]["covered"])
        self.assertIsNone(agg["by_unit"]["lines"]["measured"])
        self.assertIsNone(agg["combined_percent"])

    def test_single_observed_job_is_not_the_whole_selected_unit(self) -> None:
        proj = self.tmp / "optional-unavailable"
        _make_basic_project(proj, extra_jobs=[{
            "id": "integration", "language": "python", "format": "lcov", "unit": "lines",
            "required": False, "status": "unavailable", "native_exit": None,
            "report": "artifacts/integration/coverage.info",
        }])
        p = _run_cli("run", "--root", str(proj), "--out-dir", str(self.tmp / "out"), "--json")
        self.assertEqual(p.returncode, 0, p.stderr)
        agg = json.loads(p.stdout)["stages"]["multi_job_aggregation"]
        self.assertEqual(agg["by_job"]["py-unit"]["covered"], 2)
        self.assertIsNone(agg["by_job"]["integration"]["measured"])
        self.assertEqual(agg["by_unit"]["lines"]["jobs"], ["integration", "py-unit"])
        self.assertEqual(agg["by_unit"]["lines"]["status"], "multiple_jobs_without_source_union")
        self.assertIsNone(agg["combined_percent"])

    def test_same_line_unit_different_formats_remain_independent(self) -> None:
        proj = self.tmp / "different-formats"
        (proj / "artifacts" / "xml").mkdir(parents=True)
        (proj / "artifacts" / "xml" / "coverage.xml").write_text(
            '<coverage line-rate="0.6666666667" lines-covered="2" lines-valid="3">'
            '<sources><source>.</source></sources><packages><package name="pkg">'
            '<classes><class filename="app.py" name="app"><lines>'
            '<line number="1" hits="1"/><line number="2" hits="0"/><line number="3" hits="1"/>'
            '</lines></class></classes></package></packages></coverage>', encoding="utf-8")
        _make_basic_project(proj, extra_jobs=[{
            "id": "cobertura", "language": "python", "format": "cobertura", "unit": "lines",
            "required": True, "status": "succeeded", "native_exit": 0,
            "report": "artifacts/xml/coverage.xml",
        }])
        p = _run_cli("run", "--root", str(proj), "--out-dir", str(self.tmp / "out"), "--json")
        self.assertEqual(p.returncode, 0, p.stderr)
        agg = json.loads(p.stdout)["stages"]["multi_job_aggregation"]
        self.assertEqual(agg["by_job"]["cobertura"]["coverage_status"], "parsed")
        self.assertEqual((agg["by_job"]["cobertura"]["covered"], agg["by_job"]["cobertura"]["measured"]), (2, 3))
        self.assertEqual(agg["by_unit"]["lines"]["formats"], ["cobertura", "lcov"])
        self.assertEqual(agg["by_unit"]["lines"]["status"], "multiple_jobs_without_source_union")
        self.assertIsNone(agg["combined_percent"])

    def test_native_gcov_v2_compressed_discovery_and_counts(self) -> None:
        if not shutil.which("gcc") or not shutil.which("gcov"):
            self.skipTest("native GCC/gcov unavailable")
        proj = self.tmp / "native-gcov"
        artifacts = proj / "artifacts"
        artifacts.mkdir(parents=True)
        (proj / "stock.c").write_text("int choose(int enabled) {\n    if (enabled)\n"
                                      "        return 1;\n    return 0;\n}\n", encoding="utf-8")
        (proj / "main.c").write_text("int choose(int enabled);\n"
                                     "int main(void) { return choose(1) != 1; }\n", encoding="utf-8")
        def native(*args):
            return subprocess.run(args, cwd=proj, check=True, capture_output=True, timeout=30).stdout
        native("gcc", "--coverage", "-O0", "-c", "stock.c", "main.c")
        native("gcc", "--coverage", "stock.o", "main.o", "-o", "app")
        native(str(proj / "app"))
        summary = native("gcov", "-b", "-c", "stock.c").decode()
        self.assertIn("Lines executed:75.00% of 4", summary)
        native("gcov", "-j", "-b", "-c", "stock.c")
        import gzip
        report = proj / "stock.gcov.json.gz"
        if json.loads(gzip.decompress(report.read_bytes())).get("format_version") != "2":
            self.skipTest("native gcov JSON v2 unavailable")
        target = artifacts / report.name
        report.rename(target)
        _write_json(proj / "workflow-config.json", {
            "schema_version": 1, "artifact_dirs": ["artifacts"], "expected_jobs": [{
                "id": "c", "language": "c_cpp", "format": "gcov-json", "unit": "physical_lines",
                "required": True, "status": "succeeded", "native_exit": 0,
                "report": "artifacts/stock.gcov.json.gz",
            }],
        })
        p = _run_cli("discover", "--root", str(proj), "--artifacts-dir", "artifacts", "--json")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual([row["path"] for row in json.loads(p.stdout)["discovered_reports"]],
                         ["artifacts/stock.gcov.json.gz"])
        p = _run_cli("run", "--root", str(proj), "--out-dir", str(self.tmp / "out"), "--json")
        self.assertEqual(p.returncode, 0, p.stderr)
        agg = json.loads(p.stdout)["stages"]["multi_job_aggregation"]
        self.assertEqual((agg["by_job"]["c"]["covered"], agg["by_job"]["c"]["measured"]), (3, 4))
        self.assertEqual(agg["by_unit"]["physical_lines"]["status"], "single_job_observation")
        self.assertEqual(agg["combined_percent"], "75.00")

    def test_selected_job_aggregate_integration(self) -> None:
        proj = self.tmp / "sja"
        _make_basic_project(proj)
        report_bytes = (proj / "artifacts" / "py" / "coverage.info").read_bytes()
        app_bytes = (proj / "app.py").read_bytes()
        cfg_file = proj / "settings.txt"
        cfg_file.write_text("lcov-settings-v1\n", encoding="utf-8")
        manifest = _write_json(
            proj / "selected-manifest.json",
            {
                "schema_version": 1,
                "expected_jobs": ["py-unit"],
                "jobs": {
                    "py-unit": {
                        "report": "artifacts/py/coverage.info",
                        "format": "lcov",
                        "sha256": hashlib.sha256(report_bytes).hexdigest(),
                        "configuration": hashlib.sha256(cfg_file.read_bytes()).hexdigest(),
                        "sources": {"app.py": hashlib.sha256(app_bytes).hexdigest()},
                    }
                },
            },
        )
        p = _run_cli(
            "run", "--root", str(proj),
            "--selected-job-manifest", manifest.name,
            "--out-dir", str(self.tmp / "out"), "--json",
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        sja = json.loads(p.stdout)["stages"]["multi_job_aggregation"]["selected_job_aggregate"]
        self.assertEqual(sja["status"], "ok")
        self.assertEqual(sja["source_tool"], "examples/selected-job-aggregate/review.py")
        self.assertIn("lcov", sja["result"]["coverage"]["by_format"])

    def test_gcov_json_v1_honestly_reported_unsupported(self) -> None:
        proj = self.tmp / "gcov1"
        proj.mkdir()
        (proj / "artifacts").mkdir()
        (proj / "artifacts" / "v1.json").write_text(json.dumps({"format_version": "1", "files": []}), encoding="utf-8")
        _write_json(
            proj / "workflow-config.json",
            {
                "schema_version": 1,
                "expected_jobs": [{
                    "id": "c-json", "language": "c_cpp", "format": "gcov-json",
                    "unit": "physical_lines", "required": False, "status": "succeeded",
                    "native_exit": 0, "report": "artifacts/v1.json",
                }],
            },
        )
        p = _run_cli("run", "--root", str(proj), "--out-dir", str(self.tmp / "out"), "--json")
        self.assertEqual(p.returncode, 0, p.stderr)
        info = json.loads(p.stdout)["stages"]["multi_job_aggregation"]["by_job"]["c-json"]
        self.assertEqual(info["coverage_status"], "unsupported_gcov_json_version")
        self.assertIsNone(info["percent"])


class WorkflowStagesAndSecurityTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def test_stage1_git_identity_explicit_overrides_and_no_invented_sha(self) -> None:
        proj = self.tmp / "nogit"
        _make_basic_project(proj)
        p1 = _run_cli("run", "--root", str(proj), "--out-dir", str(self.tmp / "o1"), "--json")
        g1 = json.loads(p1.stdout)["stages"]["git_identity"]
        self.assertIsNone(g1["head_sha"])
        self.assertEqual(g1["head_sha_source"], "unavailable")
        self.assertFalse(g1["invented_sha"])

        base_sha = "1" * 40
        head_sha = "2" * 40
        p2 = _run_cli(
            "run", "--root", str(proj),
            "--base-sha", base_sha, "--head-sha", head_sha,
            "--out-dir", str(self.tmp / "o2"), "--json",
        )
        g2 = json.loads(p2.stdout)["stages"]["git_identity"]
        self.assertEqual(g2["base_sha"], base_sha)
        self.assertEqual(g2["head_sha"], head_sha)
        self.assertEqual(g2["head_sha_source"], "explicit_flag")

    def test_stage5_redacts_host_paths_and_escapes_ansi_and_workflow_cmds(self) -> None:
        proj = self.tmp / "sanitize"
        evil_id = "job\x1b[31mRED\x1b[0m ##[error]boom ::error::injected"
        _make_basic_project(proj, job_id=evil_id)
        out = self.tmp / "out"
        p = _run_cli("run", "--root", str(proj), "--out-dir", str(out), "--json")
        self.assertEqual(p.returncode, 0, p.stderr)
        summary_md = (out / "summary.md").read_text(encoding="utf-8")
        self.assertNotIn("\x1b[31m", summary_md)
        self.assertNotIn("##[error]", summary_md)
        self.assertNotIn("::error::", summary_md)
        self.assertNotIn(str(self.tmp), summary_md)
        self.assertIn("examples/local-pr-review/README.md", summary_md)

    def test_single_use_out_dir_refuses_existing_dir_and_symlink(self) -> None:
        proj = self.tmp / "single"
        _make_basic_project(proj)
        existing = self.tmp / "exists"
        existing.mkdir()
        p1 = _run_cli("run", "--root", str(proj), "--out-dir", str(existing))
        self.assertEqual(p1.returncode, 2)
        self.assertIn("single-use refusal", p1.stderr)

        link = self.tmp / "link"
        link.symlink_to(self.tmp / "dangling")
        p2 = _run_cli("run", "--root", str(proj), "--out-dir", str(link))
        self.assertEqual(p2.returncode, 2)

    def test_stage6_history_not_configured_honest(self) -> None:
        proj = self.tmp / "nohist"
        _make_basic_project(proj)
        p = _run_cli("run", "--root", str(proj), "--out-dir", str(self.tmp / "out"), "--json")
        hist = json.loads(p.stdout)["stages"]["historical_comparison"]
        self.assertEqual(hist["status"], "history_not_configured")

    def _init_history_db(self) -> Path:
        db = self.tmp / "history.db"
        base_info = self.tmp / "base.info"
        head_info = self.tmp / "head.info"
        base_info.write_text(SAMPLE_LCOV, encoding="utf-8")
        head_info.write_text(SAMPLE_LCOV_CHANGED, encoding="utf-8")
        cmds = [
            ["init", "--db", str(db), "--flags"],
            ["record", "--db", str(db), "--project", "demo", "--branch", "main", "--scope", "py",
             "--run-id", "run-1", "--commit", "a" * 40, "--observed-at", "2026-01-01T00:00:00Z",
             "--coverage", str(base_info), "--complete"],
            ["record", "--db", str(db), "--project", "demo", "--branch", "main", "--scope", "py",
             "--run-id", "run-2", "--commit", "b" * 40, "--observed-at", "2026-01-02T00:00:00Z",
             "--coverage", str(head_info), "--complete"],
        ]
        for cmd in cmds:
            proc = subprocess.run(
                [sys.executable, "-B", "-m", "coverwhy_history", *cmd],
                cwd=str(REPO_ROOT), env=_offline_env(), capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
        return db

    def test_stage6_history_compare_selected_endpoints(self) -> None:
        proj = self.tmp / "hist_ok"
        _make_basic_project(proj)
        db = self._init_history_db()
        p = _run_cli(
            "run", "--root", str(proj),
            "--history-db", str(db),
            "--history-project", "demo", "--history-branch", "main", "--history-scope", "py",
            "--history-base-run-id", "run-1", "--history-head-run-id", "run-2",
            "--out-dir", str(self.tmp / "out"), "--json",
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        hist = json.loads(p.stdout)["stages"]["historical_comparison"]
        self.assertEqual(hist["status"], "compared")
        self.assertEqual(hist["compare_status"], "selected_endpoints")
        self.assertEqual(hist["comparison"]["schema"], "coverwhy-history-endpoint-comparison-v1")

    def test_stage6_history_compare_missing_endpoint_surfaces_status_not_compared(self) -> None:
        proj = self.tmp / "hist_miss"
        _make_basic_project(proj)
        db = self._init_history_db()
        p = _run_cli(
            "run", "--root", str(proj),
            "--history-db", str(db),
            "--history-project", "demo", "--history-branch", "main", "--history-scope", "py",
            "--history-base-run-id", "run-1", "--history-head-run-id", "run-missing",
            "--out-dir", str(self.tmp / "out"), "--json",
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        hist = json.loads(p.stdout)["stages"]["historical_comparison"]
        self.assertEqual(hist["status"], "history_missing_endpoint")
        self.assertEqual(hist["compare_status"], "missing_endpoint")


class MonorepoAndProvidersTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def test_monorepo_run_sh_end_to_end_and_cache_hit(self) -> None:
        work = self.tmp / "work"
        out1 = self.tmp / "out1"
        out2 = self.tmp / "out2"
        cache = self.tmp / "cache"
        if os.name == "nt":
            # run.sh has a POSIX path interface even when hosted by Git Bash.
            # Its separate relative-path native test exercises this same
            # runner from a fresh caller cwd. Keep all four native producers
            # and both real cache evaluations, using its documented paths.
            runner_args = [work.name, out1.name, cache.name]
            runner_cwd = self.tmp
        else:
            runner_args = [str(work), str(out1), str(cache)]
            runner_cwd = REPO_ROOT
        p1 = subprocess.run(
            ["sh", str(FIXTURE_DIR / "run.sh"), *runner_args],
            cwd=str(runner_cwd), env=_offline_env(), capture_output=True, text=True, check=False, timeout=90,
        )
        self.assertEqual(p1.returncode, 0, p1.stderr)
        r1 = json.loads(p1.stdout)
        self.assertEqual(r1["stages"]["quality_gate"]["verdict"], "passed")
        self.assertEqual(r1["cache"]["cache_status"], "miss")
        by_job = r1["stages"]["multi_job_aggregation"]["by_job"]
        self.assertEqual(by_job["py-pricing"]["coverage_status"], "parsed")
        self.assertEqual(by_job["go-ledger"]["coverage_status"], "parsed")
        self.assertEqual(by_job["node-billing"]["coverage_status"], "parsed")
        self.assertEqual(by_job["native-calc"]["coverage_status"], "parsed")
        self.assertEqual(by_job["java-tax"]["job_status"], "unavailable")
        self.assertEqual(by_job["dotnet-vat"]["job_status"], "unavailable")
        self.assertTrue(r1["stages"]["multi_job_aggregation"]["mixed_units_detected"])
        self.assertIsNone(r1["stages"]["multi_job_aggregation"]["combined_percent"])

        p2 = _run_cli(
            "run", "--root", str(work), "--config", "workflow-config.json",
            "--jobs-manifest", str(work / "jobs-manifest.json"),
            "--cache-dir", str(cache), "--out-dir", str(out2), "--json",
        )
        self.assertEqual(p2.returncode, 0, p2.stderr)
        r2 = json.loads(p2.stdout)
        self.assertEqual(r2["cache"]["cache_status"], "hit")
        self.assertEqual((out1 / "policy-summary.json").read_bytes(), (out2 / "policy-summary.json").read_bytes())
        self.assertEqual((out1 / "summary.md").read_bytes(), (out2 / "summary.md").read_bytes())

    def test_monorepo_run_sh_relative_paths_from_caller_directory(self) -> None:
        for tool in ("sh", "node", "gcc", "gcov"):
            if not shutil.which(tool):
                self.skipTest(f"native relative-path fixture requires {tool}")
        go_version = (subprocess.run(["go", "version"], env=_offline_env(), text=True,
                                     capture_output=True, check=False, timeout=15)
                      if shutil.which("go") else None)
        go_available = bool(go_version and go_version.returncode == 0
                            and go_version.stdout.startswith("go version go"))
        work = "relative work"
        out = "relative out"
        cache = "relative cache"
        p = subprocess.run(
            ["sh", str(FIXTURE_DIR / "run.sh"), work, out, cache],
            cwd=str(self.tmp), env=_offline_env(),
            capture_output=True, text=True, check=False, timeout=90,
        )
        # This is still a real native run; an unavailable Go toolchain must
        # remain a failed required job rather than be covered by the others.
        self.assertEqual(p.returncode, 0 if go_available else 1, p.stderr)
        result = json.loads(p.stdout)
        self.assertEqual(result["stages"]["quality_gate"]["verdict"],
                         "passed" if go_available else "native_failed")
        self.assertEqual(result["cache"]["cache_status"], "miss")
        jobs = ("py-pricing", "node-billing", "native-calc") + (("go-ledger",) if go_available else ())
        for job in jobs:
            with self.subTest(job=job):
                observation = result["stages"]["multi_job_aggregation"]["by_job"][job]
                self.assertEqual(observation["job_status"], "succeeded")
                self.assertEqual(observation["coverage_status"], "parsed")
        if not go_available:
            self.assertEqual(result["stages"]["multi_job_aggregation"]["by_job"]["go-ledger"]["job_status"], "failed")
        filenames = ("py-pricing/coverage.info", "node-billing/coverage.info",
                     "native-calc/calc.c.gcov") + (("go-ledger/coverage.out",) if go_available else ())
        for filename in filenames:
            self.assertTrue((self.tmp / work / "artifacts" / filename).is_file(), filename)
        self.assertTrue((self.tmp / out / "policy-summary.json").is_file())
        self.assertTrue((self.tmp / cache).is_dir())

    def test_all_five_provider_configs_call_same_orchestrator_and_pass_checks(self) -> None:
        expected = [
            "github-actions.yml",
            "gitlab-ci.yml",
            "circleci.yml",
            "azure-pipelines.yml",
            "Jenkinsfile",
        ]
        for name in expected:
            path = PROVIDERS_DIR / name
            self.assertTrue(path.is_file(), f"missing provider config: {name}")
            text = path.read_text(encoding="utf-8")
            self.assertIn("examples/bulk-ci-workflow/run.sh", text, name)
            self.assertIn("static_syntax_validated", text, name)
            self.assertIn("hosted_unverified", text, name)
        if shutil.which("ruby"):
            for name in expected[:-1]:
                proc = subprocess.run(
                    ["ruby", "-ryaml", "-e", "YAML.load_file(ARGV[0])", str(PROVIDERS_DIR / name)],
                    capture_output=True, text=True, check=False,
                )
                self.assertEqual(proc.returncode, 0, f"{name}: {proc.stderr}")

    def test_circleci_has_no_when_always_on_store_artifacts(self) -> None:
        text = (PROVIDERS_DIR / "circleci.yml").read_text(encoding="utf-8")
        self.assertIn("persist_to_workspace", text)
        self.assertIn("requires:", text)
        lines = text.splitlines()
        for idx, line in enumerate(lines):
            if "store_artifacts:" in line:
                block = "\n".join(lines[idx: idx + 4])
                self.assertNotIn("when: always", block)

    def test_github_actions_pinned_shas_and_readonly_permissions(self) -> None:
        text = (PROVIDERS_DIR / "github-actions.yml").read_text(encoding="utf-8")
        self.assertIn("contents: read", text)
        self.assertIn("if: always()", text)
        self.assertIn("actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683", text)
        self.assertIn("actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02", text)

    def test_gitlab_azure_jenkins_preserve_failure_reporting(self) -> None:
        gitlab = (PROVIDERS_DIR / "gitlab-ci.yml").read_text(encoding="utf-8")
        self.assertIn("when: always", gitlab)
        self.assertIn("needs:", gitlab)
        self.assertIn("|| true", gitlab)
        azure = (PROVIDERS_DIR / "azure-pipelines.yml").read_text(encoding="utf-8")
        self.assertIn("condition: succeededOrFailed()", azure)
        jenkins = (PROVIDERS_DIR / "Jenkinsfile").read_text(encoding="utf-8")
        self.assertIn("post {", jenkins)
        self.assertIn("always {", jenkins)
        self.assertIn("NATIVE_EXIT", jenkins)
        self.assertIn("returnStatus: true", jenkins)


if __name__ == "__main__":
    unittest.main()
