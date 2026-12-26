import hashlib
import http.server
import importlib.util
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Tuple

import baseline

ROOT = Path(__file__).parent
CLI = [sys.executable, "-I", str(ROOT / "baseline.py")]
COVERWHY_CLI = [sys.executable, str(ROOT / "coverwhy.py")]
GO_BASE = ROOT / "examples/base.out"
PY_BASE = ROOT / "examples/python-base.json"
PY_HEAD = ROOT / "examples/python-head.json"
HAS_COVERAGE = importlib.util.find_spec("coverage") is not None
HAS_GO = shutil.which("go") is not None

COMMIT_A = "a" * 40
COMMIT_B = "b" * 40
TREE_A = "1" * 40
TREE_B = "2" * 40
REPO = "acme/widget"


def _make_bundle_zip(bundle_dir: Path, *, extra_entries: Dict[str, bytes] = None, symlink_name: str = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for child in sorted(bundle_dir.iterdir()):
            if child.is_file():
                zf.write(child, arcname=child.name)
        for name, data in (extra_entries or {}).items():
            zf.writestr(name, data)
        if symlink_name:
            info = zipfile.ZipInfo(symlink_name)
            info.create_system = 3
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(info, "target")
    return buf.getvalue()


class _MockGitHubServer:
    """Two-port local HTTP server mimicking GitHub API + cross-origin blob redirect."""

    def __init__(self, listing_fn, zip_bytes: bytes = b""):
        self.listing_fn = listing_fn
        self.zip_bytes = zip_bytes
        self.api_auth_seen = []
        self.blob_auth_seen = []

        parent = self

        class BlobHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                parent.blob_auth_seen.append(self.headers.get("Authorization"))
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Length", str(len(parent.zip_bytes)))
                self.end_headers()
                self.wfile.write(parent.zip_bytes)

            def log_message(self, fmt, *args):
                pass

        class ApiHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                parent.api_auth_seen.append(self.headers.get("Authorization"))
                if self.path.startswith("/repos/") and "/actions/artifacts?" in self.path:
                    code, body = parent.listing_fn(self.path, self.headers.get("Authorization"))
                    raw = json.dumps(body).encode("utf-8")
                    self.send_response(code)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                elif self.path.startswith("/download/"):
                    status, target = parent.listing_fn(self.path, self.headers.get("Authorization"))
                    if status == 302:
                        self.send_response(302)
                        self.send_header("Location", target)
                        self.end_headers()
                    else:
                        raw = json.dumps({"message": "denied"}).encode("utf-8")
                        self.send_response(status)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(raw)))
                        self.end_headers()
                        self.wfile.write(raw)
                else:
                    self.send_response(404)
                    self.end_headers()

            def log_message(self, fmt, *args):
                pass

        self.blob_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), BlobHandler)
        self.api_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), ApiHandler)
        self.blob_url = f"http://127.0.0.1:{self.blob_srv.server_port}/bundle.zip"
        self.api_base = f"http://127.0.0.1:{self.api_srv.server_port}"
        self._threads = [
            threading.Thread(target=self.blob_srv.serve_forever, daemon=True),
            threading.Thread(target=self.api_srv.serve_forever, daemon=True),
        ]

    def __enter__(self):
        for t in self._threads:
            t.start()
        return self

    def __exit__(self, *exc):
        self.api_srv.shutdown()
        self.blob_srv.shutdown()
        self.api_srv.server_close()
        self.blob_srv.server_close()


class BaselineTests(unittest.TestCase):
    def _create_sample_bundle(
        self,
        tmp: Path,
        report: Path = GO_BASE,
        *,
        commit_sha: str = COMMIT_A,
        tree_sha: str = TREE_A,
        fmt: str = "go",
        branch: str = "main",
        workflow: str = "Save Go coverage baseline",
        toolchain: str = "go1.24.3",
        test_command: str = "go test -coverprofile=base.out ./...",
        created_at: datetime = None,
    ) -> Tuple[Path, dict]:
        bundle_dir = tmp / "bundle"
        manifest = baseline.create_baseline_manifest(
            report_path=report,
            manifest_path=bundle_dir / "manifest.json",
            commit_sha=commit_sha,
            tree_sha=tree_sha,
            repository=REPO,
            branch=branch,
            workflow=workflow,
            run_id="42",
            run_attempt="1",
            fmt=fmt,
            toolchain=toolchain,
            test_command=test_command,
            copy_report_to_dir=bundle_dir,
            now=created_at or datetime.now(timezone.utc),
        )
        return bundle_dir, manifest

    def _fetch_sample_artifact(self, root: Path, dest: Path) -> dict:
        bundle_dir, manifest = self._create_sample_bundle(root / "source")
        valid_zip = _make_bundle_zip(bundle_dir)

        def listing(path, auth):
            if "/actions/artifacts?" in path:
                return 200, {
                    "artifacts": [{
                        "id": 111, "name": manifest["artifact_name"], "expired": False,
                        "created_at": manifest["created_at"],
                        "archive_download_url": f"{srv.api_base}/download/111",
                        "workflow_run": {"id": 42, "head_sha": COMMIT_A, "head_branch": "main",
                                         "repository_id": 100, "head_repository_id": 100},
                    }]
                }
            return 302, srv.blob_url

        with _MockGitHubServer(listing, valid_zip) as srv:
            return baseline.fetch_github_artifact(
                repository=REPO, expected_commit=COMMIT_A, expected_format="go",
                expected_config_hash=manifest["config_hash"], expected_branch="main",
                dest_dir=dest, api_base=srv.api_base, allow_insecure_http=True,
            )

    def test_config_hash_determinism_and_sensitivity(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "go.mod"
            cfg.write_text("module example.org/a\ngo 1.24\n", encoding="utf-8")
            h1, _ = baseline.compute_config_hash(
                fmt="go",
                toolchain="go1.24.3",
                test_command="go test  -coverprofile=base.out  ./...",
                config_files=[cfg],
                config_root=Path(tmp),
                exclude=["*_gen.go", "*.pb.go"],
                extra={"tags": "unit"},
            )
            h2, _ = baseline.compute_config_hash(
                fmt="go",
                toolchain="go1.24.3",
                test_command="go test -coverprofile=base.out ./...",
                config_files=[cfg],
                config_root=Path(tmp),
                exclude=["*.pb.go", "*_gen.go"],
                extra={"tags": "unit"},
            )
            self.assertEqual(h1, h2)

            # Mutating toolchain, flags, exclude, or config file MUST change hash
            h_tc, _ = baseline.compute_config_hash(
                fmt="go", toolchain="go1.23.0",
                test_command="go test -coverprofile=base.out ./...",
                config_files=[cfg], config_root=Path(tmp),
                exclude=["*.pb.go", "*_gen.go"], extra={"tags": "unit"},
            )
            h_cmd, _ = baseline.compute_config_hash(
                fmt="go", toolchain="go1.24.3",
                test_command="go test -race -coverprofile=base.out ./...",
                config_files=[cfg], config_root=Path(tmp),
                exclude=["*.pb.go", "*_gen.go"], extra={"tags": "unit"},
            )
            cfg.write_text("module example.org/a\ngo 1.23\n", encoding="utf-8")
            h_cfg, _ = baseline.compute_config_hash(
                fmt="go", toolchain="go1.24.3",
                test_command="go test -coverprofile=base.out ./...",
                config_files=[cfg], config_root=Path(tmp),
                exclude=["*.pb.go", "*_gen.go"], extra={"tags": "unit"},
            )
            self.assertNotEqual(h1, h_tc)
            self.assertNotEqual(h1, h_cmd)
            self.assertNotEqual(h1, h_cfg)

            # Missing config file & non-40-hex commit rejected
            with self.assertRaises(ValueError):
                baseline.compute_config_hash(
                    fmt="go", toolchain="go1.24.3", test_command="go test ./...",
                    config_files=[Path(tmp) / "missing.mod"],
                )
            for bad_sha in ("main", "HEAD", "abc1234", "z" * 40):
                with self.assertRaises(ValueError):
                    baseline.build_cache_key("go", h1, bad_sha)

    def test_config_hash_preserves_shell_argument_identity(self):
        def fingerprint(command):
            return baseline.compute_config_hash(
                fmt="go", toolchain="go1.24.3", test_command=command,
            )[0]

        # Real Bash argument boundaries: the two quoted values differ, even
        # though a whitespace split and join collapses them into one string.
        pairs = [
            ('printf "%s" "a  b"', 'printf "%s" "a b"'),
            ('printf "%s" a\\  b', 'printf "%s" a\\ b'),
            ('printf "%s" a\nb', 'printf "%s" a b'),
            ('printf "%s" a\u00a0b', 'printf "%s" a b'),
            ('printf "%s" "a b"', 'printf "%s" a b'),
        ]
        for left, right in pairs:
            with self.subTest(left=left, right=right):
                self.assertNotEqual(fingerprint(left), fingerprint(right))
                self.assertEqual(fingerprint(left), fingerprint(left))
        self.assertEqual(
            fingerprint("go test -coverprofile=base.out ./..."),
            fingerprint("  go\ttest  -coverprofile=base.out  ./...  "),
        )

    def test_config_hash_preserves_toolchain_and_extra_values(self):
        def fingerprint(toolchain, extra):
            return baseline.compute_config_hash(
                fmt="coverage-py", toolchain=toolchain, test_command="coverage run -m pytest",
                extra=extra,
            )[0]

        with self.subTest(field="toolchain"):
            self.assertNotEqual(
                fingerprint("python 3.12  vendor", {}), fingerprint("python 3.12 vendor", {}),
            )
        with self.subTest(field="extra"):
            first = baseline._parse_kv_pairs(["env= value "])
            second = baseline._parse_kv_pairs(["env=value"])
            self.assertNotEqual(fingerprint("python3.12", first), fingerprint("python3.12", second))
            self.assertEqual(first, {"env": " value "})
        self.assertEqual(
            fingerprint("python3.12", {"env": "A", "deps": "B"}),
            fingerprint("python3.12", {"deps": "B", "env": "A"}),
        )

    def test_full_identity_and_versioned_cache_artifact_names(self):
        first, second = "a" * 12 + "1" * 52, "a" * 12 + "2" * 52
        for build in (baseline.build_cache_key, baseline.build_artifact_name):
            with self.subTest(build=build.__name__):
                name = build("go", first, COMMIT_A)
                self.assertNotEqual(name, build("go", second, COMMIT_A))
                self.assertIn("baseline-v2-", name)
                self.assertIn(first, name)

    def test_legacy_config_identity_bundle_rejected_without_expected_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundle, manifest = self._create_sample_bundle(Path(tmp))
            manifest["schema_version"] = 1
            (bundle / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            result = baseline.verify_baseline(
                manifest_path=bundle / "manifest.json",
                expected_commit=COMMIT_A, expected_repo=REPO,
            )
            self.assertFalse(result["verified"])
            self.assertIsNone(result["report_path"])
            self.assertIn("regenerate", " ".join(result["reasons"]))

    def test_changed_command_cannot_reuse_baseline(self):
        with tempfile.TemporaryDirectory() as tmp:
            left, right = 'go test -run "a  b" ./...', 'go test -run "a b" ./...'
            bundle, manifest = self._create_sample_bundle(Path(tmp), test_command=left)
            right_hash, _ = baseline.compute_config_hash(
                fmt="go", toolchain="go1.24.3", test_command=right,
            )
            # Exercise the actual verifier, not only the hash helper.
            good = baseline.verify_baseline(
                manifest_path=bundle / "manifest.json", expected_commit=COMMIT_A,
                expected_repo=REPO, expected_config_hash=manifest["config_hash"],
            )
            bad = baseline.verify_baseline(
                manifest_path=bundle / "manifest.json", expected_commit=COMMIT_A,
                expected_repo=REPO, expected_config_hash=right_hash,
            )
            self.assertTrue(good["verified"])
            self.assertFalse(bad["verified"])
            self.assertEqual(bad["status"], "mismatch")
            self.assertIsNone(bad["report_path"])

    def test_cli_legacy_pipe_preserves_create_and_verify_with_unicode_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "東京"
            folder.mkdir()
            report = folder / "base.out"
            manifest = folder / "manifest.json"
            report.write_bytes(GO_BASE.read_bytes())
            cli = [sys.executable, "-B", str(ROOT / "baseline.py")]
            create = ["create", "--report", str(report), "--manifest", str(manifest),
                      "--commit-sha", COMMIT_A, "--tree-sha", TREE_A, "--repository", REPO,
                      "--toolchain", "go", "--test-command", "go test"]
            verify = ["verify", "--manifest", str(manifest), "--expected-commit", COMMIT_A,
                      "--expected-repo", REPO]
            for encoding, display in (
                ("cp1252:surrogateescape", b"\\u6771\\u4eac"),
                ("cp1252:replace", b"??"),
                ("utf-8:surrogateescape", "東京".encode("utf-8")),
            ):
                with self.subTest(encoding=encoding):
                    env = dict(os.environ, PYTHONIOENCODING=encoding,
                               GITHUB_OUTPUT=str(folder / "step-output"))
                    for args in (create, verify):
                        step = subprocess.run(cli + args, capture_output=True, env=env, timeout=30)
                        self.assertEqual(step.returncode, 0, step.stderr)
                        self.assertIn(display, step.stdout)
                    raw = subprocess.run(cli + verify + ["--json"], capture_output=True, env=env, timeout=30)
                    self.assertEqual(raw.returncode, 0, raw.stderr)
                    data = json.loads(raw.stdout)
                    self.assertTrue(data["verified"])
                    self.assertEqual(Path(data["report_path"]).resolve(), report.resolve())

    def test_create_and_verify_go_and_python_happy_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            go_dir, go_m = self._create_sample_bundle(t / "go", GO_BASE, fmt="go")
            res_go = baseline.verify_baseline(
                manifest_path=go_dir / "manifest.json",
                expected_commit=COMMIT_A,
                expected_repo=REPO,
                expected_tree=TREE_A,
                expected_format="go",
                expected_metric="statement-coverage",
                expected_config_hash=go_m["config_hash"],
                expected_branch="main",
                expected_workflow="Save Go coverage baseline",
            )
            self.assertTrue(res_go["verified"])
            self.assertEqual(res_go["status"], "ok")

            py_dir, py_m = self._create_sample_bundle(
                t / "py", PY_BASE, fmt="coverage-py", toolchain="python3.12+coverage7.18.0",
                test_command="coverage run -m pytest && coverage json -o base.json",
                workflow="Save Python coverage baseline",
            )
            self.assertEqual(py_m["metric"], "executable-line-coverage")
            self.assertEqual(py_m["unit"], "executable lines")
            res_py = baseline.verify_baseline(
                manifest_path=py_dir / "manifest.json",
                expected_commit=COMMIT_A,
                expected_repo=REPO,
                expected_tree=TREE_A,
                expected_format="coverage-py",
                expected_metric="executable-line-coverage",
                expected_config_hash=py_m["config_hash"],
            )
            self.assertTrue(res_py["verified"])
            self.assertEqual(res_py["status"], "ok")

            # Verify CLI writes GITHUB_OUTPUT cleanly
            gh_out = t / "gh_output"
            env = {**os.environ, "GITHUB_OUTPUT": str(gh_out)}
            r = subprocess.run(
                CLI + [
                    "verify", "--manifest", str(go_dir / "manifest.json"),
                    "--expected-commit", COMMIT_A, "--expected-repo", REPO,
                    "--expected-format", "go", "--expected-config-hash", go_m["config_hash"],
                ],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            out_txt = gh_out.read_text(encoding="utf-8")
            self.assertIn("verified=true", out_txt)
            self.assertIn("needs_fallback=false", out_txt)
            self.assertIn("status=ok", out_txt)

    def test_refuses_failed_tests_on_create_and_verify(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            with self.assertRaises(baseline.BaselineError) as ctx:
                baseline.create_baseline_manifest(
                    report_path=GO_BASE,
                    manifest_path=t / "manifest.json",
                    commit_sha=COMMIT_A,
                    repository=REPO,
                    toolchain="go1.24.3",
                    test_command="go test ./...",
                    test_status="failed",
                )
            self.assertEqual(ctx.exception.status, "failed_tests")

            # Tampered manifest claiming failed test run must also be rejected on verify
            bundle_dir, manifest = self._create_sample_bundle(t)
            manifest["test_status"] = "failed"
            (bundle_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            res = baseline.verify_baseline(
                manifest_path=bundle_dir / "manifest.json",
                expected_commit=COMMIT_A, expected_repo=REPO,
            )
            self.assertFalse(res["verified"])
            self.assertEqual(res["status"], "failed_tests")

    def test_negative_missing_stale_corrupt_symlink_and_mismatches(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)

            # Missing manifest + fallback CLI behavior
            res_missing = baseline.verify_baseline(
                manifest_path=t / "nope" / "manifest.json",
                expected_commit=COMMIT_A, expected_repo=REPO,
            )
            self.assertEqual((res_missing["verified"], res_missing["status"]), (False, "missing"))
            strict_cli = subprocess.run(
                CLI + ["verify", "--manifest", str(t / "nope/manifest.json"),
                       "--expected-commit", COMMIT_A, "--expected-repo", REPO],
                capture_output=True, text=True,
            )
            self.assertEqual(strict_cli.returncode, 1)

            gh_out = t / "gh_out_fb"
            fb_cli = subprocess.run(
                CLI + ["verify", "--manifest", str(t / "nope/manifest.json"),
                       "--expected-commit", COMMIT_A, "--expected-repo", REPO, "--emit-fallback-output"],
                env={**os.environ, "GITHUB_OUTPUT": str(gh_out)}, capture_output=True, text=True,
            )
            self.assertEqual(fb_cli.returncode, 0, fb_cli.stderr)
            self.assertIn("verified=false", gh_out.read_text(encoding="utf-8"))
            self.assertIn("needs_fallback=true", gh_out.read_text(encoding="utf-8"))
            self.assertIn("::warning", fb_cli.stdout)

            # Stale manifest (20 days old vs max_age_days=14)
            old_ts = datetime.now(timezone.utc) - timedelta(days=20)
            old_dir, old_m = self._create_sample_bundle(t / "stale", created_at=old_ts)
            res_stale = baseline.verify_baseline(
                manifest_path=old_dir / "manifest.json",
                expected_commit=COMMIT_A, expected_repo=REPO, max_age_days=14,
            )
            self.assertEqual((res_stale["verified"], res_stale["status"]), (False, "stale"))

            # Future clock skew > 5 min rejected
            future_ts = datetime.now(timezone.utc) + timedelta(hours=2)
            fut_dir, _ = self._create_sample_bundle(t / "future", created_at=future_ts)
            self.assertEqual(
                baseline.verify_baseline(
                    manifest_path=fut_dir / "manifest.json",
                    expected_commit=COMMIT_A, expected_repo=REPO,
                )["status"],
                "stale",
            )

            # Mismatches: wrong commit, tree, repo, format, metric, config_hash, branch, workflow
            good_dir, good_m = self._create_sample_bundle(t / "good")
            for label, kwargs in (
                ("wrong_commit", {"expected_commit": COMMIT_B}),
                ("wrong_tree", {"expected_commit": COMMIT_A, "expected_tree": TREE_B}),
                ("wrong_repo", {"expected_commit": COMMIT_A, "expected_repo": "other/repo"}),
                ("wrong_format", {"expected_commit": COMMIT_A, "expected_format": "coverage-py"}),
                ("wrong_metric", {"expected_commit": COMMIT_A, "expected_metric": "branch-coverage"}),
                ("wrong_config", {"expected_commit": COMMIT_A, "expected_config_hash": "f" * 64}),
                ("wrong_branch", {"expected_commit": COMMIT_A, "expected_branch": "release"}),
                ("wrong_workflow", {"expected_commit": COMMIT_A, "expected_workflow": "Other WF"}),
            ):
                with self.subTest(case=label):
                    kw = {"manifest_path": good_dir / "manifest.json", "expected_repo": REPO}
                    kw.update(kwargs)
                    r = baseline.verify_baseline(**kw)
                    self.assertFalse(r["verified"], label)
                    self.assertEqual(r["status"], "mismatch", (label, r))

            # Tampered report content (SHA-256 / size mismatch)
            tamper_dir, _ = self._create_sample_bundle(t / "tamper")
            (tamper_dir / "report.out").write_text("mode: set\na.go:1.1,2.2 1 1\n", encoding="utf-8")
            self.assertEqual(
                baseline.verify_baseline(
                    manifest_path=tamper_dir / "manifest.json",
                    expected_commit=COMMIT_A, expected_repo=REPO,
                )["status"],
                "corrupt",
            )

            # Duplicate key / NaN / unsafe report_file path in manifest
            bad_m = t / "bad_m"
            bad_m.mkdir()
            (bad_m / "manifest.json").write_text('{"schema_version": 1, "schema_version": 1}', encoding="utf-8")
            self.assertEqual(
                baseline.verify_baseline(manifest_path=bad_m / "manifest.json", expected_commit=COMMIT_A, expected_repo=REPO)["status"],
                "corrupt",
            )
            (bad_m / "manifest.json").write_text('{"schema_version": NaN}', encoding="utf-8")
            self.assertEqual(
                baseline.verify_baseline(manifest_path=bad_m / "manifest.json", expected_commit=COMMIT_A, expected_repo=REPO)["status"],
                "corrupt",
            )
            m_trav = dict(good_m)
            m_trav["report_file"] = "../escape.out"
            (bad_m / "manifest.json").write_text(json.dumps(m_trav), encoding="utf-8")
            self.assertEqual(
                baseline.verify_baseline(manifest_path=bad_m / "manifest.json", expected_commit=COMMIT_A, expected_repo=REPO)["status"],
                "corrupt",
            )

            # Symlink report rejected
            sym_dir, _ = self._create_sample_bundle(t / "sym")
            real_copy = t / "real.out"
            shutil.copyfile(sym_dir / "report.out", real_copy)
            (sym_dir / "report.out").unlink()
            (sym_dir / "report.out").symlink_to(real_copy)
            self.assertEqual(
                baseline.verify_baseline(manifest_path=sym_dir / "manifest.json", expected_commit=COMMIT_A, expected_repo=REPO)["status"],
                "corrupt",
            )

            # Format disagreement between manifest ("coverage-py") and actual report bytes (Go)
            swap_dir, swap_m = self._create_sample_bundle(t / "swap", report=GO_BASE, fmt="go")
            swap_m["format"] = "coverage-py"
            swap_m["language"] = "python"
            swap_m["unit"] = "executable lines"
            swap_m["metric"] = "executable-line-coverage"
            swap_m["cache_key"] = baseline.build_cache_key("coverage-py", swap_m["config_hash"], COMMIT_A)
            (swap_dir / "manifest.json").write_text(json.dumps(swap_m), encoding="utf-8")
            res_swap = baseline.verify_baseline(
                manifest_path=swap_dir / "manifest.json",
                expected_commit=COMMIT_A, expected_repo=REPO, expected_format="coverage-py",
            )
            self.assertEqual((res_swap["verified"], res_swap["status"]), (False, "mismatch"))

    def test_fetch_artifact_exact_commit_redirect_strip_auth_and_fork_denials(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            bundle_dir, manifest = self._create_sample_bundle(t / "bundle")
            valid_zip = _make_bundle_zip(bundle_dir)
            art_name = manifest["artifact_name"]
            cfg_hash = manifest["config_hash"]
            newer_art_name = baseline.build_artifact_name("go", cfg_hash, COMMIT_B)

            # 1. Exact commit selection (ignores newer "latest" artifact) + strips auth on cross-origin redirect
            def listing_ok(path, auth):
                if "/actions/artifacts?" in path:
                    return 200, {
                        "artifacts": [
                            {
                                "id": 999,
                                "name": newer_art_name,
                                "expired": False,
                                "created_at": "2026-12-23T12:00:00Z",
                                "archive_download_url": f"{srv.api_base}/download/999",
                                "workflow_run": {"id": 42, "head_sha": COMMIT_B, "head_branch": "main", "repository_id": 100, "head_repository_id": 100},
                            },
                            {
                                "id": 111,
                                "name": art_name,
                                "expired": False,
                                "created_at": "2026-12-22T12:00:00Z",
                                "archive_download_url": f"{srv.api_base}/download/111",
                                "workflow_run": {"id": 42, "head_sha": COMMIT_A, "head_branch": "main", "repository_id": 100, "head_repository_id": 100},
                            },
                        ]
                    }
                return 302, srv.blob_url

            with _MockGitHubServer(listing_ok, valid_zip) as srv:
                res = baseline.fetch_github_artifact(
                    repository=REPO,
                    expected_commit=COMMIT_A,
                    expected_format="go",
                    expected_config_hash=cfg_hash,
                    expected_branch="main",
                    dest_dir=t / "dl_ok",
                    token="ghs_test_secret",
                    api_base=srv.api_base,
                    allow_insecure_http=True,
                )
            self.assertTrue(res["verified"], res)
            self.assertEqual(res["artifact_id"], 111)
            self.assertEqual(srv.api_auth_seen[0], "Bearer ghs_test_secret")
            # Cross-origin blob host must NEVER receive Authorization header
            self.assertEqual(srv.blob_auth_seen, [None])

            # 2. Fork PR / restricted token HTTP 403 -> permission_denied (never falls back to latest)
            with _MockGitHubServer(lambda p, a: (403, {"message": "Resource not accessible"}), valid_zip) as srv:
                res_403 = baseline.fetch_github_artifact(
                    repository=REPO, expected_commit=COMMIT_A, expected_format="go",
                    expected_config_hash=cfg_hash, dest_dir=t / "dl_403",
                    token="ghs_fork_ro", api_base=srv.api_base, allow_insecure_http=True,
                )
            self.assertEqual((res_403["verified"], res_403["status"]), (False, "permission_denied"))

            # 3. Fork-origin artifact spoofing same commit SHA & branch -> mismatch
            def listing_fork_spoof(path, auth):
                if "/actions/artifacts?" in path:
                    return 200, {
                        "artifacts": [{
                            "id": 222,
                            "name": art_name,
                            "expired": False,
                            "created_at": "2026-12-23T01:00:00Z",
                            "archive_download_url": f"{srv.api_base}/download/222",
                            "workflow_run": {"id": 42, "head_sha": COMMIT_A, "head_branch": "main", "repository_id": 100, "head_repository_id": 9999},
                        }]
                    }
                return 302, srv.blob_url

            with _MockGitHubServer(listing_fork_spoof, valid_zip) as srv:
                res_spoof = baseline.fetch_github_artifact(
                    repository=REPO, expected_commit=COMMIT_A, expected_format="go",
                    expected_config_hash=cfg_hash, expected_branch="main", dest_dir=t / "dl_spoof",
                    api_base=srv.api_base, allow_insecure_http=True,
                )
            self.assertEqual((res_spoof["verified"], res_spoof["status"]), (False, "mismatch"))

            # 4. Expired artifact -> stale
            def listing_expired(path, auth):
                return 200, {
                    "artifacts": [{
                        "id": 333, "name": art_name, "expired": True,
                        "workflow_run": {"id": 42, "head_sha": COMMIT_A, "head_branch": "main", "repository_id": 100, "head_repository_id": 100},
                    }]
                }

            with _MockGitHubServer(listing_expired, valid_zip) as srv:
                res_exp = baseline.fetch_github_artifact(
                    repository=REPO, expected_commit=COMMIT_A, expected_format="go",
                    expected_config_hash=cfg_hash, dest_dir=t / "dl_exp",
                    api_base=srv.api_base, allow_insecure_http=True,
                )
            self.assertEqual((res_exp["verified"], res_exp["status"]), (False, "stale"))

            # 5. Zip-slip & symlink zip entries rejected
            evil_zip = _make_bundle_zip(bundle_dir, extra_entries={"../pwned.txt": b"boom"})
            sym_zip = _make_bundle_zip(bundle_dir, symlink_name="evil_link")
            for label, payload in (("zip_slip", evil_zip), ("zip_symlink", sym_zip), ("bad_zip", b"not-a-zip")):
                def listing_bad(path, auth):
                    if "/actions/artifacts?" in path:
                        return 200, {
                            "artifacts": [{
                                "id": 444, "name": art_name, "expired": False,
                                "created_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
                                "archive_download_url": f"{srv.api_base}/download/444",
                                "workflow_run": {"id": 42, "head_sha": COMMIT_A, "head_branch": "main", "repository_id": 100, "head_repository_id": 100},
                            }]
                        }
                    return 302, srv.blob_url

                with self.subTest(case=label):
                    with _MockGitHubServer(listing_bad, payload) as srv:
                        res_bad = baseline.fetch_github_artifact(
                            repository=REPO, expected_commit=COMMIT_A, expected_format="go",
                            expected_config_hash=cfg_hash, dest_dir=t / f"dl_{label}",
                            api_base=srv.api_base, allow_insecure_http=True,
                        )
                    self.assertEqual((res_bad["verified"], res_bad["status"]), (False, "corrupt"))

    def test_fetch_artifact_requires_manifest_run_identity(self):
        """A bundle copied from a different successful run is not this artifact's provenance."""
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            bundle, manifest = self._create_sample_bundle(t)
            payload = _make_bundle_zip(bundle)
            now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
            for run_id, expected in ((42, "ok"), (43, "mismatch"), (None, "mismatch"),
                                     (True, "mismatch"), ("42", "mismatch")):
                with self.subTest(run_id=run_id):
                    def listing(path, auth):
                        if "/actions/artifacts?" in path:
                            run = {"head_sha": COMMIT_A, "head_branch": "main",
                                   "repository_id": 100, "head_repository_id": 100}
                            if run_id is not None:
                                run["id"] = run_id
                            return 200, {"artifacts": [{
                                "id": 111, "name": manifest["artifact_name"],
                                "expired": False, "created_at": now_iso,
                                "archive_download_url": f"{srv.api_base}/download/111",
                                "workflow_run": run,
                            }]}
                        return 302, srv.blob_url

                    dest = t / f"result-{run_id!r}"
                    with _MockGitHubServer(listing, payload) as srv:
                        result = baseline.fetch_github_artifact(
                            repository=REPO, expected_commit=COMMIT_A, expected_format="go",
                            expected_config_hash=manifest["config_hash"], expected_branch="main",
                            dest_dir=dest, api_base=srv.api_base, allow_insecure_http=True,
                        )
                    self.assertEqual(result["status"], expected)
                    self.assertEqual(result["verified"], expected == "ok")
                    self.assertEqual(dest.exists(), expected == "ok")

    def test_exact_archive_allowlist_and_transactional_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for fmt, report, filename in (
                ("go", GO_BASE, "report.out"),
                ("coverage-py", PY_BASE, "report.json"),
            ):
                bundle, manifest = self._create_sample_bundle(root / fmt, report, fmt=fmt)
                raw_manifest = (bundle / "manifest.json").read_bytes()
                raw_report = (bundle / filename).read_bytes()
                pair = [("manifest.json", raw_manifest), (filename, raw_report)]
                other = "report.json" if fmt == "go" else "report.out"
                malformed = dict(manifest, report_file="extra.txt")
                invalid = {
                    "extra": pair + [("extra.txt", b"decoy")],
                    "directory": pair + [("dir/", b"")],
                    "metadata": pair + [("__MACOSX/.DS_Store", b"decoy")],
                    "dot_path": [("manifest.json", raw_manifest), ("./" + filename, raw_report)],
                    "traversal": pair + [("../decoy.txt", b"decoy")],
                    "absolute": pair + [("/decoy.txt", b"decoy")],
                    "duplicate": pair + [(filename, raw_report)],
                    "wrong_report": [("manifest.json", raw_manifest), (other, raw_report)],
                    "wrong_manifest_name": [("manifest.json", json.dumps(malformed).encode()), (filename, raw_report)],
                    "malformed_manifest": [("manifest.json", b"{"), (filename, raw_report)],
                    "missing_report": [("manifest.json", raw_manifest)],
                    "both_reports": pair + [(other, raw_report)],
                    "oversized_manifest": [("manifest.json", b"x" * (baseline.MAX_MANIFEST_BYTES + 1)), (filename, raw_report)],
                    "deep_manifest": [("manifest.json", b"[" * 2000 + b"]" * 2000), (filename, raw_report)],
                }
                for label, entries in invalid.items():
                    with self.subTest(fmt=fmt, label=label):
                        archive = root / (fmt + "-" + label + ".zip")
                        with zipfile.ZipFile(archive, "w") as zf:
                            for name, data in entries:
                                zf.writestr(name, data)
                        dest = root / (fmt + "-" + label)
                        with self.assertRaises(baseline.BaselineError):
                            baseline._safe_extract_bundle_zip(archive, dest)
                        self.assertFalse(dest.exists(), "invalid ZIP left a partially extracted bundle")
                for kind in (stat.S_IFLNK, stat.S_IFIFO):
                    with self.subTest(fmt=fmt, kind=kind):
                        archive = root / (fmt + "-special-" + str(kind) + ".zip")
                        with zipfile.ZipFile(archive, "w") as zf:
                            zf.writestr("manifest.json", raw_manifest)
                            info = zipfile.ZipInfo(filename)
                            info.create_system = 3
                            info.external_attr = (kind | 0o600) << 16
                            zf.writestr(info, raw_report)
                        dest = root / (fmt + "-special-" + str(kind))
                        with self.assertRaises(baseline.BaselineError):
                            baseline._safe_extract_bundle_zip(archive, dest)
                        self.assertFalse(dest.exists())
                archive = root / (fmt + "-valid.zip")
                archive.write_bytes(_make_bundle_zip(bundle))
                dest = root / (fmt + "-valid")
                dest.mkdir()
                self.assertEqual(baseline._safe_extract_bundle_zip(archive, dest), dest / "manifest.json")
                self.assertEqual({p.name for p in dest.iterdir()}, {"manifest.json", filename})
                self.assertEqual((dest / filename).read_bytes(), raw_report)

    def test_fetch_rejects_extra_and_wrong_identity_without_promoting(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            bundle, manifest = self._create_sample_bundle(t)
            valid_zip = _make_bundle_zip(bundle)
            def listing(path, auth):
                if "/actions/artifacts?" in path:
                    return 200, {"artifacts": [{
                        "id": 111, "name": manifest["artifact_name"], "expired": False,
                        "created_at": manifest["created_at"],
                        "archive_download_url": f"{srv.api_base}/download/111",
                        "workflow_run": {"id": 42, "head_sha": COMMIT_A, "head_branch": "main",
                                         "repository_id": 100, "head_repository_id": 100},
                    }]}
                return 302, srv.blob_url
            bad_zip = _make_bundle_zip(bundle, extra_entries={"extra.txt": b"decoy"})
            wrong = dict(manifest, commit_sha=COMMIT_B)
            (bundle / "manifest.json").write_text(json.dumps(wrong), encoding="utf-8")
            wrong_zip = _make_bundle_zip(bundle)
            (bundle / "manifest.json").write_text(
                json.dumps(dict(manifest, test_status="failed")), encoding="utf-8",
            )
            failed_zip = _make_bundle_zip(bundle)
            wrong_content = PY_BASE.read_bytes()
            (bundle / "report.out").write_bytes(wrong_content)
            (bundle / "manifest.json").write_text(json.dumps(dict(
                manifest, report_bytes=len(wrong_content),
                report_sha256=hashlib.sha256(wrong_content).hexdigest(),
            )), encoding="utf-8")
            wrong_type_zip = _make_bundle_zip(bundle)
            for label, payload, expected in (
                ("extra", bad_zip, "corrupt"), ("wrong_identity", wrong_zip, "mismatch"),
                ("failed_tests", failed_zip, "failed_tests"), ("wrong_type", wrong_type_zip, "mismatch"),
                ("valid", valid_zip, "ok"),
            ):
                with self.subTest(label=label):
                    dest = t / label
                    dest.mkdir()
                    with _MockGitHubServer(listing, payload) as srv:
                        result = baseline.fetch_github_artifact(
                            repository=REPO, expected_commit=COMMIT_A, expected_format="go",
                            expected_config_hash=manifest["config_hash"], expected_branch="main",
                            dest_dir=dest, api_base=srv.api_base, allow_insecure_http=True,
                        )
                    self.assertEqual(result["status"], expected)
                    self.assertEqual(result["verified"], expected == "ok")
                    self.assertEqual({p.name for p in dest.iterdir()},
                                     {"report.out", "manifest.json"} if expected == "ok" else set())

    def test_fetch_destination_rejects_nonempty_and_working_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            parent = root / "parent"
            cwd = parent / "work"
            cwd.mkdir(parents=True)
            nonempty = root / "old-cache"
            nonempty.mkdir()
            sentinel = nonempty / "previous.txt"
            sentinel.write_bytes(b"existing user data")
            file_dest = root / "file"
            file_dest.write_bytes(b"existing file")
            current = Path.cwd()
            try:
                os.chdir(cwd)
                # Never let the old implementation reach a network fetch or
                # recursive delete in this regression, even in disposable dirs.
                for dest in (nonempty, file_dest, Path("."), Path(".."), cwd, parent, cwd / ".."):
                    with self.subTest(dest=dest):
                        opener = mock.Mock(side_effect=AssertionError("unsafe destination reached network"))
                        result = baseline.fetch_github_artifact(
                            repository=REPO, expected_commit=COMMIT_A, expected_format="go",
                            expected_config_hash="f" * 64, dest_dir=dest, opener=opener,
                        )
                        self.assertFalse(result["verified"])
                        self.assertEqual(result["status"], "corrupt")
                        self.assertIsNone(result["report_path"])
                        opener.assert_not_called()
            finally:
                os.chdir(current)
            self.assertEqual(sentinel.read_bytes(), b"existing user data")
            self.assertEqual(file_dest.read_bytes(), b"existing file")
            self.assertTrue(cwd.is_dir())

    def test_fetch_destination_rejects_symlink_components(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            real = root / "real"
            real.mkdir()
            sentinel = real / "previous.txt"
            sentinel.write_bytes(b"existing user data")
            link = root / "link"
            dangling = root / "dangling"
            try:
                link.symlink_to(real, target_is_directory=True)
                dangling.symlink_to(root / "missing", target_is_directory=True)
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"directory symlink unavailable: {exc}")
            for dest in (link, link / "new", dangling, dangling / "new", link / ".." / "new"):
                with self.subTest(dest=dest):
                    opener = mock.Mock(side_effect=AssertionError("unsafe destination reached network"))
                    result = baseline.fetch_github_artifact(
                        repository=REPO, expected_commit=COMMIT_A, expected_format="go",
                        expected_config_hash="f" * 64, dest_dir=dest, opener=opener,
                    )
                    self.assertEqual((result["verified"], result["status"]), (False, "corrupt"))
                    self.assertIsNone(result["report_path"])
                    opener.assert_not_called()
            self.assertEqual(sentinel.read_bytes(), b"existing user data")
            self.assertTrue(link.is_symlink())
            self.assertTrue(dangling.is_symlink())
            self.assertFalse((real / "new").exists())
            self.assertFalse((root / "missing").exists())

    @unittest.skipUnless(os.name == "nt", "Windows extended-length and device namespace handling")
    def test_fetch_destination_windows_namespace_aliases_and_refusals(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            parent = root / "parent"
            cwd = parent / "work"
            cwd.mkdir(parents=True)
            ext = Path("\\\\?\\" + str(cwd))
            ext_parent = Path("\\\\?\\" + str(parent))
            ext_forward = Path("//?/" + str(cwd).replace("\\", "/"))
            self.assertEqual(baseline._destination_comparison_key(ext), baseline._destination_comparison_key(cwd))
            self.assertEqual(baseline._destination_comparison_key(ext_forward), baseline._destination_comparison_key(cwd))
            self.assertEqual(
                baseline._destination_comparison_key(Path(r"\\?\UNC\server\share\dir")),
                baseline._destination_comparison_key(Path(r"\\server\share\dir")),
            )
            self.assertEqual(
                baseline._destination_comparison_key(Path(r"\\?\C:\Users\Example")),
                baseline._destination_comparison_key(Path(r"c:\users\example")),
            )
            unsupported = (
                Path(r"\\.\C:\foo"),
                Path(r"\\.\PhysicalDrive0"),
                Path(r"\\.\pipe\coverwhy-test"),
                Path(r"\\?\GLOBALROOT\Device\HarddiskVolumeShadowCopy1\foo"),
                Path(r"\\?\Volume{01234567-89ab-cdef-0123-456789abcdef}\foo"),
                Path(r"\\?\PIPE\coverwhy-test"),
                Path(r"\\?\C:"),
                Path(r"\\?\UNC\server"),
                Path(r"\??\C:\foo"),
            )
            def fail_lstat(self, *args, **kwargs):
                raise AssertionError(f"unsupported namespace touched filesystem: {self}")
            for dest in unsupported:
                with self.subTest(dest=str(dest)):
                    opener = mock.Mock(side_effect=AssertionError("unsafe destination reached network"))
                    with mock.patch.object(Path, "lstat", fail_lstat):
                        result = baseline.fetch_github_artifact(
                            repository=REPO, expected_commit=COMMIT_A, expected_format="go",
                            expected_config_hash="f" * 64, dest_dir=dest, opener=opener,
                        )
                    self.assertFalse(result["verified"])
                    self.assertEqual(result["status"], "corrupt")
                    self.assertIsNone(result["report_path"])
                    opener.assert_not_called()
            current = Path.cwd()
            try:
                os.chdir(cwd)
                for dest in (ext, ext_forward, ext_parent):
                    with self.subTest(dest=str(dest)):
                        opener = mock.Mock(side_effect=AssertionError("unsafe destination reached network"))
                        result = baseline.fetch_github_artifact(
                            repository=REPO, expected_commit=COMMIT_A, expected_format="go",
                            expected_config_hash="f" * 64, dest_dir=dest, opener=opener,
                        )
                        self.assertFalse(result["verified"])
                        self.assertEqual(result["status"], "corrupt")
                        self.assertIsNone(result["report_path"])
                        opener.assert_not_called()
            finally:
                os.chdir(current)
            self.assertTrue(cwd.is_dir())
            self.assertEqual(list(cwd.iterdir()), [])
            # Supported extended-length paths are accepted and keep their actual I/O spelling.
            ext_dest = Path("\\\\?\\" + str(root / "extended" / "fetched"))
            result = self._fetch_sample_artifact(root, ext_dest)
            self.assertTrue(result["verified"], result)
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["report_path"], str(ext_dest / "report.out"))
            self.assertEqual({p.name for p in ext_dest.iterdir()}, {"manifest.json", "report.out"})
            self.assertEqual(Path(result["report_path"]).read_bytes(), GO_BASE.read_bytes())
            self.assertFalse(list((root / "extended").glob(".coverwhy-baseline-*")))

    def test_fetch_destination_changes_and_install_failure_are_safe(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            bundle, manifest = self._create_sample_bundle(root / "source")
            valid_zip = _make_bundle_zip(bundle)
            def listing(path, auth):
                if "/actions/artifacts?" in path:
                    return 200, {"artifacts": [{
                        "id": 111, "name": manifest["artifact_name"], "expired": False,
                        "created_at": manifest["created_at"],
                        "archive_download_url": f"{srv.api_base}/download/111",
                        "workflow_run": {"id": 42, "head_sha": COMMIT_A, "head_branch": "main",
                                         "repository_id": 100, "head_repository_id": 100},
                    }]}
                return 302, srv.blob_url

            def fetch(dest):
                with _MockGitHubServer(listing, valid_zip) as srv_arg:
                    nonlocal srv
                    srv = srv_arg
                    return baseline.fetch_github_artifact(
                        repository=REPO, expected_commit=COMMIT_A, expected_format="go",
                        expected_config_hash=manifest["config_hash"], expected_branch="main",
                        dest_dir=dest, api_base=srv.api_base, allow_insecure_http=True,
                    )
            srv = None
            # A verified artifact cannot replace a previous, valid-looking bundle.
            prior = root / "prior"
            shutil.copytree(bundle, prior)
            before = {p.name: p.read_bytes() for p in prior.iterdir()}
            self.assertEqual(fetch(prior)["status"], "corrupt")
            self.assertEqual({p.name: p.read_bytes() for p in prior.iterdir()}, before)

            target = root / "late-data"
            target.mkdir()
            verify = baseline.verify_baseline
            def add_data(*args, **kwargs):
                result = verify(*args, **kwargs)
                (target / "new.txt").write_bytes(b"arrived during verification")
                return result
            with mock.patch.object(baseline, "verify_baseline", side_effect=add_data):
                result = fetch(target)
            self.assertEqual((result["verified"], result["status"]), (False, "corrupt"))
            self.assertIsNone(result["report_path"])
            self.assertEqual((target / "new.txt").read_bytes(), b"arrived during verification")
            self.assertEqual({p.name for p in target.iterdir()}, {"new.txt"})

            target = root / "install-failure"
            target.mkdir()
            install_attr = "rename" if os.name == "nt" else "replace"
            real_install = getattr(os, install_attr)
            def fail_install(src, dst, *args, **kwargs):
                if Path(dst) == target:
                    raise OSError("simulated installation failure")
                return real_install(src, dst, *args, **kwargs)
            with mock.patch.object(baseline.os, install_attr, side_effect=fail_install):
                result = fetch(target)
            self.assertEqual((result["verified"], result["status"]), (False, "error"))
            self.assertIsNone(result["report_path"])
            self.assertTrue(target.is_dir())
            self.assertEqual(list(target.iterdir()), [])
            self.assertFalse(list(root.glob(".coverwhy-baseline-*")))

            target = root / "stage-swap"
            target.mkdir()
            displaced = root / "displaced-stage"
            def swap_staging(*args, **kwargs):
                result = verify(*args, **kwargs)
                self.assertTrue(result["verified"])
                staging_dir = kwargs["manifest_path"].parent.parent
                staging_dir.rename(displaced)
                # This test never leaves the disposable fixture directory.
                shutil.copytree(displaced, staging_dir)
                (staging_dir / "bundle" / "report.out").write_bytes(b"unverified content")
                return result
            with mock.patch.object(baseline, "verify_baseline", side_effect=swap_staging):
                result = fetch(target)
            self.assertEqual((result["verified"], result["status"]), (False, "corrupt"))
            self.assertIsNone(result["report_path"])
            self.assertEqual(list(target.iterdir()), [])
            self.assertTrue(displaced.is_dir())
            replacement_stages = list(root.glob(".coverwhy-baseline-*"))
            self.assertEqual(len(replacement_stages), 1)
            self.assertEqual((replacement_stages[0] / "bundle" / "report.out").read_bytes(), b"unverified content")

    def test_late_file_at_empty_destination_is_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            target = root / "empty-dest"
            target.mkdir()
            sentinel = b"arrived after destination checks"
            operation = "rename" if os.name == "nt" else "replace"
            real_install = getattr(os, operation)
            injected = []

            def install_with_late_file(src, dst, *args, **kwargs):
                if Path(dst) == target:
                    if target.is_dir():
                        target.rmdir()
                    target.write_bytes(sentinel)
                    injected.append(True)
                return real_install(src, dst, *args, **kwargs)

            with mock.patch.object(baseline.os, operation, side_effect=install_with_late_file):
                result = self._fetch_sample_artifact(root, target)
            self.assertEqual(injected, [True])
            self.assertFalse(result["verified"])
            self.assertEqual(result["status"], "error")
            self.assertIsNone(result["report_path"])
            self.assertTrue(target.is_file())
            self.assertEqual(target.read_bytes(), sentinel)
            self.assertEqual(list(root.glob(".coverwhy-baseline-*")), [])

    def test_late_file_at_absent_destination_is_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            target = root / "late-dest"
            sentinel = b"arrived before final install"
            operation = "rename" if os.name == "nt" else "replace"
            real_install = getattr(os, operation)
            injected = []

            def install_with_late_file(src, dst, *args, **kwargs):
                if Path(dst) == target:
                    target.write_bytes(sentinel)
                    injected.append(True)
                return real_install(src, dst, *args, **kwargs)

            with mock.patch.object(baseline.os, operation, side_effect=install_with_late_file):
                result = self._fetch_sample_artifact(root, target)
            self.assertEqual(injected, [True])
            self.assertFalse(result["verified"])
            self.assertEqual(result["status"], "error")
            self.assertIsNone(result["report_path"])
            self.assertTrue(target.is_file())
            self.assertEqual(target.read_bytes(), sentinel)
            self.assertEqual(list(root.glob(".coverwhy-baseline-*")), [])

    def test_fetch_cli_rejects_unsafe_destination_with_fallback_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            dest = root / "destination"
            dest.mkdir()
            sentinel = dest / "previous.txt"
            sentinel.write_bytes(b"keep")
            output = root / "github-output"
            cmd = CLI + [
                "fetch-artifact", "--repository", REPO, "--expected-commit", COMMIT_A,
                "--expected-format", "go", "--expected-config-hash", "f" * 64,
                "--dest-dir", str(dest), "--api-base", "https://127.0.0.1:1", "--json",
            ]
            env = dict(os.environ, GITHUB_OUTPUT=str(output))
            for fallback in (False, True):
                result = subprocess.run(
                    cmd + (["--emit-fallback-output"] if fallback else []),
                    cwd=root, env=env, capture_output=True, text=True, timeout=15,
                )
                self.assertEqual(result.returncode, 0 if fallback else 1, result.stderr)
                payload = json.loads(result.stdout)
                self.assertEqual((payload["verified"], payload["status"]), (False, "corrupt"))
                self.assertIsNone(payload["report_path"])
                self.assertIn("verified=false", output.read_text(encoding="utf-8"))
                self.assertIn("needs_fallback=true", output.read_text(encoding="utf-8"))
                self.assertIn("status=corrupt", output.read_text(encoding="utf-8"))
                self.assertEqual(sentinel.read_bytes(), b"keep")
                self.assertEqual({p.name for p in dest.iterdir()}, {"previous.txt"})

    def test_adversarial_pr7_audit_regressions(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            bundle_dir, manifest = self._create_sample_bundle(t / "bundle")
            art_name = manifest["artifact_name"]
            cfg_hash = manifest["config_hash"]

            # 1. Tampered and wrong-type artifact_name rejected
            for bad_name in ("coverwhy-baseline-go-deadbeef0000-" + COMMIT_B, 12345):
                bad_m = dict(manifest)
                bad_m["artifact_name"] = bad_name
                (bundle_dir / "manifest.json").write_text(json.dumps(bad_m), encoding="utf-8")
                res = baseline.verify_baseline(
                    manifest_path=bundle_dir / "manifest.json",
                    expected_commit=COMMIT_A, expected_repo=REPO,
                    expected_format="go", expected_config_hash=cfg_hash,
                )
                self.assertEqual((res["verified"], res["status"]), (False, "corrupt"))
            (bundle_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

            # 2. Incomplete zip cannot reuse stale report.out in non-empty dest_dir
            only_manifest_zip = t / "only_manifest.zip"
            with zipfile.ZipFile(only_manifest_zip, "w") as zf:
                zf.write(bundle_dir / "manifest.json", arcname="manifest.json")
            stale_dest = t / "stale_dest"
            stale_dest.mkdir()
            shutil.copyfile(bundle_dir / "report.out", stale_dest / "report.out")
            with self.assertRaises(baseline.BaselineError) as ctx:
                baseline._safe_extract_bundle_zip(only_manifest_zip, stale_dest)
            self.assertEqual(ctx.exception.status, "corrupt")

            def listing_valid_meta(path, auth):
                if "/actions/artifacts?" in path:
                    return 200, {
                        "artifacts": [{
                            "id": 555, "name": art_name, "expired": False,
                            "created_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
                            "archive_download_url": f"{srv.api_base}/download/555",
                            "workflow_run": {"id": 42, "head_sha": COMMIT_A, "head_branch": "main", "repository_id": 100, "head_repository_id": 100},
                        }]
                    }
                return 302, srv.blob_url

            with _MockGitHubServer(listing_valid_meta, only_manifest_zip.read_bytes()) as srv:
                res_stale_reuse = baseline.fetch_github_artifact(
                    repository=REPO, expected_commit=COMMIT_A, expected_format="go",
                    expected_config_hash=cfg_hash, expected_branch="main", dest_dir=stale_dest,
                    api_base=srv.api_base, allow_insecure_http=True,
                )
            self.assertEqual((res_stale_reuse["verified"], res_stale_reuse["status"]), (False, "corrupt"))
            self.assertEqual({p.name for p in stale_dest.iterdir()}, {"report.out"})
            self.assertEqual((stale_dest / "report.out").read_bytes(), (bundle_dir / "report.out").read_bytes())

            # 3. Duplicate member names in zip rejected
            dup_zip = t / "dup.zip"
            with zipfile.ZipFile(dup_zip, "w") as zf:
                zf.write(bundle_dir / "manifest.json", arcname="manifest.json")
                zf.write(bundle_dir / "manifest.json", arcname="manifest.json")
            with self.assertRaises(baseline.BaselineError):
                baseline._safe_extract_bundle_zip(dup_zip, t / "dup_dest")

            # 4. Cumulative zip-bomb limit enforced across entries (even with small limit override)
            bomb_zip = t / "bomb.zip"
            with zipfile.ZipFile(bomb_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("manifest.json", b"A" * 100_000)
                zf.writestr("report.out", b"B" * 100_000)
            orig_max = baseline.MAX_ARCHIVE_BYTES
            try:
                baseline.MAX_ARCHIVE_BYTES = 120_000
                with self.assertRaises(baseline.BaselineError) as bctx:
                    baseline._safe_extract_bundle_zip(bomb_zip, t / "bomb_dest")
                self.assertEqual(bctx.exception.status, "corrupt")
                # Also verify streaming total_copied guard when declared header sizes lie (0) while stream inflates 200KB
                orig_infolist = zipfile.ZipFile.infolist
                orig_open = zipfile.ZipFile.open
                class _LyingZipInfo:
                    def __init__(self, real):
                        self._real = real
                        self.file_size = 0
                    def __getattr__(self, name):
                        return getattr(self._real, name)
                def _lying_infolist(self_zf):
                    return [_LyingZipInfo(inf) for inf in orig_infolist(self_zf)]
                def _real_open(self_zf, name, mode="r", *a, **kw):
                    target = name._real if isinstance(name, _LyingZipInfo) else name
                    return orig_open(self_zf, target, mode, *a, **kw)
                zipfile.ZipFile.infolist = _lying_infolist
                zipfile.ZipFile.open = _real_open
                try:
                    with self.assertRaises(baseline.BaselineError) as sctx:
                        baseline._safe_extract_bundle_zip(bomb_zip, t / "bomb_spoof_dest")
                    self.assertEqual(sctx.exception.status, "corrupt")
                    self.assertIn("expanded beyond size limit", str(sctx.exception))
                finally:
                    zipfile.ZipFile.infolist = orig_infolist
                    zipfile.ZipFile.open = orig_open
            finally:
                baseline.MAX_ARCHIVE_BYTES = orig_max

            # 5. Symlink overwrite refusal on both report.out and manifest.json during create
            victim = t / "victim.txt"
            victim.write_text("KEEP_INTACT", encoding="utf-8")
            sym_r = t / "sym_r"
            sym_r.mkdir()
            (sym_r / "report.out").symlink_to(victim)
            with self.assertRaises(ValueError):
                baseline.create_baseline_manifest(
                    report_path=GO_BASE, manifest_path=sym_r / "manifest.json",
                    commit_sha=COMMIT_A, repository=REPO, toolchain="go1.24.3",
                    test_command="go test ./...", copy_report_to_dir=sym_r,
                )
            self.assertEqual(victim.read_text(encoding="utf-8"), "KEEP_INTACT")

            sym_m = t / "sym_m"
            sym_m.mkdir()
            (sym_m / "manifest.json").symlink_to(victim)
            with self.assertRaises(ValueError):
                baseline.create_baseline_manifest(
                    report_path=GO_BASE, manifest_path=sym_m / "manifest.json",
                    commit_sha=COMMIT_A, repository=REPO, toolchain="go1.24.3",
                    test_command="go test ./...", copy_report_to_dir=sym_m,
                )
            self.assertEqual(victim.read_text(encoding="utf-8"), "KEEP_INTACT")

            # 6. Missing repository_id / head_repository_id rejected as mismatch
            valid_zip = _make_bundle_zip(bundle_dir)
            def listing_missing_ids(path, auth):
                if "/actions/artifacts?" in path:
                    return 200, {
                        "artifacts": [{
                            "id": 666, "name": art_name, "expired": False,
                            "archive_download_url": f"{srv.api_base}/download/666",
                            "workflow_run": {"head_sha": COMMIT_A, "head_branch": "main"},
                        }]
                    }
                return 302, srv.blob_url

            with _MockGitHubServer(listing_missing_ids, valid_zip) as srv:
                res_no_id = baseline.fetch_github_artifact(
                    repository=REPO, expected_commit=COMMIT_A, expected_format="go",
                    expected_config_hash=cfg_hash, expected_branch="main", dest_dir=t / "dl_noid",
                    api_base=srv.api_base, allow_insecure_http=True,
                )
            self.assertEqual((res_no_id["verified"], res_no_id["status"]), (False, "mismatch"))

            # 7. Stale server-side artifact.created_at cannot be bypassed by fresh manifest.created_at
            old_srv_ts = (datetime.now(timezone.utc) - timedelta(days=30)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
            def listing_old_srv_ts(path, auth):
                if "/actions/artifacts?" in path:
                    return 200, {
                        "artifacts": [{
                            "id": 777, "name": art_name, "expired": False, "created_at": old_srv_ts,
                            "archive_download_url": f"{srv.api_base}/download/777",
                            "workflow_run": {"id": 42, "head_sha": COMMIT_A, "head_branch": "main", "repository_id": 100, "head_repository_id": 100},
                        }]
                    }
                return 302, srv.blob_url

            with _MockGitHubServer(listing_old_srv_ts, valid_zip) as srv:
                res_old_srv = baseline.fetch_github_artifact(
                    repository=REPO, expected_commit=COMMIT_A, expected_format="go",
                    expected_config_hash=cfg_hash, expected_branch="main", dest_dir=t / "dl_oldsrv",
                    max_age_days=14, api_base=srv.api_base, allow_insecure_http=True,
                )
            self.assertEqual((res_old_srv["verified"], res_old_srv["status"]), (False, "stale"))

            # 8. head_branch: None is rejected cleanly (not coerced to "None")
            def listing_null_branch(path, auth):
                if "/actions/artifacts?" in path:
                    return 200, {
                        "artifacts": [{
                            "id": 888, "name": art_name, "expired": False,
                            "archive_download_url": f"{srv.api_base}/download/888",
                            "workflow_run": {"id": 42, "head_sha": COMMIT_A, "head_branch": None, "repository_id": 100, "head_repository_id": 100},
                        }]
                    }
                return 302, srv.blob_url

            with _MockGitHubServer(listing_null_branch, valid_zip) as srv:
                res_null_br = baseline.fetch_github_artifact(
                    repository=REPO, expected_commit=COMMIT_A, expected_format="go",
                    expected_config_hash=cfg_hash, expected_branch="None", dest_dir=t / "dl_nullbr",
                    api_base=srv.api_base, allow_insecure_http=True,
                )
            self.assertEqual((res_null_br["verified"], res_null_br["status"]), (False, "mismatch"))

            # 9. Missing server-side created_at is rejected when max_age_days is set
            def listing_missing_created(path, auth):
                if "/actions/artifacts?" in path:
                    return 200, {
                        "artifacts": [{
                            "id": 990, "name": art_name, "expired": False,
                            "archive_download_url": f"{srv.api_base}/download/990",
                            "workflow_run": {"id": 42, "head_sha": COMMIT_A, "head_branch": "main", "repository_id": 100, "head_repository_id": 100},
                        }]
                    }
                return 302, srv.blob_url

            with _MockGitHubServer(listing_missing_created, valid_zip) as srv:
                res_no_ts = baseline.fetch_github_artifact(
                    repository=REPO, expected_commit=COMMIT_A, expected_format="go",
                    expected_config_hash=cfg_hash, expected_branch="main", dest_dir=t / "dl_nots",
                    max_age_days=14, api_base=srv.api_base, allow_insecure_http=True,
                )
            self.assertEqual((res_no_ts["verified"], res_no_ts["status"]), (False, "corrupt"))
            self.assertIn("created_at", "; ".join(res_no_ts["reasons"]))

            # 10. Cross-origin pagination Link URL is refused before sending Authorization token
            import io
            seen_urls = []
            class _FakeResp(io.BytesIO):
                def __init__(self, data, headers=None):
                    super().__init__(data)
                    self.headers = headers or {}
                def __enter__(self):
                    return self
                def __exit__(self, *exc):
                    return False

            def fake_opener_xorigin_page(req, timeout=30):
                seen_urls.append((req.full_url, req.get_header("Authorization")))
                return _FakeResp(
                    b'{"artifacts": []}',
                    headers={"Link": '<https://evil.example/steal?page=2>; rel="next"'},
                )

            res_xpage = baseline.fetch_github_artifact(
                repository=REPO, expected_commit=COMMIT_A, expected_format="go",
                expected_config_hash=cfg_hash, dest_dir=t / "dl_xpage",
                token="secret-tok", api_base="https://api.github.com", opener=fake_opener_xorigin_page,
            )
            self.assertEqual((res_xpage["verified"], res_xpage["status"]), (False, "corrupt"))
            self.assertEqual(len(seen_urls), 1)
            self.assertNotIn("evil.example", seen_urls[0][0])

            # 11. Cross-origin direct archive_download_url strips Authorization header
            now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
            dl_auth_seen = []
            def fake_opener_xorigin_dl(req, timeout=30):
                if "/actions/artifacts?" in req.full_url:
                    body = json.dumps({
                        "artifacts": [{
                            "id": 991, "name": art_name, "expired": False, "created_at": now_iso,
                            "archive_download_url": "https://blobs.example/bundle.zip",
                            "workflow_run": {"id": 42, "head_sha": COMMIT_A, "head_branch": "main", "repository_id": 100, "head_repository_id": 100},
                        }]
                    }).encode("utf-8")
                    return _FakeResp(body)
                dl_auth_seen.append(req.get_header("Authorization"))
                return _FakeResp(valid_zip)

            res_xdl = baseline.fetch_github_artifact(
                repository=REPO, expected_commit=COMMIT_A, expected_format="go",
                expected_config_hash=cfg_hash, expected_branch="main", dest_dir=t / "dl_xdl",
                token="secret-tok", api_base="https://api.github.com", opener=fake_opener_xorigin_dl,
            )
            self.assertTrue(res_xdl["verified"], res_xdl)
            self.assertEqual(dl_auth_seen, [None])

            # 12. Non-regular Unix FIFO entry in zip archive rejected
            fifo_zip_path = t / "fifo.zip"
            with zipfile.ZipFile(fifo_zip_path, "w") as zf:
                zf.writestr("manifest.json", (bundle_dir / "manifest.json").read_bytes())
                info = zipfile.ZipInfo("evil.fifo")
                info.external_attr = (stat.S_IFIFO | 0o644) << 16
                zf.writestr(info, b"")
            with self.assertRaises(baseline.BaselineError) as ctx:
                baseline._safe_extract_bundle_zip(fifo_zip_path, t / "fifo_out")
            self.assertEqual(ctx.exception.status, "corrupt")

    def test_copyable_workflows_security_invariants(self):
        workflows = [
            ROOT / "examples/cached-baseline-go-save.yml",
            ROOT / "examples/cached-baseline-go-pr.yml",
            ROOT / "examples/cached-baseline-python-save.yml",
            ROOT / "examples/cached-baseline-python-pr.yml",
        ]
        sha_pin = re.compile(r"uses:\s+[^@\s]+@([0-9a-f]{40}|<COVERWHY_COMMIT_SHA>)")
        for wf in workflows:
            text = wf.read_text(encoding="utf-8")
            code_lines = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
            code_text = "\n".join(code_lines)
            with self.subTest(workflow=wf.name):
                self.assertNotIn("pull_request_target", code_text)
                self.assertNotIn("restore-keys:", code_text)
                self.assertNotIn("pull-requests: write", code_text)
                self.assertIn("permissions:\n  contents: read", code_text)
                self.assertIn("persist-credentials: false", code_text)
                # Ensure NO raw ${{ ... }} expressions appear inside shell run: blocks
                in_run_block = False
                run_indent = 0
                for line in code_lines:
                    stripped = line.lstrip()
                    indent = len(line) - len(stripped)
                    if stripped.startswith("run:"):
                        in_run_block = stripped == "run: |" or stripped == "run: >"
                        run_indent = indent
                        self.assertNotIn("${{", stripped, f"raw expression in run line of {wf.name}: {stripped}")
                    elif in_run_block:
                        if stripped and indent <= run_indent:
                            in_run_block = False
                        else:
                            self.assertNotIn("${{", stripped, f"raw expression in shell block of {wf.name}: {stripped}")
                uses_lines = [line.strip() for line in code_lines if line.strip().startswith("- uses:") or line.strip().startswith("uses:")]
                self.assertTrue(uses_lines)
                for line in uses_lines:
                    self.assertRegex(line, sha_pin, f"unpinned action in {wf.name}: {line}")
                if wf.name.endswith("-save.yml"):
                    if re.search(r"path:\s+\.[^/\s]+", code_text):
                        self.assertIn("include-hidden-files: true", code_text,
                                      f"hidden directory upload in {wf.name} must set include-hidden-files: true")
                if wf.name.endswith("-pr.yml"):
                    # Clean restore directory and trusted baseline verification must precede PR head checkout
                    idx_clean = code_text.index("rm -rf .coverwhy-baseline")
                    idx_restore = code_text.index("actions/cache/restore@")
                    idx_verify = code_text.index("coverwhy-baseline verify")
                    idx_head_checkout = code_text.index("path: candidate")
                    self.assertLess(idx_clean, idx_restore)
                    self.assertLess(idx_verify, idx_head_checkout)
                    self.assertIn("if: steps.verify.outputs.verified != 'true'", code_text)

    def test_save_workflows_upload_only_the_two_bundle_files(self):
        """Pin upload-artifact v4's hidden-directory and archive-root contract."""
        for language, report, fmt, filename in (
            ("go", GO_BASE, "go", "report.out"),
            ("python", PY_BASE, "coverage-py", "report.json"),
        ):
            with self.subTest(language=language), tempfile.TemporaryDirectory() as tmp:
                # Read the actual copyable template, not a duplicate YAML fixture.
                workflow = ROOT / f"examples/cached-baseline-{language}-save.yml"
                upload = workflow.read_text(encoding="utf-8").split(
                    "uses: actions/upload-artifact@", 1
                )[1]
                # upload-artifact >=4.4 ignores files under dot directories by default.
                self.assertRegex(upload, r"(?m)^ {10}include-hidden-files: true$")
                paths = re.search(r"(?m)^ {10}path: \|\n((?: {12}[^\n]+\n)+)", upload)
                self.assertIsNotNone(paths, "upload paths must be an explicit file allowlist")
                selected = paths.group(1).split()
                self.assertEqual(
                    set(selected),
                    {".coverwhy-baseline/manifest.json", f".coverwhy-baseline/{filename}"},
                )
                self.assertEqual(len(selected), 2)
                self.assertIn("if-no-files-found: error", upload)

                # Exercise the intended flat archive layout with a real created bundle.
                # This models the documented common-root rule, not a hosted Actions run.
                workspace = Path(tmp)
                bundle = workspace / ".coverwhy-baseline"
                manifest = baseline.create_baseline_manifest(
                    report_path=report,
                    manifest_path=bundle / "manifest.json",
                    commit_sha=COMMIT_A,
                    tree_sha=TREE_A,
                    repository=REPO,
                    fmt=fmt,
                    toolchain="fixture",
                    test_command="fixture",
                    copy_report_to_dir=bundle,
                )
                (bundle / ".unrelated-secret").write_text("not for upload", encoding="utf-8")
                archive = workspace / "artifact.zip"
                with zipfile.ZipFile(archive, "w") as zf:
                    for path in selected:
                        source = workspace / path
                        zf.write(source, arcname=source.relative_to(bundle).as_posix())
                with zipfile.ZipFile(archive) as zf:
                    self.assertEqual(set(zf.namelist()), {"manifest.json", filename})
                extracted = baseline._safe_extract_bundle_zip(archive, workspace / "restored")
                result = baseline.verify_baseline(
                    manifest_path=extracted,
                    expected_commit=COMMIT_A,
                    expected_tree=TREE_A,
                    expected_repo=REPO,
                    expected_format=fmt,
                    expected_config_hash=manifest["config_hash"],
                )
                self.assertTrue(result["verified"], result)

    @unittest.skipUnless(HAS_GO, "go toolchain not installed")
    def test_real_go_cached_baseline_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "gomod"
            repo.mkdir()
            (repo / "go.mod").write_text("module example.org/demo\n\ngo 1.22\n", encoding="utf-8")
            (repo / "demo.go").write_text(
                "package demo\nfunc A() int { return 1 }\nfunc B() int { return 2 }\n", encoding="utf-8"
            )
            (repo / "demo_test.go").write_text(
                'package demo\nimport "testing"\nfunc TestA(t *testing.T) { if A() != 1 { t.Fatal() } }\n', encoding="utf-8"
            )
            subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
            subprocess.run(["git", "add", "."], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-m", "base"], cwd=repo, check=True, capture_output=True)
            base_sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()
            base_tree = subprocess.run(["git", "rev-parse", "HEAD^{tree}"], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()

            base_out = Path(tmp) / "base.out"
            subprocess.run(["go", "test", f"-coverprofile={base_out}", "./..."], cwd=repo, check=True, capture_output=True)
            go_ver = subprocess.run(["go", "env", "GOVERSION"], check=True, capture_output=True, text=True).stdout.strip()
            bundle = Path(tmp) / "bundle"
            manifest = baseline.create_baseline_manifest(
                report_path=base_out,
                manifest_path=bundle / "manifest.json",
                commit_sha=base_sha,
                tree_sha=base_tree,
                repository=REPO,
                branch="main",
                fmt="go",
                toolchain=go_ver,
                test_command="go test -coverprofile=base.out ./...",
                config_files=[repo / "go.mod"],
                config_root=repo,
                copy_report_to_dir=bundle,
            )
            # Commit 2 adds a real test for B()
            (repo / "demo_test.go").write_text(
                'package demo\nimport "testing"\nfunc TestA(t *testing.T) { A(); B() }\n', encoding="utf-8"
            )
            head_out = Path(tmp) / "head.out"
            subprocess.run(["go", "test", f"-coverprofile={head_out}", "./..."], cwd=repo, check=True, capture_output=True)

            ver = baseline.verify_baseline(
                manifest_path=bundle / "manifest.json",
                expected_commit=base_sha,
                expected_tree=base_tree,
                expected_repo=REPO,
                expected_format="go",
                expected_config_hash=manifest["config_hash"],
                expected_branch="main",
            )
            self.assertTrue(ver["verified"])
            diff = subprocess.run(
                COVERWHY_CLI + [ver["report_path"], str(head_out), "--json"],
                check=True, capture_output=True, text=True,
            )
            data = json.loads(diff.stdout)
            self.assertEqual(data["before"], [1, 2])
            self.assertEqual(data["after"], [2, 2])
            self.assertEqual(data["delta_pp"], 50.0)

    @unittest.skipUnless(HAS_COVERAGE, "coverage.py not installed")
    def test_real_python_cached_baseline_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "pyproj"
            repo.mkdir()
            rc = repo / ".coverwhy.coveragerc"
            rc.write_text("[run]\nrelative_files = true\n", encoding="utf-8")
            (repo / "app.py").write_text("def f():\n    return 1\ndef g():\n    return 2\n", encoding="utf-8")
            (repo / "test_app.py").write_text("from app import f\nassert f() == 1\n", encoding="utf-8")
            subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
            subprocess.run(["git", "add", "."], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-m", "base"], cwd=repo, check=True, capture_output=True)
            base_sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()

            base_json = Path(tmp) / "base.json"
            subprocess.run([sys.executable, "-m", "coverage", "run", f"--rcfile={rc}", "test_app.py"], cwd=repo, check=True, capture_output=True)
            subprocess.run([sys.executable, "-m", "coverage", "json", f"--rcfile={rc}", "-o", str(base_json)], cwd=repo, check=True, capture_output=True)

            bundle = Path(tmp) / "bundle"
            manifest = baseline.create_baseline_manifest(
                report_path=base_json,
                manifest_path=bundle / "manifest.json",
                commit_sha=base_sha,
                repository=REPO,
                branch="main",
                fmt="coverage-py",
                toolchain="python-test+coverage",
                test_command="coverage run --rcfile=.coverwhy.coveragerc test_app.py",
                config_files=[rc],
                config_root=repo,
                copy_report_to_dir=bundle,
            )
            (repo / "test_app.py").write_text("from app import f, g\nassert f() + g() == 3\n", encoding="utf-8")
            head_json = Path(tmp) / "head.json"
            subprocess.run([sys.executable, "-m", "coverage", "run", f"--rcfile={rc}", "test_app.py"], cwd=repo, check=True, capture_output=True)
            subprocess.run([sys.executable, "-m", "coverage", "json", f"--rcfile={rc}", "-o", str(head_json)], cwd=repo, check=True, capture_output=True)

            ver = baseline.verify_baseline(
                manifest_path=bundle / "manifest.json",
                expected_commit=base_sha,
                expected_repo=REPO,
                expected_format="coverage-py",
                expected_metric="executable-line-coverage",
                expected_config_hash=manifest["config_hash"],
                expected_branch="main",
            )
            self.assertTrue(ver["verified"])
            diff = subprocess.run(
                COVERWHY_CLI + [ver["report_path"], str(head_json), "--json"],
                check=True, capture_output=True, text=True,
            )
            data = json.loads(diff.stdout)
            self.assertEqual(data["before"], [5, 6])
            self.assertEqual(data["after"], [6, 6])
            self.assertAlmostEqual(data["delta_pp"], 100 / 6)


if __name__ == "__main__":
    unittest.main()
