"""Source-only bounded local native coverage policy replay; no publisher or provenance claim."""
from __future__ import annotations

import glob
import hashlib
from pathlib import Path
import sys
import tempfile
import time
from typing import Optional

import coverwhy_ingest as inventory
import coverwhy_policy as policy
import coverwhy_pr_service_preflight as preflight
import coverwhy_raw_facts as raw_facts
from coverwhy_evidence_io import EvidenceArgumentParser, read_selected_bytes
from coverwhy_git_diff import _Git, acquire_git_diff
from coverwhy_policy_lock import policy_sha256
from coverwhy_workspace.safeio import validate_root
from pydiff import parse_git_diff

SCHEMA = "coverwhy-pr-semantic-replay-v1"
MAX_PIN = 2 * inventory.MAX_MANIFEST
MAX_SOURCE_TOTAL = 32 * 1024 * 1024
MAX_SOURCE_FILES = 2048
MAX_RAW_TOTAL = 32 * 1024 * 1024
ERROR = "Unsupported, inconsistent or unavailable local semantic replay evidence; no replay-verified intent."
_need = preflight._need


def _path(raw: str) -> str:
    path = inventory._relative(raw)
    _need(not any(part.casefold() == ".git" for part in path.split("/")))
    return path


def _materialize(git: _Git, commit: str, root: Path) -> set[str]:
    _, match = git.run("rev-parse", "--verify", "--end-of-options", commit + "^{commit}", reject_stderr=True)
    _need(match.decode("ascii").strip() == commit)
    _, listing = git.run("ls-tree", "-r", "-z", "--full-tree", commit, limit=2 * 1024 * 1024, reject_stderr=True)
    _need(listing.endswith(b"\0"))
    entries = listing.split(b"\0")[:-1]
    _need(0 < len(entries) <= MAX_SOURCE_FILES)
    total = 0
    paths: set[str] = set()
    aliases: dict[str, str] = {}
    for row in entries:
        info, raw = row.split(b"\t", 1)
        mode, kind, oid = info.decode("ascii").split(" ")
        _need(mode in ("100644", "100755") and kind == "blob" and len(oid) == len(commit))
        preflight._hex(oid, preflight._COMMIT)
        name = _path(raw.decode("utf-8"))
        _need(name not in paths)
        parts = name.split("/")
        for depth in range(1, len(parts) + 1):
            prefix = "/".join(parts[:depth])
            alias = inventory._alias(prefix)
            _need(alias not in aliases or aliases[alias] == prefix)
            aliases[alias] = prefix
        _, data = git.run("cat-file", "blob", oid, limit=min(MAX_SOURCE_TOTAL - total, policy.MAX_SOURCE_BYTES), reject_stderr=True)
        total += len(data)
        algorithm = "sha1" if len(oid) == 40 else "sha256"
        _need(hashlib.new(algorithm, b"blob " + str(len(data)).encode("ascii") + b"\0" + data).hexdigest() == oid)
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as out:
            out.write(data)
        paths.add(name)
    return paths


def _validate_scope(config: dict) -> None:
    flags = config["flags"]
    _need(config["source_root"] == "." and not config["components"] and not config["ignore"]
          and not config["fixes"] and not config["separators"] and config["max_lost"] is None)
    gates = [config["gates"], *(f["gates"] for f in flags.values())]
    _need(any(gate for gate in gates) and all(set(gate) <= {"project"} and
          all(set(rule) == {"min"} for rule in gate.values()) for gate in gates))
    formats = {flag["format"] for flag in flags.values()}
    _need(formats == {"lcov"} or (len(flags) == len(formats) == 1 and formats <= raw_facts.FORMATS.keys()))
    for flag in flags.values():
        _need(not flag["carry"] and all(not glob.has_magic(_path(name)) for name in flag["reports"]))
        if flag["format"] in raw_facts.FORMATS:
            # Initial native scope: one literal report, no ambiguous OR of
            # multiple shards/flags or statement/line unit aggregation.
            _need(len(flag["reports"]) == 1 and flag["expected"] in (None, 1))


def _native_paths(data: bytes, fmt: str, config: dict, source: policy.Source, tracked: set[str]) -> dict:
    """Strict mapping, allowing only Go's actual root module prefix."""
    cells, problems = policy._parse_report(data, fmt)
    _need(not problems and bool(cells))
    module = source.go_module
    if fmt == "go":
        _need("go.mod" in tracked and module is not None and not any(p.endswith("/go.mod") for p in tracked))
        _path(module)
    mapping = {}
    for raw in cells:
        _path(raw)
        if fmt == "go":
            _need(raw.startswith(module + "/"))
            path = _path(raw[len(module) + 1:])
            _need(path.endswith(".go"))
        else:
            path = raw
        _need(path in tracked and policy.normalize_path(raw, fmt, config, source) == path)
        mapping[raw] = path
    _need(len(mapping) == len(set(mapping.values())))
    return mapping


def _reconcile_native(snapshot: dict, rows: dict) -> None:
    """Cross-check immutable raw native bytes against actual evaluator cells."""
    for name, (data, fmt, mapping) in rows.items():
        flag = snapshot["flags"][name]
        _need(flag["format"] == fmt and flag["carried"] is None and set(flag["files"]) == set(mapping.values()))
        files = {}
        for path, entry in flag["files"].items():
            cells = entry["cells"]  # the native snapshot wire representation
            if fmt == "go":
                measured = sum(cell[4] for cell in cells)
                covered = sum(cell[4] for cell in cells if cell[5])
            else:
                measured = len(cells)
                covered = sum(cell[1] for cell in cells)
            files[path] = {"measured": measured, "covered": covered}
        request = {"schema_version": 1, "format": fmt, "unit": raw_facts.FORMATS[fmt], "sha256": hashlib.sha256(data).hexdigest(),
                   "paths": mapping, "files": files, "measured": sum(f["measured"] for f in files.values()),
                   "covered": sum(f["covered"] for f in files.values())}
        raw_facts.verify_raw_facts(data, request)


def _reports(manifest: dict, spool: Path, config: dict, source: Path, tracked: set[str]) -> dict:
    parsed = inventory._manifest(manifest)
    _need(set(parsed["flags"]) == set(config["flags"]))
    accepted = inventory.validate_manifest(inventory._canonical(parsed), spool)
    _need(accepted.complete)
    aliases: dict[str, str] = {}
    for name in tracked:
        parts = name.split("/")
        for depth in range(1, len(parts) + 1):
            prefix = "/".join(parts[:depth])
            aliases[inventory._alias(prefix)] = prefix
    total = 0
    native_rows = {}
    for name, flag in config["flags"].items():
        declared = parsed["flags"][name]
        reports = declared["reports"]
        wanted = flag["expected"] if flag["expected"] is not None else len(flag["reports"])
        fmt = flag["format"]
        _need(declared["format"] == fmt and declared["expected_reports"] == wanted
              and sorted(entry["path"] for entry in reports.values()) == sorted(flag["reports"]))
        for ident, entry in reports.items():
            data = accepted.reports_by_flag[name][ident]
            total += len(data)
            _need(total <= MAX_RAW_TOTAL)
            if fmt == "lcov":
                for line in data.decode("utf-8").splitlines():
                    if line.startswith("SF:"):
                        _need(_path(line[3:]) in tracked)
            else:
                mapping = _native_paths(data, fmt, config, policy.Source(source), tracked)
                native_rows[name] = (data, fmt, mapping)
            path = _path(entry["path"])
            _need(inventory._alias(path) not in aliases)
            parts = path.split("/")
            for depth in range(1, len(parts) + 1):
                prefix = "/".join(parts[:depth])
                alias = inventory._alias(prefix)
                _need(alias not in aliases or aliases[alias] == prefix)
                aliases[alias] = prefix
            target = source / path
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as out:
                out.write(data)
    return native_rows


def replay_policy(source_repo: Path, base: str, head: str, config_data: bytes,
                  baseline: dict, baseline_root: Path, current: dict, current_root: Path,
                  report: dict, diff_mode: str) -> dict:
    """Recompute exact narrow policy report from selected immutable raw bytes."""
    base, head = (preflight._hex(value, preflight._COMMIT) for value in (base, head))
    _need(diff_mode in ("none", "merge-base") and base != head)
    for manifest, commit in ((baseline, base), (current, head)):
        _need(manifest["commit"] == commit)
    _need(all(baseline[key] == current[key] for key in ("project", "repository", "scope")))
    config = policy.parse_config(inventory._decode(config_data, inventory.MAX_MANIFEST))
    _validate_scope(config)
    root = validate_root(source_repo)
    git = _Git(root, time.monotonic() + 45)
    _, top = git.run("rev-parse", "--show-toplevel", reject_stderr=True)
    _need(Path(top.decode("utf-8").strip()).resolve() == root)
    promisor, _ = git.run("config", "--get-regexp", r"^(remote\..*\.promisor|extensions\.partialclone)$",
                         allowed=(0, 1), reject_stderr=True)
    _need(promisor == 1)
    diff = None
    if diff_mode == "merge-base":
        patch = acquire_git_diff(root, mode="merge-base", base=base, head=head, detect_renames=False)
        _need(patch.base_commit == base and patch.head_commit == head)
        diff = parse_git_diff(patch.text)
    with tempfile.TemporaryDirectory(prefix="coverwhy-pinned-replay.") as temp:
        roots = [Path(temp) / name for name in ("base", "head")]
        snapshots = None
        for checkout, commit, manifest, spool in zip(roots, (base, head), (baseline, current),
                                                    (baseline_root, current_root)):
            checkout.mkdir()
            tracked = _materialize(git, commit, checkout)
            _need("coverwhy.json" in tracked and read_selected_bytes(checkout / "coverwhy.json", inventory.MAX_MANIFEST) == config_data)
            native_rows = _reports(manifest, spool, config, checkout, tracked)
            bound = policy.load_config(checkout / "coverwhy.json")
            expected, snapshots = policy.evaluate(bound, checkout, policy.Source(checkout), commit=commit,
                                                  baseline=snapshots, diff=diff if commit == head else None)
            _reconcile_native(snapshots, native_rows)
            if commit == base:
                _need(snapshots["complete"] and not expected["problems"])
                # Native CLI serializes and then reloads the snapshot into its
                # normalized internal representation; reuse that exact parser.
                snapshot_file = Path(temp) / "reconstructed-baseline.json"
                encoded = preflight.service.canonical(snapshots)
                _need(len(encoded) <= policy.MAX_REPORT_BYTES)
                snapshot_file.write_bytes(encoded)
                snapshots = policy.load_snapshot(snapshot_file)
        expected["trust"] = {"policy_sha256": policy_sha256(config_data), "policy_commit": base, "tested_commit": head}
        _need(preflight.service.canonical(expected) == preflight.service.canonical(report))
        return expected


def replay(pin: bytes, digest: str, intent_path: Path, root: Path, handoff_path: Path, query_path: Path,
           check_path: Path, comment: Optional[Path], native: int, source_repo: Path, baseline_root: Path) -> dict:
    _need(preflight._sha(pin) == preflight._hex(digest, preflight._DIGEST))
    pinned = preflight._fields(preflight._decode(pin, MAX_PIN), "schema intent_sha256 baseline_inventory diff_mode")
    _need(pinned["schema"] == SCHEMA)
    intent = preflight._pinned_file(intent_path, pinned["intent_sha256"], preflight.MAX_PIN)
    receipt = preflight.preflight(intent, pinned["intent_sha256"], root, handoff_path, query_path, check_path, comment, native)
    identity = preflight._decode(intent, preflight.MAX_PIN)
    doc = preflight._decode(preflight._pinned_file(handoff_path, identity["handoff_sha256"], preflight.handoff.MAX_MANIFEST_BYTES), preflight.handoff.MAX_MANIFEST_BYTES)
    config = preflight._member(root, doc["config"], inventory.MAX_MANIFEST)
    report = preflight._decode(preflight._member(root, doc["policy"], preflight.handoff.MAX_POLICY_BYTES), preflight.handoff.MAX_POLICY_BYTES)
    replay_policy(source_repo, identity["base"], identity["head"], config, pinned["baseline_inventory"], baseline_root,
                  doc["inventory"], root, report, pinned["diff_mode"])
    return receipt_fields(receipt, digest, pinned, identity, config, report, doc["policy"]["sha256"])


def receipt_fields(receipt: dict, digest: str, pinned: dict, identity: dict,
                   config: bytes, report: dict, raw_policy_digest: str) -> dict:
    """Exact declaration of what a trusted semantic replay receipt binds."""
    result = {**receipt, "schema": "coverwhy-pr-semantic-replay-receipt-v2", "raw_policy_replayed": True,
            "replay_manifest_sha256": digest, "native_execution_verified": False,
            "base_commit": identity["base"], "head_commit": identity["head"],
            "reviewed_config_sha256": preflight._sha(config),
            "raw_policy_sha256": raw_policy_digest,
            "canonical_policy_sha256": preflight._sha(preflight.service.canonical(report)),
            "baseline_inventory_sha256": preflight._sha(inventory._canonical(inventory._manifest(pinned["baseline_inventory"]))),
            "diff_mode": pinned["diff_mode"]}
    # LCOV's established v2 receipt remains byte-compatible. New native
    # support explicitly declares the cross-checked format and real unit.
    cfg = policy.parse_config(inventory._decode(config, inventory.MAX_MANIFEST))
    formats = {f["format"] for f in cfg["flags"].values()}
    if formats <= raw_facts.FORMATS.keys() and len(formats) == 1:
        fmt = next(iter(formats))
        result["native_raw_facts_reconciled"] = {"format": fmt, "unit": raw_facts.FORMATS[fmt]}
    return result


def main() -> int:
    parser = EvidenceArgumentParser(description=__doc__)
    once = inventory._Once
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--expect-sha256", action=once, required=True)
    parser.add_argument("--native-exit", action=once, required=True, type=preflight._exit)
    for name in ("intent", "root", "handoff", "query", "check", "source-repo", "baseline-root"):
        parser.add_argument("--" + name, action=once, required=True, type=Path)
    parser.add_argument("--comment", action=once, type=Path)
    a = parser.parse_args()
    try:
        result = replay(read_selected_bytes(a.manifest, MAX_PIN), a.expect_sha256, a.intent, a.root, a.handoff, a.query,
                        a.check, a.comment, a.native_exit, a.source_repo, a.baseline_root)
        return preflight._emit(result, a.native_exit)
    except (ValueError, RuntimeError, OSError, KeyError, TypeError, AttributeError, IndexError, OverflowError, RecursionError):
        print(ERROR, file=sys.stderr)
        return a.native_exit or 2


if __name__ == "__main__":
    sys.exit(main())
