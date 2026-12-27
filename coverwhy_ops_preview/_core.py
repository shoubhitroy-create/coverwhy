"""Bounded, private normalized evidence boundary for operations preview."""
from __future__ import annotations

import json
import re

from coverwhy_evidence_io import emit_stdout, read_selected_bytes

BYTE_LIMIT = 512 * 1024
ROWS = 256
MAX_INT = 10**12
MAX_OUTPUT = 4096


class InputError(ValueError):
    """Invalid or incompatible normalized evidence (fixed public messages)."""


def require(ok, message):
    if not ok:
        raise InputError(message)


def shape(value, *keys):
    require(type(value) is dict and set(value) == set(keys), "Unexpected or missing fields for this workflow.")
    return value


def integer(value, low=0, high=MAX_INT):
    require(type(value) is int and low <= value <= high, "Expected a bounded integer.")
    return value


def boolean(value):
    require(type(value) is bool, "Expected a boolean.")
    return value


def choice(value, *options):
    require(type(value) is str and value in options, "Unexpected value for an enumerated field.")
    return value


def token(value):
    require(type(value) is str and 1 <= len(value) <= 128 and re.fullmatch(r"[A-Za-z0-9_.:/@+-]+", value) is not None,
            "Expected a bounded opaque identifier; no values, messages or whitespace.")
    return value


def digest(value):
    require(type(value) is str and re.fullmatch(r"sha256:[0-9a-f]{64}", value) is not None,
            "Expected a lowercase sha256: digest identifier.")
    return value


def nullable(value, check):
    return None if value is None else check(value)


def rows(value, *keys):
    require(type(value) is list and len(value) <= ROWS, "Expected a bounded record list.")
    return [shape(row, *keys) for row in value]


def distinct(value, check=token):
    require(type(value) is list and len(value) <= ROWS, "Expected a bounded identifier list.")
    seen = set()
    for item in value:
        item = check(item)
        require(item not in seen, "Duplicate identity or value in a declared list.")
        seen.add(item)
    return seen


def index(value, identity="id"):
    result = {}
    for pos, row in enumerate(value, 1):
        key = token(row[identity])
        require(key not in result, "Duplicate record identity.")
        result[key] = (pos, row)
    return result


def pair_map(value, key1, key2):
    result = {}
    for pos, row in enumerate(value, 1):
        key = (token(row[key1]), token(row[key2]))
        require(key not in result, "Duplicate paired record identity.")
        result[key] = (pos, row)
    return result


def interval(start, end):
    a, b = integer(start), integer(end)
    require(a < b, "Expected a nonempty half-open interval.")
    return a, b


def overlap(a, b):
    return max(a[0], b[0]) < min(a[1], b[1])


class Report:
    def __init__(self, key, question):
        self.key, self.question = key, question
        self.counts = {"review": 0, "uncertain": 0}
        self.findings = []
        self.metrics = {}

    def add(self, kind, code, row=0, **numbers):
        self.counts[kind] += 1
        if len(self.findings) < MAX_OUTPUT:
            self.findings.append({"kind": kind, "code": code, "row": row, **numbers})

    def review(self, code, row=0, **numbers):
        self.add("review", code, row, **numbers)

    def unknown(self, code, row=0, **numbers):
        self.add("uncertain", code, row, **numbers)

    def finish(self):
        status = "review-needed" if self.counts["review"] else "inconclusive" if self.counts["uncertain"] else "no-recorded-mismatch"
        return {"schema": "coverwhy-ops-observations-v1", "workflow": self.key, "question": self.question,
                "status": status, "advisory_only": True, "counts": self.counts, "metrics": self.metrics,
                "findings": self.findings, "omitted_findings": sum(self.counts.values()) - len(self.findings),
                "limitation": "Only these explicit records and declarations were checked. No live state, causal, deployment or release authorization claim."}


def _pairs(pairs):
    out = {}
    for key, value in pairs:
        require(key not in out, "Duplicate JSON key.")
        out[key] = value
    return out


def _parse_int(text):
    require(len(text) <= 14, "Integer token exceeds the supported bound.")
    value = int(text)
    require(abs(value) <= MAX_INT, "Integer exceeds the supported bound.")
    return value


def _reject_number(_):
    raise InputError("Use bounded exact integers, not floats or non-finite numbers.")


def _depth(text):
    depth, quoted, escape = 0, False, False
    for char in text:
        if quoted:
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in "[{":
            depth += 1
            require(depth <= 32, "JSON nesting exceeds the supported bound.")
        elif char in "]}":
            depth -= 1
            require(depth >= 0, "Invalid JSON nesting.")


def load(path):
    try:
        data = read_selected_bytes(path, BYTE_LIMIT)
        raw = data.decode("utf-8")
        _depth(raw)
        return json.loads(raw, object_pairs_hook=_pairs, parse_int=_parse_int,
                          parse_float=_reject_number, parse_constant=_reject_number)
    except InputError:
        raise
    except (OSError, ValueError, RecursionError, UnicodeError):
        raise InputError("Unable to read a bounded regular UTF-8 JSON receipt.") from None


def safe_print(data):
    return emit_stdout(json.dumps(data, ensure_ascii=True, sort_keys=True))


# These judge facts outside their lists, so an empty list can be a full answer:
# no schema transition is needed, or a zero total has nothing to allocate.
EMPTY_LISTS_ALLOWED = frozenset({"rollback-evidence", "cost-allocation-reconciliation"})


def _lists(value):
    if type(value) is list:
        yield value
    for item in value.values() if type(value) is dict else value if type(value) is list else ():
        yield from _lists(item)


def check_workflow(registry, key, value):
    question, fn = registry[key]
    require(type(value) is dict and value.get("schema") == f"coverwhy-ops-{key}-v1",
            "Receipt schema does not match the selected workflow.")
    fields = dict(value)
    del fields["schema"]
    report = Report(key, question)
    fn(fields, report)
    records = list(_lists(fields))
    if (key not in EMPTY_LISTS_ALLOWED and records and not any(records)
            and not any(report.counts.values())):
        # Nothing was examined, so an empty receipt cannot be a clean result.
        report.unknown("no-records-supplied")
    return report.finish()
