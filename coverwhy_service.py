"""EXPERIMENTAL, source-only: a local aggregate coverage/test evidence store.

Run ``python -m coverwhy_service`` from a source checkout. It is not part of the
installed package. It stores aggregate counts and caller-declared identity in a
local file; it uploads nothing, runs no tests and authenticates nobody.

Exit codes: 0 success, including a duplicate and a successfully stored FAILED CI
run; 1 only from ``query run --require-gate`` when the gate is not "passed";
2 unusable arguments, input or store; 3 at least one identity conflict.
"""
from __future__ import annotations

import argparse
import io
import sqlite3
import sys
from typing import Any, Optional

import coverwhy_service_backup as backup
import coverwhy_service_contract as contract
import coverwhy_service_export as query_export
import coverwhy_service_http as service
import coverwhy_service_store as store
from coverwhy_evidence_io import (EvidenceArgumentParser, EvidenceIOError, INPUT_ERROR, emit_stdout,
                                  read_selected_bytes)
from coverwhy_workspace import safeio

MAX_EVIDENCE_BYTES = 1024 * 1024
MAX_POLICY_BYTES = 4 * 1024 * 1024
MAX_JUNIT_BYTES = 32 * 1024 * 1024   # one file
MAX_JUNIT_TOTAL = 64 * 1024 * 1024
MAX_JUNIT_FILES = 64
MAX_INGEST_FILES = 200
STORE_ERROR = "Unable to use the local evidence store."
SERVE_ERROR = "Unable to serve on the requested loopback port."


class CommandError(ValueError):
    """Fixed public message."""


class _Once(argparse.Action):
    """A repeated single-value option is an error, not last-value-wins."""

    def __call__(self, parser: Any, namespace: Any, values: Any, option_string: Optional[str] = None) -> None:
        if getattr(namespace, self.dest) is not None:
            parser.error("repeated option")
        setattr(namespace, self.dest, values)


def _integer(maximum: int) -> Any:
    def convert(raw: str) -> int:
        if not (raw.isascii() and raw.isdigit() and len(raw) <= 16 and int(raw) <= maximum):
            raise ValueError
        return int(raw)
    return convert


def _emit(document: dict) -> int:
    return emit_stdout(service.render(document))


def _document(name: str, **fields: Any) -> dict:
    return {"kind": f"coverwhy-service-{name}", "schema_version": 1, **fields}


def _build(args: argparse.Namespace) -> int:
    if args.policy_report is not None and None in (args.policy_exit, args.policy_mode):
        raise CommandError("--policy-report also needs --policy-exit and --policy-mode.")
    if (args.shards_expected is None) != (args.shards_received is None):
        raise CommandError("Give --shards-expected and --shards-received together.")
    if len(args.junit) > MAX_JUNIT_FILES:
        raise CommandError(INPUT_ERROR)
    policy = None if args.policy_report is None else read_selected_bytes(args.policy_report, MAX_POLICY_BYTES)
    junit: list[bytes] = []
    for name in args.junit:
        junit.append(read_selected_bytes(name, MAX_JUNIT_BYTES))
        if sum(map(len, junit)) > MAX_JUNIT_TOTAL:
            raise CommandError(INPUT_ERROR)
    expected, received = args.shards_expected, args.shards_received or 0
    state = "unknown" if expected is None else "complete" if received == expected else "partial"
    evidence = contract.build_evidence(
        policy_report=policy, policy_exit=args.policy_exit, mode=args.policy_mode or "strict", junit_reports=junit,
        identity={key: getattr(args, key) for key in ("project", "repository", "branch", "commit", "run_id")},
        observed_at=args.observed_at, native={"status": args.native_status, "exit_code": args.native_exit},
        shards={"state": state, "expected": expected, "received": received})
    text = contract.canonical(evidence).decode("ascii")
    if args.out is None:
        return emit_stdout(text)
    try:
        target = safeio.validate_root(args.out)
        with safeio.directory(target.parent) as parent:
            parent.create(target.name, (text + "\n").encode("ascii"))
    except (OSError, ValueError):
        raise CommandError("Unable to create the output file. Existing files are never overwritten.") from None
    return _emit(_document("build", digest=contract.evidence_digest(evidence), gate=contract.gate(evidence)))


def _ingest(args: argparse.Namespace) -> int:
    if len(args.evidence) > MAX_INGEST_FILES:
        raise CommandError(INPUT_ERROR)
    # Every file is read and validated before the first write.
    documents = [contract.parse_evidence(read_selected_bytes(name, MAX_EVIDENCE_BYTES)) for name in args.evidence]
    items: list[dict] = []
    failure = None
    for index, evidence in enumerate(documents):
        try:
            done = store.ingest(args.db, evidence)
            items.append({"index": index, "result": done["result"], "digest": done["digest"], "gate": contract.gate(evidence)})
        except (store.StoreError, sqlite3.Error, OSError) as error:
            failure = str(error) if isinstance(error, store.StoreError) else STORE_ERROR
            # Earlier files are committed; say so, and stop. A retry sees them as duplicates.
            items.append({"index": index, "result": "error", "digest": contract.evidence_digest(evidence),
                          "gate": contract.gate(evidence)})
            break
    results = [item["result"] for item in items]
    counts = {name: results.count(name) for name in ("stored", "duplicate", "conflict", "error")}
    counts["not_attempted"] = len(documents) - len(items)
    output = _emit(_document("ingest", items=items, counts=counts))
    if failure is not None:
        raise CommandError(failure)
    return output or (3 if counts["conflict"] else 0)


def _local_query_fields(name: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    # The local CLI supports repository-specific conflict review and export.
    # Keep the existing loopback HTTP query contract and scoped facade unchanged.
    required, optional = service.QUERIES[name]
    if name == "conflicts":
        optional = (*optional, "repository")
    return required, optional


def _local_query_filters(name: str, raw: dict[str, str]) -> dict[str, Any]:
    if name == "conflicts" and "repository" in raw:
        filters = service.parse_filters(name, {k: v for k, v in raw.items() if k != "repository"})
        filters["repository"] = store._label(raw["repository"])
        return filters
    return service.parse_filters(name, raw)


def _query(args: argparse.Namespace) -> int:
    required, optional = _local_query_fields(args.query)
    raw = {key: getattr(args, key) for key in required + optional if getattr(args, key) is not None}
    result = service.run_query(args.db, args.query, _local_query_filters(args.query, raw))
    output = _emit(result)
    if output or not getattr(args, "require_gate", False):
        return output
    gate = result["items"][0]["gate"] if len(result["items"]) == 1 else "run_not_found"
    if gate == "passed" and result["items"][0]["conflicts"]:
        gate = "run_has_conflicts"  # contradictory evidence for this run was rejected
    elif gate == "passed":
        return 0
    elif gate not in service.GATES:
        gate = "run_not_found"
    print(f"Required gate is not passed: {gate}", file=sys.stderr)
    return 1


def _export_query(args: argparse.Namespace) -> int:
    required, optional = _local_query_fields(args.query)
    raw = {key: getattr(args, key) for key in required + optional
           if key != "cursor" and getattr(args, key) is not None}
    filters = _local_query_filters(args.query, raw)
    return _emit(_document("export-query", **query_export.export_query(
        args.db, args.out, args.expect_source_sha256, args.query, filters)))


def _read_query_export(args: argparse.Namespace) -> int:
    result = query_export.read_query_export(args.archive, page=args.page, rows=args.rows)
    if isinstance(result, str):
        return emit_stdout(result, end="")
    return _emit(result)


def _serve(args: argparse.Namespace) -> int:
    def announce(port: int) -> int:
        return _emit(_document("listening", host=service.HOST, port=port, url=f"http://{service.HOST}:{port}/"))
    try:
        return service.serve(args.db, args.port or 0, announce)
    except OSError:
        raise CommandError(SERVE_ERROR) from None


def _parser() -> EvidenceArgumentParser:
    parser = EvidenceArgumentParser(prog="python -m coverwhy_service", description=__doc__,
                                    formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name: str, summary: str, into: Any = commands) -> argparse.ArgumentParser:
        item = into.add_parser(name, help=summary, description=summary)
        if name not in ("build", "query", "export-query", "read-query-export"):
            item.add_argument("--db", metavar="FILE", required=True, action=_Once, help="local evidence store")
        return item

    command("init", "create a new, empty store")
    command("inspect-store", "inspect local schema and snapshot counts without migration or full verification")
    command("migrate", "upgrade a legacy version 1 store to default version 2")

    for name, summary in (("backup", "verify and export one SQLite snapshot to a new file"),
                          ("restore", "verify a saved SQLite store and restore to a new file"),
                          ("upgrade-repository-index", "opt in to version 3 by upgrading a pinned version 2 backup to a new file")):
        item = command(name, summary)
        item.add_argument("--out", metavar="FILE", required=True, action=_Once, help="new file; never overwrites")
        if name in ("restore", "upgrade-repository-index"):
            item.add_argument("--expect-source-sha256", metavar="HEX", action=_Once,
                              required=name == "upgrade-repository-index",
                              help="independently pinned exact bytes of a closed portable backup")

    build = command("build", "turn saved reports and declared CI facts into one evidence file")
    build.add_argument("--policy-report", metavar="FILE", action=_Once, help="saved coverwhy-check --json output")
    build.add_argument("--policy-exit", metavar="N", type=_integer(255), action=_Once,
                       help="actual exit code of coverwhy-check; without a report only 2 or more is accepted")
    build.add_argument("--policy-mode", choices=("strict", "advisory"), action=_Once,
                       help="advisory if coverwhy-check ran with --advisory")
    build.add_argument("--junit", metavar="FILE", action="append", default=[], help="saved JUnit XML (repeatable)")
    for name in ("project", "repository", "branch", "commit", "run-id"):
        build.add_argument(f"--{name}", required=True, action=_Once, help="declared identity, not verified")
    build.add_argument("--observed-at", metavar="UTC", required=True, action=_Once, help="YYYY-MM-DDTHH:MM:SSZ")
    build.add_argument("--native-status", choices=("passed", "failed", "skipped", "unknown"), required=True, action=_Once,
                       help="declared result of the CI job's own tests")
    build.add_argument("--native-exit", metavar="N", type=_integer(255), action=_Once,
                       help="exit code of those tests; required (0) for passed")
    build.add_argument("--shards-expected", metavar="N", type=_integer(10**15), action=_Once)
    build.add_argument("--shards-received", metavar="N", type=_integer(10**15), action=_Once)
    build.add_argument("--out", metavar="FILE", action=_Once, help="new file; never overwrites (default: stdout)")

    ingest = command("ingest", "store evidence files; a failed CI run is stored successfully (exit 0)")
    ingest.add_argument("evidence", metavar="EVIDENCE", nargs="+")

    queries = command("query", "print one JSON query result").add_subparsers(dest="query", required=True)
    for name in service.QUERIES:
        required, optional = _local_query_fields(name)
        item = command(name, f"query {name}", queries)
        for key in required + optional:
            item.add_argument("--" + key.replace("_", "-"), required=key in required, action=_Once)
        if name == "run":
            item.add_argument("--require-gate", action="store_true", help='exit 1 unless the run\'s gate is "passed"')

    exports = command("export-query", "save all bounded query pages from a pinned portable snapshot").add_subparsers(
        dest="query", required=True)
    for name in query_export.PAGINATED_QUERIES:
        required, optional = _local_query_fields(name)
        item = command(name, f"export {name} pages to JSONL", exports)
        item.add_argument("--out", metavar="FILE", required=True, action=_Once, help="new file; never overwrites")
        item.add_argument("--expect-source-sha256", metavar="HEX", required=True, action=_Once,
                          help="independently pinned exact bytes of a closed portable backup")
        for key in required + optional:
            if key != "cursor":
                item.add_argument("--" + key.replace("_", "-"), required=key in required, action=_Once)

    archive = command("read-query-export", "inspect or extract saved portable query pages without a database")
    archive.add_argument("--archive", metavar="FILE", required=True, action=_Once, help="saved query export JSONL")
    mode = archive.add_mutually_exclusive_group()
    mode.add_argument("--page", metavar="N", type=_integer(query_export.MAX_PAGES), action=_Once,
                      help="print the original 1-based saved query page")
    mode.add_argument("--rows", action="store_true", help="print one JSON document with the original ordered items")

    serve = command("serve", "read-only, unauthenticated HTTP on 127.0.0.1 only")
    serve.add_argument("--port", metavar="N", type=_integer(65535), action=_Once, help="default 0: an unused port")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(newline="\n")  # the same bytes as the HTTP body on every platform
    args = _parser().parse_args(argv)
    try:
        if args.command == "init":
            store.init_store(args.db)
            return _emit(_document("init", result="created"))
        if args.command == "inspect-store":
            return _emit(_document(args.command, **store.inspect_store(args.db)))
        if args.command in ("backup", "restore", "upgrade-repository-index"):
            return _emit(_document(args.command, **backup.copy_verified(args.db, args.out,
                                expected_source_sha256=getattr(args, "expect_source_sha256", None),
                                upgrade_repository_index=args.command == "upgrade-repository-index")))
        if args.command == "migrate":
            done = store.migrate_store(args.db)
            return _emit(_document("migrate", result=done["result"], from_version=done["from_version"],
                                   to_version=done["schema_version"]))
        return {"build": _build, "ingest": _ingest, "query": _query,
                "export-query": _export_query, "read-query-export": _read_query_export,
                "serve": _serve}[args.command](args)
    except (CommandError, query_export.ExportError, EvidenceIOError, contract.ContractError, store.StoreError, service.QueryError) as error:
        message = str(error)  # every one of these classes has fixed messages
    except (sqlite3.Error, OSError):
        message = STORE_ERROR
    try:
        print(message, file=sys.stderr)
    except (OSError, ValueError):
        pass
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
