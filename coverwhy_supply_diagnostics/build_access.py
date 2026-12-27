"""Review explicitly saved ordered build read/write observations and contracts."""

from __future__ import annotations

from typing import Any

from . import common as c


def analyze(data: Any) -> dict[str, Any]:
    d = c.obj(data, {"schema", "complete", "files", "actions", "events"})
    if d["schema"] != "coverwhy-build-access-receipt-v1":
        raise c.EvidenceError("unsupported build access evidence schema")
    report = c.Report("build-access")
    complete = c.boolean(d["complete"])
    if not complete:
        report.add("build_access_trace_scope_partial", unknown=True)
    files = c.index(c.array(d["files"], 2000))
    actions = c.index(c.array(d["actions"], 512))
    for _, r in files.values():
        c.obj(r, {"id", "root", "fresh_generated", "read_only", "exclusive_writer"})
        c.ident(r["root"])
        for key in ("fresh_generated", "read_only", "exclusive_writer"):
            c.boolean(r[key])
    action_contracts = {}
    for identity, (ai, raw) in actions.items():
        r = c.obj(
            raw,
            {
                "id",
                "completed",
                "inputs",
                "outputs",
                "must_read",
                "must_write",
                "allowed_read_roots",
                "allowed_write_roots",
            },
        )
        c.boolean(r["completed"])
        values = {
            key: c.unique(c.array(r[key], 1024))
            for key in (
                "inputs",
                "outputs",
                "must_read",
                "must_write",
                "allowed_read_roots",
                "allowed_write_roots",
            )
        }
        if (
            (values["inputs"] | values["outputs"]) - files.keys()
            or values["must_read"] - values["inputs"]
            or values["must_write"] - values["outputs"]
        ):
            raise c.EvidenceError(
                "action contract references unknown or contradictory file identity"
            )
        action_contracts[identity] = values
        if not r["completed"]:
            report.add("action_execution_not_confirmed_complete", ai, unknown=True)
    preceding = 0
    writers: dict[str, set[str]] = {}
    last_write: dict[str, tuple[int, str | None]] = {}
    read_by: dict[str, set[str]] = {key: set() for key in actions}
    write_by: dict[str, set[str]] = {key: set() for key in actions}
    for ei, raw in enumerate(c.array(d["events"], 20000), 1):
        event = c.obj(raw, {"sequence", "action", "file", "operation", "sha256"})
        order = c.integer(event["sequence"], 1)
        if order <= preceding:
            raise c.EvidenceError("event ordering missing or ambiguous")
        preceding = order
        action, identity = c.ident(event["action"]), c.ident(event["file"])
        if action not in actions or identity not in files:
            raise c.EvidenceError("unmapped access observation")
        op = c.label(event["operation"], ("read", "write"))
        h = None if event["sha256"] is None else c.digest(event["sha256"])
        ai = actions[action][0]
        fi, file = files[identity]
        contract = action_contracts[action]
        if op == "read":
            read_by[action].add(identity)
            if (
                identity not in contract["inputs"]
                and identity not in contract["outputs"]
            ):
                report.add(
                    "observed_read_not_declared_as_input_or_action_output", ai, fi, ei
                )
            if file["root"] not in contract["allowed_read_roots"]:
                report.add(
                    "observed_read_outside_explicit_allowed_root_set", ai, fi, ei
                )
            if file["fresh_generated"] and identity not in last_write:
                report.add(
                    "fresh_generated_file_read_before_recorded_write"
                    if complete
                    else "generated_file_producer_order_unknown",
                    ai,
                    fi,
                    ei,
                    unknown=not complete,
                )
            if identity in last_write:
                wi, previous = last_write[identity]
                if not complete or previous is None or h is None:
                    report.add(
                        "consumer_latest_write_digest_evidence_unknown",
                        ai,
                        fi,
                        ei,
                        unknown=True,
                    )
                elif previous != h:
                    report.add(
                        "recorded_read_digest_differs_from_latest_prior_write",
                        ai,
                        fi,
                        wi,
                        ei,
                    )
        else:
            write_by[action].add(identity)
            if identity not in contract["outputs"]:
                report.add("observed_write_not_declared_as_output", ai, fi, ei)
            if file["root"] not in contract["allowed_write_roots"]:
                report.add(
                    "observed_write_outside_explicit_allowed_root_set", ai, fi, ei
                )
            if file["read_only"]:
                report.add("observed_write_to_explicitly_protected_input", ai, fi, ei)
            group = writers.setdefault(identity, set())
            if group and action not in group and file["exclusive_writer"]:
                report.add("exclusive_output_has_multiple_observed_writers", ai, fi, ei)
            group.add(action)
            last_write[identity] = ei, h
    for identity, (ai, action_record) in actions.items():
        contract = action_contracts[identity]
        for key, actual, code in (
            (
                "must_read",
                read_by[identity],
                "required_read_not_in_complete_action_trace",
            ),
            (
                "must_write",
                write_by[identity],
                "required_write_not_in_complete_action_trace",
            ),
        ):
            for absent in sorted(contract[key] - actual):
                if complete and action_record["completed"]:
                    report.add(code, ai, files[absent][0])
                else:
                    report.add(
                        "required_action_access_observation_unknown",
                        ai,
                        files[absent][0],
                        unknown=True,
                    )
    return report.output()
