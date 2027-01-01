"""Explicit local native proof from a reviewed and pinned Python runner; no remote trust."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from typing import Optional

import coverwhy_pr_semantic_intent as intent_guard
import coverwhy_pr_semantic_replay as semantic
import coverwhy_pr_service_preflight as preflight
from coverwhy_evidence_io import EvidenceArgumentParser, emit_stdout, read_selected_bytes
from coverwhy_git_diff import _Git, acquire_git_diff
from coverwhy_policy_lock import _committed_policy
from coverwhy_workspace.safeio import directory, validate_root

SCHEMA = "coverwhy-local-run-request-v1"
RESULT = "coverwhy-local-run-receipt-v1"
RUNNER = "python-unittest-coverage-json-v1"
MAX_REQUEST = 32 * 1024
MAX_RECEIPT = 32 * 1024
MAX_REPORT = 32 * 1024 * 1024
MAX_JUNIT = 8 * 1024 * 1024
ERROR = "Unusable local run evidence; no trusted-run proof."
WORKER = Path(__file__).resolve().with_name("coverwhy_local_run_worker.py")
IDENTITY = "project repository branch head base pull_request workflow_id run_number run_attempt author_id"
ARTIFACTS = {"coverage": ("head.report", MAX_REPORT), "junit": ("head.xml", MAX_JUNIT)}
_need = preflight._need


def _environment(home: Path) -> dict:
    return {"PATH": os.defpath, "HOME": str(home), "TMPDIR": str(home), "LC_ALL": "C", "TZ": "UTC",
            "PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1"}


def _producer(raw: dict) -> dict:
    obj = preflight._fields(raw, "runner python_sha256 python_version coverage_version coverage_implementation_sha256 worker_sha256")
    _need(obj["runner"] == RUNNER)
    for name in ("python_sha256", "coverage_implementation_sha256", "worker_sha256"):
        preflight._hex(obj[name], preflight._DIGEST)
    for name in ("python_version", "coverage_version"):
        _need(type(obj[name]) is str and 0 < len(obj[name]) <= 64 and obj[name].isascii() and obj[name].isprintable())
    return obj


def _identify(home: Path) -> dict:
    result = subprocess.run([sys.executable, "-I", "-B", str(WORKER), "identify"], cwd=home, env=_environment(home),
                            capture_output=True, timeout=20, check=False)
    _need(result.returncode == 0 and len(result.stdout) <= MAX_REQUEST and not result.stderr)
    return _producer(preflight._decode(result.stdout, MAX_REQUEST))


def _request(pin: bytes, digest: str, nonce: str) -> dict:
    _need(preflight._sha(pin) == preflight._hex(digest, preflight._DIGEST))
    req = preflight._fields(preflight._decode(pin, MAX_REQUEST), f"schema nonce reviewed_config_sha256 producer {IDENTITY}")
    _need(req["schema"] == SCHEMA and req["nonce"] == preflight._hex(nonce, preflight._DIGEST))
    preflight._hex(req["reviewed_config_sha256"], preflight._DIGEST)
    _producer(req["producer"])
    for key in ("head", "base"):
        preflight._hex(req[key], preflight._COMMIT)
    _need(req["head"] != req["base"])
    for key in ("pull_request", "workflow_id", "run_number", "run_attempt", "author_id"):
        preflight._num(req[key], 1, preflight.MAX_ID)
    _need(preflight._comment.lower_repo(req["repository"]) == req["repository"])
    preflight.service._identity({"project": req["project"], "repository": req["repository"], "branch": req["branch"],
                                 "commit": req["head"], "run_id": f"gh-{req['workflow_id']}-{req['run_number']}-{req['run_attempt']}"})
    return req


def _config(data: bytes) -> None:
    config = semantic.policy.parse_config(preflight.handoff.inventory._decode(data, preflight.handoff.inventory.MAX_MANIFEST))
    semantic._validate_scope(config)
    _need(len(config["flags"]) == 1)
    flag = next(iter(config["flags"].values()))
    _need(flag["format"] == "coverage-py" and flag["reports"] == ["head.report"])


def _member(root: Path, name: str, cap: int) -> dict:
    data = read_selected_bytes(root / name, cap)
    _need(bool(data))
    return {"path": name, "size": len(data), "sha256": preflight._sha(data)}


def _receipt(request: dict, digest: str, native: int, members: dict) -> dict:
    return {"schema": RESULT, "request_sha256": digest, "nonce": request["nonce"], "producer": request["producer"],
            **{k: request[k] for k in IDENTITY.split()}, "reviewed_config_sha256": request["reviewed_config_sha256"],
            "native_exit": native, "artifacts": members, "exclusive_output_directory": True,
            "local_process_observed": True, "remote_identity_authenticated": False, "remote_freshness_verified": False,
            "publisher_authorized": False}


def run(pin: bytes, digest: str, nonce: str, repository: Path, output_parent: Path) -> dict:
    _need(os.name == "posix")  # exclusive dirfd creation only in this preview
    req = _request(pin, digest, nonce)
    source = validate_root(repository)
    git = _Git(source, time.monotonic() + 45)
    _, top = git.run("rev-parse", "--show-toplevel", reject_stderr=True)
    _need(Path(top.decode("utf-8").strip()).resolve() == source.resolve())
    _, head = git.run("rev-parse", "--verify", "HEAD^{commit}", reject_stderr=True)
    _need(head.decode("ascii").strip() == req["head"])
    _, base = git.run("rev-parse", "--verify", "--end-of-options", req["base"] + "^{commit}", reject_stderr=True)
    _need(base.decode("ascii").strip() == req["base"])
    dirty = acquire_git_diff(source, mode="working-tree", base="HEAD")
    _need(not dirty.text)
    _, untracked = git.run("ls-files", "--others", "-z", limit=2 * 1024 * 1024, reject_stderr=True)
    _need(not untracked)
    reviewed = _committed_policy(git, req["base"], "coverwhy.json")
    _need(preflight._sha(reviewed) == req["reviewed_config_sha256"])
    _config(reviewed)
    parent = validate_root(output_parent)
    name = "run-" + nonce
    output = parent / name
    _need(source.resolve() != output.resolve() and source.resolve() not in output.resolve().parents)
    with tempfile.TemporaryDirectory(prefix="cw-reviewed-run.") as tmp:
        home = Path(tmp).resolve()
        checkout = home / "source"
        checkout.mkdir()
        tracked = semantic._materialize(git, req["head"], checkout)
        _need("coverwhy.json" in tracked and read_selected_bytes(checkout / "coverwhy.json", preflight.handoff.inventory.MAX_MANIFEST) == reviewed)
        _need(not any(p in tracked for p in ("head.report", "head.xml", ".coverage")))
        _need(_identify(home) == req["producer"])
        with directory(parent) as anchored:
            os.mkdir(name, mode=0o700, dir_fd=anchored.fd)  # fails for any existing file/dir/link; never overwrite
        with directory(output) as opened:
            before = os.fstat(opened.fd)
            proc = subprocess.run([sys.executable, "-I", "-B", str(WORKER), "run", str(checkout), str(output),
                                   json.dumps(req["producer"], sort_keys=True)], cwd=checkout, env=_environment(home),
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90, check=False)
            _need(proc.returncode in (0, 1) and os.path.samestat(before, output.stat()))
            _need(set(os.listdir(opened.fd)) == {item[0] for item in ARTIFACTS.values()})
            members = {role: _member(output, path, cap) for role, (path, cap) in ARTIFACTS.items()}
        _need(_identify(home) == req["producer"])
        return _receipt(req, digest, proc.returncode, members)


def verify(request_path: Path, request_sha: str, nonce: str, proof_path: Path, proof_sha: str,
           replay_manifest: Path, replay_sha: str, semantic_receipt: Path, semantic_sha: str,
           intent: Path, root: Path, handoff: Path, query: Path, check: Path, comment: Optional[Path], native: int) -> dict:
    req = _request(preflight._pinned_file(request_path, request_sha, MAX_REQUEST), request_sha, nonce)
    stronger = intent_guard.guard(replay_manifest, replay_sha, semantic_receipt, semantic_sha, intent, root, handoff,
                                   query, check, comment, native)
    pinned = preflight._decode(preflight._pinned_file(replay_manifest, replay_sha, semantic.MAX_PIN), semantic.MAX_PIN)
    identity = preflight._decode(preflight._pinned_file(intent, pinned["intent_sha256"], preflight.MAX_PIN), preflight.MAX_PIN)
    _need(all(req[key] == identity[key] for key in IDENTITY.split()))
    doc = preflight._decode(preflight._pinned_file(handoff, identity["handoff_sha256"], preflight.handoff.MAX_MANIFEST_BYTES), preflight.handoff.MAX_MANIFEST_BYTES)
    cfg = preflight._member(root, doc["config"], preflight.handoff.inventory.MAX_MANIFEST)
    _need(preflight._sha(cfg) == req["reviewed_config_sha256"])
    _config(cfg)
    groups = doc["inventory"]["flags"]
    _need(len(groups) == 1 and len(next(iter(groups.values()))["reports"]) == 1 and len(doc["junit"]["reports"]) == 1)
    members = {role: _member(root, path, cap) for role, (path, cap) in ARTIFACTS.items()}
    expected_members = {"coverage": next(iter(next(iter(groups.values()))["reports"].values())),
                        "junit": next(iter(doc["junit"]["reports"].values()))}
    _need(preflight.service.canonical(members) == preflight.service.canonical(expected_members))
    receipt = preflight._decode(preflight._pinned_file(proof_path, proof_sha, MAX_RECEIPT), MAX_RECEIPT)
    _need(preflight.service.canonical(receipt) == preflight.service.canonical(_receipt(req, request_sha, native, members)))
    return {**stronger, "schema": "coverwhy-pr-local-run-proof-v1", "trusted_local_receipt_pin_matched": True, "trusted_local_process_observed": True,
            "local_run_request_sha256": request_sha, "local_run_receipt_sha256": proof_sha, "run_nonce": nonce,
            "local_process_reexecuted_by_verifier": False, "publisher_authorized": False}


def main() -> int:
    parser = EvidenceArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("identify")
    r = sub.add_parser("run")
    v = sub.add_parser("verify")
    once = preflight.handoff.inventory._Once
    for p in (r, v):
        p.add_argument("--request", type=Path, action=once, required=True)
        p.add_argument("--expect-request-sha256", action=once, required=True)
        p.add_argument("--expect-nonce", action=once, required=True)
    r.add_argument("--source-repo", type=Path, action=once, required=True)
    r.add_argument("--output-parent", type=Path, action=once, required=True)
    for name in ("proof", "replay-manifest", "semantic-receipt", "intent", "root", "handoff", "query", "check"):
        v.add_argument("--" + name, type=Path, action=once, required=True)
    for name in ("proof", "replay", "semantic"):
        v.add_argument("--expect-" + name + "-sha256", action=once, required=True)
    v.add_argument("--native-exit", type=preflight._exit, action=once, required=True)
    v.add_argument("--comment", type=Path, action=once)
    a = parser.parse_args()
    try:
        if a.action == "identify":
            with tempfile.TemporaryDirectory(prefix="cw-run-identity.") as tmp:
                return emit_stdout(preflight.service.canonical(_identify(Path(tmp).resolve())).decode("ascii"))
        if a.action == "run":
            result = run(read_selected_bytes(a.request, MAX_REQUEST), a.expect_request_sha256, a.expect_nonce, a.source_repo, a.output_parent)
            return emit_stdout(preflight.service.canonical(result).decode("ascii")) or result["native_exit"]
        return preflight._emit(verify(a.request, a.expect_request_sha256, a.expect_nonce, a.proof, a.expect_proof_sha256,
                                      a.replay_manifest, a.expect_replay_sha256, a.semantic_receipt, a.expect_semantic_sha256,
                                      a.intent, a.root, a.handoff, a.query, a.check, a.comment, a.native_exit), a.native_exit)
    except (ValueError, RuntimeError, OSError, KeyError, TypeError, AttributeError, IndexError, OverflowError, RecursionError, subprocess.SubprocessError):
        print(ERROR, file=sys.stderr)
        return getattr(a, "native_exit", None) or 2


if __name__ == "__main__":
    sys.exit(main())
