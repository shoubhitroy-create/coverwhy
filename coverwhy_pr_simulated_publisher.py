"""Offline POSIX simulated PR publication journal. Never contacts a provider."""

from __future__ import annotations

import os
import sys
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Callable

import coverwhy_pr_service_preflight as preflight
from coverwhy_evidence_io import EvidenceArgumentParser, emit_stdout
from coverwhy_pr_check_receipt import _request_plan, _response_id
from coverwhy_workspace import safeio

ERROR = "Simulated publication blocked: conflicting, incomplete or uncertain local evidence."
LIMIT = 4 * 1024 * 1024
MAX_ATTEMPTS = 256
JOURNAL = "journal.json"
MOCK = "mock-effects.json"
LOCK = "publisher.lock"
RECEIPT_FIELDS = (
    "schema status eligible_success_intent exit_code check_conclusion check_sha256 comment_sha256 "
    "manifest_sha256 handoff_sha256 service_query_sha256 service_evidence_sha256 native_exit policy_exit service_gate "
    "identity_authenticated remote_freshness_verified publisher_authorized raw_policy_replayed "
    "replay_manifest_sha256 native_execution_verified base_commit head_commit reviewed_config_sha256 "
    "raw_policy_sha256 canonical_policy_sha256 baseline_inventory_sha256 diff_mode semantic_receipt_sha256 "
    "trusted_receipt_pin_matched raw_policy_reexecuted_by_guard"
)


def need(ok):
    if not ok:
        raise ValueError(ERROR)


def canonical(obj):
    return preflight.service.canonical(obj)


def digest(obj):
    return preflight._sha(canonical(obj))


def sha(raw):
    return preflight._sha(raw)


def prepare(
    guard_path: Path,
    guard_sha: str,
    intent_path: Path,
    check_path: Path,
    comment_path: Path | None,
):
    """Consume a separately pinned stronger semantic-intent receipt and exact plans.

    The caller must obtain the guard digest independently. This does not rerun
    semantic replay or authorize any publisher; the only transport is mock state.
    """
    g = preflight._decode(preflight._pinned_file(guard_path, guard_sha, 32768), 32768)
    fields = set(RECEIPT_FIELDS.split())
    native_field = "native_raw_facts_reconciled"
    # Preserve LCOV's established guard bytes and plan digest. Accept precisely
    # the additional W14 native declaration, not arbitrary receipt extensions.
    need(type(g) is dict and set(g) in (fields, fields | {native_field}))
    if native_field in g:
        raw = preflight._fields(g[native_field], "format unit")
        need(
            raw
            in (
                {"format": "go", "unit": "statements"},
                {"format": "coverage-py", "unit": "lines"},
            )
        )
    need(g["schema"] == "coverwhy-pr-semantic-intent-v1")
    for k in ("trusted_receipt_pin_matched", "raw_policy_replayed"):
        need(g[k] is True)
    for k in (
        "raw_policy_reexecuted_by_guard",
        "native_execution_verified",
        "identity_authenticated",
        "remote_freshness_verified",
        "publisher_authorized",
    ):
        need(g[k] is False)
    for k in (
        "manifest_sha256",
        "check_sha256",
        "handoff_sha256",
        "service_query_sha256",
        "service_evidence_sha256",
        "replay_manifest_sha256",
        "reviewed_config_sha256",
        "raw_policy_sha256",
        "canonical_policy_sha256",
        "baseline_inventory_sha256",
        "semantic_receipt_sha256",
    ):
        preflight._hex(g[k], preflight._DIGEST)
    need(g["diff_mode"] in ("none", "merge-base"))
    intent = preflight._fields(
        preflight._decode(
            preflight._pinned_file(
                intent_path, g["manifest_sha256"], preflight.MAX_PIN
            ),
            preflight.MAX_PIN,
        ),
        "schema project repository branch head base pull_request workflow_id run_number run_attempt author_id "
        "native_exit handoff_sha256 query_sha256 evidence_sha256 check_sha256 comment_sha256",
    )
    need(
        intent["schema"] == preflight.SCHEMA
        and intent["head"] == g["head_commit"]
        and intent["base"] == g["base_commit"]
    )
    need(preflight._comment.lower_repo(intent["repository"]) == intent["repository"])
    for k in ("head", "base"):
        preflight._hex(intent[k], preflight._COMMIT)
    for k in ("pull_request", "workflow_id", "run_number", "run_attempt", "author_id"):
        preflight._num(intent[k], 1, preflight.MAX_ID)
    for k, other in (
        ("handoff_sha256", "handoff_sha256"),
        ("query_sha256", "service_query_sha256"),
        ("evidence_sha256", "service_evidence_sha256"),
        ("check_sha256", "check_sha256"),
        ("comment_sha256", "comment_sha256"),
    ):
        need(intent[k] == g[other])
    need(
        preflight._num(intent["native_exit"], 0, 255)
        == preflight._num(g["native_exit"], 0, 255)
    )
    check = preflight._decode(
        preflight._pinned_file(check_path, g["check_sha256"], preflight.MAX_CHECK),
        preflight.MAX_CHECK,
    )
    status = _request_plan(check, intent["head"])
    need(
        status["native_exit"] == g["native_exit"]
        and status["policy_exit"] == preflight._num(g["policy_exit"], 0, 255)
    )
    need(status["conclusion"] == g["check_conclusion"])
    success = status["conclusion"] == "success"
    need(
        g["eligible_success_intent"] is success
        and g["status"] == ("matched_success" if success else "matched_failure")
    )
    effective = status["native_exit"] or status["policy_exit"] or int(not success)
    need(
        preflight._num(g["exit_code"], 0, 255) == effective
        and ((g["service_gate"] == "passed") is success)
    )
    comment = None
    if g["comment_sha256"] is not None:
        need(comment_path is not None)
        comment = preflight._decode(
            preflight._pinned_file(
                comment_path, g["comment_sha256"], preflight.MAX_COMMENT
            ),
            preflight.MAX_COMMENT,
        )
        preflight._verify_comment(comment, intent, status, g["check_sha256"])
    else:
        need(comment_path is None)
    identity = {
        k: intent[k]
        for k in (
            "repository",
            "pull_request",
            "workflow_id",
            "run_number",
            "run_attempt",
            "head",
            "base",
            "author_id",
        )
    }
    # Head is deliberately NOT part of attempt key: a changed head for one
    # run/attempt is a conflicting plan, not a new creation.
    key = digest(
        {
            k: identity[k]
            for k in (
                "repository",
                "pull_request",
                "workflow_id",
                "run_number",
                "run_attempt",
            )
        }
    )
    stream = digest(
        {k: identity[k] for k in ("repository", "pull_request", "workflow_id")}
    )
    return {
        "key": key,
        "stream": stream,
        "identity": identity,
        "guard_sha256": guard_sha,
        **({native_field: g[native_field]} if native_field in g else {}),
        "check_sha256": g["check_sha256"],
        "comment_sha256": g["comment_sha256"],
        "check": check,
        "comment": comment,
        "native_exit": g["native_exit"],
        "exit_code": effective,
    }


@contextmanager
def locked(root: Path):
    need(os.name == "posix")
    import fcntl

    with safeio.directory(root) as folder:
        info = os.fstat(folder.fd)
        # Owner-only workspace; no claim to detect adversarial same-UID writers.
        need(info.st_uid == os.getuid() and not (info.st_mode & 0o022))
        fd = os.open(
            LOCK,
            os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
            0o600,
            dir_fd=folder.fd,
        )
        try:
            safeio.check_regular(os.fstat(fd), 0)
            need(os.path.samestat(os.fstat(fd), folder.stat(LOCK)))
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            need(os.path.samestat(os.fstat(fd), folder.stat(LOCK)))
            os.fsync(fd)
            os.fsync(folder.fd)
            yield folder
        finally:
            os.close(fd)


def load(folder, name):
    return preflight._decode(folder.read(name, folder.stat(name), LIMIT), LIMIT)


def write(folder, name, data):
    """Atomic replace + file and directory fsync; permanent lock inode is retained."""
    raw = canonical(data)
    need(len(raw) <= LIMIT)
    temp = "publisher-" + uuid.uuid4().hex + ".tmp"
    fd = os.open(
        temp,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
        0o600,
        dir_fd=folder.fd,
    )
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(raw)
            file.flush()
            os.fsync(file.fileno())
        # Reject existing unsafe outputs, never follow aliases.
        try:
            safeio.check_regular(folder.stat(name), LIMIT)
        except FileNotFoundError:
            pass
        os.replace(temp, name, src_dir_fd=folder.fd, dst_dir_fd=folder.fd)
        os.fsync(folder.fd)
    finally:
        try:
            os.unlink(temp, dir_fd=folder.fd)
        except FileNotFoundError:
            pass


def init(root):
    with locked(root) as folder:
        need(set(os.listdir(folder.fd)) == {LOCK})
        write(folder, JOURNAL, {"schema": 1, "attempts": {}})
        write(folder, MOCK, {"schema": 1, "next_id": 1, "effects": {}, "comments": {}})


def sequence(plan):
    i = plan["identity"]
    return i["run_number"], i["run_attempt"]


def effect_key(plan, kind):
    return plan["key"] + ":" + kind


def expected_comment(plan):
    return plan["comment"]["request_body"]["body"]


def validate_effect(plan, kind, receipt, expected_id=None):
    """Independently compare exact operation identity and simulated response."""
    need(
        type(receipt) is dict
        and set(receipt)
        == {
            "kind",
            "attempt",
            "plan_sha256",
            "request_sha256",
            "request_body_sha256",
            "action",
            "response",
        }
    )
    need(
        receipt["kind"] == kind
        and receipt["attempt"] == plan["key"]
        and receipt["plan_sha256"] == digest(plan)
    )
    if kind == "check":
        need(
            receipt["request_sha256"] == plan["check_sha256"]
            and receipt["request_body_sha256"] == digest(plan["check"])
            and receipt["action"] == "create"
        )
        identifier = _response_id(receipt["response"], plan["check"], expected_id)
    else:
        need(
            receipt["request_sha256"] == plan["comment_sha256"]
            and receipt["request_body_sha256"]
            == digest(plan["comment"]["request_body"])
            and receipt["action"] == plan["comment"]["action"]
        )
        response = receipt["response"]
        need(
            type(response) is dict
            and set(response) == {"id", "body", "author_id", "managed_key", "sequence"}
        )
        identifier = preflight._num(response["id"], 1, preflight.MAX_ID)
        need(
            response["body"] == expected_comment(plan)
            and response["author_id"] == plan["identity"]["author_id"]
            and response["managed_key"] == plan["comment"]["managed_key"]
            and response["sequence"] == list(sequence(plan))
        )
        if plan["comment"]["action"] == "update":
            need(identifier == plan["comment"]["comment_id"])
    need(expected_id is None or identifier == expected_id)
    return identifier


def _comment_precondition(plan, mock):
    comment = plan["comment"]
    if comment is None:
        return
    current = mock["comments"].get(comment["managed_key"])
    if comment["action"] == "create":
        need(current is None)
    else:
        need(
            current is not None
            and current["id"] == comment["comment_id"]
            and current["author_id"] == plan["identity"]["author_id"]
            and tuple(current["sequence"]) < sequence(plan)
            and sha(current["body"].encode("utf-8"))
            == comment["expected_previous_body_sha256"]
        )


def _effect(plan, kind, mock):
    key = effect_key(plan, kind)
    need(key not in mock["effects"])
    if kind == "check":
        need(mock["next_id"] < preflight.MAX_ID)
        response = {
            **plan["check"],
            "id": mock["next_id"],
            "started_at": "2026-01-01T00:00:00Z",
            "completed_at": "2026-01-01T00:00:00Z",
        }
        mock["next_id"] += 1
    else:
        _comment_precondition(plan, mock)
        comment = plan["comment"]
        identifier = (
            mock["next_id"] if comment["action"] == "create" else comment["comment_id"]
        )
        if comment["action"] == "create":
            need(mock["next_id"] < preflight.MAX_ID)
            mock["next_id"] += 1
        response = {
            "id": identifier,
            "body": expected_comment(plan),
            "author_id": plan["identity"]["author_id"],
            "managed_key": comment["managed_key"],
            "sequence": list(sequence(plan)),
        }
        mock["comments"][comment["managed_key"]] = response
    receipt = {
        "kind": kind,
        "attempt": plan["key"],
        "plan_sha256": digest(plan),
        "request_sha256": plan[kind + "_sha256"],
        "request_body_sha256": digest(
            plan["check"] if kind == "check" else plan["comment"]["request_body"]
        ),
        "action": "create" if kind == "check" else plan["comment"]["action"],
        "response": response,
    }
    validate_effect(plan, kind, receipt)
    mock["effects"][key] = receipt
    return receipt


def execute(
    root, plan, *, reconcile=False, fault: Callable[[str], None] = lambda _: None
):
    """Execute only the simulated local mock. Unknown pending absence stays blocked.

    Explicit reconciliation adopts an exact independently retained mock receipt;
    never assumes absence means no external effect. Completed replay is a noop.
    """
    with locked(root) as folder:
        journal, mock = load(folder, JOURNAL), load(folder, MOCK)
        need(
            set(journal) == {"schema", "attempts"}
            and type(journal["schema"]) is int
            and journal["schema"] == 1
            and type(journal["attempts"]) is dict
        )
        need(
            set(mock) == {"schema", "next_id", "effects", "comments"}
            and type(mock["schema"]) is int
            and mock["schema"] == 1
            and type(mock["effects"]) is dict
            and type(mock["comments"]) is dict
        )
        preflight._num(mock["next_id"], 1, preflight.MAX_ID)
        attempts = journal["attempts"]
        need(len(attempts) <= MAX_ATTEMPTS and len(mock["effects"]) <= 2 * MAX_ATTEMPTS)
        # Validate cross-file ledger coherence before considering another
        # effect. This is consistency inside a trusted local workspace, not
        # tamper-proof storage or authorization.
        latest_comments = {}
        created_ids = set()
        for k, a in attempts.items():
            preflight._hex(k, preflight._DIGEST)
            need(
                type(a) is dict
                and set(a)
                == {
                    "plan_sha256",
                    "stream",
                    "sequence",
                    "states",
                    "receipts",
                    "expected_ids",
                }
            )
            preflight._hex(a["plan_sha256"], preflight._DIGEST)
            preflight._hex(a["stream"], preflight._DIGEST)
            need(type(a["sequence"]) is list and len(a["sequence"]) == 2)
            for n in a["sequence"]:
                preflight._num(n, 1, preflight.MAX_ID)
            states, receipts = a["states"], a["receipts"]
            ids = a["expected_ids"]
            need(
                type(states) is dict
                and set(states) in ({"check"}, {"check", "comment"})
                and all(v in ("ready", "pending", "done") for v in states.values())
                and type(receipts) is dict
                and set(receipts) == {n for n, v in states.items() if v == "done"}
                and type(ids) is dict
                and set(ids) == {n for n, v in states.items() if v != "ready"}
            )
            need(states.get("comment", "ready") == "ready" or states["check"] == "done")
            for n, v in states.items():
                if n in ids:
                    preflight._num(ids[n], 1, preflight.MAX_ID)
                effect = mock["effects"].get(k + ":" + n)
                if v == "ready":
                    need(effect is None)
                elif v == "done":
                    need(effect is not None and effect == receipts[n])
        # Missing journal marker for any mock effect is uncertain, never create again.
        for raw_key, effect in mock["effects"].items():
            k, sep, kind = raw_key.partition(":")
            need(sep == ":" and kind in ("check", "comment") and k in attempts)
            a = attempts[k]
            need(
                a["states"].get(kind) in ("pending", "done")
                and effect["plan_sha256"] == a["plan_sha256"]
                and effect["attempt"] == k
                and effect["kind"] == kind
            )
            response = effect["response"]
            identifier = preflight._num(response["id"], 1, preflight.MAX_ID)
            need(identifier < mock["next_id"] and identifier == a["expected_ids"][kind])
            if effect["action"] == "create":
                need(identifier not in created_ids)
                created_ids.add(identifier)
            else:
                need(kind == "comment" and effect["action"] == "update")
            if kind == "comment":
                slot = response["managed_key"]
                need(response["sequence"] == a["sequence"])
                prior = latest_comments.get(slot)
                if prior is not None:
                    need(
                        prior["id"] == identifier
                        and prior["author_id"] == response["author_id"]
                        and prior["sequence"] != response["sequence"]
                    )
                if prior is None or tuple(prior["sequence"]) < tuple(
                    response["sequence"]
                ):
                    latest_comments[slot] = response
        need(latest_comments == mock["comments"])
        attempt = attempts.get(plan["key"])
        psha = digest(plan)
        if attempt is None:
            need(not reconcile and len(attempts) < MAX_ATTEMPTS)
            # Any unresolved earlier attempt on the stream blocks another
            # run, regardless of sequence. Older unknown effects cannot race.
            for a in attempts.values():
                if a["stream"] == plan["stream"]:
                    need(all(v == "done" for v in a["states"].values()))
                    need(tuple(a["sequence"]) < sequence(plan))
            _comment_precondition(plan, mock)
            attempt = {
                "plan_sha256": psha,
                "stream": plan["stream"],
                "sequence": list(sequence(plan)),
                "states": {
                    "check": "ready",
                    **({"comment": "ready"} if plan["comment"] is not None else {}),
                },
                "receipts": {},
                "expected_ids": {},
            }
            attempts[plan["key"]] = attempt
        else:
            need(
                attempt["plan_sha256"] == psha
                and attempt["stream"] == plan["stream"]
                and attempt["sequence"] == list(sequence(plan))
            )
        kinds = ["check"] + (["comment"] if plan["comment"] is not None else [])
        need(set(attempt["states"]) == set(kinds))
        changed = False
        for kind in kinds:
            state = attempt["states"][kind]
            key = effect_key(plan, kind)
            if state == "done":
                need(
                    key in mock["effects"]
                    and attempt["receipts"][kind] == mock["effects"][key]
                )
                validate_effect(
                    plan, kind, mock["effects"][key], attempt["expected_ids"][kind]
                )
                continue
            if state == "pending":
                need(reconcile and key in mock["effects"])
                receipt = mock["effects"][key]
                validate_effect(plan, kind, receipt, attempt["expected_ids"][kind])
            else:
                need(state == "ready" and key not in mock["effects"])
                if kind == "comment":
                    _comment_precondition(plan, mock)
                fault(kind + ":before-marker")
                attempt["expected_ids"][kind] = (
                    plan["comment"]["comment_id"]
                    if kind == "comment" and plan["comment"]["action"] == "update"
                    else mock["next_id"]
                )
                attempt["states"][kind] = "pending"
                write(folder, JOURNAL, journal)
                fault(kind + ":after-marker")
                receipt = _effect(plan, kind, mock)
                validate_effect(plan, kind, receipt, attempt["expected_ids"][kind])
                write(folder, MOCK, mock)
                fault(kind + ":after-effect")
            attempt["receipts"][kind] = receipt
            attempt["states"][kind] = "done"
            write(folder, JOURNAL, journal)
            fault(kind + ":after-done")
            changed = True
        return {
            "schema": "coverwhy-pr-simulated-publisher-v1",
            "result": "simulated_effects_recorded" if changed else "noop",
            "attempt": plan["key"],
            "plan_sha256": psha,
            "receipts": attempt["receipts"],
            "publisher_authorized": False,
            "network_used": False,
            "exactly_once_proven": False,
            "exit_code": plan["exit_code"],
        }


def main():
    parser = EvidenceArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("init")
    p.add_argument("--journal-dir", required=True, type=Path)
    once = preflight.handoff.inventory._Once
    for command in ("apply", "reconcile"):
        p = sub.add_parser(command)
        for name in ("journal-dir", "guard", "intent", "check"):
            p.add_argument("--" + name, required=True, type=Path, action=once)
        p.add_argument("--expect-guard-sha256", required=True, action=once)
        p.add_argument("--comment", type=Path, action=once)
    args = parser.parse_args()
    plan = None
    try:
        if args.command == "init":
            init(args.journal_dir)
            return 0
        plan = prepare(
            args.guard, args.expect_guard_sha256, args.intent, args.check, args.comment
        )
        result = execute(args.journal_dir, plan, reconcile=args.command == "reconcile")
        return emit_stdout(canonical(result).decode("ascii")) or result["exit_code"]
    except (
        ValueError,
        OSError,
        RuntimeError,
        AttributeError,
        KeyError,
        TypeError,
        RecursionError,
        OverflowError,
    ):
        print(ERROR, file=sys.stderr)
        return (plan["native_exit"] if plan is not None else 0) or 2


if __name__ == "__main__":
    sys.exit(main())
