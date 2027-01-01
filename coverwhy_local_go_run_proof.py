"""Fixed reviewed local native Go execution receipt; no remote or sandbox claim."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import selectors
import signal
import subprocess
import sys
import tempfile
import time

import coverwhy_go_inventory as go_inventory
import coverwhy_pr_semantic_replay as semantic
import coverwhy_pr_service_preflight as pf
from coverwhy_evidence_io import EvidenceArgumentParser, emit_stdout, read_selected_bytes
from coverwhy_git_diff import _Git, acquire_git_diff
from coverwhy_workspace.safeio import directory, validate_root

SCHEMA = "coverwhy-local-go-run-request-v1"
RESULT = "coverwhy-local-go-run-receipt-v1"
RUNNER = "go-root-native-count-json-v1"
MAX_PIN = 32 * 1024
MAX_EXECUTABLE = 64 * 1024 * 1024
MAX_MODULE = 4096
MAX_EVENTS = 8 * 1024 * 1024
MAX_STDERR = 1024 * 1024
MAX_COVERAGE = 32 * 1024 * 1024
MAX_EVENT_ROWS = 50000
ARTIFACTS = {"coverage": ("coverage.out", MAX_COVERAGE), "native_events": ("events.jsonl", MAX_EVENTS),
             "stderr": ("stderr.txt", MAX_STDERR)}
ERROR = "Unusable local Go run evidence; no trusted-run receipt."
_need = pf._need
_MODULE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*(?:/[A-Za-z0-9][A-Za-z0-9._-]*)+")
_GO_FILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.go")
_VERSION = re.compile(r"go version go[0-9]+\.[0-9]+(?:\.[0-9]+)? [a-z0-9]+/[a-z0-9]+")


class NativeFailure(ValueError):
    """An observed failed native command could not produce usable evidence."""


def _environment(home: Path, binary: Path) -> dict:
    # Only fixed process settings; no caller environment, workspace file,
    # global Go preferences, module proxy, toolchain auto-download, or cgo.
    cache = home / "build-cache"
    cache.mkdir(exist_ok=True)
    return {"PATH": os.defpath, "HOME": str(home), "TMPDIR": str(home), "LC_ALL": "C", "TZ": "UTC",
            "GOENV": "off", "GOWORK": "off", "GOTOOLCHAIN": "local", "GOPROXY": "off", "GOSUMDB": "off",
            "GOVCS": "*:off", "CGO_ENABLED": "0", "GOFLAGS": "-mod=readonly", "GO111MODULE": "on",
            "GOROOT": str(binary.parent.parent), "GOCACHE": str(cache), "GOPATH": str(home / "gopath")}


def _capture(argv: list[str], cwd: Path, env: dict, timeout: int, out_cap: int, err_cap: int) -> tuple[int, bytes, bytes]:
    """Bound stdout/stderr and wall time for the fixed local process."""
    proc = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, shell=False, start_new_session=True)
    buffers = [bytearray(), bytearray()]; limits = [out_cap, err_cap]
    deadline = time.monotonic() + timeout
    complete = False
    try:
        with selectors.DefaultSelector() as sel:
            for index, stream in enumerate((proc.stdout, proc.stderr)):
                sel.register(stream, selectors.EVENT_READ, index)
            while sel.get_map():
                remaining = deadline - time.monotonic()
                _need(remaining > 0)
                for key, _ in sel.select(min(remaining, 1)):
                    data = os.read(key.fileobj.fileno(), 65536)
                    if not data:
                        sel.unregister(key.fileobj)
                        continue
                    index = key.data
                    _need(len(buffers[index]) + len(data) <= limits[index])
                    buffers[index].extend(data)
        code = proc.wait(timeout=max(.001, deadline - time.monotonic()))
        complete = True
        return code, bytes(buffers[0]), bytes(buffers[1])
    finally:
        if not complete or proc.poll() is None:
            try: os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError: pass
            proc.wait(timeout=5)
        proc.stdout.close(); proc.stderr.close()


def _producer(raw: dict) -> dict:
    obj = pf._fields(raw, "runner go_sha256 go_version")
    _need(obj["runner"] == RUNNER and type(obj["go_version"]) is str and _VERSION.fullmatch(obj["go_version"]) is not None)
    pf._hex(obj["go_sha256"], pf._DIGEST)
    return obj


def identify(binary: Path, home: Path) -> dict:
    _need(os.name == "posix" and binary.is_absolute() and binary.name == "go" and binary.parent.name == "bin")
    sha = pf._sha(read_selected_bytes(binary, MAX_EXECUTABLE))
    rc, out, err = _capture([str(binary), "version"], home, _environment(home, binary), 15, 4096, 4096)
    _need(rc == 0 and not err and pf._sha(read_selected_bytes(binary, MAX_EXECUTABLE)) == sha)
    return _producer({"runner": RUNNER, "go_sha256": sha, "go_version": out.decode("ascii").strip()})


def _request(raw: bytes, digest: str, nonce: str) -> dict:
    _need(pf._sha(raw) == pf._hex(digest, pf._DIGEST))
    req = pf._fields(pf._decode(raw, MAX_PIN), "schema nonce head module_path module_sha256 producer")
    _need(req["schema"] == SCHEMA and req["nonce"] == pf._hex(nonce, pf._DIGEST))
    pf._hex(req["head"], pf._COMMIT); pf._hex(req["module_sha256"], pf._DIGEST); _producer(req["producer"])
    _need(type(req["module_path"]) is str and _MODULE.fullmatch(req["module_path"]) is not None)
    return req


def _module(raw: bytes, req: dict) -> None:
    # Intentionally narrow: root module with no require/replace/retract/tool
    # clauses, no implicit workspace, no vendor or nested module. This is an
    # offline module-resolution restriction, not a sandbox for trusted tests.
    _need(pf._sha(raw) == req["module_sha256"])
    lines = [line.strip() for line in raw.decode("ascii").splitlines() if line.strip()]
    _need(len(lines) == 2 and lines[0] == "module " + req["module_path"] and
          re.fullmatch(r"go 1\.[0-9]+(?:\.[0-9]+)?", lines[1]) is not None)


def _source(req: dict, repository: Path, checkout: Path) -> set[str]:
    source = validate_root(repository); git = _Git(source, time.monotonic() + 45)
    _, top = git.run("rev-parse", "--show-toplevel", reject_stderr=True)
    _need(Path(top.decode("utf-8").strip()).resolve() == source.resolve())
    _, head = git.run("rev-parse", "--verify", "HEAD^{commit}", reject_stderr=True)
    _need(head.decode("ascii").strip() == req["head"])
    _need(not acquire_git_diff(source, mode="working-tree", base="HEAD").text)
    _, untracked = git.run("ls-files", "--others", "-z", limit=2 * 1024 * 1024, reject_stderr=True)
    _need(not untracked)
    promisor, _ = git.run("config", "--get-regexp", r"^(remote\..*\.promisor|extensions\.partialclone)$", allowed=(0, 1), reject_stderr=True)
    _need(promisor == 1)
    tracked = semantic._materialize(git, req["head"], checkout)
    _need("go.mod" in tracked and all(name in ("go.mod", "coverwhy.json") or _GO_FILE.fullmatch(name) for name in tracked))
    _need(any(name.endswith("_test.go") for name in tracked))
    _module(read_selected_bytes(checkout / "go.mod", MAX_MODULE), req)
    return tracked


def _pairs(items):
    result = {}
    for key, value in items:
        _need(key not in result); result[key] = value
    return result


def _events(raw: bytes, module: str, native: int) -> dict:
    _need(raw.endswith(b"\n") and len(raw) <= MAX_EVENTS)
    rows = raw.splitlines(); _need(0 < len(rows) <= MAX_EVENT_ROWS)
    active = set(); finished = {}; package_start = 0; terminal = None
    for row in rows:
        _need(0 < len(row) <= 256 * 1024 and terminal is None)
        # Go emits floating Elapsed fields; accept ordinary finite JSON, do
        # not interpret timestamps/timings or use test Output as commands.
        record = json.loads(row.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=lambda _: _need(False))
        _need(type(record) is dict and record.get("Package") == module and type(record.get("Action")) is str)
        action = record["Action"]; name = record.get("Test")
        _need(name is None or (type(name) is str and 0 < len(name) <= 1024))
        if action == "start":
            _need(name is None and package_start == 0); package_start = 1
        else:
            _need(package_start == 1)
            if action == "run":
                _need(name is not None and name not in active and name not in finished); active.add(name)
            elif action in ("pass", "fail", "skip"):
                if name is None:
                    _need(action in ("pass", "fail") and not active); terminal = action
                else:
                    _need(name in active); active.remove(name); finished[name] = action
            elif action in ("pause", "cont"):
                _need(name in active)
            else:
                _need(action == "output" and type(record.get("Output")) is str and (name is None or name in active or name in finished))
    _need(terminal == ("pass" if native == 0 else "fail") and bool(finished) and not active)
    counts = {state: sum(value == state for value in finished.values()) for state in ("pass", "fail", "skip")}
    _need((counts["fail"] > 0) == (native == 1) and counts["pass"] + counts["fail"] > 0)
    return {"package_terminal": terminal, "observed_test_terminals": len(finished),
            "passed": counts["pass"], "failed": counts["fail"], "skipped": counts["skip"]}


def _facts(coverage: bytes, events: bytes, req: dict, native: int, tracked=None) -> dict:
    mode, files = go_inventory._inventory(coverage)
    _need(mode == "count" and bool(files))
    prefix = req["module_path"] + "/"
    for raw in files:
        _need(raw.startswith(prefix) and _GO_FILE.fullmatch(raw[len(prefix):]) is not None and
              (tracked is None or raw[len(prefix):] in tracked))
    measured = sum(cell[0] for blocks in files.values() for cell in blocks.values())
    covered = sum(cell[0] for blocks in files.values() for cell in blocks.values() if cell[1])
    _need(measured > 0)
    return {"coverage": {"format": "go", "unit": "statements", "mode": mode, "observed_files": len(files),
                         "covered": covered, "measured": measured}, "events": _events(events, req["module_path"], native)}


def _member(name: str, raw: bytes) -> dict:
    return {"path": name, "size": len(raw), "sha256": pf._sha(raw)}


def _receipt(req: dict, digest: str, native: int, data: dict, tracked=None) -> dict:
    _need(type(native) is int and native in (0, 1))
    facts = _facts(data["coverage"], data["native_events"], req, native, tracked)
    return {"schema": RESULT, "request_sha256": digest, "nonce": req["nonce"], "head": req["head"],
            "module_path": req["module_path"], "module_sha256": req["module_sha256"], "producer": req["producer"],
            "native_exit": native, "facts": facts,
            "artifacts": {role: _member(name, data[role]) for role, (name, cap) in ARTIFACTS.items()},
            "exclusive_output_directory": True, "local_process_observed": True,
            "native_profile_completeness_proven": False, "whole_toolchain_attested": False,
            "source_execution_sandboxed": False, "native_junit_generated": False,
            "remote_identity_authenticated": False, "remote_freshness_verified": False, "publisher_authorized": False}


def run(raw: bytes, digest: str, nonce: str, repository: Path, output_parent: Path, binary: Path) -> dict:
    _need(os.name == "posix")
    req = _request(raw, digest, nonce)
    parent = validate_root(output_parent); source = validate_root(repository)
    name = "run-" + nonce; output = parent / name
    _need(source.resolve() != output.resolve() and source.resolve() not in output.resolve().parents)
    with tempfile.TemporaryDirectory(prefix="cw-reviewed-go-run.") as temp:
        home = Path(temp).resolve(); checkout = home / "source"; checkout.mkdir()
        tracked = _source(req, repository, checkout)
        _need(identify(binary, home) == req["producer"])
        with directory(parent) as opened:
            os.mkdir(name, mode=0o700, dir_fd=opened.fd)
            original = os.stat(name, dir_fd=opened.fd, follow_symlinks=False)
        native, events, stderr = _capture([str(binary), "test", "-json", "-count=1", "-covermode=count",
                                          "-coverprofile=" + str(home / "native.out"), "."],
                                         checkout, _environment(home, binary), 240, MAX_EVENTS, MAX_STDERR)
        _need(native in (0, 1))
        try:
            _need(identify(binary, home) == req["producer"])
            data = {"coverage": read_selected_bytes(home / "native.out", MAX_COVERAGE), "native_events": events, "stderr": stderr}
            result = _receipt(req, digest, native, data, tracked)
            with directory(output) as opened:
                _need(os.path.samestat(original, os.fstat(opened.fd)) and not os.listdir(opened.fd))
                for role, (path, cap) in ARTIFACTS.items():
                    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=opened.fd)
                    with os.fdopen(fd, "wb") as stream: stream.write(data[role])
                _need(set(os.listdir(opened.fd)) == {value[0] for value in ARTIFACTS.values()})
                for role, (path, cap) in ARTIFACTS.items():
                    _need(opened.read(path, opened.stat(path), cap) == data[role])
            return result
        except (ValueError, RuntimeError, OSError, KeyError, TypeError, AttributeError, IndexError, OverflowError, RecursionError, subprocess.SubprocessError):
            if native: raise NativeFailure(ERROR) from None
            raise


def verify(request: Path, request_sha: str, nonce: str, receipt: Path, receipt_sha: str, output_parent: Path, native: int) -> dict:
    req = _request(pf._pinned_file(request, request_sha, MAX_PIN), request_sha, nonce)
    provided = pf._decode(pf._pinned_file(receipt, receipt_sha, MAX_PIN), MAX_PIN)
    output = validate_root(output_parent) / ("run-" + nonce)
    with directory(output) as opened:
        _need(set(os.listdir(opened.fd)) == {value[0] for value in ARTIFACTS.values()})
        data = {role: opened.read(path, opened.stat(path), cap) for role, (path, cap) in ARTIFACTS.items()}
    expected = _receipt(req, request_sha, native, data)
    _need(pf.service.canonical(expected) == pf.service.canonical(provided))
    return {**expected, "schema": "coverwhy-verified-local-go-run-v1", "trusted_local_receipt_pin_matched": True,
            "local_process_reexecuted_by_verifier": False, "local_run_receipt_sha256": receipt_sha}


def main() -> int:
    parser = EvidenceArgumentParser(description=__doc__); commands = parser.add_subparsers(dest="action", required=True)
    once = pf.handoff.inventory._Once
    ident, launch, check = (commands.add_parser(value) for value in ("identify", "run", "verify"))
    for p in (ident, launch): p.add_argument("--go-executable", type=Path, required=True, action=once)
    for p in (launch, check):
        for name in ("request", "output-parent"): p.add_argument("--" + name, type=Path, required=True, action=once)
        for name in ("expect-request-sha256", "expect-nonce"): p.add_argument("--" + name, required=True, action=once)
    launch.add_argument("--source-repo", type=Path, required=True, action=once)
    check.add_argument("--receipt", type=Path, required=True, action=once)
    check.add_argument("--expect-receipt-sha256", required=True, action=once)
    check.add_argument("--expect-native-exit", type=pf._exit, required=True, action=once, choices=(0, 1))
    a = parser.parse_args()
    try:
        if a.action == "identify":
            with tempfile.TemporaryDirectory(prefix="cw-go-identify.") as temp:
                result = identify(a.go_executable, Path(temp))
        elif a.action == "run":
            result = run(read_selected_bytes(a.request, MAX_PIN), a.expect_request_sha256, a.expect_nonce,
                         a.source_repo, a.output_parent, a.go_executable)
        else:
            result = verify(a.request, a.expect_request_sha256, a.expect_nonce, a.receipt, a.expect_receipt_sha256,
                            a.output_parent, a.expect_native_exit)
        return emit_stdout(pf.service.canonical(result).decode("ascii")) or result.get("native_exit", 0)
    except NativeFailure:
        print(ERROR, file=sys.stderr); return 1
    except (ValueError, RuntimeError, OSError, KeyError, TypeError, AttributeError, IndexError, OverflowError, RecursionError, subprocess.SubprocessError):
        print(ERROR, file=sys.stderr); return getattr(a, "expect_native_exit", None) or 2


if __name__ == "__main__":
    sys.exit(main())
