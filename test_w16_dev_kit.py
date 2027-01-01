"""Unit and end-to-end verification tests for examples/w16-dev-kit."""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Dict, List

REPO_ROOT = Path(__file__).resolve().parent
KIT_DIR = REPO_ROOT / "examples" / "w16-dev-kit"
PRODUCE_PY = KIT_DIR / "produce.py"
RUN_PAIR_SH = KIT_DIR / "run_pair.sh"
RUN_PAIR_PS1 = KIT_DIR / "run_pair.ps1"
TOOL_VERSIONS_JSON = KIT_DIR / "TOOL_VERSIONS.json"

PUBLISHED_080_COMMIT = "9737295fe73c27744bfb04f756e9d2e2e434cbf4"
RUNNABLE_LANGS = ("python", "node", "go")
SCENARIOS = (
    "missing_scope",
    "changed_lines",
    "test_skip_failure",
    "absent_shard",
    "baseline_update",
    "safe_comparison",
)
W16_ONLY_CLI_NAMES = frozenset({
    "coverwhy-ci",
    "coverwhy-check",
    "coverwhy-history",
    "coverwhy-gcov",
    "coverwhy-migrate",
})
W16_ONLY_FLAGS = frozenset({
    "--component",
    "--indirect-coverage",
    "--max-indirect-loss",
    "--base-report-root",
    "--baseline-kind",
    "--expected-baseline-kind",
    "--fail-on-missing",
})
SECRET_RES = (
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY"),
)


def _kit_env() -> Dict[str, str]:
    env = os.environ.copy()
    pipx_bin = "/opt/pipx/bin"
    if os.path.isdir(pipx_bin) and pipx_bin not in env.get("PATH", "").split(os.pathsep):
        env["PATH"] = pipx_bin + os.pathsep + env.get("PATH", "")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PIP_NO_INDEX"] = "1"
    env["GOPROXY"] = "off"
    env["GOSUMDB"] = "off"
    return env


def _cli_cmd(name: str) -> List[str]:
    mapping = {
        "coverwhy": [sys.executable, str(REPO_ROOT / "coverwhy.py")],
        "coverwhy-tests": [sys.executable, str(REPO_ROOT / "testhealth.py")],
        "coverwhy-baseline": [sys.executable, str(REPO_ROOT / "baseline.py")],
        "coverwhy-ci": [sys.executable, str(REPO_ROOT / "coverwhy_ci.py")],
    }
    return mapping[name]


class TestW16DevKit(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory(prefix="w16-devkit-test-")
        cls.tmp = Path(cls._tmpdir.name)
        cls.cwd_outside = cls.tmp / "fresh-cwd"
        cls.cwd_outside.mkdir()
        cls.full_out = cls.tmp / "full-output"
        cls._source_snapshot = sorted(
            p.relative_to(KIT_DIR).as_posix() for p in KIT_DIR.rglob("*") if p.is_file()
        )
        proc = subprocess.run(
            ["bash", str(RUN_PAIR_SH), "--out-dir", str(cls.full_out), "--language", "all", "--scenario", "all", "--json"],
            cwd=cls.cwd_outside,
            env=_kit_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=120,
            check=False,
        )
        if proc.returncode != 0:
            raise AssertionError(f"run_pair.sh failed ({proc.returncode}): {proc.stderr}\n{proc.stdout}")
        cls.summary = json.loads(proc.stdout)
        cls.manifest = json.loads((cls.full_out / "MANIFEST.json").read_text(encoding="utf-8"))

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmpdir.cleanup()

    def test_01_kit_files_and_tool_versions_matrix(self) -> None:
        self.assertTrue(PRODUCE_PY.is_file())
        self.assertTrue(RUN_PAIR_SH.is_file())
        self.assertTrue(RUN_PAIR_PS1.is_file())
        meta = json.loads(TOOL_VERSIONS_JSON.read_text(encoding="utf-8"))
        for lang in RUNNABLE_LANGS:
            self.assertEqual(meta["languages"][lang]["status"], "available_offline")
            self.assertFalse(meta["languages"][lang]["network_required"])
        for lang in ("java", "dotnet"):
            self.assertEqual(meta["languages"][lang]["status"], "unavailable_offline_coverage_tool")
            self.assertEqual(meta["languages"][lang]["coverage_formats"], [])
        self.assertFalse(meta["shell_wrappers"]["powershell"]["verified_on_linux"])

    def test_02_source_tree_not_mutated_by_run(self) -> None:
        after = sorted(p.relative_to(KIT_DIR).as_posix() for p in KIT_DIR.rglob("*") if p.is_file())
        self.assertEqual(self._source_snapshot, after)

    def test_03_manifest_covers_all_languages_and_scenarios(self) -> None:
        self.assertEqual(self.manifest["schema"], "coverwhy-w16-dev-kit-manifest-v1")
        self.assertFalse(self.manifest["network_required"])
        self.assertEqual(sorted(self.manifest["languages_executed"]), sorted(RUNNABLE_LANGS))
        self.assertEqual(sorted(self.manifest["scenarios_executed"]), sorted(SCENARIOS))
        self.assertIn("java", self.manifest["languages_unavailable_offline"])
        self.assertIn("dotnet", self.manifest["languages_unavailable_offline"])
        self.assertGreaterEqual(self.summary["artifact_count"], 100)

    def test_04_posix_verify_succeeds_from_outside_checkout(self) -> None:
        proc = subprocess.run(
            ["bash", str(RUN_PAIR_SH), "--verify", str(self.full_out), "--json"],
            cwd=self.cwd_outside,
            env=_kit_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertTrue(data["verified"])
        self.assertEqual(data["artifact_count"], len(self.manifest["artifacts"]))

    def test_05_unavailable_java_refused_without_fabricating_report(self) -> None:
        out = self.tmp / "java-attempt"
        proc = subprocess.run(
            [sys.executable, str(PRODUCE_PY), "--out-dir", str(out), "--language", "java"],
            cwd=self.cwd_outside,
            env=_kit_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(proc.returncode, 3)
        self.assertIn("unavailable_offline_coverage_tool", proc.stderr)
        self.assertFalse(out.exists())

    def test_06_unavailable_dotnet_refused_without_fabricating_report(self) -> None:
        out = self.tmp / "dotnet-attempt"
        proc = subprocess.run(
            [sys.executable, str(PRODUCE_PY), "--out-dir", str(out), "--language", "dotnet"],
            cwd=self.cwd_outside,
            env=_kit_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(proc.returncode, 3)
        self.assertIn("unavailable_offline_coverage_tool", proc.stderr)
        self.assertFalse(out.exists())

    def test_07_existing_empty_output_dir_refused(self) -> None:
        existing = self.tmp / "existing-empty"
        existing.mkdir()
        proc = subprocess.run(
            [sys.executable, str(PRODUCE_PY), "--out-dir", str(existing), "--language", "python", "--scenario", "safe_comparison"],
            cwd=self.cwd_outside,
            env=_kit_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("already exists", proc.stderr)
        self.assertEqual(list(existing.iterdir()), [])

    def test_08_existing_nonempty_output_dir_preserved(self) -> None:
        existing = self.tmp / "existing-nonempty"
        existing.mkdir()
        sentinel = existing / "keep.txt"
        sentinel.write_text("do-not-touch\n", encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, str(PRODUCE_PY), "--out-dir", str(existing), "--language", "node", "--scenario", "safe_comparison"],
            cwd=self.cwd_outside,
            env=_kit_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "do-not-touch\n")

    def test_09_symlink_output_dir_and_parent_refused(self) -> None:
        real_parent = self.tmp / "real-parent"
        real_parent.mkdir()
        link_parent = self.tmp / "link-parent"
        link_parent.symlink_to(real_parent)
        p1 = subprocess.run(
            [sys.executable, str(PRODUCE_PY), "--out-dir", str(link_parent / "out"), "--language", "go", "--scenario", "safe_comparison"],
            cwd=self.cwd_outside,
            env=_kit_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(p1.returncode, 2)
        self.assertIn("symlink", p1.stderr)
        link_out = self.tmp / "link-out"
        link_out.symlink_to(real_parent)
        p2 = subprocess.run(
            [sys.executable, str(PRODUCE_PY), "--out-dir", str(link_out), "--language", "go", "--scenario", "safe_comparison"],
            cwd=self.cwd_outside,
            env=_kit_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(p2.returncode, 2)

    def test_10_output_dir_inside_kit_source_refused(self) -> None:
        inside = KIT_DIR / "should-not-exist-out"
        proc = subprocess.run(
            [sys.executable, str(PRODUCE_PY), "--out-dir", str(inside), "--language", "python", "--scenario", "safe_comparison"],
            cwd=self.cwd_outside,
            env=_kit_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("source tree", proc.stderr)
        self.assertFalse(inside.exists())

    def test_11_missing_tool_failure_controls(self) -> None:
        missing = str(self.tmp / "no-such-binary-xyz")
        cases = [
            ("--language", "python", "--coverage-bin", missing),
            ("--language", "python", "--pytest-bin", missing),
            ("--language", "node", "--node-bin", missing),
            ("--language", "go", "--go-bin", missing),
        ]
        for idx, extra in enumerate(cases):
            out = self.tmp / f"missing-tool-{idx}"
            proc = subprocess.run(
                [sys.executable, str(PRODUCE_PY), "--out-dir", str(out), "--scenario", "safe_comparison", *extra],
                cwd=self.cwd_outside,
                env=_kit_env(),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=15,
                check=False,
            )
            self.assertEqual(proc.returncode, 2, f"{extra}: {proc.stderr}")
            self.assertIn("missing required tool", proc.stderr)
            self.assertFalse(out.exists())

    def test_12_verify_rejects_missing_tampered_extra_and_unreadable(self) -> None:
        # Missing dir
        p_missing = subprocess.run(
            [sys.executable, str(PRODUCE_PY), "--verify", str(self.tmp / "nope")],
            cwd=self.cwd_outside,
            env=_kit_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(p_missing.returncode, 1)

        # Copy full_out to test mutations safely
        copy_dir = self.tmp / "tamper-copy"
        shutil.copytree(self.full_out, copy_dir)
        target = copy_dir / "safe_comparison" / "python" / "base" / "coverage.json"
        target.write_text(target.read_text(encoding="utf-8") + " ", encoding="utf-8")
        p_tamper = subprocess.run(
            [sys.executable, str(PRODUCE_PY), "--verify", str(copy_dir)],
            cwd=self.cwd_outside,
            env=_kit_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(p_tamper.returncode, 1)
        self.assertIn("mismatched", p_tamper.stderr)

        # Restore, add extra file
        shutil.copy2(self.full_out / "safe_comparison" / "python" / "base" / "coverage.json", target)
        (copy_dir / "unexpected.txt").write_text("hi\n", encoding="utf-8")
        p_extra = subprocess.run(
            [sys.executable, str(PRODUCE_PY), "--verify", str(copy_dir)],
            cwd=self.cwd_outside,
            env=_kit_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(p_extra.returncode, 1)
        self.assertIn("extra", p_extra.stderr)

        # Remove extra, delete expected file
        (copy_dir / "unexpected.txt").unlink()
        target.unlink()
        p_del = subprocess.run(
            [sys.executable, str(PRODUCE_PY), "--verify", str(copy_dir)],
            cwd=self.cwd_outside,
            env=_kit_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(p_del.returncode, 1)
        self.assertIn("missing", p_del.stderr)

        # Corrupt MANIFEST.json
        (copy_dir / "MANIFEST.json").write_text("{not-json", encoding="utf-8")
        p_bad = subprocess.run(
            [sys.executable, str(PRODUCE_PY), "--verify", str(copy_dir)],
            cwd=self.cwd_outside,
            env=_kit_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(p_bad.returncode, 1)
        self.assertIn("unreadable", p_bad.stderr)

    def test_13_zero_leaked_home_paths_or_secrets(self) -> None:
        home = str(Path.home())
        for path in sorted(self.full_out.rglob("*")):
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            rel = path.relative_to(self.full_out).as_posix()
            self.assertNotIn(home, text, f"leaked home path in {rel}")
            self.assertNotIn(str(self.full_out), text, f"leaked output root in {rel}")
            self.assertNotIn('hostname="devbox"', text, f"leaked hostname in {rel}")
            for pat in SECRET_RES:
                self.assertIsNone(pat.search(text), f"secret-like pattern in {rel}")

    def test_14_all_xml_and_json_artifacts_parse_cleanly(self) -> None:
        xml_count = 0
        json_count = 0
        for path in sorted(self.full_out.rglob("*")):
            if not path.is_file():
                continue
            if path.suffix == ".xml":
                xml_count += 1
                ET.parse(path)
            elif path.name == "go-test.json":
                json_count += 1
                lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
                self.assertGreater(len(lines), 0, f"empty NDJSON in {path}")
                for ln in lines:
                    json.loads(ln)
            elif path.suffix == ".json":
                json_count += 1
                json.loads(path.read_text(encoding="utf-8"))
        self.assertGreater(xml_count, 20)
        self.assertGreater(json_count, 20)

    def test_15_missing_scope_catches_denominator_shrink_all_languages(self) -> None:
        for lang in RUNNABLE_LANGS:
            info = self.manifest["results"]["missing_scope"][lang]
            self.assertEqual(info["runs"]["base"]["native_exit_code"], 0)
            self.assertEqual(info["runs"]["head"]["native_exit_code"], 0)
            cmd = info["coverwhy_commands"]["published_0_8_0"][0]
            parts = shlex.split(cmd)
            proc = subprocess.run(_cli_cmd(parts[0]) + parts[1:], cwd=self.full_out, env=_kit_env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30, check=False)
            self.assertEqual(proc.returncode, 1, f"{lang}: {proc.stdout}\n{proc.stderr}")
            self.assertIn("because less code was measured", proc.stdout)

    def test_16_changed_lines_python_pass_and_fail(self) -> None:
        info = self.manifest["results"]["changed_lines"]["python"]
        patch = self.full_out / "changed_lines" / "python" / "change.patch"
        self.assertIn("@@", patch.read_text(encoding="utf-8"))
        pass_parts = shlex.split(info["coverwhy_commands"]["published_0_8_0"][0])
        fail_parts = shlex.split(info["coverwhy_commands"]["published_0_8_0"][1])
        p_pass = subprocess.run(_cli_cmd(pass_parts[0]) + pass_parts[1:] + ["--json"], cwd=self.full_out, env=_kit_env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30, check=False)
        p_fail = subprocess.run(_cli_cmd(fail_parts[0]) + fail_parts[1:] + ["--json"], cwd=self.full_out, env=_kit_env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30, check=False)
        self.assertEqual(p_pass.returncode, 0, f"stdout={p_pass.stdout}\nstderr={p_pass.stderr}")
        self.assertEqual(p_fail.returncode, 1, f"stdout={p_fail.stdout}\nstderr={p_fail.stderr}")
        # The real patch adds blank physical lines 9 and 10 and six
        # executable lines 11–16. Keep strict threshold semantics, but
        # supply the retained exact head source to prove non-code lines.
        source = (patch.parent / info["source_root"] / "billing.py").read_text(encoding="utf-8")
        self.assertEqual(source.splitlines()[8:10], ["", ""])
        for label, process, covered, missed, gate_status in (
            ("head-pass", p_pass, [11, 12, 13, 14, 15, 16], [], "pass"),
            ("head-fail", p_fail, [11, 12, 14, 16], [13, 15], "fail"),
        ):
            self.assertEqual(info["runs"][label]["native_exit_code"], 0)
            native = json.loads((patch.parent / label / "coverage.json").read_text(encoding="utf-8"))["files"]["billing.py"]
            self.assertEqual([line for line in native["executed_lines"] if line >= 9], covered)
            self.assertEqual([line for line in native["missing_lines"] if line >= 9], missed)
            result = json.loads(process.stdout)
            row = next(row for row in result["files"] if row["file"] == "billing.py")
            self.assertEqual(row["changed_covered"], covered)
            self.assertEqual(row["changed_missed"], missed)
            self.assertEqual(row["changed_skipped_non_code"], [9, 10])
            self.assertEqual(row["changed_unmapped"], [])
            self.assertTrue(result["source_aware"])
            self.assertTrue(result["changed_line_gate"]["complete"])
            self.assertEqual(result["changed_line_gate"]["status"], gate_status)
            self.assertEqual((result["changed_line_gate"]["covered"], result["changed_line_gate"]["measured"]), (len(covered), 6))

        # Report-only native evidence is not enough to waive the two lines.
        root_index = pass_parts.index("--source-root")
        report_only = pass_parts[:root_index] + pass_parts[root_index + 2:]
        p_report_only = subprocess.run(_cli_cmd(report_only[0]) + report_only[1:] + ["--json"], cwd=self.full_out, env=_kit_env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30, check=False)
        self.assertEqual(p_report_only.returncode, 1, f"stdout={p_report_only.stdout}\nstderr={p_report_only.stderr}")
        unrooted = json.loads(p_report_only.stdout)
        self.assertFalse(unrooted["changed_line_gate"]["complete"])
        self.assertEqual(unrooted["summary"]["changed_unmapped"], 2)
        self.assertEqual(unrooted["files"][0]["changed_unmapped"], [9, 10])
        self.assertIsNone(unrooted["summary"]["changed_line_coverage_pct"])

    def test_17_changed_lines_node_pass_and_fail(self) -> None:
        info = self.manifest["results"]["changed_lines"]["node"]
        pass_parts = shlex.split(info["coverwhy_commands"]["published_0_8_0"][0])
        fail_parts = shlex.split(info["coverwhy_commands"]["published_0_8_0"][1])
        p_pass = subprocess.run(_cli_cmd(pass_parts[0]) + pass_parts[1:], cwd=self.full_out, env=_kit_env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30, check=False)
        p_fail = subprocess.run(_cli_cmd(fail_parts[0]) + fail_parts[1:], cwd=self.full_out, env=_kit_env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30, check=False)
        self.assertEqual(p_pass.returncode, 0, f"stdout={p_pass.stdout}\nstderr={p_pass.stderr}")
        self.assertEqual(p_fail.returncode, 1, f"stdout={p_fail.stdout}\nstderr={p_fail.stderr}")
        self.assertIn("changed-line", p_fail.stderr)

    def test_18_changed_lines_go_explicitly_refuses_statement_diff(self) -> None:
        info = self.manifest["results"]["changed_lines"]["go"]
        self.assertEqual(info["changed_lines_mode"], "unsupported_statement_format_refused")
        parts = shlex.split(info["coverwhy_commands"]["published_0_8_0"][0])
        proc = subprocess.run(_cli_cmd(parts[0]) + parts[1:], cwd=self.full_out, env=_kit_env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30, check=False)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("statements", proc.stderr)

    def test_19_test_skip_failure_preserves_exit_and_catches_regression(self) -> None:
        for lang in RUNNABLE_LANGS:
            info = self.manifest["results"]["test_skip_failure"][lang]
            self.assertEqual(info["runs"]["base"]["native_exit_code"], 0)
            self.assertEqual(info["runs"]["head"]["native_exit_code"], 1)
            tests = info["runs"]["head"]["tests"]
            skip_key = "skip" if lang == "go" else "skipped"
            fail_key = "fail" if lang == "go" else "failure"
            self.assertEqual(tests[skip_key], 1, f"{lang}: {tests}")
            self.assertEqual(tests[fail_key], 1, f"{lang}: {tests}")
            # Private W16 coverwhy-ci preserves native failure
            ci_parts = shlex.split(info["coverwhy_commands"]["private_w16_preview"][0])
            p_ci = subprocess.run(_cli_cmd(ci_parts[0]) + ci_parts[1:], cwd=self.full_out, env=_kit_env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30, check=False)
            self.assertEqual(p_ci.returncode, 1, f"{lang}: {p_ci.stdout}\n{p_ci.stderr}")
            self.assertIn("native_failed", p_ci.stdout)
            # Published 0.8.0 coverwhy-tests catches real pass->fail regression for Python & Node
            if lang in ("python", "node"):
                th_parts = shlex.split(info["coverwhy_commands"]["published_0_8_0"][0])
                p_th = subprocess.run(_cli_cmd(th_parts[0]) + th_parts[1:], cwd=self.full_out, env=_kit_env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30, check=False)
                self.assertEqual(p_th.returncode, 1, f"{lang}: {p_th.stdout}\n{p_th.stderr}")
                self.assertIn("regressed", p_th.stdout)
            else:
                self.assertEqual(info["junit_xml"], "unavailable_native_without_third_party")

    def test_20_absent_shard_detected_not_treated_as_zero(self) -> None:
        for lang in RUNNABLE_LANGS:
            info = self.manifest["results"]["absent_shard"][lang]
            spec = json.loads((self.full_out / "absent_shard" / lang / "expected_shards.json").read_text(encoding="utf-8"))
            self.assertEqual(len(spec["expected_shards"]), 2)
            missing_name = spec["missing_in_head"][0]
            self.assertFalse((self.full_out / "absent_shard" / lang / "head" / "shards" / missing_name).exists())
            cw_parts = shlex.split(info["coverwhy_commands"]["published_0_8_0"][0])
            p_cw = subprocess.run(_cli_cmd(cw_parts[0]) + cw_parts[1:], cwd=self.full_out, env=_kit_env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30, check=False)
            self.assertEqual(p_cw.returncode, 1)
            self.assertIn(missing_name, p_cw.stderr)
            ci_parts = shlex.split(info["coverwhy_commands"]["private_w16_preview"][0])
            p_ci = subprocess.run(_cli_cmd(ci_parts[0]) + ci_parts[1:], cwd=self.full_out, env=_kit_env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30, check=False)
            self.assertEqual(p_ci.returncode, 2)

    def test_21_baseline_update_rejects_stale_and_accepts_promoted(self) -> None:
        for lang in RUNNABLE_LANGS:
            info = self.manifest["results"]["baseline_update"][lang]
            self.assertTrue(info["baseline_manifests_created"])
            stale_parts = shlex.split(info["coverwhy_commands"]["published_0_8_0"][0])
            prom_parts = shlex.split(info["coverwhy_commands"]["published_0_8_0"][1])
            p_stale = subprocess.run(_cli_cmd(stale_parts[0]) + stale_parts[1:], cwd=self.full_out, env=_kit_env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30, check=False)
            p_prom = subprocess.run(_cli_cmd(prom_parts[0]) + prom_parts[1:], cwd=self.full_out, env=_kit_env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30, check=False)
            self.assertEqual(p_stale.returncode, 1)
            self.assertIn("commit SHA mismatch", p_stale.stderr)
            self.assertEqual(p_prom.returncode, 0, p_prom.stderr)

    def test_22_safe_comparison_passes_strict_scope_all_languages(self) -> None:
        for lang in RUNNABLE_LANGS:
            info = self.manifest["results"]["safe_comparison"][lang]
            parts = shlex.split(info["coverwhy_commands"]["published_0_8_0"][0])
            proc = subprocess.run(_cli_cmd(parts[0]) + parts[1:], cwd=self.full_out, env=_kit_env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30, check=False)
            self.assertEqual(proc.returncode, 0, f"{lang}: {proc.stdout}\n{proc.stderr}")
            self.assertIn("Diagnosis [better]", proc.stdout)

    def test_23_deterministic_semantic_reproducibility(self) -> None:
        run_a = self.tmp / "repro-a"
        run_b = self.tmp / "repro-b"
        for out in (run_a, run_b):
            proc = subprocess.run(
                [sys.executable, str(PRODUCE_PY), "--out-dir", str(out), "--language", "all", "--scenario", "safe_comparison"],
                cwd=self.cwd_outside,
                env=_kit_env(),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=60,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
        ma = json.loads((run_a / "MANIFEST.json").read_text(encoding="utf-8"))
        mb = json.loads((run_b / "MANIFEST.json").read_text(encoding="utf-8"))
        self.assertEqual(ma["results"], mb["results"])
        self.assertEqual(sorted(ma["artifacts"].keys()), sorted(mb["artifacts"].keys()))

    def test_24_published_080_commands_contain_no_w16_only_clis_or_flags(self) -> None:
        for scen, langs in self.manifest["results"].items():
            for lang, info in langs.items():
                for cmd in info["coverwhy_commands"]["published_0_8_0"]:
                    parts = shlex.split(cmd)
                    self.assertNotIn(parts[0], W16_ONLY_CLI_NAMES, f"{scen}/{lang}: {cmd}")
                    for tok in parts[1:]:
                        flag = tok.split("=", 1)[0]
                        self.assertNotIn(flag, W16_ONLY_FLAGS, f"{scen}/{lang}: {cmd}")
        # When git history has published 0.8.0 commit, verify pyproject.toml entrypoints don't include W16-only scripts.
        git_check = subprocess.run(
            ["git", "show", f"{PUBLISHED_080_COMMIT}:pyproject.toml"],
            cwd=REPO_ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            check=False,
        )
        if git_check.returncode == 0:
            scripts_section = git_check.stdout.split("[project.scripts]", 1)[1].split("[", 1)[0]
            for name in W16_ONLY_CLI_NAMES:
                self.assertNotIn(f"{name} =", scripts_section)

    def test_25_powershell_wrapper_static_checks(self) -> None:
        text = RUN_PAIR_PS1.read_text(encoding="utf-8")
        self.assertIn("Set-StrictMode -Version Latest", text)
        self.assertIn('$ErrorActionPreference = "Stop"', text)
        self.assertIn("pwsh is unavailable", text)
        self.assertIn("exit $LASTEXITCODE", text)
        # Must NOT assume bash on Windows.
        self.assertIsNone(re.search(r"(?<!no )(?<!without )\bbash\b", text.split("param(", 1)[1]))
        # Balanced braces and parentheses (ignoring string literals simply since script is clean).
        self.assertEqual(text.count("{"), text.count("}"))
        self.assertEqual(text.count("("), text.count(")"))
        self.assertIn("[string]$OutDir", text)
        self.assertIn("[string]$Verify", text)
        for lang in ("python", "node", "go", "java", "dotnet"):
            self.assertIn(f'"{lang}"', text)
        for scen in SCENARIOS:
            self.assertIn(f'"{scen}"', text)

    def test_26_shell_wrapper_syntax_and_python_ast_parse(self) -> None:
        bash_proc = subprocess.run(["bash", "-n", str(RUN_PAIR_SH)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False)
        self.assertEqual(bash_proc.returncode, 0, bash_proc.stderr)
        import ast

        ast.parse(PRODUCE_PY.read_text(encoding="utf-8"), filename=str(PRODUCE_PY))
        # Ensure Python 3.9+ safe syntax (no match/case).
        self.assertNotIn("\n    match ", PRODUCE_PY.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
