"""Unit and integration tests for scripts/setup_doctor.py (W16 pre-flight doctor)."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

REPO_ROOT = Path(__file__).resolve().parent
DOCTOR_SCRIPT = REPO_ROOT / "scripts" / "setup_doctor.py"
COVERWHY_SCRIPT = REPO_ROOT / "coverwhy.py"


def _cov_json(files: dict[str, list[int]]) -> str:
    payload = {
        "meta": {"version": "7.0", "format": 2, "branch_coverage": False},
        "files": {
            name: {
                "executed_lines": executed,
                "missing_lines": [100],
                "excluded_lines": [],
                "summary": {
                    "covered_lines": len(executed),
                    "num_statements": len(executed) + 1,
                    "missing_lines": 1,
                },
            }
            for name, executed in files.items()
        },
        "totals": {
            "covered_lines": sum(len(v) for v in files.values()),
            "num_statements": sum(len(v) + 1 for v in files.values()),
        },
    }
    return json.dumps(payload, indent=2)


def _junit_xml(passed: int = 1, failures: int = 0) -> str:
    cases = [f'<testcase classname="t" name="ok_{i}" time="0.01"/>' for i in range(passed)]
    for i in range(failures):
        cases.append(f'<testcase classname="t" name="fail_{i}" time="0.01"><failure message="boom"/></testcase>')
    total = passed + failures
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        f'<testsuite name="pytest" tests="{total}" failures="{failures}" errors="0" skipped="0">'
        + "".join(cases)
        + "</testsuite>"
    )


def _snapshot_tree(root: Path) -> dict[str, tuple[str, int]]:
    snap: dict[str, tuple[str, int]] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(filenames):
            fp = Path(dirpath) / name
            if fp.is_symlink():
                snap[fp.relative_to(root).as_posix()] = (f"SYMLINK:{os.readlink(fp)}", 0)
            else:
                data = fp.read_bytes()
                st = fp.stat()
                snap[fp.relative_to(root).as_posix()] = (hashlib.sha256(data).hexdigest(), int(st.st_mtime_ns))
    return snap


def _run_cli(args: list[str], env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    run_env = os.environ.copy() if env is None else env.copy()
    run_env["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run(
        [sys.executable, "-B", str(DOCTOR_SCRIPT), *args],
        cwd=str(REPO_ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env=run_env,
        timeout=30,
        check=False,
    )


def _finding_ids(data: dict) -> set[str]:
    return {f["id"] for f in data["findings"]}


def _finding_by_id(data: dict, fid: str) -> dict:
    for f in data["findings"]:
        if f["id"] == fid:
            return f
    raise AssertionError(f"Finding {fid!r} not found in {[f['id'] for f in data['findings']]}")


def _git_init_commit(repo_dir: Path, filename: str = "src/app.py", commit_epoch: int | None = None,
                     *, stable_line_endings: bool = False) -> None:
    src = repo_dir / filename
    src.parent.mkdir(parents=True, exist_ok=True)
    if stable_line_endings:
        src.write_bytes(b"x = 1\n")
    else:
        src.write_text("x = 1\n", encoding="utf-8")
    env = os.environ.copy()
    env.update({
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.invalid",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.invalid",
    })
    if commit_epoch is not None:
        env["GIT_AUTHOR_DATE"] = f"{commit_epoch} +0000"
        env["GIT_COMMITTER_DATE"] = f"{commit_epoch} +0000"
    subprocess.run(["git", "init", "-b", "main", str(repo_dir)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
    if stable_line_endings:
        # The doctor intentionally probes without system Git configuration.
        # Keep ordinary clean/dirty fixture LF semantics local to the repo.
        subprocess.run(["git", "-C", str(repo_dir), "config", "--local", "core.autocrlf", "false"],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
    subprocess.run(["git", "-C", str(repo_dir), "add", filename], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
    subprocess.run(["git", "-C", str(repo_dir), "commit", "-m", "init"], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)


class SetupDoctorTests(unittest.TestCase):
    def test_real_local_toolchain_detection(self) -> None:
        proc = _run_cli(["--json"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["schema"], "coverwhy-preflight-doctor-v1")
        self.assertTrue(data["advisory_only"])
        self.assertFalse(data["completeness_guaranteed"])
        tools = data["toolchains"]
        for expected in ("python", "git", "coverwhy_cli"):
            self.assertTrue(tools[expected]["available"], f"{expected} should be detected locally")
            self.assertTrue(tools[expected]["version"])

    def test_isolated_empty_path_missing_tools(self) -> None:
        env = {"PATH": ""}
        if os.name == "nt":
            # Keep the required Windows runtime environment for CPython
            # initialization; still intentionally expose no search PATH.
            env["SystemRoot"] = os.environ["SystemRoot"]
        proc = _run_cli(["--json"], env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        tools = data["toolchains"]
        for name in ("python", "pip", "uv", "pytest", "coverage", "node", "go", "javac", "dotnet", "gcc", "git"):
            self.assertFalse(tools[name]["available"], f"{name} should be unavailable with empty PATH")
            self.assertFalse(tools[name]["on_path"])
        # Repo-local coverwhy.py fallback still works via sys.executable.
        self.assertEqual(tools["coverwhy_cli"]["kind"], "coverwhy-script")

    def test_git_metadata_clean_repo(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            _git_init_commit(repo, stable_line_endings=True)
            proc = _run_cli(["--project", str(repo), "--json"])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(proc.stdout)
            git_info = data["git"]
            self.assertTrue(git_info["in_repo"])
            self.assertEqual(git_info["branch"], "main")
            self.assertEqual(len(git_info["head_sha"]), 40)
            self.assertFalse(git_info["dirty"])
            self.assertTrue(git_info["project_matches_git_root"])
            self.assertFalse(git_info["cwd_matches_git_root"])

    def test_git_metadata_dirty_and_subdir_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            _git_init_commit(repo, stable_line_endings=True)
            sub = repo / "src"
            (repo / "dirty.txt").write_text("untracked\n", encoding="utf-8")
            proc = _run_cli(["--project", str(sub), "--json"])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(proc.stdout)
            self.assertTrue(data["git"]["dirty"])
            self.assertEqual(data["git"]["dirty_count"], 1)
            self.assertFalse(data["git"]["project_matches_git_root"])
            f = _finding_by_id(data, "project_not_git_root")
            self.assertEqual(f["basis"], "observed_fact")
            self.assertEqual(f["severity"], "warning")

    def test_valid_pair_clean_pass_with_optional_junit_omitted(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            (repo / "src").mkdir()
            (repo / "src" / "app.py").write_text("a = 1\n", encoding="utf-8")
            old_ts = int(time.time()) - 10
            os.utime(repo / "src" / "app.py", (old_ts, old_ts))
            base = repo / "base.json"
            head = repo / "head.json"
            base.write_text(_cov_json({"src/app.py": [1]}), encoding="utf-8")
            head.write_text(_cov_json({"src/app.py": [1, 2]}), encoding="utf-8")
            proc = _run_cli(["--project", str(repo), "--base", str(base), "--head", str(head), "--json"])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(proc.stdout)
            self.assertEqual(data["status"], "ok")
            self.assertFalse(data["blocking"])
            self.assertEqual(data["reports"]["base"]["format"], "coverage-py")
            self.assertEqual(data["reports"]["head"]["format"], "coverage-py")
            self.assertEqual(data["reports"]["junit"]["status"], "omitted")
            self.assertIn("junit_optional_omitted", _finding_ids(data))
            self.assertFalse(data["completeness_guaranteed"])

    def test_valid_pair_with_junit_and_deterministic_json(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            base = repo / "base.json"
            head = repo / "head.json"
            junit = repo / "junit.xml"
            base.write_text(_cov_json({"src/app.py": [1]}), encoding="utf-8")
            head.write_text(_cov_json({"src/app.py": [1, 2]}), encoding="utf-8")
            junit.write_text(_junit_xml(passed=2), encoding="utf-8")
            args = ["--project", str(repo), "--base", str(base), "--head", str(head), "--junit", str(junit), "--json"]
            p1 = _run_cli(args)
            p2 = _run_cli(args)
            self.assertEqual(p1.returncode, 0, p1.stderr)
            self.assertEqual(p1.stdout, p2.stdout)
            data = json.loads(p1.stdout)
            self.assertEqual(data["reports"]["junit"]["format"], "junit")
            self.assertEqual(data["reports"]["junit"]["status"], "readable")

    def test_missing_baseline_warning(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            head = Path(td) / "head.json"
            head.write_text(_cov_json({"src/app.py": [1]}), encoding="utf-8")
            proc = _run_cli(["--head", str(head), "--json"])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(proc.stdout)
            f = _finding_by_id(data, "missing_baseline")
            self.assertEqual(f["severity"], "warning")
            self.assertEqual(f["basis"], "observed_fact")

    def test_missing_explicit_baseline_file_blocking(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            missing = Path(td) / "does-not-exist.json"
            proc = _run_cli(["--base", str(missing), "--json"])
            self.assertEqual(proc.returncode, 1)
            data = json.loads(proc.stdout)
            self.assertTrue(data["blocking"])
            self.assertIn("missing_base_file", _finding_ids(data))

    def test_missing_explicit_junit_blocking(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            missing = Path(td) / "missing-junit.xml"
            proc = _run_cli(["--junit", str(missing), "--json"])
            self.assertEqual(proc.returncode, 1)
            data = json.loads(proc.stdout)
            self.assertIn("missing_junit_file", _finding_ids(data))

    def test_wrong_format_plain_text_and_html(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            txt = Path(td) / "notes.txt"
            txt.write_text("hello world not a report\n", encoding="utf-8")
            p1 = _run_cli(["--head", str(txt), "--json"])
            self.assertEqual(p1.returncode, 1)
            self.assertIn("wrong_report_format_head", _finding_ids(json.loads(p1.stdout)))

            html = Path(td) / "index.html"
            html.write_text("<!DOCTYPE html><html><body>Coverage 90%</body></html>", encoding="utf-8")
            p2 = _run_cli(["--head", str(html), "--json"])
            self.assertEqual(p2.returncode, 1)
            self.assertIn("wrong_format_html_head", _finding_ids(json.loads(p2.stdout)))

    def test_misnamed_extension_detected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bad_ext = Path(td) / "coverage.json"
            bad_ext.write_text("TN:\nSF:src/app.js\nDA:1,1\nLF:1\nLH:1\nend_of_record\n", encoding="utf-8")
            proc = _run_cli(["--head", str(bad_ext), "--json"])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(proc.stdout)
            self.assertEqual(data["reports"]["head"]["format"], "lcov")
            f = _finding_by_id(data, "misnamed_extension_head")
            self.assertEqual(f["basis"], "observed_fact")
            self.assertEqual(f["severity"], "warning")

    def test_empty_report_file_blocking(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            empty = Path(td) / "empty.json"
            empty.write_bytes(b"")
            proc = _run_cli(["--head", str(empty), "--json"])
            self.assertEqual(proc.returncode, 1)
            self.assertIn("empty_report_head", _finding_ids(json.loads(proc.stdout)))

    def test_binary_sqlite_coverage_unsupported(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / ".coverage"
            db.write_bytes(b"SQLite format 3\x00" + b"\x00" * 64)
            proc = _run_cli(["--head", str(db), "--json"])
            self.assertEqual(proc.returncode, 1)
            f = _finding_by_id(json.loads(proc.stdout), "unsupported_coverage_sqlite_head")
            self.assertIn("coverage json", f["remediation"])

    def test_binary_garbage_unsupported(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            blob = Path(td) / "cov.bin"
            blob.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\xff\xfe")
            proc = _run_cli(["--head", str(blob), "--json"])
            self.assertEqual(proc.returncode, 1)
            self.assertIn("binary_garbage_head", _finding_ids(json.loads(proc.stdout)))

    def test_v8_raw_json_unsupported(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            v8 = Path(td) / "v8.json"
            v8.write_text(json.dumps({
                "result": [{
                    "scriptId": "1",
                    "url": "file:///app.js",
                    "functions": [{"functionName": "f", "ranges": [{"startOffset": 0, "endOffset": 10, "count": 1}]}],
                }]
            }), encoding="utf-8")
            proc = _run_cli(["--head", str(v8), "--json"])
            self.assertEqual(proc.returncode, 1)
            f = _finding_by_id(json.loads(proc.stdout), "unsupported_v8_json_head")
            self.assertEqual(f["basis"], "observed_fact")
            self.assertIn("LCOV", f["remediation"])

    def test_istanbul_summary_json_unsupported(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ist = Path(td) / "coverage-summary.json"
            ist.write_text(json.dumps({
                "total": {
                    "lines": {"total": 10, "covered": 8, "skipped": 0, "pct": 80},
                    "statements": {"total": 10, "covered": 8, "skipped": 0, "pct": 80},
                }
            }), encoding="utf-8")
            proc = _run_cli(["--head", str(ist), "--json"])
            self.assertEqual(proc.returncode, 1)
            self.assertIn("unsupported_istanbul_summary_head", _finding_ids(json.loads(proc.stdout)))

    def test_jacoco_xml_requires_diff_guidance(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            jac = Path(td) / "jacoco.xml"
            jac.write_text(
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<!DOCTYPE report PUBLIC "-//JACOCO//DTD Report 1.1//EN" "report.dtd">'
                '<report name="demo"><package name="p"><sourcefile name="A.java">'
                '<line nr="1" mi="0" ci="1" mb="0" cb="0"/></sourcefile></package></report>',
                encoding="utf-8",
            )
            proc = _run_cli(["--head", str(jac), "--json"])
            self.assertEqual(proc.returncode, 1)
            f = _finding_by_id(json.loads(proc.stdout), "jacoco_requires_diff_head")
            self.assertIn("--format jacoco --diff", f["remediation"])

    def test_coverlet_and_opencover_reuse_guidance(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            coverlet = Path(td) / "coverlet.json"
            coverlet.write_text(json.dumps({
                "sample.dll": {"src/App.cs": {"App": {"System.Void App::Run()": {"Lines": {"1": 1}, "Branches": []}}}}
            }), encoding="utf-8")
            p1 = _run_cli(["--head", str(coverlet), "--json"])
            self.assertEqual(p1.returncode, 1)
            f1 = _finding_by_id(json.loads(p1.stdout), "unsupported_json_producer_head")
            self.assertIn("Coverlet JSON", f1["message"])

            oc = Path(td) / "opencover.xml"
            oc.write_text('<?xml version="1.0"?><CoverageSession><Summary/><Modules/></CoverageSession>', encoding="utf-8")
            p2 = _run_cli(["--head", str(oc), "--json"])
            self.assertEqual(p2.returncode, 1)
            self.assertIn("unsupported_opencover_xml_head", _finding_ids(json.loads(p2.stdout)))

    def test_incompatible_report_formats_blocking(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "base.out"
            head = Path(td) / "head.json"
            base.write_text("mode: set\nexample.com/a.go:1.1,2.2 1 1\n", encoding="utf-8")
            head.write_text(_cov_json({"src/app.py": [1]}), encoding="utf-8")
            proc = _run_cli(["--base", str(base), "--head", str(head), "--json"])
            self.assertEqual(proc.returncode, 1)
            self.assertIn("incompatible_report_formats", _finding_ids(json.loads(proc.stdout)))

    def test_stale_report_vs_source_heuristic(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            src = repo / "app.py"
            src.write_text("x = 1\n", encoding="utf-8")
            head = repo / "head.json"
            head.write_text(_cov_json({"app.py": [1]}), encoding="utf-8")
            now = int(time.time())
            os.utime(head, (now - 120, now - 120))
            os.utime(src, (now, now))
            proc = _run_cli(["--project", str(repo), "--head", str(head), "--json"])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            f = _finding_by_id(json.loads(proc.stdout), "stale_report_vs_source_head")
            self.assertEqual(f["basis"], "heuristic_inference")
            self.assertEqual(f["severity"], "warning")

    def test_stale_report_vs_head_commit_heuristic(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            commit_epoch = int(time.time()) - 60
            _git_init_commit(repo, "app.py", commit_epoch=commit_epoch)
            head = repo / "head.json"
            head.write_text(_cov_json({"app.py": [1]}), encoding="utf-8")
            os.utime(head, (commit_epoch - 300, commit_epoch - 300))
            os.utime(repo / "app.py", (commit_epoch - 400, commit_epoch - 400))
            proc = _run_cli(["--project", str(repo), "--head", str(head), "--json"])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            f = _finding_by_id(json.loads(proc.stdout), "stale_report_vs_head_head")
            self.assertEqual(f["basis"], "heuristic_inference")

    def test_path_mapping_windows_backslashes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "base.json"
            head = Path(td) / "head.json"
            base.write_text(_cov_json({"src\\app.py": [1]}), encoding="utf-8")
            head.write_text(_cov_json({"src/app.py": [1]}), encoding="utf-8")
            proc = _run_cli(["--base", str(base), "--head", str(head), "--json"])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(proc.stdout)
            f = _finding_by_id(data, "path_mapping_backslash")
            self.assertEqual(f["basis"], "observed_fact")
            self.assertIn("--normalize-separators", f["remediation"])

    def test_path_mapping_case_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "base.json"
            head = Path(td) / "head.json"
            base.write_text(_cov_json({"src/App.py": [1]}), encoding="utf-8")
            head.write_text(_cov_json({"src/app.py": [1]}), encoding="utf-8")
            proc = _run_cli(["--base", str(base), "--head", str(head), "--json"])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            f = _finding_by_id(json.loads(proc.stdout), "path_mapping_case_mismatch")
            self.assertEqual(f["basis"], "observed_fact")

    def test_path_mapping_prefix_mismatch_and_bad_report_root(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "base.json"
            head = Path(td) / "head.json"
            base.write_text(_cov_json({"old_ci/src/app.py": [1]}), encoding="utf-8")
            head.write_text(_cov_json({"new_ci/src/app.py": [1]}), encoding="utf-8")
            p1 = _run_cli(["--base", str(base), "--head", str(head), "--json"])
            self.assertEqual(p1.returncode, 0, p1.stderr)
            d1 = json.loads(p1.stdout)
            self.assertEqual(_finding_by_id(d1, "zero_path_overlap")["basis"], "observed_fact")
            self.assertEqual(_finding_by_id(d1, "path_mapping_prefix_mismatch")["basis"], "heuristic_inference")

            p2 = _run_cli([
                "--base", str(base),
                "--head", str(head),
                "--base-report-root", "nonexistent/prefix",
                "--json",
            ])
            self.assertEqual(p2.returncode, 1)
            self.assertIn("bad_base_report_root", _finding_ids(json.loads(p2.stdout)))

    def test_path_mapping_nested_repo_prefix_vs_project(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            (repo / "src").mkdir()
            (repo / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
            base = repo / "base.json"
            head = repo / "head.json"
            base.write_text(_cov_json({"nested/src/app.py": [1]}), encoding="utf-8")
            head.write_text(_cov_json({"nested/src/app.py": [1]}), encoding="utf-8")
            proc = _run_cli(["--project", str(repo), "--base", str(base), "--head", str(head), "--json"])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            f = _finding_by_id(json.loads(proc.stdout), "nested_repo_prefix_mismatch")
            self.assertEqual(f["basis"], "heuristic_inference")
            self.assertIn("--head-report-root nested", f["remediation"])

    def test_spaces_and_unicode_paths(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "my repo café 日本語"
            repo.mkdir()
            base = repo / "base report é.json"
            head = repo / "head report 日本.json"
            base.write_text(_cov_json({"src/café mod.py": [1]}), encoding="utf-8")
            head.write_text(_cov_json({"src/café mod.py": [1, 2]}), encoding="utf-8")
            proc = _run_cli([
                "--project", str(repo),
                "--base", str(base),
                "--head", str(head),
                "--validate-commands",
                "--json",
            ])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(proc.stdout)
            self.assertEqual(data["summary"]["errors"], 0)
            self.assertTrue(any(r["executed"] and r["status"] == "ok" for r in data["command_validations"]))

    def test_empty_project_directory(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            empty_dir = Path(td) / "empty"
            empty_dir.mkdir()
            proc = _run_cli(["--project", str(empty_dir), "--json"])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(proc.stdout)
            self.assertTrue(data["project"]["is_empty"])
            self.assertIn("empty_project_dir", _finding_ids(data))

    def test_malformed_paths_traversal_device_and_symlink_escape(self) -> None:
        # Null byte via Python API (OS argv rejects embedded NUL before Python starts).
        import scripts.setup_doctor as sd
        res_null = sd.run_doctor(head="bad\x00path.json")
        self.assertEqual(res_null["exit_code"], 1)
        self.assertIn("null_byte_path_head", _finding_ids(res_null))

        # Traversal '..'
        p_trav = _run_cli(["--head", "../secret.json", "--json"])
        self.assertEqual(p_trav.returncode, 1)
        self.assertIn("traversal_path_head", _finding_ids(json.loads(p_trav.stdout)))

        # Windows device namespace
        p_dev = _run_cli(["--head", r"\\?\C:\foo\cov.json", "--json"])
        self.assertEqual(p_dev.returncode, 1)
        self.assertIn("unsafe_device_path_head", _finding_ids(json.loads(p_dev.stdout)))

        # Reserved Windows device name
        p_res = _run_cli(["--head", "CON.json", "--json"])
        self.assertEqual(p_res.returncode, 1)
        self.assertIn("reserved_device_name_head", _finding_ids(json.loads(p_res.stdout)))

        # Symlink escaping --project
        with tempfile.TemporaryDirectory() as td1, tempfile.TemporaryDirectory() as td2:
            repo = Path(td1)
            outside = Path(td2) / "outside.json"
            outside.write_text(_cov_json({"a.py": [1]}), encoding="utf-8")
            link = repo / "escape.json"
            link.symlink_to(outside)
            p_sym = _run_cli(["--project", str(repo), "--head", str(link), "--json"])
            self.assertEqual(p_sym.returncode, 1)
            self.assertIn("symlink_outside_project_head", _finding_ids(json.loads(p_sym.stdout)))

    def test_report_outside_project_root_warning(self) -> None:
        with tempfile.TemporaryDirectory() as td1, tempfile.TemporaryDirectory() as td2:
            repo = Path(td1)
            (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
            outside = Path(td2) / "head.json"
            outside.write_text(_cov_json({"app.py": [1]}), encoding="utf-8")
            proc = _run_cli(["--project", str(repo), "--head", str(outside), "--json"])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            f = _finding_by_id(json.loads(proc.stdout), "report_outside_project_head")
            self.assertEqual(f["severity"], "warning")
            self.assertEqual(f["basis"], "observed_fact")

    def test_nonzero_native_exit_code_never_masked(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "base.json"
            head = Path(td) / "head.json"
            base.write_text(_cov_json({"app.py": [1]}), encoding="utf-8")
            head.write_text(_cov_json({"app.py": [1]}), encoding="utf-8")
            proc = _run_cli(["--base", str(base), "--head", str(head), "--native-exit-code", "1", "--json"])
            self.assertEqual(proc.returncode, 1)
            data = json.loads(proc.stdout)
            self.assertEqual(data["native_exit_code"], 1)
            f = _finding_by_id(data, "native_test_failed")
            self.assertEqual(f["severity"], "error")
            self.assertEqual(f["basis"], "observed_fact")

    def test_validate_commands_real_subprocess_clean_and_invalid_flag(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "base.json"
            head = Path(td) / "head.json"
            base.write_text(_cov_json({"app.py": [1]}), encoding="utf-8")
            head.write_text(_cov_json({"app.py": [1, 2]}), encoding="utf-8")

            ok_proc = _run_cli([
                "--cli", str(COVERWHY_SCRIPT),
                "--base", str(base),
                "--head", str(head),
                "--validate-commands",
                "--json",
            ])
            self.assertEqual(ok_proc.returncode, 0, ok_proc.stderr)
            ok_data = json.loads(ok_proc.stdout)
            self.assertTrue(any(r["command"].startswith("coverwhy --json --explain") and r["executed"] and r["exit_code"] == 0
                                for r in ok_data["command_validations"]))

            bad_proc = _run_cli([
                "--cli", str(COVERWHY_SCRIPT),
                "--validate-commands",
                "--check-command", f"coverwhy.py --bogus-flag {base} {head}",
                "--check-command", f"coverwhy.py --format jacoco {base} {head}",
                "--check-command", f"coverwhy.py --head-report-root src {base} {head}",
                "--json",
            ])
            self.assertEqual(bad_proc.returncode, 1)
            bad_data = json.loads(bad_proc.stdout)
            fids = _finding_ids(bad_data)
            self.assertIn("unknown_cli_flag", fids)
            self.assertIn("invalid_cli_format_combo", fids)
            self.assertIn("invalid_cli_flag_combo", fids)
            self.assertTrue(any(r["executed"] and r["exit_code"] == 2 for r in bad_data["command_validations"]))

    def test_validate_commands_skips_mutating_html_flag(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "base.json"
            head = Path(td) / "head.json"
            out_html = Path(td) / "should_not_exist.html"
            base.write_text(_cov_json({"app.py": [1]}), encoding="utf-8")
            head.write_text(_cov_json({"app.py": [1]}), encoding="utf-8")
            proc = _run_cli([
                "--validate-commands",
                "--check-command", f"coverwhy.py {base} {head} --html {out_html}",
                "--json",
            ])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertFalse(out_html.exists())
            data = json.loads(proc.stdout)
            self.assertTrue(any(r["status"] == "skipped_mutating_flag" for r in data["command_validations"]))

    def test_config_inspection_reuses_workspace_preflight(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            cfg = repo / "pyproject.toml"
            cfg.write_text('[tool.pytest.ini_options]\naddopts = "--cov=app --cov-report=xml"\n', encoding="utf-8")
            proc = _run_cli(["--project", str(repo), "--config", str(cfg), "--json"])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(proc.stdout)
            self.assertEqual(data["config"]["status"], "analyzed_static")
            self.assertIn("cobertura", data["config"]["outputs"])

    def test_non_mutation_proof(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            _git_init_commit(repo, "app.py")
            base = repo / "base.json"
            head = repo / "head.json"
            base.write_text(_cov_json({"app.py": [1]}), encoding="utf-8")
            head.write_text(_cov_json({"app.py": [1, 2]}), encoding="utf-8")
            before = _snapshot_tree(repo)
            proc = _run_cli([
                "--project", str(repo),
                "--base", str(base),
                "--head", str(head),
                "--validate-commands",
                "--json",
            ])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            after = _snapshot_tree(repo)
            self.assertEqual(before, after)

    def test_redaction_strips_home_and_tokens(self) -> None:
        home = os.environ.get("HOME", "/home/example")
        secret_ghp = "ghp_" + "A" * 24
        secret_cmd = f"coverwhy.py --token={secret_ghp} Bearer eyJhbGciOiJIUzI1NiJ9.abcdef"
        proc = _run_cli([
            "--project", home if Path(home).exists() else str(REPO_ROOT),
            "--check-command", secret_cmd,
            "--redact",
            "--json",
        ])
        raw = proc.stdout
        self.assertNotIn(secret_ghp, raw)
        self.assertNotIn("eyJhbGciOiJIUzI1NiJ9", raw)
        if Path(home).exists() and len(home) > 1:
            self.assertNotIn(home, raw)
        self.assertIn("<REDACTED_TOKEN>", raw)
        data = json.loads(raw)
        self.assertTrue(data["redacted"])

    def test_human_output_and_invalid_args_exit_2(self) -> None:
        proc_human = _run_cli(["--native-exit-code", "3"])
        self.assertEqual(proc_human.returncode, 1)
        self.assertIn("BLOCKED", proc_human.stdout)
        self.assertIn("[ERROR] [observed] native_test_failed", proc_human.stdout)
        self.assertIn("Completeness guaranteed: no.", proc_human.stdout)

        proc_bad = _run_cli(["--does-not-exist"])
        self.assertEqual(proc_bad.returncode, 2)

        proc_bad_int = _run_cli(["--native-exit-code", "notanint"])
        self.assertEqual(proc_bad_int.returncode, 2)

    def test_missing_explicit_cli_blocking(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            missing_cli = Path(td) / "no_such_coverwhy"
            proc = _run_cli(["--cli", str(missing_cli), "--validate-commands", "--json"])
            self.assertEqual(proc.returncode, 1)
            fids = _finding_ids(json.loads(proc.stdout))
            self.assertIn("missing_coverwhy_cli", fids)
            self.assertIn("cli_unavailable_for_validation", fids)


if __name__ == "__main__":
    unittest.main()
