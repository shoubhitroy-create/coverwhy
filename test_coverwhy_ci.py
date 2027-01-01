"""Thorough unittest suite (including adversarial & regression tests) for coverwhy_ci."""

from __future__ import annotations

import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import coverwhy_ci  # noqa: E402

GO_SET_BASE = (
    "mode: set\n"
    "example.com/pkg/a.go:1.1,2.2 1 1\n"
    "example.com/pkg/a.go:3.1,4.2 1 1\n"
)
GO_SET_HEAD_PASS = (
    "mode: set\n"
    "example.com/pkg/a.go:1.1,2.2 1 1\n"
    "example.com/pkg/a.go:3.1,4.2 1 1\n"
)
GO_SET_HEAD_DROP = (
    "mode: set\n"
    "example.com/pkg/a.go:1.1,2.2 1 1\n"
    "example.com/pkg/a.go:3.1,4.2 1 0\n"
)
GO_SET_HEAD_SCOPE = (
    "mode: set\n"
    "example.com/pkg/a.go:1.1,2.2 1 1\n"
    "example.com/pkg/b.go:1.1,2.2 1 1\n"
)
GO_COUNT_HEAD = (
    "mode: count\n"
    "example.com/pkg/a.go:1.1,2.2 1 3\n"
    "example.com/pkg/a.go:3.1,4.2 1 0\n"
)
COV_PY_JSON = json.dumps(
    {
        "meta": {"version": "7.6.0", "branch_coverage": False},
        "files": {
            "app/mod.py": {
                "executed_lines": [1, 2, 3],
                "missing_lines": [4],
                "excluded_lines": [],
            }
        },
    }
)
LCOV_INFO = (
    "TN:\n"
    "SF:src/index.js\n"
    "DA:1,1\n"
    "DA:2,0\n"
    "LF:2\n"
    "LH:1\n"
    "end_of_record\n"
)
COBERTURA_XML = (
    '<?xml version="1.0" ?>'
    '<coverage version="1.0" line-rate="0.5" lines-covered="1" lines-valid="2">'
    "<packages><package name=\"p\">"
    "<classes><class name=\"C\" filename=\"src/c.py\" line-rate=\"0.5\">"
    '<lines><line number="1" hits="1"/><line number="2" hits="0"/></lines>'
    "</class></classes></package></packages></coverage>"
)
JUNIT_PASS = (
    '<?xml version="1.0" encoding="utf-8"?>'
    '<testsuite name="suite" tests="2" failures="0" errors="0" skipped="0">'
    '<testcase classname="pkg.TestA" name="test_one" time="0.01"/>'
    '<testcase classname="pkg.TestA" name="test_two" time="0.02"/>'
    "</testsuite>"
)
JUNIT_FAIL_INJECT = (
    '<?xml version="1.0" encoding="utf-8"?>'
    '<testsuite name="suite" tests="1" failures="1" errors="0" skipped="0">'
    '<testcase classname="pkg.TestEvil" name="test_##[error]pwn">'
    '<failure message="##[error]boom ::set-output name=x::y &lt;script&gt;alert(1)&lt;/script&gt; https://evil.example www.evil.example\r\nline2">'
    "trace\u202e"
    "</failure></testcase></testsuite>"
)


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _make_zip(zip_path: Path, entries: list[tuple[str, bytes, dict | None]]) -> Path:
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data, meta in entries:
            zi = zipfile.ZipInfo(name)
            zi.compress_type = zipfile.ZIP_DEFLATED
            if meta:
                if "external_attr" in meta:
                    zi.external_attr = meta["external_attr"]
                if "flag_bits" in meta:
                    zi.flag_bits = meta["flag_bits"]
                if "compress_type" in meta:
                    zi.compress_type = meta["compress_type"]
            zf.writestr(zi, data)
    return zip_path


class CoverWhyCITests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="cwci-test-")
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run_cli(self, args: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = coverwhy_ci.main(args)
        return code, out.getvalue(), err.getvalue()

    # 1. Clean pass (strict + advisory)
    def test_clean_pass_strict_and_advisory(self) -> None:
        base = _write(self.tmp / "base.out", GO_SET_BASE)
        head = _write(self.tmp / "head.out", GO_SET_HEAD_PASS)
        for mode in ("advisory", "strict"):
            code, out, err = self._run_cli(
                [
                    "--base", str(base),
                    "--head", str(head),
                    "--mode", mode,
                    "--min-coverage", "100",
                    "--max-drop-pp", "0",
                    "--strict-scope",
                    "--native-exit-code", "0",
                    "--native-test-status", "passed",
                    "--json",
                ]
            )
            self.assertEqual(code, 0, err)
            data = json.loads(out)
            self.assertEqual(data["schema"], "coverwhy-ci-report-v1")
            self.assertEqual(data["diagnostic_status"], "ok")
            self.assertEqual(data["gate_status"], "pass")
            self.assertEqual(data["effective_exit_code"], 0)
            self.assertEqual(data["baseline"]["status"], "verified")
            self.assertEqual(data["flag_inventory_status"], "not_attached")
            self.assertIsNone(data["expected_inventory_ref"])
            self.assertIsNone(data["provenance_receipt_ref"])
            self.assertIn("do NOT prove", data["provenance_note"])

    def test_requested_gates_need_applicable_head_and_baseline_evidence(self) -> None:
        head = _write(self.tmp / "head.out", GO_SET_HEAD_PASS)
        junit = _write(self.tmp / "tests.xml", JUNIT_PASS)
        cases = [
            ["--head", str(head), "--max-drop-pp", "0"],
            ["--head", str(head), "--strict-scope"],
            ["--junit-head", str(junit), "--min-coverage", "100"],
            ["--head", str(head), "--expected-base-commit", "a" * 40],
            ["--head", str(head), "--expected-base-branch", "main"],
        ]
        for options in cases:
            for mode, native, expected in (("strict", 0, 2), ("advisory", 0, 0),
                                            ("strict", 17, 17), ("advisory", 17, 17)):
                with self.subTest(options=options, mode=mode, native=native):
                    code, out, err = self._run_cli([
                        "--json", "--mode", mode, "--native-exit-code", str(native), *options])
                    self.assertEqual(code, expected, err)
                    report = json.loads(out)
                    self.assertFalse(report["gate_passed"])
                    self.assertEqual(report["diagnostic_status"],
                                     "native_failed" if native else "missing_artifact")
                    self.assertTrue(any(e["status"] == "missing_artifact" for e in report["errors"]))
                    if "--expected-base-commit" in options or "--expected-base-branch" in options:
                        self.assertEqual(report["provenance"]["base_status"], "missing")
                        self.assertEqual(report["baseline"]["status"], "missing")
        for options in (["--junit-head", str(junit)], ["--head", str(head), "--min-coverage", "100"]):
            code, out, err = self._run_cli(["--json", "--mode", "strict", *options])
            self.assertEqual(code, 0, err)
            self.assertEqual(json.loads(out)["diagnostic_status"], "ok")

    def test_comparison_gates_need_all_matching_shard_evidence(self) -> None:
        base = self.tmp / "base"
        head = self.tmp / "head"
        first, second = GO_SET_HEAD_PASS, GO_SET_HEAD_SCOPE
        _write(base / "one.out", first)
        _write(base / "two.out", second)
        _write(head / "one.out", first)
        for options in (["--max-drop-pp", "0"], ["--strict-scope"]):
            for b, h in ((base, head), (head, base)):
                with self.subTest(options=options, base=b):
                    args = ["--json","--mode","strict","--base",str(b),"--head",str(h),*options]
                    code, out, err = self._run_cli(args)
                    self.assertEqual(code, 2, err)
                    report = json.loads(out)
                    self.assertFalse(report["gate_passed"])
                    self.assertEqual(report["diagnostic_status"], "missing_artifact")
                    self.assertEqual(report["coverage"]["groups"][0]["status"], "missing_artifact")
        _write(head / "two.out", second)
        for options in (["--max-drop-pp", "0"], ["--strict-scope"]):
            code, out, err = self._run_cli([
                "--json","--mode","strict","--base",str(base),"--head",str(head),*options])
            self.assertEqual(code, 0, err)
            self.assertTrue(json.loads(out)["gate_passed"])

    # 2. Missing expected shard distinguishes missing_artifact from pass/fail
    def test_missing_expected_shard_strict_vs_advisory(self) -> None:
        head = _write(self.tmp / "unit/go.out", GO_SET_HEAD_PASS)
        res_strict = coverwhy_ci.evaluate_ci(
            head_paths=[str(head)],
            expect=["go.out", "missing-shard.out"],
            mode="strict",
        )
        self.assertEqual(res_strict["expected_reports"]["status"], "missing_artifact")
        self.assertEqual(res_strict["expected_reports"]["missing"], ["missing-shard.out"])
        self.assertEqual(res_strict["diagnostic_status"], "missing_artifact")
        self.assertEqual(res_strict["gate_status"], "error")
        self.assertEqual(res_strict["effective_exit_code"], 2)

        res_adv = coverwhy_ci.evaluate_ci(
            head_paths=[str(head)],
            expect=["go.out", "missing-shard.out"],
            mode="advisory",
        )
        self.assertEqual(res_adv["diagnostic_status"], "missing_artifact")
        self.assertEqual(res_adv["gate_status"], "advisory")
        self.assertEqual(res_adv["effective_exit_code"], 0)

    # 3. Native failure preserved even when coverage passes 100%
    def test_native_failure_preserved_under_passing_coverage(self) -> None:
        base = _write(self.tmp / "base.out", GO_SET_BASE)
        head = _write(self.tmp / "head.out", GO_SET_HEAD_PASS)
        for mode in ("advisory", "strict"):
            summary_path = self.tmp / f"summary-{mode}.md"
            code, out, _ = self._run_cli(
                [
                    "--base", str(base),
                    "--head", str(head),
                    "--mode", mode,
                    "--min-coverage", "100",
                    "--native-exit-code", "3",
                    "--native-test-status", "failed",
                    "--summary-out", str(summary_path),
                    "--json",
                ]
            )
            self.assertEqual(code, 3)
            data = json.loads(out)
            self.assertEqual(data["native_exit_code"], 3)
            self.assertEqual(data["native_test_status"], "failed")
            self.assertEqual(data["diagnostic_status"], "native_failed")
            self.assertEqual(data["gate_status"], "native_failed")
            self.assertEqual(data["effective_exit_code"], 3)
            md = summary_path.read_text(encoding="utf-8")
            self.assertIn("native_failed", md)
            self.assertIn("go:statements:set", md)

    # 4. Retry / cancelled / timed_out native status with zero native_exit_code
    def test_cancelled_and_timed_out_native_status(self) -> None:
        head = _write(self.tmp / "head.out", GO_SET_HEAD_PASS)
        for status in ("cancelled", "timed_out", "failed"):
            res = coverwhy_ci.evaluate_ci(
                head_paths=[str(head)],
                mode="advisory",
                native_exit_code=0,
                native_test_status=status,
                run_attempt="2",
            )
            self.assertEqual(res["gate_status"], "native_failed")
            self.assertEqual(res["effective_exit_code"], 1)
            self.assertEqual(res["provenance"]["head"]["run_attempt"], "2")

    # 5. Advisory vs strict on threshold failure
    def test_threshold_failure_advisory_vs_strict(self) -> None:
        base = _write(self.tmp / "base.out", GO_SET_BASE)
        head = _write(self.tmp / "head.out", GO_SET_HEAD_DROP)
        res_adv = coverwhy_ci.evaluate_ci(
            base_paths=[str(base)],
            head_paths=[str(head)],
            mode="advisory",
            min_coverage="90",
            max_drop_pp="5",
        )
        self.assertEqual(res_adv["diagnostic_status"], "threshold_failed")
        self.assertEqual(res_adv["gate_status"], "advisory")
        self.assertEqual(res_adv["effective_exit_code"], 0)

        res_strict = coverwhy_ci.evaluate_ci(
            base_paths=[str(base)],
            head_paths=[str(head)],
            mode="strict",
            min_coverage="90",
            max_drop_pp="5",
        )
        self.assertEqual(res_strict["diagnostic_status"], "threshold_failed")
        self.assertEqual(res_strict["gate_status"], "fail")
        self.assertEqual(res_strict["effective_exit_code"], 1)

    # 6. Strict scope violation
    def test_strict_scope_violation(self) -> None:
        base = _write(self.tmp / "base.out", GO_SET_BASE)
        head = _write(self.tmp / "head.out", GO_SET_HEAD_SCOPE)
        res = coverwhy_ci.evaluate_ci(
            base_paths=[str(base)],
            head_paths=[str(head)],
            mode="strict",
            strict_scope=True,
        )
        self.assertEqual(res["diagnostic_status"], "scope_changed")
        self.assertEqual(res["gate_status"], "fail")
        self.assertEqual(res["effective_exit_code"], 1)

    # 7. Duplicate path detection via manifest
    def test_duplicate_relative_path_flagged_and_never_summed(self) -> None:
        _write(self.tmp / "m/a.out", GO_SET_HEAD_PASS)
        manifest = _write(
            self.tmp / "m/manifest.json",
            json.dumps(
                {
                    "schema": "coverwhy-ci-manifest-v1",
                    "reports": [
                        {"path": "a.out", "name": "shard.out"},
                        {"path": "a.out", "name": "shard.out"},
                    ],
                }
            ),
        )
        res = coverwhy_ci.evaluate_ci(head_manifests=[str(manifest)], mode="strict")
        self.assertEqual(res["duplicates"]["head"]["paths"], ["shard.out"])
        self.assertEqual(res["coverage"]["groups"][0]["status"], "ambiguous")
        self.assertEqual(res["coverage"]["groups"][0]["aggregation"], "refused_duplicate_reports")
        self.assertEqual(res["effective_exit_code"], 2)

    # 8. Duplicate SHA-256 content bytes under different paths
    def test_duplicate_sha256_bytes_flagged_and_never_summed(self) -> None:
        d = self.tmp / "dupdir"
        _write(d / "shard-1.out", GO_SET_HEAD_PASS)
        _write(d / "shard-2.out", GO_SET_HEAD_PASS)
        res = coverwhy_ci.evaluate_ci(head_paths=[str(d)], mode="strict")
        self.assertEqual(len(res["duplicates"]["head"]["digests"]), 1)
        self.assertEqual(
            res["duplicates"]["head"]["digests"][0]["paths"], ["shard-1.out", "shard-2.out"]
        )
        self.assertEqual(res["coverage"]["groups"][0]["status"], "ambiguous")
        self.assertEqual(res["diagnostic_status"], "ambiguous")
        self.assertEqual(res["effective_exit_code"], 2)

    # 9. ZIP traversal rejection (`..`)
    def test_zip_traversal_rejected(self) -> None:
        z = _make_zip(self.tmp / "trav.zip", [("../escape.out", GO_SET_HEAD_PASS.encode(), None)])
        res = coverwhy_ci.evaluate_ci(head_paths=[str(z)], mode="strict")
        self.assertEqual(res["diagnostic_status"], "corrupt")
        self.assertEqual(res["effective_exit_code"], 2)

    # 10. ZIP leading slash rejected
    def test_zip_absolute_path_rejected(self) -> None:
        z = _make_zip(self.tmp / "abs.zip", [("/etc/passwd", b"x", None)])
        res = coverwhy_ci.evaluate_ci(head_paths=[str(z)], mode="strict")
        self.assertEqual(res["diagnostic_status"], "corrupt")
        self.assertEqual(res["effective_exit_code"], 2)

    # 11. ZIP backslash and Windows drive path rejected
    def test_zip_backslash_and_drive_rejected(self) -> None:
        for bad_name in ("sub\\evil.out", "C:evil.out", "C:/evil.out", "CON.out", "a\x00b.out"):
            z = _make_zip(self.tmp / f"bad-{abs(hash(bad_name))}.zip", [(bad_name, b"x", None)])
            res = coverwhy_ci.evaluate_ci(head_paths=[str(z)], mode="strict")
            self.assertEqual(res["diagnostic_status"], "corrupt", bad_name)
            self.assertEqual(res["effective_exit_code"], 2, bad_name)

    # 12. ZIP bomb decompression ratio rejected
    def test_zip_bomb_ratio_rejected(self) -> None:
        payload = b"A" * (512 * 1024)
        z = _make_zip(self.tmp / "bomb.zip", [("bomb.out", payload, None)])
        res = coverwhy_ci.evaluate_ci(
            head_paths=[str(z)],
            mode="strict",
            limits=coverwhy_ci.CollectionLimits(max_zip_ratio=50.0),
        )
        self.assertEqual(res["diagnostic_status"], "corrupt")
        self.assertEqual(res["effective_exit_code"], 2)
        self.assertTrue(any("ratio" in e["message"].lower() for e in res["errors"]))

    # 13. Encrypted ZIP member rejected
    def test_zip_encrypted_member_rejected(self) -> None:
        z = _make_zip(
            self.tmp / "enc.zip",
            [("a.out", GO_SET_HEAD_PASS.encode(), None)],
        )
        # Python's ZipFile.writestr clears flag_bits on unencrypted writes;
        # patch the general-purpose bit flag (bit 0 = encrypted) in both
        # the local file header (PK\x03\x04 +6) and central directory (PK\x01\x02 +8).
        raw = bytearray(z.read_bytes())
        lh = raw.find(b"PK\x03\x04")
        cd = raw.find(b"PK\x01\x02")
        self.assertGreaterEqual(lh, 0)
        self.assertGreaterEqual(cd, 0)
        raw[lh + 6] |= 0x01
        raw[cd + 8] |= 0x01
        z.write_bytes(bytes(raw))
        res = coverwhy_ci.evaluate_ci(head_paths=[str(z)], mode="strict")
        self.assertEqual(res["diagnostic_status"], "corrupt")
        self.assertEqual(res["effective_exit_code"], 2)
        self.assertTrue(any("encrypted" in e["message"].lower() for e in res["errors"]))

    # 14. Symlink ZIP member rejected
    def test_zip_symlink_member_rejected(self) -> None:
        z = _make_zip(
            self.tmp / "sym.zip",
            [
                (
                    "link.out",
                    b"/etc/passwd",
                    {"external_attr": (stat.S_IFLNK | 0o777) << 16},
                )
            ],
        )
        res = coverwhy_ci.evaluate_ci(head_paths=[str(z)], mode="strict")
        self.assertEqual(res["diagnostic_status"], "corrupt")
        self.assertEqual(res["effective_exit_code"], 2)

    # 15. Duplicate member names in ZIP rejected
    def test_zip_duplicate_member_rejected(self) -> None:
        import warnings

        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            z = _make_zip(
                self.tmp / "dup.zip",
                [
                    ("a.out", GO_SET_HEAD_PASS.encode(), None),
                    ("a.out", GO_SET_HEAD_DROP.encode(), None),
                ],
            )
        res = coverwhy_ci.evaluate_ci(head_paths=[str(z)], mode="strict")
        self.assertEqual(res["diagnostic_status"], "corrupt")
        self.assertEqual(res["effective_exit_code"], 2)

    # 16. Nested paths with spaces work in directory AND ZIP
    def test_nested_paths_with_spaces_supported(self) -> None:
        nested = self.tmp / "dir with spaces" / "sub shard" / "go report.out"
        _write(nested, GO_SET_HEAD_PASS)
        res_dir = coverwhy_ci.evaluate_ci(head_paths=[str(self.tmp / "dir with spaces")], mode="strict")
        self.assertEqual(res_dir["diagnostic_status"], "ok")
        self.assertEqual(res_dir["files"]["head"][0]["logical_name"], "sub shard/go report.out")

        z = _make_zip(
            self.tmp / "spaced archive.zip",
            [("team alpha/my coverage.out", GO_SET_HEAD_PASS.encode(), None)],
        )
        res_zip = coverwhy_ci.evaluate_ci(head_paths=[str(z)], mode="strict")
        self.assertEqual(res_zip["diagnostic_status"], "ok")
        self.assertEqual(res_zip["files"]["head"][0]["logical_name"], "team alpha/my coverage.out")

    # 17. Windows backslash/drive path rejected on CLI fs input
    def test_windows_path_syntax_rejected_on_posix(self) -> None:
        if os.name == "nt":
            self.skipTest("POSIX-specific check")
        for bad in ("C:\\temp\\report.out", "\\\\.\\pipe\\foo", "sub\\file.out", "../outside.out"):
            res = coverwhy_ci.evaluate_ci(head_paths=[bad], mode="strict")
            self.assertEqual(res["diagnostic_status"], "corrupt", bad)
            self.assertEqual(res["effective_exit_code"], 2, bad)

    # 18. Symlink and hardlink filesystem inputs rejected
    def test_symlink_and_hardlink_inputs_rejected(self) -> None:
        real = _write(self.tmp / "real.out", GO_SET_HEAD_PASS)
        sym = self.tmp / "sym.out"
        sym.symlink_to(real)
        res_sym = coverwhy_ci.evaluate_ci(head_paths=[str(sym)], mode="strict")
        self.assertEqual(res_sym["diagnostic_status"], "corrupt")
        self.assertEqual(res_sym["effective_exit_code"], 2)

        hard_src = _write(self.tmp / "hard_src.out", GO_SET_HEAD_PASS)
        hard_dst = self.tmp / "hard_dst.out"
        os.link(hard_src, hard_dst)
        res_hard = coverwhy_ci.evaluate_ci(head_paths=[str(hard_src)], mode="strict")
        self.assertEqual(res_hard["diagnostic_status"], "corrupt")
        self.assertEqual(res_hard["effective_exit_code"], 2)

    # 19. Wrong source SHA / repo / branch rejected
    def test_wrong_source_sha_and_repo_rejected(self) -> None:
        head = _write(self.tmp / "head.out", GO_SET_HEAD_PASS)
        res = coverwhy_ci.evaluate_ci(
            head_paths=[str(head)],
            commit_sha="a" * 40,
            expected_commit="b" * 40,
            repository="org/wrong",
            expected_repo="org/right",
            branch="feat",
            expected_branch="main",
            mode="strict",
        )
        self.assertEqual(res["provenance"]["head_status"], "mismatch")
        self.assertEqual(res["diagnostic_status"], "mismatch")
        self.assertEqual(res["effective_exit_code"], 2)

    # 20. Stale baseline rejected via max_age_days
    def test_stale_baseline_rejected(self) -> None:
        base_f = _write(self.tmp / "b/base.out", GO_SET_BASE)
        head_f = _write(self.tmp / "h/head.out", GO_SET_HEAD_PASS)
        old_ts = (datetime.now(timezone.utc) - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
        fresh_ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        b_man = _write(
            self.tmp / "b/manifest.json",
            json.dumps(
                {
                    "schema": "coverwhy-ci-manifest-v1",
                    "created_at": old_ts,
                    "reports": ["base.out"],
                }
            ),
        )
        h_man = _write(
            self.tmp / "h/manifest.json",
            json.dumps(
                {
                    "schema": "coverwhy-ci-manifest-v1",
                    "created_at": fresh_ts,
                    "reports": ["head.out"],
                }
            ),
        )
        _ = (base_f, head_f)
        res = coverwhy_ci.evaluate_ci(
            base_manifests=[str(b_man)],
            head_manifests=[str(h_man)],
            max_age_days=14,
            mode="strict",
        )
        self.assertEqual(res["baseline"]["status"], "stale")
        self.assertEqual(res["diagnostic_status"], "stale")
        self.assertEqual(res["effective_exit_code"], 2)

    # 21. Real git init + shallow clone detection
    def test_shallow_clone_detected_via_real_git(self) -> None:
        origin = self.tmp / "origin"
        origin.mkdir()
        git_env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": os.environ.get("HOME", ""),
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@e",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@e",
        }
        subprocess.run(["git", "init", str(origin)], check=True, capture_output=True, env=git_env)
        _write(origin / "f.txt", "1\n")
        subprocess.run(["git", "-C", str(origin), "add", "f.txt"], check=True, capture_output=True, env=git_env)
        subprocess.run(["git", "-C", str(origin), "commit", "-m", "c1"], check=True, capture_output=True, env=git_env)
        _write(origin / "f.txt", "2\n")
        subprocess.run(["git", "-C", str(origin), "commit", "-am", "c2"], check=True, capture_output=True, env=git_env)

        shallow = self.tmp / "shallow"
        subprocess.run(
            ["git", "clone", "--depth=1", f"file://{origin}", str(shallow)],
            check=True,
            capture_output=True,
            env=git_env,
        )
        base = _write(self.tmp / "base.out", GO_SET_BASE)
        head = _write(self.tmp / "head.out", GO_SET_HEAD_PASS)
        res = coverwhy_ci.evaluate_ci(
            base_paths=[str(base)],
            head_paths=[str(head)],
            baseline_kind="merge-base",
            git_dir=str(shallow),
            mode="strict",
        )
        self.assertTrue(res["baseline"]["git"]["is_shallow_clone"])
        self.assertEqual(res["baseline"]["status"], "shallow_clone")
        self.assertEqual(res["diagnostic_status"], "shallow_clone")
        self.assertEqual(res["effective_exit_code"], 2)

    # 22. Mixed incomparable formats never summed; JUnit separated
    def test_mixed_incomparable_formats_and_junit_separated(self) -> None:
        d = self.tmp / "mixed"
        _write(d / "go.out", GO_SET_HEAD_PASS)
        _write(d / "py.json", COV_PY_JSON)
        _write(d / "js.info", LCOV_INFO)
        _write(d / "net.xml", COBERTURA_XML)
        _write(d / "tests.xml", JUNIT_PASS)
        res = coverwhy_ci.evaluate_ci(head_paths=[str(d)], mode="strict")
        cov = res["coverage"]
        self.assertEqual(len(cov["groups"]), 4)
        self.assertEqual(len(cov["incomparable_metric_groups"]), 4)
        group_keys = {g["key"] for g in cov["groups"]}
        self.assertEqual(
            group_keys,
            {
                "go:statements:set",
                "coverage-py:executable lines",
                "lcov:lines",
                "cobertura:lines",
            },
        )
        self.assertEqual(res["junit"]["status"], "diagnosed")
        self.assertEqual(res["junit"]["counts"]["tests"], 2)

    # 23. Go mode mismatch (set vs count) incompatible
    def test_go_mode_mismatch_incompatible(self) -> None:
        base = _write(self.tmp / "base.out", GO_SET_BASE)
        head = _write(self.tmp / "head.out", GO_COUNT_HEAD)
        res = coverwhy_ci.evaluate_ci(base_paths=[str(base)], head_paths=[str(head)], mode="strict")
        self.assertTrue(res["coverage"]["has_incompatible"])
        self.assertEqual(res["baseline"]["status"], "incompatible")
        self.assertEqual(res["effective_exit_code"], 2)

    # 24. Markdown sanitization against multiline, HTML, bare URLs, workflow commands
    def test_markdown_sanitization_workflow_commands_and_html(self) -> None:
        junit = _write(self.tmp / "junit.xml", JUNIT_FAIL_INJECT)
        res = coverwhy_ci.evaluate_ci(junit_head=[str(junit)], mode="advisory")
        self.assertEqual(res["junit"]["status"], "diagnosed")
        md = coverwhy_ci.render_markdown_summary(res)
        self.assertNotIn("##[error]", md)
        self.assertNotIn("::set-output", md)
        self.assertNotIn("<script>", md)
        self.assertNotIn("https://evil.example", md)
        self.assertNotIn("www.evil.example", md)
        self.assertNotIn("\u202e", md)

        raw = "##[error]boom ::set-output name=x::y <script>alert(1)</script> https://evil.example www.evil.example\r\nline2\u202e\x1b[31mred\x1b[0m"
        cell = coverwhy_ci._md_cell(raw, limit=400)
        self.assertNotIn("##[", cell)
        self.assertNotIn("::", cell)
        self.assertNotIn("<script>", cell)
        self.assertNotIn("https://", cell)
        self.assertNotIn("www.", cell)
        self.assertNotIn("\r", cell)
        self.assertNotIn("\n", cell)
        self.assertNotIn("\u202e", cell)
        self.assertNotIn("\x1b", cell)
        self.assertIn("#&#35;&#91;", cell)
        self.assertIn("&#58;&#58;", cell)

    # 25. Deterministic JSON output (sort_keys, ensure_ascii, allow_nan=False)
    def test_deterministic_json_output_and_non_ascii_escaped(self) -> None:
        head = _write(self.tmp / "caf\u00e9.out", GO_SET_HEAD_PASS)
        r1 = coverwhy_ci.evaluate_ci(head_paths=[str(head)], mode="advisory")
        r2 = coverwhy_ci.evaluate_ci(head_paths=[str(head)], mode="advisory")
        j1 = coverwhy_ci.format_json_report(r1)
        j2 = coverwhy_ci.format_json_report(r2)
        self.assertEqual(j1, j2)
        self.assertTrue(j1.isascii())
        self.assertIn("\\u00e9", j1)

    # 26. Provider env detection across providers and zero secret leakage
    def test_provider_detection_and_secret_allowlist(self) -> None:
        secret_env = {
            "GITHUB_TOKEN": "ghp_SUPERSECRETTOKEN",
            "CODECOV_TOKEN": "cc_SECRET",
            "AWS_SECRET_ACCESS_KEY": "aws_SECRET",
            "CI_JOB_TOKEN": "gl_SECRET",
            "BUILDKITE_AGENT_ACCESS_TOKEN": "bk_SECRET",
        }
        cases = [
            ({**secret_env, "GITHUB_ACTIONS": "true", "GITHUB_REPOSITORY": "o/r", "GITHUB_SHA": "a" * 40, "GITHUB_RUN_ID": "42"}, "github-actions", "o/r"),
            ({**secret_env, "CIRCLECI": "true", "CIRCLE_PROJECT_USERNAME": "o", "CIRCLE_PROJECT_REPONAME": "r", "CIRCLE_BUILD_NUM": "7"}, "circleci", "o/r"),
            ({**secret_env, "BUILDKITE": "true", "BUILDKITE_PIPELINE_SLUG": "my-pipe", "BUILDKITE_RETRY_COUNT": "1"}, "buildkite", "my-pipe"),
            ({**secret_env, "GITLAB_CI": "true", "CI_PROJECT_PATH": "g/p", "CI_PIPELINE_ID": "99"}, "gitlab-ci", "g/p"),
            ({**secret_env, "JENKINS_URL": "https://ci.example", "JOB_NAME": "j", "BUILD_NUMBER": "12"}, "jenkins", None),
            ({**secret_env, "TF_BUILD": "True", "BUILD_REPOSITORY_NAME": "az/r", "BUILD_BUILDID": "5"}, "azure-devops", "az/r"),
            ({**secret_env, "BITBUCKET_BUILD_NUMBER": "3", "BITBUCKET_REPO_FULL_NAME": "bb/r"}, "bitbucket-pipelines", "bb/r"),
            ({**secret_env}, "local", None),
        ]
        for env, expected_provider, expected_repo in cases:
            ctx = coverwhy_ci.detect_provider_context(env)
            self.assertEqual(ctx["provider"], expected_provider)
            if expected_repo is not None:
                self.assertEqual(ctx["fields"].get("repository"), expected_repo)
            serialized = json.dumps(ctx)
            for secret_val in secret_env.values():
                self.assertNotIn(secret_val, serialized)

    # 27. Malformed JSON / duplicate manifest keys / wrong schema rejected
    def test_malformed_manifest_and_duplicate_keys_rejected(self) -> None:
        bad_json = _write(self.tmp / "bad.json", "{not json")
        r1 = coverwhy_ci.evaluate_ci(head_manifests=[str(bad_json)], mode="strict")
        self.assertEqual(r1["diagnostic_status"], "corrupt")
        self.assertEqual(r1["effective_exit_code"], 2)

        dup_keys = _write(
            self.tmp / "dup.json",
            '{"schema": "coverwhy-ci-manifest-v1", "schema": "coverwhy-ci-manifest-v1", "reports": []}',
        )
        r2 = coverwhy_ci.evaluate_ci(head_manifests=[str(dup_keys)], mode="strict")
        self.assertEqual(r2["diagnostic_status"], "corrupt")
        self.assertEqual(r2["effective_exit_code"], 2)

        wrong_schema = _write(
            self.tmp / "wrong.json",
            json.dumps({"schema": "other-v9", "reports": []}),
        )
        r3 = coverwhy_ci.evaluate_ci(head_manifests=[str(wrong_schema)], mode="strict")
        self.assertEqual(r3["diagnostic_status"], "corrupt")
        self.assertEqual(r3["effective_exit_code"], 2)

    # 28. Non-overlap optional hook fields exposed cleanly
    def test_external_hook_refs_exposed(self) -> None:
        _write(self.tmp / "h/go.out", GO_SET_HEAD_PASS)
        manifest = _write(
            self.tmp / "h/manifest.json",
            json.dumps(
                {
                    "schema": "coverwhy-ci-manifest-v1",
                    "expected_inventory_ref": "inv/expected-v1.json",
                    "provenance_receipt_ref": "prov/receipt-v1.json",
                    "reports": ["go.out"],
                }
            ),
        )
        res = coverwhy_ci.evaluate_ci(head_manifests=[str(manifest)], mode="strict")
        self.assertEqual(res["expected_inventory_ref"], "inv/expected-v1.json")
        self.assertEqual(res["provenance_receipt_ref"], "prov/receipt-v1.json")
        self.assertEqual(res["flag_inventory_status"], "external_ref")

    # 29. Baseline missing when baseline_kind != none and no base supplied
    def test_missing_baseline_when_kind_requires_it(self) -> None:
        head = _write(self.tmp / "go.out", GO_SET_HEAD_PASS)
        res = coverwhy_ci.evaluate_ci(
            head_paths=[str(head)],
            baseline_kind="previous-successful-run",
            mode="strict",
        )
        self.assertEqual(res["baseline"]["status"], "missing")
        self.assertEqual(res["effective_exit_code"], 2)

    # 30. JUnit base/head comparison separated from coverage
    def test_junit_base_head_comparison_and_expect_junit(self) -> None:
        cov_base = _write(self.tmp / "cov_b.out", GO_SET_BASE)
        cov_head = _write(self.tmp / "cov_h.out", GO_SET_HEAD_PASS)
        jb = _write(self.tmp / "junit_b.xml", JUNIT_PASS)
        jh = _write(self.tmp / "junit_h.xml", JUNIT_PASS)
        res = coverwhy_ci.evaluate_ci(
            coverage_base=[str(cov_base)],
            coverage_head=[str(cov_head)],
            junit_base=[str(jb)],
            junit_head=[str(jh)],
            expect_junit=["junit_h.xml"],
            mode="strict",
        )
        self.assertEqual(res["diagnostic_status"], "ok")
        self.assertEqual(res["junit"]["status"], "compared")
        self.assertEqual(res["expected_reports"]["status"], "complete")
        self.assertEqual(res["effective_exit_code"], 0)

    # 31. File count limit enforced
    def test_max_files_limit_enforced(self) -> None:
        d = self.tmp / "many"
        for i in range(4):
            _write(d / f"r{i}.out", f"mode: set\nexample.com/p/f{i}.go:1.1,2.2 1 1\n")
        res = coverwhy_ci.evaluate_ci(
            head_paths=[str(d)],
            mode="strict",
            limits=coverwhy_ci.CollectionLimits(max_files=2),
        )
        self.assertEqual(res["diagnostic_status"], "corrupt")
        self.assertEqual(res["effective_exit_code"], 2)

    # 32. Real CLI invocation via subprocess with --json-out and --summary-out
    def test_cli_subprocess_writes_json_and_summary(self) -> None:
        base = _write(self.tmp / "base.out", GO_SET_BASE)
        head = _write(self.tmp / "head.out", GO_SET_HEAD_PASS)
        json_out = self.tmp / "out/report.json"
        md_out = self.tmp / "out/summary.md"
        script = Path(__file__).resolve().parent / "coverwhy_ci.py"
        proc = subprocess.run(
            [
                sys.executable,
                str(script),
                "--base", str(base),
                "--head", str(head),
                "--mode", "strict",
                "--json-out", str(json_out),
                "--summary-out", str(md_out),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(json_out.read_text(encoding="utf-8"))
        self.assertEqual(data["schema"], "coverwhy-ci-report-v1")
        self.assertIn("CoverWhy CI Report (pass)", md_out.read_text(encoding="utf-8"))

    # 33. Unreadable CLI invocation exits 2 even in advisory mode
    def test_bad_cli_args_exit_2_in_advisory(self) -> None:
        code, _, _ = self._run_cli(["--mode", "invalid-mode"])
        self.assertEqual(code, 2)


class CoverWhyCIRedTeamTests(unittest.TestCase):
    """Red-team audit and regression tests for coverwhy_ci invariants."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="cwci-rt-")
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run_cli(self, args: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = coverwhy_ci.main(args)
        return code, out.getvalue(), err.getvalue()

    def test_repeated_contradictory_cli_flags_rejected_exit_2(self) -> None:
        head = _write(self.tmp / "head.out", GO_SET_HEAD_PASS)
        cases = [
            ["--head", str(head), "--native-exit-code", "1", "--native-exit-code", "0"],
            ["--head", str(head), "--native-exit-code", "0", "--native-exit-code", "2"],
            ["--head", str(head), "--native-test-status", "failed", "--native-test-status", "passed"],
            ["--head", str(head), "--mode", "strict", "--mode", "advisory"],
            ["--head", str(head), "--baseline-kind", "merge-base", "--baseline-kind", "none"],
            ["--head", str(head), "--provider", "github-actions", "--provider", "local"],
            ["--head", str(head), "--expected-commit", "a" * 40, "--expected-commit", "b" * 40],
            ["--head", str(head), "--expected-base-commit", "a" * 40, "--expected-base-commit", "b" * 40],
            ["--head", str(head), "--expected-repo", "o/a", "--expected-repo", "o/b"],
            ["--head", str(head), "--expected-branch", "main", "--expected-branch", "dev"],
            ["--head", str(head), "--expected-base-branch", "main", "--expected-base-branch", "dev"],
            ["--head", str(head), "--max-age-days", "1", "--max-age-days", "999"],
            ["--head", str(head), "--git-dir", str(self.tmp), "--git-dir", str(self.tmp)],
            ["--head", str(head), "--min-coverage", "95", "--min-coverage", "0"],
            ["--head", str(head), "--max-drop-pp", "0", "--max-drop-pp", "100"],
            ["--head", str(head), "--expected-inventory-ref", "a", "--expected-inventory-ref", "b"],
            ["--head", str(head), "--provenance-receipt-ref", "a", "--provenance-receipt-ref", "b"],
            ["--head", str(head), "--json-out", str(self.tmp / "a.json"), "--json-out", str(self.tmp / "b.json")],
            ["--head", str(head), "--summary-out", str(self.tmp / "a.md"), "--summary-out", str(self.tmp / "b.md")],
            ["--head", str(head), "--commit-sha", "a" * 40, "--commit-sha", "b" * 40],
            ["--head", str(head), "--run-id", "1", "--run-id", "2"],
            ["--head", str(head), "--run-attempt", "1", "--run-attempt", "2"],
            ["--head", str(head), "--repository", "o/a", "--repository", "o/b"],
            ["--head", str(head), "--branch", "main", "--branch", "dev"],
            ["--head", str(head), "--workflow", "w1", "--workflow", "w2"],
            ["--head", str(head), "--config-hash", "h1", "--config-hash", "h2"],
            ["--head", str(head), "--created-at", "2026-12-30T00:00:00Z", "--created-at", "2026-12-30T01:00:00Z"],
            ["--head", str(head), "--max-files", "1", "--max-files", "99"],
            ["--head", str(head), "--max-file-bytes", "100", "--max-file-bytes", "99999"],
            ["--head", str(head), "--max-total-bytes", "100", "--max-total-bytes", "99999"],
            ["--head", str(head), "--max-zip-ratio", "10", "--max-zip-ratio", "1000"],
        ]
        for args in cases:
            code, _, err = self._run_cli(args)
            self.assertEqual(code, 2, f"expected exit 2 for {args}, got {code}: {err}")
            self.assertIn("duplicate option", err.lower(), args)

    def test_all_single_valued_options_use_once_action(self) -> None:
        parser = coverwhy_ci._build_parser()
        expected_once = {
            "--mode",
            "--native-exit-code",
            "--native-test-status",
            "--baseline-kind",
            "--provider",
            "--expected-commit",
            "--expected-base-commit",
            "--expected-repo",
            "--expected-branch",
            "--expected-base-branch",
            "--max-age-days",
            "--git-dir",
            "--min-coverage",
            "--max-drop-pp",
            "--expected-inventory-ref",
            "--provenance-receipt-ref",
            "--json-out",
            "--summary-out",
            "--commit-sha",
            "--run-id",
            "--run-attempt",
            "--repository",
            "--branch",
            "--workflow",
            "--config-hash",
            "--created-at",
            "--max-files",
            "--max-file-bytes",
            "--max-total-bytes",
            "--max-zip-ratio",
        }
        actions_by_opt = {
            opt: action for action in parser._actions for opt in action.option_strings
        }
        for opt in sorted(expected_once):
            self.assertIn(opt, actions_by_opt, opt)
            self.assertIsInstance(actions_by_opt[opt], coverwhy_ci._Once, opt)

    def test_advisory_exit_zero_is_honest_never_gate_passed(self) -> None:
        base = _write(self.tmp / "base.out", GO_SET_BASE)
        head_pass = _write(self.tmp / "head_pass.out", GO_SET_HEAD_PASS)
        head_drop = _write(self.tmp / "head_drop.out", GO_SET_HEAD_DROP)
        head_scope = _write(self.tmp / "head_scope.out", GO_SET_HEAD_SCOPE)
        head_dup = _write(self.tmp / "head_dup.out", GO_SET_HEAD_PASS)
        head_count = _write(self.tmp / "head_count.out", GO_COUNT_HEAD)
        corrupt = _write(self.tmp / "corrupt.xml", "<testsuite><broken")

        # Clean pass really sets gate_passed=True and does NOT say NOT a passing gate
        clean = coverwhy_ci.evaluate_ci(base_paths=[str(base)], head_paths=[str(head_pass)], mode="advisory")
        self.assertEqual(clean["gate_status"], "pass")
        self.assertTrue(clean["gate_passed"])
        self.assertEqual(clean["effective_exit_code"], 0)
        self.assertNotIn("NOT a passing gate", coverwhy_ci.render_markdown_summary(clean))

        old_ts = (datetime.now(timezone.utc) - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
        stale_m = _write(
            self.tmp / "stale/manifest.json",
            json.dumps({"schema": "coverwhy-ci-manifest-v1", "created_at": old_ts, "reports": ["h.out"]}),
        )
        _write(self.tmp / "stale/h.out", GO_SET_HEAD_PASS)

        advisory_cases: dict[str, dict] = {
            "threshold_fail": dict(base_paths=[str(base)], head_paths=[str(head_drop)], max_drop_pp="5"),
            "scope_fail": dict(base_paths=[str(base)], head_paths=[str(head_scope)], strict_scope=True),
            "missing_expected": dict(head_paths=[str(head_pass)], expect=["head_pass.out", "missing.out"]),
            "duplicate_bytes": dict(head_paths=[str(head_pass), str(head_dup)]),
            "stale": dict(head_manifests=[str(stale_m)], max_age_days=7),
            "mismatch": dict(head_paths=[str(head_pass)], commit_sha="a" * 40, expected_commit="b" * 40),
            "incompatible": dict(base_paths=[str(base)], head_paths=[str(head_count)]),
            "corrupt": dict(head_paths=[str(corrupt)]),
        }
        for label, kwargs in advisory_cases.items():
            res = coverwhy_ci.evaluate_ci(mode="advisory", **kwargs)
            self.assertNotEqual(res["diagnostic_status"], "ok", label)
            self.assertEqual(res["gate_status"], "advisory", label)
            self.assertFalse(res["gate_passed"], label)
            self.assertEqual(res["effective_exit_code"], 0, label)
            md = coverwhy_ci.render_markdown_summary(res)
            self.assertIn("(NOT a passing gate)", md, label)

        # Defense in depth: _decide_exit must never return "pass" when any fail flag is True.
        for kw in (
            dict(has_hard_error=True, has_threshold_fail=False, has_scope_fail=False),
            dict(has_hard_error=False, has_threshold_fail=True, has_scope_fail=False),
            dict(has_hard_error=False, has_threshold_fail=False, has_scope_fail=True),
        ):
            status, code = coverwhy_ci._decide_exit(
                mode="advisory",
                native_exit_code=0,
                native_test_status="passed",
                diagnostic_status="ok",
                **kw,
            )
            self.assertEqual(status, "advisory", kw)
            self.assertEqual(code, 0, kw)

    def test_native_failure_precedence_signals_overflow_and_missing_or_corrupt(self) -> None:
        head_pass = _write(self.tmp / "head.out", GO_SET_HEAD_PASS)
        corrupt = _write(self.tmp / "corrupt.out", "not valid report data")
        missing = str(self.tmp / "does-not-exist.out")

        for native_code, expected_rc in [(1, 1), (256, 1), (999, 1), (-9, 137), (-15, 143), (-128, 1)]:
            for target in (str(head_pass), str(corrupt), missing):
                for mode in ("advisory", "strict"):
                    res = coverwhy_ci.evaluate_ci(
                        head_paths=[target],
                        mode=mode,
                        native_exit_code=native_code,
                    )
                    self.assertEqual(res["gate_status"], "native_failed", (native_code, target, mode))
                    self.assertFalse(res["gate_passed"])
                    self.assertEqual(res["diagnostic_status"], "native_failed")
                    self.assertEqual(res["effective_exit_code"], expected_rc, (native_code, target, mode))

        # CLI accepts negative signal exit code (-9 -> 137).
        code, out, err = self._run_cli(
            ["--head", str(head_pass), "--mode", "advisory", "--native-exit-code", "-9", "--json"]
        )
        self.assertEqual(code, 137, err)
        data = json.loads(out)
        self.assertFalse(data["gate_passed"])
        self.assertEqual(data["gate_status"], "native_failed")
        self.assertEqual(data["effective_exit_code"], 137)

        # Native failing status with zero exit code wins over missing/corrupt too.
        for status in ("cancelled", "timed_out", "failed"):
            res = coverwhy_ci.evaluate_ci(
                head_paths=[missing],
                mode="advisory",
                native_exit_code=0,
                native_test_status=status,
            )
            self.assertEqual(res["gate_status"], "native_failed")
            self.assertFalse(res["gate_passed"])
            self.assertEqual(res["effective_exit_code"], 1)

    def test_non_finite_max_age_days_and_max_zip_ratio_rejected(self) -> None:
        head = _write(self.tmp / "head.out", GO_SET_HEAD_PASS)
        for bad_age in (float("inf"), float("-inf"), float("nan"), -1.0):
            res = coverwhy_ci.evaluate_ci(
                head_paths=[str(head)],
                created_at="2026-12-30T00:00:00Z",
                max_age_days=bad_age,
                mode="strict",
            )
            self.assertEqual(res["diagnostic_status"], "corrupt", bad_age)
            self.assertFalse(res["gate_passed"])
            self.assertEqual(res["effective_exit_code"], 2, bad_age)

        # Must also reject cleanly in CLI without unhandled OverflowError.
        code, _, err = self._run_cli(
            [
                "--head", str(head),
                "--created-at", "2026-12-30T00:00:00Z",
                "--max-age-days", "inf",
                "--mode", "strict",
            ]
        )
        self.assertEqual(code, 2, err)

        for bad_ratio in (float("inf"), float("-inf"), float("nan"), 0.5):
            with self.assertRaises(coverwhy_ci.CIReportError):
                coverwhy_ci.CollectionLimits(max_zip_ratio=bad_ratio).validate()

        code_r, _, err_r = self._run_cli(
            ["--head", str(head), "--max-zip-ratio", "inf", "--mode", "strict"]
        )
        self.assertEqual(code_r, 2, err_r)
        self.assertIn("max_zip_ratio", err_r)

    def test_stale_future_missing_and_naive_timestamps(self) -> None:
        head = _write(self.tmp / "head.out", GO_SET_HEAD_PASS)
        fixed_now = datetime(2026, 12, 30, 12, 0, 0, tzinfo=timezone.utc)

        r_old = coverwhy_ci.evaluate_ci(
            head_paths=[str(head)],
            created_at="2026-12-20T12:00:00Z",
            max_age_days=7,
            now=fixed_now,
            mode="strict",
        )
        self.assertEqual(r_old["diagnostic_status"], "stale")
        self.assertEqual(r_old["effective_exit_code"], 2)

        r_future = coverwhy_ci.evaluate_ci(
            head_paths=[str(head)],
            created_at="2026-12-30T12:10:00Z",
            max_age_days=7,
            now=fixed_now,
            mode="strict",
        )
        self.assertEqual(r_future["diagnostic_status"], "corrupt")
        self.assertEqual(r_future["effective_exit_code"], 2)

        r_missing_ts = coverwhy_ci.evaluate_ci(
            head_paths=[str(head)],
            max_age_days=7,
            now=fixed_now,
            mode="strict",
        )
        self.assertEqual(r_missing_ts["diagnostic_status"], "stale")
        self.assertEqual(r_missing_ts["effective_exit_code"], 2)

        r_naive = coverwhy_ci.evaluate_ci(
            head_paths=[str(head)],
            created_at="2026-12-30T12:00:00",
            max_age_days=7,
            now=fixed_now,
            mode="strict",
        )
        self.assertEqual(r_naive["diagnostic_status"], "corrupt")
        self.assertEqual(r_naive["effective_exit_code"], 2)

    def test_empty_and_header_only_reports_never_pass(self) -> None:
        empty_dir = self.tmp / "empty_dir"
        empty_dir.mkdir()
        r_dir = coverwhy_ci.evaluate_ci(head_paths=[str(empty_dir)], mode="strict")
        self.assertEqual(r_dir["diagnostic_status"], "missing_artifact")
        self.assertFalse(r_dir["gate_passed"])
        self.assertEqual(r_dir["effective_exit_code"], 2)

        r_dir_adv = coverwhy_ci.evaluate_ci(head_paths=[str(empty_dir)], mode="advisory")
        self.assertEqual(r_dir_adv["gate_status"], "advisory")
        self.assertFalse(r_dir_adv["gate_passed"])
        self.assertIn("(NOT a passing gate)", coverwhy_ci.render_markdown_summary(r_dir_adv))

        empty_manifest = _write(
            self.tmp / "empty_manifest.json",
            json.dumps({"schema": "coverwhy-ci-manifest-v1", "reports": []}),
        )
        r_man = coverwhy_ci.evaluate_ci(head_manifests=[str(empty_manifest)], mode="strict")
        self.assertEqual(r_man["diagnostic_status"], "missing_artifact")
        self.assertFalse(r_man["gate_passed"])
        self.assertEqual(r_man["effective_exit_code"], 2)

        samples = {
            "empty.txt": b"",
            "go_header.out": b"mode: set\n",
            "lcov_header.info": b"TN:\n",
            "lcov_sf_only.info": b"TN:\nSF:src/a.js\nend_of_record\n",
            "cobertura_empty.xml": b'<?xml version="1.0"?><coverage></coverage>',
            "junit_empty.xml": b'<?xml version="1.0"?><testsuite name="s" tests="0" failures="0" errors="0"/>',
        }
        for name, data in samples.items():
            fp = self.tmp / name
            fp.write_bytes(data)
            r = coverwhy_ci.evaluate_ci(head_paths=[str(fp)], mode="strict")
            self.assertEqual(r["diagnostic_status"], "corrupt", name)
            self.assertFalse(r["gate_passed"], name)
            self.assertEqual(r["effective_exit_code"], 2, name)

    def test_conflicting_manifests_cli_override_and_bool_provenance_rejected(self) -> None:
        _write(self.tmp / "cm/a.out", GO_SET_HEAD_PASS)
        _write(self.tmp / "cm/b.out", GO_SET_HEAD_SCOPE)
        m1 = _write(
            self.tmp / "cm/m1.json",
            json.dumps({
                "schema": "coverwhy-ci-manifest-v1",
                "commit_sha": "a" * 40,
                "created_at": "2026-12-30T11:00:00Z",
                "reports": ["a.out"],
            }),
        )
        m2 = _write(
            self.tmp / "cm/m2.json",
            json.dumps({
                "schema": "coverwhy-ci-manifest-v1",
                "commit_sha": "b" * 40,
                "created_at": "2020-01-01T00:00:00Z",
                "reports": ["b.out"],
            }),
        )
        r_conflict = coverwhy_ci.evaluate_ci(
            head_manifests=[str(m1), str(m2)],
            expected_commit="a" * 40,
            max_age_days=1,
            now=datetime(2026, 12, 30, 12, 0, 0, tzinfo=timezone.utc),
            mode="strict",
        )
        self.assertEqual(r_conflict["diagnostic_status"], "mismatch")
        self.assertFalse(r_conflict["gate_passed"])
        self.assertEqual(r_conflict["effective_exit_code"], 2)

        # CLI --commit-sha must not silently mask a conflicting manifest commit_sha.
        r_override = coverwhy_ci.evaluate_ci(
            head_manifests=[str(m2)],
            commit_sha="a" * 40,
            expected_commit="a" * 40,
            mode="strict",
        )
        self.assertEqual(r_override["diagnostic_status"], "mismatch")
        self.assertFalse(r_override["gate_passed"])
        self.assertEqual(r_override["effective_exit_code"], 2)

        # Boolean provenance field in manifest must be rejected as corrupt.
        m_bool = _write(
            self.tmp / "cm/bool.json",
            json.dumps({
                "schema": "coverwhy-ci-manifest-v1",
                "commit_sha": True,
                "reports": ["a.out"],
            }),
        )
        r_bool = coverwhy_ci.evaluate_ci(head_manifests=[str(m_bool)], mode="strict")
        self.assertEqual(r_bool["diagnostic_status"], "corrupt")
        self.assertFalse(r_bool["gate_passed"])
        self.assertEqual(r_bool["effective_exit_code"], 2)

    def test_expected_inventory_optional_vs_required(self) -> None:
        _write(self.tmp / "inv/a.out", GO_SET_HEAD_PASS)
        m = _write(
            self.tmp / "inv/manifest.json",
            json.dumps({
                "schema": "coverwhy-ci-manifest-v1",
                "expected_reports": [
                    {"name": "a.out", "kind": "coverage", "required": True},
                    {"name": "opt.out", "kind": "coverage", "required": False},
                ],
                "reports": ["a.out"],
            }),
        )
        r_ok = coverwhy_ci.evaluate_ci(head_manifests=[str(m)], mode="strict")
        self.assertEqual(r_ok["expected_reports"]["status"], "complete")
        self.assertTrue(r_ok["gate_passed"])
        self.assertEqual(r_ok["effective_exit_code"], 0)

        r_miss_junit = coverwhy_ci.evaluate_ci(
            head_manifests=[str(m)],
            expect_junit=["tests.xml"],
            mode="strict",
        )
        self.assertEqual(r_miss_junit["expected_reports"]["status"], "missing_artifact")
        self.assertEqual(r_miss_junit["expected_reports"]["missing"], ["tests.xml"])
        self.assertFalse(r_miss_junit["gate_passed"])
        self.assertEqual(r_miss_junit["effective_exit_code"], 2)

    def test_zip_case_collision_trailing_space_and_size_caps(self) -> None:
        case_zip = _make_zip(
            self.tmp / "case.zip",
            [("Report.out", GO_SET_HEAD_PASS.encode(), None), ("report.out", GO_SET_HEAD_DROP.encode(), None)],
        )
        r_case = coverwhy_ci.evaluate_ci(head_paths=[str(case_zip)], mode="strict")
        self.assertEqual(r_case["diagnostic_status"], "corrupt")
        self.assertEqual(r_case["effective_exit_code"], 2)

        tspace_zip = _make_zip(
            self.tmp / "tspace.zip",
            [("report.out ", GO_SET_HEAD_PASS.encode(), None)],
        )
        r_space = coverwhy_ci.evaluate_ci(head_paths=[str(tspace_zip)], mode="strict")
        self.assertEqual(r_space["diagnostic_status"], "corrupt")
        self.assertEqual(r_space["effective_exit_code"], 2)

        total_zip = _make_zip(
            self.tmp / "total.zip",
            [("a.out", GO_SET_HEAD_PASS.encode(), None), ("b.out", GO_SET_HEAD_SCOPE.encode(), None)],
        )
        for limits in (
            coverwhy_ci.CollectionLimits(max_files=1),
            coverwhy_ci.CollectionLimits(max_file_bytes=20),
            coverwhy_ci.CollectionLimits(max_total_bytes=60),
        ):
            r_lim = coverwhy_ci.evaluate_ci(head_paths=[str(total_zip)], mode="strict", limits=limits)
            self.assertEqual(r_lim["diagnostic_status"], "corrupt", limits)
            self.assertEqual(r_lim["effective_exit_code"], 2, limits)

        empty_zip = _make_zip(self.tmp / "empty.zip", [])
        r_empty = coverwhy_ci.evaluate_ci(head_paths=[str(empty_zip)], mode="strict")
        self.assertEqual(r_empty["diagnostic_status"], "corrupt")
        self.assertEqual(r_empty["effective_exit_code"], 2)

        dir_zip = _make_zip(self.tmp / "dir.zip", [("sub/", b"", None)])
        r_dir = coverwhy_ci.evaluate_ci(head_paths=[str(dir_zip)], mode="strict")
        self.assertEqual(r_dir["diagnostic_status"], "corrupt")
        self.assertEqual(r_dir["effective_exit_code"], 2)

    def test_malformed_json_utf8_xml_and_trailing_garbage(self) -> None:
        bad_manifests = {
            "nan.json": b'{"schema":"coverwhy-ci-manifest-v1","x":NaN,"reports":[]}',
            "inf.json": b'{"schema":"coverwhy-ci-manifest-v1","x":Infinity,"reports":[]}',
            "list.json": b"[]",
            "bad_utf8.json": b"\xff\xfe{}",
            "trailing.json": b'{"schema":"coverwhy-ci-manifest-v1","reports":[]} trailing',
        }
        for name, data in bad_manifests.items():
            fp = self.tmp / name
            fp.write_bytes(data)
            r = coverwhy_ci.evaluate_ci(head_manifests=[str(fp)], mode="strict")
            self.assertEqual(r["diagnostic_status"], "corrupt", name)
            self.assertEqual(r["effective_exit_code"], 2, name)

        bad_reports = {
            "bad_utf8.out": b"\xff\xfe\x00\x01",
            "bad_xml.xml": b"<testsuite><broken",
            "trailing_covpy.json": b'{"meta":{"version":"7.6"},"files":{"a.py":{"executed_lines":[1],"missing_lines":[]}}} garbage',
            "nan_covpy.json": b'{"meta":{"version":"7.6"},"files":{"a.py":{"executed_lines":[NaN],"missing_lines":[]}}}',
        }
        for name, data in bad_reports.items():
            fp = self.tmp / name
            fp.write_bytes(data)
            r = coverwhy_ci.evaluate_ci(head_paths=[str(fp)], mode="strict")
            self.assertEqual(r["diagnostic_status"], "corrupt", name)
            self.assertEqual(r["effective_exit_code"], 2, name)

    def test_stderr_workflow_command_escaping_and_secret_non_disclosure(self) -> None:
        script = Path(__file__).resolve().parent / "coverwhy_ci.py"
        secrets = {
            "GITHUB_TOKEN": "ghp_REDTEAM_SECRET_123456",
            "CODECOV_TOKEN": "cc_REDTEAM_SECRET_654321",
            "AWS_SECRET_ACCESS_KEY": "aws_REDTEAM_SECRET_abcdef",
            "CI_JOB_TOKEN": "gl_REDTEAM_SECRET_fedcba",
            "BUILDKITE_AGENT_ACCESS_TOKEN": "bk_REDTEAM_SECRET_098765",
        }
        env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": os.environ.get("HOME", ""),
            "GITHUB_ACTIONS": "true",
            "GITHUB_REPOSITORY": "o/r",
            "GITHUB_SHA": "a" * 40,
            **secrets,
        }
        head = _write(self.tmp / "head.out", GO_SET_HEAD_PASS)
        json_out = self.tmp / "out.json"
        md_out = self.tmp / "out.md"

        # Pass path
        proc_ok = subprocess.run(
            [
                sys.executable, str(script),
                "--head", str(head),
                "--mode", "strict",
                "--json-out", str(json_out),
                "--summary-out", str(md_out),
                "--json",
            ],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_ok.returncode, 0, proc_ok.stderr)
        combined_ok = proc_ok.stdout + proc_ok.stderr + json_out.read_text() + md_out.read_text()
        for secret in secrets.values():
            self.assertNotIn(secret, combined_ok)

        # Error path with workflow-command injection in bad flag value
        proc_err = subprocess.run(
            [
                sys.executable, str(script),
                "--head", "##[error]pwn::set-output name=x::y",
                "--max-zip-ratio", "inf",
                "--mode", "strict",
            ],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_err.returncode, 2)
        for secret in secrets.values():
            self.assertNotIn(secret, proc_err.stdout + proc_err.stderr)

        # Direct stderr escaping check via invalid output path containing ##[ and ::
        code_e, out_e, err_e = self._run_cli(
            [
                "--head", str(head),
                "--max-files", "0",
                "--mode", "strict",
            ]
        )
        self.assertEqual(code_e, 2)
        self.assertNotIn("##[", out_e + err_e)
        self.assertNotIn("::", out_e + err_e)

        # Zero-width split workflow command neutralized in _md_cell and stderr sanitizer.
        self.assertNotIn("##[", coverwhy_ci._md_cell("##\u200b[error]x"))
        self.assertNotIn("::", coverwhy_ci._md_cell(":\u200b:set-output name=a::b"))
        self.assertNotIn("##[", coverwhy_ci._sanitize_stderr_msg("##[error]x::set-output name=a::b"))
        self.assertNotIn("::", coverwhy_ci._sanitize_stderr_msg("##[error]x::set-output name=a::b"))

    def test_wave4_lcov_cobertura_covpy_and_junit_compatibility(self) -> None:
        lcov_base = (
            "TN:\nSF:src/a.js\nFN:1,foo\nFNDA:1,foo\nFNF:1\nFNH:1\n"
            "BRDA:1,0,0,1\nBRDA:1,0,1,0\nBRF:2\nBRH:1\n"
            "DA:1,1\nDA:2,1\nLF:2\nLF:1\nLH:2\nend_of_record\n"
        )
        lcov_head = (
            "TN:\nSF:src/a.js\nFN:1,foo\nFNDA:1,foo\nFNF:1\nFNH:1\n"
            "BRDA:1,0,0,1\nBRDA:1,0,1,0\nBRF:2\nBRH:1\n"
            "DA:1,1\nDA:2,0\nLF:2\nLH:1\nend_of_record\n"
        )
        cob_base = (
            '<?xml version="1.0"?><coverage version="1.0" line-rate="1.0" branch-rate="0.5" lines-covered="2" lines-valid="2">'
            '<packages><package name="p"><classes><class name="C" filename="src/c.py">'
            '<lines><line number="1" hits="1" branch="true" condition-coverage="50% (1/2)"/>'
            '<line number="2" hits="1"/></lines></class></classes></package></packages></coverage>'
        )
        cob_head = (
            '<?xml version="1.0"?><coverage version="1.0" line-rate="0.5" branch-rate="0.5" lines-covered="1" lines-valid="2">'
            '<packages><package name="p"><classes><class name="C" filename="src/c.py">'
            '<lines><line number="1" hits="1" branch="true" condition-coverage="50% (1/2)"/>'
            '<line number="2" hits="0"/></lines></class></classes></package></packages></coverage>'
        )
        _write(self.tmp / "w4_b/cov.info", lcov_base)
        _write(self.tmp / "w4_h/cov.info", lcov_head)
        _write(self.tmp / "w4_b/cov.xml", cob_base)
        _write(self.tmp / "w4_h/cov.xml", cob_head)
        _write(self.tmp / "w4_b/py.json", COV_PY_JSON)
        _write(self.tmp / "w4_h/py.json", COV_PY_JSON)
        _write(self.tmp / "w4_b/junit.xml", JUNIT_PASS)
        _write(self.tmp / "w4_h/junit.xml", JUNIT_PASS)

        res = coverwhy_ci.evaluate_ci(
            base_paths=[str(self.tmp / "w4_b")],
            head_paths=[str(self.tmp / "w4_h")],
            mode="strict",
            max_drop_pp="10",
        )
        self.assertEqual(res["diagnostic_status"], "threshold_failed")
        self.assertFalse(res["gate_passed"])
        self.assertEqual(res["effective_exit_code"], 1)
        self.assertEqual(res["junit"]["status"], "compared")
        by_key = {g["key"]: g for g in res["coverage"]["groups"]}
        self.assertEqual(by_key["lcov:lines"]["status"], "threshold_failed")
        self.assertEqual(by_key["cobertura:lines"]["status"], "threshold_failed")
        self.assertEqual(by_key["coverage-py:executable lines"]["status"], "ok")

    def test_multi_shard_strict_scope_group_status(self) -> None:
        other_shard = (
            "mode: set\n"
            "example.com/pkg/c.go:1.1,2.2 1 1\n"
            "example.com/pkg/c.go:3.1,4.2 1 1\n"
        )
        _write(self.tmp / "ms_b/s1.out", GO_SET_BASE)
        _write(self.tmp / "ms_b/s2.out", other_shard)
        _write(self.tmp / "ms_h/s1.out", GO_SET_HEAD_SCOPE)
        _write(self.tmp / "ms_h/s2.out", other_shard)
        res = coverwhy_ci.evaluate_ci(
            base_paths=[str(self.tmp / "ms_b")],
            head_paths=[str(self.tmp / "ms_h")],
            strict_scope=True,
            mode="strict",
        )
        self.assertEqual(res["diagnostic_status"], "scope_changed")
        self.assertEqual(res["coverage"]["groups"][0]["status"], "scope_changed")
        self.assertFalse(res["gate_passed"])
        self.assertEqual(res["effective_exit_code"], 1)


if __name__ == "__main__":
    unittest.main()
