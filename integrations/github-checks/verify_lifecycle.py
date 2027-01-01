#!/usr/bin/env python3
"""Run a controlled local PR pipeline; the saved server responses are fixtures."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any

BOOTSTRAP = ("import runpy,sys;sys.path.insert(0,sys.argv[1]);"
             "sys.argv=sys.argv[2:];runpy.run_module(sys.argv[0],run_name='__main__')")
CHECK_ID = 424242  # Synthetic fixture identity, never a real Check Run.
BASE_SOURCE = "def f(x):\n    if x:\n        return 1\n    return 2\n"
HEAD_SOURCE = "def f(x):\n    if x > 0:\n        return 3\n    return 4\n"
CONTROL_TEST = """import os
import unittest
from app import f

class PositivePath(unittest.TestCase):
    def test_positive(self):
        self.assertGreater(f(1), 0)
        if os.environ.get("COVERWHY_EXAMPLE_NATIVE_FAIL") == "1":
            self.fail("intentional local failure control")
"""


def need(flag: bool) -> None:
    if not flag:
        raise ValueError("local lifecycle control did not match")


def hash_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def encode(obj: Any) -> bytes:
    return (json.dumps(obj, ensure_ascii=True, sort_keys=True, indent=2) + "\n").encode("utf-8")


def real_directory(path: Path) -> Path:
    need(path.is_absolute() and path.is_dir() and path.resolve(strict=True) == path)
    return path


def child_env(home: Path) -> dict[str, str]:
    return {"PATH": os.defpath, "HOME": str(home), "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
            "TZ": "UTC", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0", "PYTHONDONTWRITEBYTECODE": "1", "PIP_NO_INDEX": "1"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python", type=Path, required=True,
                        help="absolute reviewed interpreter with coverage.py already installed")
    parser.add_argument("--tool-source", type=Path, required=True, help="absolute reviewed candidate source")
    parser.add_argument("--output-dir", type=Path, required=True, help="new private directory outside tool source")
    parser.add_argument("--fail-native", action="store_true", help="intentional failure of the controlled local test")
    args = parser.parse_args()
    os.umask(0o077)
    effective = 2
    try:
        source = real_directory(args.tool_source)
        need(args.python.is_absolute() and args.python.is_file())
        need(args.output_dir.is_absolute())
        parent = real_directory(args.output_dir.parent)
        out = parent/args.output_dir.name
        need(not out.is_relative_to(source) and not source.is_relative_to(out))
        out.mkdir(mode=0o700)  # Never overwrite any previous receipt directory.
        repo = out/"controlled-project"
        repo.mkdir()
        env = child_env(out)
        records = []

        def run(label, command, *, cwd=out, extra_env=None):
            result = subprocess.run([str(x) for x in command], cwd=cwd,
                                    env={**env, **(extra_env or {})}, stdin=subprocess.DEVNULL,
                                    capture_output=True, check=False, timeout=120)
            (out/(label+".stdout")).write_bytes(result.stdout)
            (out/(label+".stderr.private.txt")).write_bytes(result.stderr)
            records.append({"step": label, "exit_code": result.returncode, "stdout_sha256": hash_bytes(result.stdout)})
            print(f"{label}: {result.returncode}", flush=True)
            return result

        def module(label, name, *argv):
            return run(label, [args.python, "-I", "-B", "-c", BOOTSTRAP, source, name, *argv])

        def git(*argv):
            result = subprocess.run(["git", "-C", str(repo), "-c", "user.name=Local fixture",
                                     "-c", "user.email=fixture@example.invalid", "-c", "commit.gpgsign=false",
                                     "-c", "core.autocrlf=false", "-c", "core.hooksPath="+str(out/"no-hooks"),
                                     *map(str, argv)], env=env, stdin=subprocess.DEVNULL,
                                    check=True, capture_output=True, timeout=30)
            return result.stdout

        git("init", "-q")
        app = repo/"app.py"
        app.write_text(BASE_SOURCE, encoding="utf-8")
        (repo/"test_app.py").write_text(CONTROL_TEST, encoding="utf-8")
        (repo/".gitignore").write_text("coverage-artifact/\n.coverage\n__pycache__/\n", encoding="utf-8")
        policy = repo/"coverwhy.json"
        policy.write_bytes(encode({
            "schema_version": 1,
            "flags": {"unit": {"format": "lcov", "reports": ["coverage-artifact/unit.info"]}},
            "project": {"min": "75"}, "patch": {"min": "66.66"},
            "branches": {"project": {"min": "50"}}, "functions": {"project": {"min": "100"}},
        }))
        policy_sha = hash_bytes(policy.read_bytes())
        git("add", "app.py", "test_app.py", ".gitignore", "coverwhy.json")
        git("commit", "-qm", "reviewed base and policy")
        base = git("rev-parse", "HEAD").decode().strip()
        app.write_text(HEAD_SOURCE, encoding="utf-8")
        git("add", "app.py")
        git("commit", "-qm", "controlled conditional and return changes")
        head = git("rev-parse", "HEAD").decode().strip()
        patch_path = out/"candidate.patch"
        patch_path.write_bytes(git("diff", "--no-ext-diff", "--no-textconv", base, head, "--", "app.py"))
        patch_sha = hash_bytes(patch_path.read_bytes())
        artifact = repo/"coverage-artifact"
        artifact.mkdir()
        report = artifact/"unit.info"
        native_env = {"COVERAGE_FILE": str(artifact/".coverage")}
        if args.fail_native:
            native_env["COVERWHY_EXAMPLE_NATIVE_FAIL"] = "1"
        need(run("coverage-version", [args.python, "-I", "-B", "-m", "coverage", "--version"]).returncode == 0)
        native = run("native-tests", [args.python, "-B", "-m", "coverage", "run", "--branch",
                                     "--include=app.py", "-m", "unittest", "test_app"],
                     cwd=repo, extra_env=native_env).returncode
        need(native == (1 if args.fail_native else 0))
        need(run("native-export", [args.python, "-B", "-m", "coverage", "lcov", "-o", report],
                 cwd=repo, extra_env=native_env).returncode == 0)
        need(report.is_file() and git("status", "--porcelain", "--untracked-files=no") == b"")
        report_sha = hash_bytes(report.read_bytes())

        # Reviewed gate, in a separate trusted source/interpreter. A real
        # native failure is not overridden by valid coverage.
        gate = out/"trusted-gate"
        prepared = run("prepare", [args.python, "-I", "-B", source/"integrations/github-checks/prepare_check.py",
                       "--repo", repo, "--tested-commit", head, "--policy-commit", base,
                       "--expect-policy-sha256", policy_sha, "--native-exit", native, "--python", args.python,
                       "--tool-source", source, "--output-dir", gate, "--summary"])
        effective = prepared.returncode
        need(effective == native)
        marker = json.loads((gate/"status.json").read_bytes())
        original = gate/"check-run.json"
        original_bytes = original.read_bytes()
        body = json.loads(original_bytes)
        need(marker["check_ready"] is True and marker["tested_commit"] == head and
             marker["policy_commit"] == base and marker["native_exit"] == native and
             marker["policy_exit"] == 0 and marker["exit_code"] == effective and
             marker["check_payload_sha256"] == hash_bytes(original_bytes))
        expected_conclusion = "failure" if native else "success"
        need(body["head_sha"] == head and body["conclusion"] == expected_conclusion)

        need(hash_bytes(report.read_bytes()) == report_sha and hash_bytes(patch_path.read_bytes()) == patch_sha
             and git("rev-parse", "HEAD").decode().strip() == head)
        review = module("review", "coverwhy_candidate_diff", report, "--format", "lcov",
                        "--diff", patch_path, "--source-root", repo, "--changed-branches", "--json")
        need(review.returncode == 0)
        review_path = out/"review.stdout"
        annotations = module("annotation-plan", "coverwhy_annotations", review_path, patch_path,
                             "--source-root", repo, "--output-format", "github-checks")
        need(annotations.returncode == 0)
        annotation_path = out/"annotation-plan.stdout"
        assembled = module("assembly", "coverwhy_check_annotation_plan", original, annotation_path,
                           "--expected-head", head, "--expected-patch-sha256", patch_sha,
                           "--expected-body-sha256", marker["check_payload_sha256"],
                           "--expected-annotation-sha256", hash_bytes(annotations.stdout))
        need(assembled.returncode == 0)
        assembly_path = out/"assembly.stdout"
        assembly = json.loads(assembled.stdout)
        need(assembly["expected_head"] == head and assembly["expected_patch_sha256"] == patch_sha
             and hash_bytes(report.read_bytes()) == report_sha and hash_bytes(patch_path.read_bytes()) == patch_sha
             and git("status", "--porcelain", "--untracked-files=no") == b"")
        expected_rows = list(assembly["create_body"]["output"].get("annotations", []))
        for update in assembly["update_bodies"]:
            expected_rows.extend(update["output"]["annotations"])
        need(len(expected_rows) == assembly["annotation_count"] == 2)

        # Controlled offline response fixtures, not HTTP results. In actual
        # CI these files must be captured by the separately authorized
        # publisher from the real final Check Run and all List responses.
        response = {
            "id": CHECK_ID, "head_sha": head, "name": body["name"], "status": "completed",
            "conclusion": expected_conclusion, "started_at": "2026-01-01T00:00:00Z",
            "completed_at": "2026-01-01T00:00:01Z",
            "output": {**body["output"], "annotations_count": len(expected_rows), "text": None,
                       "annotations_url": "https://example.invalid/fixture"},
        }
        response_path = out/"fixture-final-check-run.json"
        response_path.write_bytes(encode(response))
        page_args = []
        for i, row in enumerate(expected_rows, 1):
            page = out/f"fixture-list-page-{i}.json"
            page.write_bytes(encode([{**row, "start_column": None, "end_column": None,
                                      "title": None, "raw_details": None, "blob_href": "https://example.invalid/fixture"}]))
            page_args += ["--page", page]

        # Independent verification of the local projection. Metadata is
        # captured from the actual local producer above, not the fixtures.
        checked = module("check-receipt", "coverwhy_pr_check_receipt", "--head", head,
                         "--request", original, "--response", response_path,
                         "--expect-id", CHECK_ID, "--expect-conclusion", expected_conclusion)
        need(checked.returncode == int(bool(native)))
        listing_args = ["--assembly", assembly_path, "--expected-assembly-sha256", hash_bytes(assembled.stdout),
                        "--head", head, "--expected-patch-sha256", patch_sha, "--expect-id", CHECK_ID,
                        "--response", response_path, "--per-page", 1, *page_args, "--pages-complete"]
        listed = module("annotation-receipt", "coverwhy_check_annotation_receipt", *listing_args)
        need(listed.returncode == int(bool(native)))
        for emitted in (checked.stdout, listed.stdout):
            receipt = json.loads(emitted)
            need(receipt["consistency"] == "match" and receipt["conclusion"] == expected_conclusion
                 and receipt["network_verified"] is False and receipt["authenticity_verified"] is False)
        # Same count is not an adequate listing: a changed line is refused.
        bad = out/"fixture-wrong-list-page.json"
        wrong = json.loads(Path(page_args[1]).read_bytes())
        wrong[0]["start_line"] += 100
        wrong[0]["end_line"] += 100
        bad.write_bytes(encode(wrong))
        tampered_args = [bad if arg == page_args[1] else arg for arg in listing_args]
        refused = module("wrong-list-rejected", "coverwhy_check_annotation_receipt", *tampered_args)
        need(refused.returncode == 2 and not refused.stdout)
        (out/"acceptance.json").write_bytes(encode({
            "schema_version": 1, "kind": "controlled-offline-pr-lifecycle",
            "base": base, "head": head, "patch_sha256": patch_sha, "native_report_sha256": report_sha,
            "body_sha256": marker["check_payload_sha256"], "assembly_sha256": hash_bytes(assembled.stdout),
            "annotation_count": len(expected_rows), "native_exit": native, "gate_exit": effective,
            "server_responses": "synthetic fixtures; no public or hosted operation",
            "checks": records, "matched": True,
        }))
        print("Local lifecycle controls matched; saved server responses are fixtures only.", flush=True)
        return effective
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        print("Local lifecycle control failed; review private captures.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
