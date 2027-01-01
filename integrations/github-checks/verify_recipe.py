#!/usr/bin/env python3
"""Local acceptance probe; uses only self-authored Git and saved native LCOV."""
from __future__ import annotations
import argparse
import json
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

SCRIPT = Path(__file__).resolve().with_name("prepare_check.py")
ENV = {"PATH": os.defpath, "HOME": "/tmp", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
       "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_TERMINAL_PROMPT": "0"}


def git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                                    "-C", str(repo), *args], env=ENV, text=True, stderr=subprocess.DEVNULL).strip()


def json_write(path: Path, content: dict) -> None:
    path.write_text(json.dumps(content, sort_keys=True) + "\n", encoding="utf-8")


def fixture(work: Path, native: Path, name: str, *, minimum: str | None = "75",
            missing_policy: bool = False, malformed_policy: bool = False,
            missing_report: bool = False, all_na: bool = False, branch_gate: bool = False) -> tuple[Path, str, str]:
    repo = work / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "base")
    shutil.copyfile(native / "app.py", repo / "app.py")
    git(repo, "apply", "--reverse", str(native / "patch.diff"))
    (repo / ".gitignore").write_text("unit.info\n", encoding="utf-8")
    (repo / "doc.md").write_text("before\n", encoding="utf-8")
    policy: dict = {"schema_version": 1, "flags": {"unit": {"format": "lcov", "reports": ["unit.info"]}}}
    if minimum is not None:
        policy["project"] = {"min": minimum}
    if all_na:
        policy["patch"] = {"min": "90"}
        policy["ignore"] = ["doc.md"]
    if branch_gate:
        policy["branches"] = {"project": {"min": "50"}}
    if malformed_policy:
        (repo / "coverwhy.json").write_text("{broken", encoding="utf-8")
    elif not missing_policy:
        json_write(repo / "coverwhy.json", policy)
    git(repo, "add", ".")
    git(repo, "commit", "-qm", f"base {name}")
    base = git(repo, "rev-parse", "HEAD")
    if all_na:
        (repo / "doc.md").write_text("after\n", encoding="utf-8")
    else:
        git(repo, "apply", str(native / "patch.diff"))
    # Deliberately lower head policy: trusted base policy must still apply.
    candidate = dict(policy)
    if minimum is not None:
        candidate["project"] = {"min": "0"}
    json_write(repo / "coverwhy.json", candidate)
    git(repo, "add", ".")
    git(repo, "commit", "-qm", f"candidate {name}")
    head = git(repo, "rev-parse", "HEAD")
    if not missing_report:
        shutil.copyfile(native / ("base.info" if all_na else "head.info"), repo / "unit.info")
    return repo, base, head


def invoke(args: argparse.Namespace, work: Path, name: str, info: tuple[Path, str, str], native_exit: int,
           *, extra: tuple[str, ...] = (), tool_source: Path | None = None,
           tested_override: str | None = None, expected: int,
           reason: str, ready: bool, summary: bool = True) -> dict:
    repo, base, head = info
    out = work / (name + "-out")
    cmd = [str(args.python), "-I", "-B", str(SCRIPT), "--repo", str(repo), "--tested-commit",
           tested_override or head, "--policy-commit", base, "--native-exit", str(native_exit),
           "--python", str(args.python), "--output-dir", str(out)]
    source = tool_source or args.tool_source
    if source:
        cmd += ["--tool-source", str(source)]
    if summary:
        cmd += ["--summary"]
    p = subprocess.run(cmd + list(extra), env=ENV, cwd=work, capture_output=True, text=True)
    status = json.loads((out/"status.json").read_text()) if (out/"status.json").is_file() else {}
    actual = (p.returncode, status.get("result"), status.get("check_ready"))
    want = (expected, reason, ready)
    assert actual == want, (name, actual, want, p.stderr,
                            {f.name: f.read_text()[-800:] for f in out.glob("*.stderr.private.txt")})
    assert status["native_exit"] == native_exit
    assert "policy_report_sha256_private" not in status
    assert "policy_result" in status
    row = {"name": name, "commands": cmd + list(extra), "effective_exit": p.returncode, "status": status}
    if ready:
        body = (out/"check-run.json").read_bytes()
        payload = json.loads(body)
        assert hashlib.sha256(body).hexdigest() == status["check_payload_sha256"]
        assert payload["head_sha"] == head and payload["conclusion"] == ("success" if not expected else "failure")
        assert payload["status"] == "completed"
        assert b'unit.info' not in body and str(repo).encode() not in body
        raw_digest = (out/"policy.sha256.private.txt").read_text().strip().encode("ascii")
        assert raw_digest not in body and raw_digest not in (out/"status.json").read_bytes()
        if summary:
            assert (out/"summary.md").read_text().rstrip("\n") == payload["output"]["summary"].rstrip("\n")
        else:
            assert not (out/"summary.md").exists()
        row["public_payload"] = payload
    else:
        assert not (out/"check-run.json").exists() and not (out/"summary.md").exists()
    print(name, actual, flush=True)
    return row


def stub(work: Path, name: str, raw: bytes) -> Path:
    # Negative boundary only: intentionally faulty, reviewed test producer.
    d = work / name
    d.mkdir()
    (d/"fake.json").write_bytes(raw)
    (d/"coverwhy_policy.py").write_text(
        "from pathlib import Path\nimport sys\n"
        "sys.stdout.buffer.write(Path(__file__).with_name('fake.json').read_bytes())\n",
        encoding="utf-8")
    return d


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--python", type=Path, required=True)
    p.add_argument("--tool-source", type=Path, help="reviewed candidate with github-check-run format; otherwise installed")
    p.add_argument("--native-fixtures", type=Path, required=True, help="reviewed examples/branch-line-adapters directory")
    p.add_argument("--receipts", type=Path, required=True, help="new local result JSON")
    args = p.parse_args()
    rows: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="cw-check-recipe.") as tmp:
        work = Path(tmp)
        native = args.native_fixtures
        ok = fixture(work, native, "green")
        rc = subprocess.run([str(args.python), "-I", "-B", "-c",
                             "import sys; sys.path.insert(0,sys.argv[1]); import app; assert app.f(1)==3",
                             str(ok[0])], env=ENV, cwd=work).returncode
        assert rc == 0
        rows.append(invoke(args,work,"green",ok,rc,expected=0,reason="passed",ready=True))
        failed = fixture(work,native,"below-reviewed-floor",minimum="80")
        rows.append(invoke(args,work,"weakening-refused",failed,0,expected=1,reason="failed_policy",ready=True))
        controlled_failure = subprocess.run([str(args.python), "-I", "-B", "-c", "raise SystemExit(7)"], env=ENV).returncode
        rows.append(invoke(args,work,"native-failure-green-policy",ok,controlled_failure,
                           expected=7,reason="native_failed",ready=True))
        rows.append(invoke(args,work,"both-fail-native-priority",failed,17,expected=17,reason="native_failed",ready=True))
        missing = fixture(work,native,"absent-report",missing_report=True)
        rows.append(invoke(args,work,"missing-report-inconclusive",missing,0,expected=1,reason="inconclusive",ready=True))
        no_policy = fixture(work,native,"missing-policy",missing_policy=True)
        rows.append(invoke(args,work,"missing-trusted-policy",no_policy,0,
                           expected=2,reason="policy_execution_error",ready=False))
        invalid_policy = fixture(work,native,"invalid-policy",malformed_policy=True)
        rows.append(invoke(args,work,"malformed-trusted-policy",invalid_policy,0,
                           expected=2,reason="policy_execution_error",ready=False))
        rows.append(invoke(args,work,"pinned-digest-mismatch",ok,0,extra=("--expect-policy-sha256","0"*64),
                           expected=2,reason="policy_execution_error",ready=False))
        rows.append(invoke(args,work,"tested-head-mismatch",ok,0,tested_override=ok[1],
                           expected=2,reason="policy_execution_error",ready=False))
        rows.append(invoke(args,work,"bad-head-native-priority",ok,7,tested_override=ok[1],
                           expected=7,reason="policy_execution_error",ready=False))
        no_gate = fixture(work,native,"evidence-only",minimum=None)
        rows.append(invoke(args,work,"no-policy-gates",no_gate,0,expected=1,reason="no_applicable_gate",ready=True))
        na = fixture(work,native,"doc-only",minimum=None,all_na=True)
        rows.append(invoke(args,work,"all-not-applicable",na,0,expected=1,reason="no_applicable_gate",ready=True))
        rows.append(invoke(args,work,"repeated-run",ok,0,expected=0,reason="passed",ready=True,summary=False))
        assert (work/"green-out/check-run.json").read_bytes() == (work/"repeated-run-out/check-run.json").read_bytes()
        before = (work/"green-out/status.json").read_bytes()
        # Reusing output is refused and the old marker remains unchanged.
        command = rows[0]["commands"]
        duplicate = subprocess.run(command,env=ENV,cwd=work,capture_output=True,text=True)
        assert duplicate.returncode == 2 and (work/"green-out/status.json").read_bytes() == before
        rows.append({"name":"existing-output-refused","effective_exit":duplicate.returncode,"commands":command})
        new_out=work/"duplicate-metadata-out"
        dup_cmd=command.copy()
        dup_cmd[dup_cmd.index("--output-dir")+1]=str(new_out)
        dup_cmd += ["--tested-commit",ok[1]]
        duplicate_metadata = subprocess.run(dup_cmd,env=ENV,cwd=work,capture_output=True,text=True)
        assert duplicate_metadata.returncode==2 and not new_out.exists()
        rows.append({"name":"duplicate-trusted-metadata-refused","effective_exit":duplicate_metadata.returncode,"commands":dup_cmd})
        old = (work/"green-out/policy.private.json").read_bytes()
        bad = stub(work,"bad-producer",b"{malformed")
        rows.append(invoke(args,work,"malformed-producer-report",ok,7,tool_source=bad,
                           expected=7,reason="policy_report_unusable",ready=False))
        stale = stub(work,"stale-producer",old)
        rows.append(invoke(args,work,"stale-report-head",failed,0,tool_source=stale,
                           expected=2,reason="policy_report_unusable",ready=False))
        branch = fixture(work,native,"branch-gate",branch_gate=True)
        rows.append(invoke(args,work,"validated-branch-gate",branch,0,
                           expected=0,reason="passed",ready=True))
        # Controlled malformed gate record: head/trust binding intact, but
        # the real preview must reject an unsupported kind rather than green.
        invented = json.loads(old)
        invented["checks"][0]["kind"] = "invented_gate"
        invalid_gate = stub(work,"invented-gate-producer",json.dumps(invented).encode("utf-8"))
        if args.tool_source:
            delegate = ("import runpy,sys\n"
                        "sys.path.insert(0," + repr(str(args.tool_source)) + ")\n"
                        "runpy.run_path(" + repr(str(args.tool_source/"coverwhy_pr_check_preview.py")) + ",run_name='__main__')\n")
        else:
            delegate = ("import runpy,sys\n"
                        "sys.path.remove(" + repr(str(invalid_gate)) + ")\n"
                        "runpy.run_module('coverwhy_pr_check_preview',run_name='__main__')\n")
        (invalid_gate/"coverwhy_pr_check_preview.py").write_text(delegate,encoding="utf-8")
        rows.append(invoke(args,work,"unsupported-preview-gate",ok,0,tool_source=invalid_gate,
                           expected=2,reason="preview_unavailable",ready=False))
    with args.receipts.open("x",encoding="utf-8") as f:
        json.dump({"checks":rows, "count":len(rows), "scope":"local controlled Git fixtures; no network or hosted checks"},f,indent=2)
        f.write("\n")
    print(f"{len(rows)}/{len(rows)} checks matched",flush=True)
    return 0

if __name__=="__main__":
    raise SystemExit(main())
