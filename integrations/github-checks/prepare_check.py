#!/usr/bin/env python3
"""Source-only, offline handoff for one trusted CI native/policy check.

No tests are run, no network/API calls are made, and no secrets are read.
Run this script only from reviewed code outside the checked-out project.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

SHA = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
DIGEST = re.compile(r"[0-9a-f]{64}\Z")
MAX_POLICY = 4 * 1024 * 1024   # coverwhy_pr_check_preview's reviewed bound
MAX_VIEW = 64 * 1024
CHECK_NAME = "CoverWhy / native tests and coverage policy"
RULE_STATES = {"passed", "failed_policy", "inconclusive", "no_applicable_gate"}
SOURCE_BOOTSTRAP = ("import runpy,sys;"
                    "sys.path.insert(0,sys.argv[1]);sys.argv=sys.argv[2:];"
                    "runpy.run_module(sys.argv[0],run_name='__main__')")


class InputError(ValueError):
    pass


class Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest) is not None:
            parser.error("duplicate trusted metadata")
        setattr(namespace, self.dest, values)


def commit(value: str) -> str:
    if not SHA.fullmatch(value):
        raise argparse.ArgumentTypeError("full lowercase 40/64-character commit ID required")
    return value


def digest(value: str) -> str:
    if not DIGEST.fullmatch(value):
        raise argparse.ArgumentTypeError("full lowercase SHA-256 required")
    return value


def native_status(value: str) -> int:
    if not re.fullmatch(r"0|[1-9][0-9]{0,2}", value) or int(value) > 255:
        raise argparse.ArgumentTypeError("native process exit must be 0–255")
    return int(value)


def require(flag: bool) -> None:
    if not flag:
        raise InputError("inconsistent trusted check handoff")


def under(child: Path, parent: Path) -> bool:
    # Support Python 3.9+ without resolving an installed venv interpreter
    # to its base executable for the actual invocation.
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def real_directory(path: Path) -> Path:
    require(path.is_absolute() and path.is_dir())
    real = path.resolve(strict=True)
    require(real == path)  # no lexical '..' or linked parent directories
    return real


def trusted_python(path: Path, repo: Path) -> Path:
    require(path.is_absolute() and path.is_file() and os.access(path, os.X_OK))
    require(not under(path, repo) and not under(path.resolve(strict=True), repo))
    return path  # preserve venv/bin/python (normally a link to system Python)


def pairs(items: list[tuple[str, Any]]) -> dict:
    out: dict = {}
    for k, v in items:
        require(k not in out)
        out[k] = v
    return out


def bad_constant(_: str) -> Any:
    raise InputError("invalid JSON constant")


def load_json(path: Path, limit: int) -> tuple[dict, bytes]:
    require(path.is_file() and not path.is_symlink() and 0 < path.stat().st_size <= limit)
    with path.open("rb") as f:
        raw = f.read(limit + 1)
    require(0 < len(raw) <= limit)
    parsed = json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=bad_constant)
    require(type(parsed) is dict)
    return parsed, raw


def sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def write_bytes(path: Path, raw: bytes) -> None:
    # The trusted output directory was created exclusively and is 0700.
    with path.open("xb") as f:
        f.write(raw)


def encode(value: dict) -> bytes:
    return (json.dumps(value, ensure_ascii=True, sort_keys=True) + "\n").encode("utf-8")


def tool_env(output: Path) -> dict[str, str]:
    # No inherited token, Python import path, Git overrides, or repository-
    # supplied search path. Intended for a dedicated Ubuntu/POSIX gate.
    return {"PATH": os.defpath, "HOME": str(output), "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8", "TZ": "UTC", "GIT_TERMINAL_PROMPT": "0",
            "PIP_NO_INDEX": "1", "PIP_DISABLE_PIP_VERSION_CHECK": "1"}


def run_module(args: argparse.Namespace, module: str, tool_args: list[str], repo: Path,
               output: Path, stem: str) -> int:
    command = [str(args.python), "-I", "-B"]
    if args.tool_source:
        command += ["-c", SOURCE_BOOTSTRAP, str(args.tool_source), module]
    else:
        command += ["-m", module]
    command += tool_args
    with (output / (stem + ".tmp")).open("xb") as stdout, (output / (stem + ".stderr.private.txt")).open("xb") as stderr:
        try:
            p = subprocess.run(command, cwd=repo, env=tool_env(output),
                               stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                               timeout=120, check=False)
            rc = p.returncode
        except (subprocess.TimeoutExpired, OSError):
            return 2
    return min(255, 128 - rc) if rc < 0 else min(255, rc)


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo", required=True, type=Path, action=Once, help="real tested checkout, absolute path")
    p.add_argument("--tested-commit", type=commit, required=True, action=Once, help="trusted exact tested Git commit; check target")
    p.add_argument("--policy-commit", type=commit, required=True, action=Once, help="trusted reviewed base-policy commit")
    p.add_argument("--git-base", type=commit, action=Once, help="trusted diff base (default policy commit)")
    p.add_argument("--expect-policy-sha256", type=digest, action=Once, help="optional trusted normalized policy digest")
    p.add_argument("--native-exit", type=native_status, required=True, action=Once, help="actual native process exit from trusted job metadata")
    p.add_argument("--python", type=Path, required=True, action=Once, help="absolute trusted candidate interpreter/venv outside PR checkout")
    p.add_argument("--tool-source", type=Path, action=Once, help="explicit reviewed candidate source outside PR checkout (local source mode)")
    p.add_argument("--baseline", type=Path, action=Once, help="selected local baseline snapshot, must accompany --expect-baseline-commit")
    p.add_argument("--expect-baseline-commit", type=commit, action=Once)
    p.add_argument("--output-dir", type=Path, required=True, action=Once, help="new private directory under existing trusted parent outside checkout")
    p.add_argument("--summary", action="store_true", help="retain optional fixed minimized summary Markdown (never uploaded automatically)")
    return p


def prepare(args: argparse.Namespace) -> int:
    output: Path | None = None
    policy_exit: int | None = None
    policy_digest: str | None = None
    validated_policy_result: str | None = None
    result, effective = "handoff_error", args.native_exit or 2
    ready = False
    pub_digest = None
    try:
        repo = real_directory(args.repo)
        require(not under(Path(__file__).resolve(strict=True), repo))
        args.python = trusted_python(args.python, repo)
        if args.tool_source:
            args.tool_source = real_directory(args.tool_source)
            require(not under(args.tool_source, repo) and not under(repo, args.tool_source))
        require(bool(args.baseline) == bool(args.expect_baseline_commit))
        if args.baseline:
            require(args.baseline.is_absolute())
        require(args.output_dir.is_absolute() and args.output_dir.name not in ("", ".", ".."))
        parent = real_directory(args.output_dir.parent)
        prospective = parent / args.output_dir.name
        require(not under(prospective, repo) and not under(repo, prospective))
        if args.tool_source:
            require(not under(prospective, args.tool_source))
        prospective.mkdir(mode=0o700)  # fails rather than overwrites or follows a preexisting link
        output = prospective

        # Exact tested checkout; policy parsed from trusted base commit, not
        # the candidate's potentially lowered policy. Never --advisory.
        policy_args = ["--policy-commit", args.policy_commit, "--expect-tested-commit", args.tested_commit,
                       "--git-base", args.git_base or args.policy_commit, "--json"]
        if args.expect_policy_sha256:
            policy_args += ["--expect-policy-sha256", args.expect_policy_sha256]
        if args.baseline:
            policy_args += ["--baseline", str(args.baseline), "--expect-baseline-commit", args.expect_baseline_commit]
        policy_exit = run_module(args, "coverwhy_policy", policy_args, repo, output, "policy")
        if policy_exit not in (0, 1):
            result, effective = "policy_execution_error", args.native_exit or policy_exit
        else:
            result = "policy_report_unusable"
            report, raw = load_json(output / "policy.tmp", MAX_POLICY)
            trust = report.get("trust")
            require(type(trust) is dict and trust.get("policy_commit") == args.policy_commit
                    and trust.get("tested_commit") == args.tested_commit
                    and type(trust.get("policy_sha256")) is str and bool(DIGEST.fullmatch(trust["policy_sha256"]))
                    and report.get("commit") == args.tested_commit)
            if args.expect_policy_sha256:
                require(trust["policy_sha256"] == args.expect_policy_sha256)
            policy_digest = sha(raw)
            (output / "policy.tmp").rename(output / "policy.private.json")
            write_bytes(output / "policy.sha256.private.txt", (policy_digest + "\n").encode("ascii"))
            preview_args = ["--head", args.tested_commit, "--native-exit", str(args.native_exit),
                            "--policy-exit", str(policy_exit), "--report", str(output / "policy.private.json"),
                            "--report-sha256", policy_digest]
            result = "preview_unavailable"
            plan_exit = run_module(args, "coverwhy_pr_check_preview", preview_args, repo, output, "preview")
            plan, plan_raw = load_json(output / "preview.tmp", MAX_VIEW)
            policy_result = plan.get("policy_result")
            require(plan.get("schema_version") == 1 and plan.get("kind") == "coverwhy-pr-check-preview"
                    and plan.get("name") == CHECK_NAME and plan.get("head_sha") == args.tested_commit
                    and plan.get("native_exit") == args.native_exit and plan.get("policy_exit") == policy_exit
                    and policy_result in RULE_STATES)
            want_exit = args.native_exit or policy_exit or int(policy_result != "passed")
            want_conclusion = "failure" if want_exit else "success"
            want_reason = "native_failed" if args.native_exit else policy_result
            require(plan.get("exit_code") == plan_exit == want_exit and plan.get("conclusion") == want_conclusion
                    and plan.get("reason") == want_reason)

            result = "check_payload_unavailable"
            check_exit = run_module(args, "coverwhy_pr_check_preview",
                                    preview_args + ["--format", "github-check-run"], repo, output, "check-run")
            check, check_raw = load_json(output / "check-run.tmp", MAX_VIEW)
            require(check_exit == want_exit and set(check) == {"name", "head_sha", "status", "conclusion", "output"}
                    and check["name"] == CHECK_NAME and check["head_sha"] == args.tested_commit
                    and check["status"] == "completed" and check["conclusion"] == want_conclusion
                    and type(check["output"]) is dict and set(check["output"]) == {"title", "summary"}
                    and all(type(check["output"][k]) is str and bool(check["output"][k]) for k in ("title", "summary")))
            summary_raw: bytes | None = None
            if args.summary:
                result = "summary_unavailable"
                summary_exit = run_module(args, "coverwhy_pr_check_preview",
                                          preview_args + ["--format", "summary"], repo, output, "summary")
                summary_path = output / "summary.tmp"
                require(summary_exit == want_exit and 0 < summary_path.stat().st_size <= MAX_VIEW)
                summary_raw = summary_path.read_bytes()
                require(summary_raw.decode("utf-8").rstrip("\n") == check["output"]["summary"].rstrip("\n"))
            # Only final validated files are publishable. Raw policy/logs stay
            # private. The final status marker is required for any publisher.
            write_bytes(output / "preview.private.json", plan_raw)
            write_bytes(output / "check-run.json", check_raw)
            if summary_raw is not None:
                write_bytes(output / "summary.md", summary_raw)
            pub_digest = sha(check_raw)
            validated_policy_result = policy_result
            ready, result, effective = True, want_reason, want_exit
    except (InputError, OSError, ValueError, UnicodeError, TypeError, KeyError, RecursionError, OverflowError):
        # Never place untrusted JSON, path or tool stderr into logs/summary.
        effective = args.native_exit or 2
        ready, pub_digest, validated_policy_result = False, None, None

    if output is not None:
        # Keep raw result/stderr locally for owner troubleshooting only; the
        # .tmp streams must NOT be published. Marker is written last.
        try:
            status = {"schema_version": 1, "kind": "coverwhy-offline-check-handoff",
                      "tested_commit": args.tested_commit, "policy_commit": args.policy_commit,
                      "native_exit": args.native_exit, "policy_exit": policy_exit, "exit_code": effective,
                      "result": result, "check_ready": ready, "check_payload_sha256": pub_digest,
                      "policy_result": validated_policy_result}
            write_bytes(output / "status.json", encode(status))
        except OSError:
            return args.native_exit or 2
    # Fixed result label only; native failure precedence on all failures.
    print(f"CoverWhy local check handoff: {result}; exit {effective}.", file=sys.stderr)
    return effective


def main() -> int:
    os.umask(0o077)
    args = parser().parse_args()
    return prepare(args)


if __name__ == "__main__":
    raise SystemExit(main())
