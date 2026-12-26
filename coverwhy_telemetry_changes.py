"""Offline, advisory comparison of two saved telemetry snapshots.

Only the explicitly supported formats are interpreted. Raw identifiers, labels,
attributes, URLs and input paths are never rendered in diagnostic reports.
"""
from __future__ import annotations

import argparse
import contextlib
import errno
import json
import os
import re
import stat
import sys
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction
from typing import Any, NoReturn, Optional

MAX_FILE = 8 * 1024 * 1024
MAX_LINES = 75_000
MAX_LINE = 16_384
MAX_SAMPLES = 50_000
MAX_GROUPS = 20_000
MAX_LABELS = 32
MAX_STR = 2048
MAX_DECIMAL_DIGITS = 50
MAX_DECIMAL_EXP = 100
MAX_JSON_DEPTH = 40
MAX_JSON_NODES = 350_000
# Bound the serialized report independently of the input limits.
MAX_REPORT_ROWS = 250
METRIC_NAME = r"[a-zA-Z_:][a-zA-Z0-9_:]*"
LABEL_NAME = r"[a-zA-Z_][a-zA-Z0-9_]*"
SAMPLE_RE = re.compile(r"^(" + METRIC_NAME + r")")
LABEL_RE = re.compile(LABEL_NAME)
TYPE_RE = re.compile(r"^#\s+TYPE\s+(" + METRIC_NAME + r")\s+([a-z_]+)\s*$")
NUMBER_RE = re.compile(r"^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$")
HEX_RE = re.compile(r"^[0-9a-fA-F]+$")
Labels = tuple[tuple[str, str], ...]
MetricKey = tuple[str, Labels]
TraceKey = tuple[str, str]
OperationKey = tuple[str, str, str, str, str, int]


class TelemetryError(ValueError):
    """A fixed, content-free input diagnostic."""


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.exit(2, "Invalid arguments; use --help for supported options.\n")


def _read(path: str) -> str:
    if "://" in path or (os.name == "nt" and path.replace(chr(92), "/").startswith("//")):
        raise TelemetryError("Only saved local file paths are supported.")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    if not stat.S_ISREG(os.lstat(path).st_mode):
        raise TelemetryError("Input must be a saved regular file, not a link.")
    fd = os.open(path, flags)
    with os.fdopen(fd, "rb") as f:
        metadata = os.fstat(f.fileno())
        if not stat.S_ISREG(metadata.st_mode):
            raise TelemetryError("Input must be a saved regular file.")
        if metadata.st_size > MAX_FILE:
            raise TelemetryError("Input exceeds the file-size limit.")
        content = f.read(MAX_FILE + 1)
    if len(content) > MAX_FILE:
        raise TelemetryError("Input exceeds the file-size limit.")
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise TelemetryError("Input must be valid UTF-8.") from exc


def _number(value: str) -> Decimal:
    if len(value) > 128 or not NUMBER_RE.fullmatch(value):
        raise TelemetryError("Unsupported or non-finite numeric sample.")
    try:
        n = Decimal(value)
    except InvalidOperation as exc:
        raise TelemetryError("Invalid numeric sample.") from exc
    tup = n.as_tuple()
    if (not n.is_finite() or len(tup.digits) > MAX_DECIMAL_DIGITS
            or not isinstance(tup.exponent, int) or abs(tup.exponent) > MAX_DECIMAL_EXP):
        raise TelemetryError("Numeric sample exceeds supported precision.")
    return n


def _delta(a: Decimal, b: Decimal) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = 2 * MAX_DECIMAL_EXP + MAX_DECIMAL_DIGITS + 4
        return b - a


def _decimal(n: Decimal) -> str:
    return format(n, "f") if n else "0"


def _counter(n: Decimal) -> int:
    if n < 0 or n != n.to_integral_value():
        raise TelemetryError("Histogram counts must be nonnegative integers.")
    return int(n)


def _labels(line: str, start: int) -> tuple[Labels, int]:
    i = start + 1
    labels: dict[str, str] = {}
    while True:
        while i < len(line) and line[i] in " \t":
            i += 1
        if i < len(line) and line[i] == "}":
            return tuple(sorted(labels.items())), i + 1
        match = LABEL_RE.match(line, i)
        if not match:
            raise TelemetryError("Invalid label syntax.")
        name = match.group()
        i = match.end()
        while i < len(line) and line[i] in " \t":
            i += 1
        if i == len(line) or line[i] != "=":
            raise TelemetryError("Invalid label syntax.")
        i += 1
        while i < len(line) and line[i] in " \t":
            i += 1
        if i == len(line) or line[i] != '"':
            raise TelemetryError("Expected quoted label.")
        i += 1
        value = []
        while i < len(line) and line[i] != '"':
            c = line[i]
            i += 1
            if c == "\\":
                if i == len(line) or line[i] not in '\\"n':
                    raise TelemetryError("Unsupported label escape.")
                c = "\n" if line[i] == "n" else line[i]
                i += 1
            elif ord(c) < 32 or ord(c) == 127:
                raise TelemetryError("Invalid control character in label.")
            value.append(c)
            if len(value) > MAX_STR:
                raise TelemetryError("Label value exceeds the supported length.")
        if i == len(line):
            raise TelemetryError("Unclosed label value.")
        i += 1
        if name in labels or len(labels) >= MAX_LABELS or len(name) > MAX_STR:
            raise TelemetryError("Duplicate or excessive label.")
        labels[name] = "".join(value)
        while i < len(line) and line[i] in " \t":
            i += 1
        if i < len(line) and line[i] == ",":
            i += 1
            continue
        if i < len(line) and line[i] == "}":
            return tuple(sorted(labels.items())), i + 1
        raise TelemetryError("Invalid label delimiter.")


def _sample(line: str) -> tuple[str, Labels, str]:
    match = SAMPLE_RE.match(line)
    if not match or len(match.group()) > MAX_STR:
        raise TelemetryError("Unsupported sample name or syntax.")
    i = match.end()
    labels: Labels = ()
    if i < len(line) and line[i] == "{":
        labels, i = _labels(line, i)
    if i == len(line) or line[i] not in " \t":
        raise TelemetryError("Missing sample value.")
    tokens = line[i:].split()
    if len(tokens) != 1:
        raise TelemetryError("Timestamped samples and exemplars are not supported.")
    return match.group(), labels, tokens[0]


@dataclass(frozen=True)
class Series:
    kind: str
    value: Optional[Decimal] = None
    created: Optional[Decimal] = None
    boundaries: tuple[Optional[Decimal], ...] = ()
    counts: tuple[int, ...] = ()
    total_sum: Optional[Decimal] = None


@dataclass(frozen=True)
class MetricSnapshot:
    series: dict[MetricKey, Series]
    unsupported_samples: int
    declared_families: int
    format: str


def parse_metrics(text: str) -> MetricSnapshot:
    """Parse one strict, classic typed snapshot; no live scrape."""
    if len(text) > MAX_FILE:
        raise TelemetryError("Input exceeds the file-size limit.")
    if text.count("\n") >= MAX_LINES:
        raise TelemetryError("Input exceeds the line limit.")
    types: dict[str, tuple[str, int]] = {}
    samples: dict[tuple[str, Labels], tuple[str, int]] = {}
    eof = False
    for index, raw in enumerate(text.split("\n"), 1):
        if index > MAX_LINES or len(raw) > MAX_LINE:
            raise TelemetryError("Input exceeds the line limit.")
        line = raw.removesuffix("\r").strip(" \t")
        if not line:
            continue
        if eof:
            raise TelemetryError("Unexpected content after OpenMetrics EOF.")
        if line == "# EOF":
            eof = True
            continue
        if line.startswith("#"):
            if re.match(r"^#\s+EOF(?:\s|$)", line):
                raise TelemetryError("Invalid OpenMetrics EOF declaration.")
            if re.match(r"^#\s+TYPE(?:\s|$)", line):
                decl = TYPE_RE.fullmatch(line)
                if not decl:
                    raise TelemetryError("Invalid TYPE declaration.")
                name, kind = decl.groups()
                if name in types or len(types) >= MAX_GROUPS or len(name) > MAX_STR:
                    raise TelemetryError("Duplicate or excessive TYPE declaration.")
                types[name] = (kind, index)
            continue
        name, labels, token = _sample(line)
        key = (name, labels)
        if key in samples or len(samples) >= MAX_SAMPLES:
            raise TelemetryError("Duplicate or excessive metric sample.")
        samples[key] = (token, index)

    # Resolve suffixes against the TYPE declarations first, avoiding inference
    # from names alone and refusing ambiguous declarations.
    routes: dict[str, tuple[str, str]] = {}
    for name, (kind, _) in types.items():
        candidates = [(name, "value")]
        if kind == "counter" and eof:
            candidates = [(name + "_total", "value"), (name + "_created", "created"),
                          (name, "unsupported")]
        elif kind == "histogram":
            candidates = [(name + "_bucket", "bucket"), (name + "_count", "count"),
                          (name + "_sum", "sum"), (name, "unsupported")]
            if eof:
                candidates.append((name + "_created", "created"))
        for sample, field in candidates:
            if sample in routes:
                raise TelemetryError("Ambiguous metric TYPE and suffix declarations.")
            routes[sample] = (name, field)

    # Untyped/unsupported samples are counted explicitly, not silently used.
    unsupported = 0
    groups: dict[MetricKey, dict[str, Any]] = {}
    for (name, labels), (token, line_number) in samples.items():
        route = routes.get(name)
        if route is None:
            unsupported += 1
            continue
        family, field = route
        kind, decl_line = types[family]
        if decl_line > line_number:
            raise TelemetryError("TYPE must precede its samples.")
        if kind not in {"counter", "gauge", "histogram"}:
            unsupported += 1
            continue
        if field == "unsupported":
            raise TelemetryError("Unsupported sample name for its declared metric type.")
        boundary: Optional[Decimal] = None
        if field == "bucket":
            label_map = dict(labels)
            if "le" not in label_map:
                raise TelemetryError("Histogram bucket lacks an explicit bound.")
            bound = label_map.pop("le")
            boundary = None if bound == "+Inf" else _number(bound)
            labels = tuple(sorted(label_map.items()))
        elif kind == "histogram" and any(k == "le" for k, _ in labels):
            raise TelemetryError("Unexpected histogram bound label.")
        key = (family, labels)
        entry = groups.setdefault(key, {})
        if len(groups) > MAX_GROUPS:
            raise TelemetryError("Excessive number of metric series.")
        number = _number(token)
        if field == "bucket":
            bucket_list = entry.setdefault("buckets", [])
            if bucket_list and (bucket_list[-1][0] is None or
                                (boundary is not None and boundary <= bucket_list[-1][0])):
                raise TelemetryError("Histogram boundaries must be unique and increasing.")
            bucket_list.append((boundary, _counter(number)))
        else:
            if field in entry:
                raise TelemetryError("Ambiguous duplicate metric series.")
            entry[field] = number

    result: dict[MetricKey, Series] = {}
    for key, entry in groups.items():
        kind = types[key[0]][0]
        created = entry.get("created")
        if created is not None and created < 0:
            raise TelemetryError("Invalid creation timestamp.")
        if kind in {"counter", "gauge"}:
            value = entry.get("value")
            if value is None or (kind == "counter" and value < 0):
                raise TelemetryError("Counter or gauge lacks a valid sample.")
            result[key] = Series(kind, value=value, created=created)
        else:
            buckets = entry.get("buckets")
            if not buckets or buckets[-1][0] is not None or "count" not in entry:
                raise TelemetryError("Histogram lacks buckets, infinity, or count.")
            boundaries = tuple(bound for bound, _ in buckets)
            counts = tuple(count for _, count in buckets)
            if any(a > b for a, b in zip(counts, counts[1:])) or counts[-1] != _counter(entry["count"]):
                raise TelemetryError("Invalid cumulative histogram counts.")
            result[key] = Series(kind, created=created, boundaries=boundaries,
                                 counts=counts, total_sum=entry.get("sum"))
    return MetricSnapshot(result, unsupported, len(types), "openmetrics" if eof else "prometheus")


def _bounds(series: Series) -> list[str]:
    return ["+Inf" if b is None else _decimal(b) for b in series.boundaries]


def _percentile(bounds: list[str], counts: tuple[int, ...], pct: int = 95) -> Optional[dict[str, Any]]:
    if not counts or not counts[-1]:
        return None
    rank = (counts[-1] * pct + 99) // 100
    for i, count in enumerate(counts):
        if count >= rank:
            return {"percentile": pct, "rank": rank,
                    "lower_exclusive": bounds[i - 1] if i else None,
                    "upper_inclusive": None if bounds[i] == "+Inf" else bounds[i],
                    "observation_count": counts[-1]}
    return None  # defensive: validated cumulative counts always reach rank


def _continuity(a: Series, b: Series, attested: bool) -> str:
    if a.created != b.created:
        return "creation_evidence_changed_or_missing"
    if not attested:
        return "counter_epoch_unattested"
    return "caller_attested"


def _metric_row(slot: int, a: Optional[Series], b: Optional[Series], comparable: bool,
                elapsed: Optional[Decimal], same_epoch: bool) -> dict[str, Any]:
    row: dict[str, Any] = {"series": slot}
    if a is None or b is None:
        present = b if a is None else a
        row.update(kind=present.kind if present else "unknown",
                   status="candidate_only" if a is None else "base_only")
        return row
    if a.kind != b.kind:
        row.update(status="type_changed", base_kind=a.kind, candidate_kind=b.kind)
        return row
    row["kind"] = a.kind
    row["status"] = "matched"
    if a.kind != "histogram":
        assert a.value is not None and b.value is not None
        row.update(base_value=_decimal(a.value), candidate_value=_decimal(b.value))
        if not comparable:
            row.update(status="scope_unattested")
            return row
        change = _delta(a.value, b.value)
        if a.kind == "gauge":
            if elapsed is None:
                row["status"] = "elapsed_time_required"
            else:
                row.update(change=_decimal(change), elapsed_seconds=_decimal(elapsed))
            return row
        # Even an apparent increase can conceal a reset between snapshots.
        if change < 0:
            row["status"] = "counter_decreased_unknown"
        elif (reason := _continuity(a, b, same_epoch)) != "caller_attested":
            row["status"] = reason
        elif elapsed is None:
            row["status"] = "elapsed_time_required"
        else:
            rate = Fraction(change) / Fraction(elapsed)
            row.update(observed_increment=_decimal(change),
                       elapsed_seconds=_decimal(elapsed),
                       exact_increment_per_second={"numerator": str(rate.numerator),
                                                   "denominator": str(rate.denominator)})
        return row
    # A quantile is only bracketed by the exact producer buckets, never interpolated.
    bounds_a, bounds_b = _bounds(a), _bounds(b)
    row.update(base_count=a.counts[-1], candidate_count=b.counts[-1],
               base_p95_interval=_percentile(bounds_a, a.counts),
               candidate_p95_interval=_percentile(bounds_b, b.counts))
    if a.boundaries != b.boundaries:
        row["status"] = "histogram_boundaries_changed"
    elif not comparable:
        row["status"] = "scope_unattested"
    elif any(x > y for x, y in zip(a.counts, b.counts)):
        row["status"] = "histogram_count_decreased_unknown"
    elif (reason := _continuity(a, b, same_epoch)) != "caller_attested":
        row["status"] = reason
    elif elapsed is None:
        row["status"] = "elapsed_time_required"
    else:
        counts = tuple(y - x for x, y in zip(a.counts, b.counts))
        if any(x > y for x, y in zip(counts, counts[1:])):
            row["status"] = "histogram_interval_inconsistent"
        else:
            # Keep output bounded even for extremely high cardinality histograms.
            row.update(interval_count=counts[-1], interval_p95=_percentile(bounds_a, counts),
                       elapsed_seconds=_decimal(elapsed))
    return row


def compare_metrics(base: MetricSnapshot, candidate: MetricSnapshot, *,
                    same_scope: bool = False, elapsed_seconds: Optional[Decimal] = None,
                    same_counter_epoch: bool = False,
                    metrics: Optional[set[str]] = None,
                    labels: Optional[dict[str, str]] = None) -> dict[str, Any]:
    """Compare exact typed metric identities, with caller-asserted scope."""
    if elapsed_seconds is not None:
        elapsed_seconds = _number(str(elapsed_seconds))
        if elapsed_seconds <= 0:
            raise TelemetryError("Elapsed seconds must be positive.")
    if same_counter_epoch and not same_scope:
        raise TelemetryError("Counter continuity requires scope attestation.")
    if base.format != candidate.format:
        same_scope = False
    keys = sorted(set(base.series) | set(candidate.series))
    if metrics is not None:
        keys = [k for k in keys if k[0] in metrics]
    if labels is not None:
        keys = [k for k in keys if labels.items() <= dict(k[1]).items()]
    missing_selection = len(metrics - {k[0] for k in keys}) if metrics is not None else 0
    counts: dict[str, int] = defaultdict(int)
    rows: list[dict[str, Any]] = []
    for slot, key in enumerate(keys, 1):
        a, b = base.series.get(key), candidate.series.get(key)
        continuity = same_counter_epoch
        possible_creation_change = False
        if base.format == candidate.format == "prometheus" and a and b and a.kind == b.kind:
            if a.kind in {"counter", "histogram"}:
                # Some Prometheus exporters emit a separately typed _created
                # gauge. Treat a changed observation as a reason to abstain,
                # not proof of a restart, and do not match unrelated labels.
                family = key[0].removesuffix("_total") if a.kind == "counter" else key[0]
                creation_key = (family + "_created", key[1])
                old, new = base.series.get(creation_key), candidate.series.get(creation_key)
                old_value = old.value if old and old.kind == "gauge" else None
                new_value = new.value if new and new.kind == "gauge" else None
                if old_value != new_value:
                    possible_creation_change = True
                    continuity = False
        row = _metric_row(slot, a, b, same_scope, elapsed_seconds, continuity)
        if possible_creation_change and row["status"] == "counter_epoch_unattested":
            row["status"] = "possible_creation_gauge_changed"
        counts[row["status"]] += 1
        if len(rows) < MAX_REPORT_ROWS:
            rows.append(row)
    return {"schema": "coverwhy-telemetry-v1", "kind": "metrics",
            "comparison_status": ("observations_only" if not same_scope or not keys
                                  else "partial" if base.unsupported_samples or candidate.unsupported_samples
                                  or missing_selection or any(status != "matched" for status in counts) else "matched_observations"),
            "scope_attested": same_scope, "counter_epoch_attested": same_counter_epoch and same_scope,
            "base_format": base.format, "candidate_format": candidate.format,
            "base_unsupported_samples": base.unsupported_samples,
            "candidate_unsupported_samples": candidate.unsupported_samples,
            "selected_families_not_observed": missing_selection,
            "status_counts": dict(sorted(counts.items())),
            "observed_series": len(keys), "omitted_series": max(0, len(keys) - len(rows)),
            "series": rows, "advisory_only": True,
            "limitations": [
                "Exact family and label identity only; slot numbers do not persist between reports.",
                "Caller attestation does not verify target, measurement scope, or hidden resets.",
                "Missing series are not proof of improvement; unsupported samples are not analyzed.",
                "Histogram percentile intervals are historical producer observations, not interpolated values.",
                "Numeric telemetry may itself be sensitive; review before sharing.",
            ]}


def _unique_json(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise TelemetryError("Duplicate JSON key.")
        result[key] = value
    return result


def _int_token(token: str) -> int:
    if len(token.lstrip("-")) > 20:
        raise TelemetryError("JSON integer exceeds the supported size.")
    return int(token)


def _bad_constant(token: str) -> NoReturn:
    raise TelemetryError("Invalid JSON constant.")


def _json(text: str) -> Any:
    if len(text) > MAX_FILE:
        raise TelemetryError("Input exceeds the file-size limit.")
    # Reject pathological nesting and excessive aggregate node counts before
    # allocating the decoded object. Strings are scanned without copying.
    depth = nodes = 0
    quoted = escaped = False
    for c in text:
        if quoted:
            if escaped:
                escaped = False
            elif c == "\\":
                escaped = True
            elif c == '"':
                quoted = False
        elif c == '"':
            quoted = True
        elif c in "[{":
            depth += 1
            nodes += 1
            if depth > MAX_JSON_DEPTH or nodes > MAX_JSON_NODES:
                raise TelemetryError("JSON structure exceeds supported limits.")
        elif c in "]}":
            depth -= 1
        elif c == ",":
            nodes += 1
            if nodes > MAX_JSON_NODES:
                raise TelemetryError("JSON structure exceeds supported limits.")
    try:
        # Float-valued attributes need not be interpreted for this diagnostic;
        # preserve their token as a non-int, non-string type.
        return json.loads(text, object_pairs_hook=_unique_json, parse_int=_int_token,
                          parse_float=_number, parse_constant=_bad_constant)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise TelemetryError("Expected a single supported OTLP JSON envelope.") from exc


def _object(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TelemetryError("Invalid OTLP object.")
    return value


def _array(value: Any) -> list[Any]:
    if not isinstance(value, list):
        raise TelemetryError("Invalid OTLP array.")
    return value


def _string(value: Any, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str) or len(value) > MAX_STR or (not value and not allow_empty):
        raise TelemetryError("Missing or unsupported OTLP identity field.")
    # Unpaired surrogate/control code points cannot be portable identities.
    if any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF or ord(c) == 127 for c in value):
        raise TelemetryError("Unsupported OTLP identity character.")
    return value


def _id(value: Any, digits: int, *, allow_empty: bool = False) -> str:
    if allow_empty and value == "":
        return ""
    if (not isinstance(value, str) or len(value) != digits
            or not HEX_RE.fullmatch(value) or not value.strip("0")):
        raise TelemetryError("Invalid OTLP identifier.")
    return value.lower()


def _uint(value: Any, bits: int = 64) -> int:
    if isinstance(value, str):
        if not value or len(value) > 20 or not value.isascii() or not value.isdigit():
            raise TelemetryError("Invalid OTLP unsigned integer.")
        value = int(value)
    if type(value) is not int or value < 0 or value >= (1 << bits):
        raise TelemetryError("Invalid OTLP unsigned integer.")
    return value


def _enum(value: Any, limit: int) -> int:
    if type(value) is not int or not 0 <= value <= limit:
        raise TelemetryError("Unsupported OTLP enum value.")
    return value


@dataclass(frozen=True)
class Span:
    trace_id: str
    span_id: str
    parent_id: str
    operation: Optional[OperationKey]
    start: int
    end: int
    status: int


@dataclass(frozen=True)
class TraceSnapshot:
    spans: tuple[Span, ...]
    scope_identity_missing: int
    structural_counts: dict[str, int]


def _identity(resource: dict[str, Any]) -> tuple[Optional[str], str]:
    service: Optional[str] = None
    namespace = ""
    namespace_invalid = False
    names = set()
    for item in _array(resource.get("attributes", [])):
        attr = _object(item)
        key = _string(attr.get("key"))
        if key in names:
            raise TelemetryError("Duplicate OTLP resource attribute.")
        names.add(key)
        if key in {"service.name", "service.namespace"}:
            identity_value = _object(attr.get("value"))
            raw = identity_value.get("stringValue") if set(identity_value) == {"stringValue"} else None
            if raw is None:
                # An unsupported service identity cannot safely group spans.
                if key == "service.name":
                    service = None
                else:
                    namespace_invalid = True
            else:
                value = _string(raw, allow_empty=True)
                if key == "service.name":
                    service = value or None
                else:
                    namespace = value
    # A missing resource attribute can obscure the grouping identity.
    if namespace_invalid or _uint(resource.get("droppedAttributesCount", 0), 32):
        service = None
    return service, namespace


def _structure(spans: tuple[Span, ...]) -> dict[str, int]:
    index = {(span.trace_id, span.span_id): span for span in spans}
    roots: dict[str, int] = defaultdict(int)
    trace_ids = {span.trace_id for span in spans}
    siblings: dict[TraceKey, list[Span]] = defaultdict(list)
    missing_parent = outside = cyclic = overlap = 0
    for span in spans:
        if not span.parent_id:
            roots[span.trace_id] += 1
            continue
        key = (span.trace_id, span.parent_id)
        parent = index.get(key)
        if parent is None:
            missing_parent += 1
        else:
            if span.start < parent.start or span.end > parent.end:
                outside += 1
            siblings[key].append(span)
    # Iterative parent walking: linear in the number of spans, even with cycles.
    complete: set[TraceKey] = set()
    for start_key in index:
        active: set[TraceKey] = set()
        cursor = start_key
        while cursor in index and cursor not in complete and cursor not in active:
            active.add(cursor)
            span = index[cursor]
            if not span.parent_id:
                break
            cursor = (span.trace_id, span.parent_id)
        else:
            if cursor in active:
                cyclic += 1
        complete.update(active)
    # Count siblings that overlap at least one previous sibling. Not a critical path.
    for children in siblings.values():
        last_end = 0
        for child in sorted(children, key=lambda item: (item.start, item.end)):
            if child.start < last_end and child.end > child.start:
                overlap += 1
            if child.end > child.start:
                last_end = max(last_end, child.end)
    return {"observed_traces": len(trace_ids), "observed_spans": len(spans),
            "spans_missing_parent": missing_parent,
            "traces_without_observed_root": sum(roots[t] == 0 for t in trace_ids),
            "traces_multiple_observed_roots": sum(roots[t] > 1 for t in trace_ids),
            "parent_cycles_observed": cyclic,
            "spans_outside_parent_timestamp_range": outside,
            "sibling_spans_with_observed_overlap": overlap}


def parse_traces(text: str) -> TraceSnapshot:
    """Read a single OTLP/HTTP ExportTraceServiceRequest JSON envelope."""
    doc = _object(_json(text))
    if "resourceSpans" not in doc or set(doc) != {"resourceSpans"}:
        raise TelemetryError("Expected a supported OTLP JSON resourceSpans envelope.")
    spans = []
    seen: set[TraceKey] = set()
    missing_identity = 0
    for resource_entry in _array(doc["resourceSpans"]):
        resource_group = _object(resource_entry)
        resource = _object(resource_group.get("resource", {}))
        service, namespace = _identity(resource)
        for scope_entry in _array(resource_group.get("scopeSpans")):
            scope_group = _object(scope_entry)
            scope = _object(scope_group.get("scope", {}))
            scope_name = _string(scope.get("name", ""), allow_empty=True)
            scope_version = _string(scope.get("version", ""), allow_empty=True)
            # Schema URL/other attributes can be sensitive; never render them.
            for entry in _array(scope_group.get("spans")):
                item = _object(entry)
                trace_id = _id(item.get("traceId"), 32)
                span_id = _id(item.get("spanId"), 16)
                parent_id = _id(item.get("parentSpanId", ""), 16, allow_empty=True)
                name = _string(item.get("name"))
                kind = _enum(item.get("kind", 0), 5)
                status = _enum(_object(item.get("status", {})).get("code", 0), 2)
                start = _uint(item.get("startTimeUnixNano"))
                end = _uint(item.get("endTimeUnixNano"))
                if start == 0 or end < start:
                    raise TelemetryError("Invalid OTLP span timestamp range.")
                key = (trace_id, span_id)
                if key in seen or len(seen) >= MAX_SAMPLES:
                    raise TelemetryError("Duplicate or excessive OTLP span.")
                seen.add(key)
                if service is None:
                    operation = None
                    missing_identity += 1
                else:
                    operation = (namespace, service, scope_name, scope_version, name, kind)
                spans.append(Span(trace_id, span_id, parent_id, operation, start, end, status))
    immutable = tuple(spans)
    return TraceSnapshot(immutable, missing_identity, _structure(immutable))


def _span_groups(snapshot: TraceSnapshot,
                 operations: Optional[set[tuple[str, str]]]) -> dict[OperationKey, list[Span]]:
    groups: dict[OperationKey, list[Span]] = defaultdict(list)
    for span in snapshot.spans:
        if span.operation is not None and (operations is None
                or (span.operation[1], span.operation[4]) in operations):
            groups[span.operation].append(span)
    if len(groups) > MAX_GROUPS:
        raise TelemetryError("Excessive number of OTLP operation identities.")
    return groups


def _span_summary(spans: list[Span]) -> dict[str, int]:
    durations = sorted(span.end - span.start for span in spans)
    count = len(durations)
    return {"observed_spans": count,
            "explicit_error_spans": sum(span.status == 2 for span in spans),
            "explicit_ok_spans": sum(span.status == 1 for span in spans),
            "unset_status_spans": sum(span.status == 0 for span in spans),
            # Exact observed nearest-rank quantiles, not population estimates.
            "duration_p50_ns": durations[(count * 50 + 99) // 100 - 1],
            "duration_p95_ns": durations[(count * 95 + 99) // 100 - 1]}


def compare_traces(base: TraceSnapshot, candidate: TraceSnapshot, *, same_scope: bool = False,
                   operations: Optional[set[tuple[str, str]]] = None) -> dict[str, Any]:
    """Compare observed operation cohorts; do not equate traces across runs."""
    before, after = _span_groups(base, operations), _span_groups(candidate, operations)
    keys = sorted(set(before) | set(after))
    rows: list[dict[str, Any]] = []
    counts: dict[str, int] = defaultdict(int)
    for slot, key in enumerate(keys, 1):
        row: dict[str, Any] = {"operation": slot}
        a, b = before.get(key), after.get(key)
        if a:
            row["base"] = _span_summary(a)
        if b:
            row["candidate"] = _span_summary(b)
        if not a or not b:
            row["status"] = "candidate_only" if not a else "base_only"
        elif not same_scope:
            row["status"] = "scope_unattested"
        else:
            row["status"] = "matched_observations"
            old, new = row["base"], row["candidate"]
            row["observed_change"] = {k: new[k] - old[k] for k in old}
        counts[row["status"]] += 1
        if len(rows) < MAX_REPORT_ROWS:
            rows.append(row)
    anomaly_fields = ("spans_missing_parent", "traces_without_observed_root",
                      "traces_multiple_observed_roots", "parent_cycles_observed",
                      "spans_outside_parent_timestamp_range")
    anomalies = any(s.structural_counts[k] for s in (base, candidate) for k in anomaly_fields)
    missing_selection = (len(operations - {(k[1], k[4]) for k in keys})
                         if operations is not None else 0)
    return {"schema": "coverwhy-telemetry-v1", "kind": "traces",
            "comparison_status": ("observations_only" if not same_scope or not keys else
                                  "partial" if anomalies or base.scope_identity_missing
                                  or candidate.scope_identity_missing or missing_selection
                                  or any(status != "matched_observations" for status in counts)
                                  else "matched_observations"),
            "scope_attested": same_scope, "base_structure": base.structural_counts,
            "candidate_structure": candidate.structural_counts,
            "base_spans_missing_service_identity": base.scope_identity_missing,
            "candidate_spans_missing_service_identity": candidate.scope_identity_missing,
            "selected_operations_not_observed": missing_selection,
            "status_counts": dict(sorted(counts.items())),
            "observed_operations": len(keys),
            "omitted_operations": max(0, len(keys) - len(rows)), "operations": rows,
            "advisory_only": True, "limitations": [
                "Exact service namespace/name, instrumentation scope name/version, operation and kind only.",
                "The caller, not CoverWhy, attests comparable workloads, instrumentation and sampling.",
                "Unobserved parents/roots, cycles and timestamp containment anomalies limit graph evidence.",
                "Sibling overlap can reflect concurrency or clock skew; no critical path is inferred.",
                "UNSET is not an explicit successful status. Missing operations are not proof of a fix.",
                "Nearest-rank durations describe observed spans only; no population or causal inference.",
                "Numeric telemetry may itself be sensitive; review before sharing.",
            ]}


def render_text(report: dict[str, Any]) -> str:
    """Present fixed-vocabulary status and numeric evidence; never input names."""
    lines = ["CoverWhy telemetry comparison (advisory only)",
             "Scope: " + ("caller-attested" if report["scope_attested"] else "not attested"),
             "Comparison: " + report["comparison_status"].replace("_", " ")]
    metric = report["kind"] == "metrics"
    if metric:
        lines.append(f"Observed series: {report['observed_series']}; "
                     f"formats: {report['base_format']} -> {report['candidate_format']}; "
                     f"unsupported samples: {report['base_unsupported_samples']} -> "
                     f"{report['candidate_unsupported_samples']}; selected families absent: "
                     f"{report['selected_families_not_observed']}")
    else:
        for name in ("base", "candidate"):
            structure = report[name + "_structure"]
            lines.append(f"{name}: {structure['observed_spans']} observed spans, "
                         f"{structure['observed_traces']} observed traces, "
                         f"{structure['spans_missing_parent']} missing-parent spans, "
                         f"{structure['parent_cycles_observed']} parent cycles, "
                         f"{structure['spans_outside_parent_timestamp_range']} outside parent timestamp range, "
                         f"{structure['sibling_spans_with_observed_overlap']} observed sibling overlaps")
        lines.append(f"Spans lacking service identity: {report['base_spans_missing_service_identity']} -> "
                     f"{report['candidate_spans_missing_service_identity']}; selected operations absent: "
                     f"{report['selected_operations_not_observed']}")
    lines.extend(f"{name.replace('_', ' ')}: {count}" for name, count in report["status_counts"].items())
    rows = report["series"] if metric else report["operations"]
    # JSON is the full structured report (still bounded); keep text concise.
    for row in rows[:20]:
        if metric:
            label = f"Series {row['series']} ({row.get('kind', 'type change')})"
            detail = []
            if "base_value" in row:
                detail.append(f"observed value {row['base_value']} -> {row['candidate_value']}")
            if "change" in row:
                detail.append(f"change {row['change']}")
            if "observed_increment" in row:
                rate = row["exact_increment_per_second"]
                detail.append(f"increment {row['observed_increment']}, "
                              f"exact average per second {rate['numerator']}/{rate['denominator']}")
            if "base_count" in row:
                detail.append(f"cumulative count {row['base_count']} -> {row['candidate_count']}")
                for key, caption in (("base_p95_interval", "base p95"), ("candidate_p95_interval", "candidate p95"),
                                     ("interval_p95", "interval p95")):
                    if row.get(key) is not None:
                        interval = row[key]
                        low = interval["lower_exclusive"] or "-unbounded"
                        high = interval["upper_inclusive"] or "+unbounded"
                        closing = ")" if interval["upper_inclusive"] is None else "]"
                        detail.append(f"{caption} in ({low}, {high}{closing} (bucket evidence)")
        else:
            label = f"Operation {row['operation']}"
            detail = []
            for key in ("base", "candidate"):
                if key in row:
                    s = row[key]
                    detail.append(f"{key} {s['observed_spans']} spans, {s['explicit_error_spans']} ERROR, "
                                  f"{s['unset_status_spans']} UNSET, observed p95 {s['duration_p95_ns']} ns")
            if "observed_change" in row:
                delta = row["observed_change"]
                detail.append(f"observed ERROR-count change {delta['explicit_error_spans']:+d}, "
                              f"p95 change {delta['duration_p95_ns']:+d} ns")
        lines.append(f"{label}: {row['status'].replace('_', ' ')}" + ("; " + "; ".join(detail) if detail else ""))
    omitted = report["omitted_series"] if metric else report["omitted_operations"]
    omitted += max(0, len(rows) - 20)
    if omitted:
        lines.append(f"{omitted} additional rows omitted from text.")
    lines.extend("Limit: " + limit for limit in report["limitations"])
    return "\n".join(lines)


def _stdout_is_pipe() -> bool:
    try:
        return stat.S_ISFIFO(os.fstat(sys.stdout.fileno()).st_mode)
    except (AttributeError, OSError, ValueError):
        return False


def _broken_stdout_error(error: OSError, pipe: bool) -> bool:
    # Windows CRT writes to an anonymous pipe whose reader closed can raise
    # EINVAL rather than BrokenPipeError. Restrict that mapping to pipe
    # handles so real file/device output errors are not reported as success.
    return (isinstance(error, BrokenPipeError) or error.errno == errno.EPIPE
            or os.name == "nt" and pipe and (
                error.errno == errno.EINVAL or getattr(error, "winerror", None) in (109, 232, 233)))


def _discard_failed_stdout() -> None:
    """Quarantine a failed buffered stream before interpreter shutdown.

    Merely dup2'ing fd 1 may leave a Windows TextIOWrapper/BufferedWriter
    with an unwritten buffer or an unusable handle. Drain/close the original
    if possible, and replace the interpreter's stdout reference with a live
    null stream so the shutdown flush cannot turn the intended exit into 120.
    """
    old = sys.stdout
    sink = open(os.devnull, "w", encoding="utf-8")
    with contextlib.suppress(AttributeError, OSError, ValueError):
        os.dup2(sink.fileno(), old.fileno())
    with contextlib.suppress(OSError, ValueError):
        old.flush()
    # Keep sink alive through interpreter finalization, even when close or
    # flush of the old wrapper fails. Do not let its destructor retry via
    # sys.stdout/sys.__stdout__.
    sys.stdout = sink
    if sys.__stdout__ is old:
        sys.__stdout__ = sink  # type: ignore[misc]  # intentionally replace broken original stream
    with contextlib.suppress(OSError, ValueError):
        old.close()


def main(argv: Optional[list[str]] = None) -> int:
    parser = _Parser(description="Compare saved runtime telemetry locally (advisory only).")
    sub = parser.add_subparsers(dest="command", required=True, parser_class=_Parser)
    p_metrics = sub.add_parser("metrics", help="typed Prometheus/OpenMetrics snapshots")
    p_traces = sub.add_parser("traces", help="saved OTLP JSON trace envelopes")
    for p in (p_metrics, p_traces):
        p.add_argument("base")
        p.add_argument("candidate")
        p.add_argument("--same-scope", action="store_true",
                       help="attest comparable collection and measurement scope")
        p.add_argument("--json", action="store_true", help="bounded private structured report")
    p_metrics.add_argument("--elapsed-seconds", help="explicit elapsed wall-clock time")
    p_metrics.add_argument("--same-counter-epoch", action="store_true",
                           help="attest uninterrupted counter/histogram epochs")
    p_metrics.add_argument("--metric", action="append", help="select exact declared family (repeatable)")
    p_metrics.add_argument("--label", action="append", nargs=2, metavar=("NAME", "VALUE"),
                           help="select exact decoded label pair (repeatable; avoid secret arguments)")
    p_traces.add_argument("--operation", action="append", nargs=2, metavar=("SERVICE", "OPERATION"),
                          help="select exact service and operation name (repeatable)")
    args = parser.parse_args(argv)
    try:
        if args.command == "metrics":
            elapsed = _number(args.elapsed_seconds) if args.elapsed_seconds is not None else None
            if args.metric and (len(args.metric) > MAX_LABELS or any(not re.fullmatch(METRIC_NAME, n) for n in args.metric)):
                raise TelemetryError("Invalid metric selection.")
            selected_labels = None
            if args.label:
                if len(args.label) > MAX_LABELS:
                    raise TelemetryError("Excessive label selection.")
                selected_labels = {}
                for name, value in args.label:
                    if (len(name) > MAX_STR or len(value) > MAX_STR
                            or not LABEL_RE.fullmatch(name) or name in selected_labels):
                        raise TelemetryError("Invalid or duplicate label selection.")
                    selected_labels[name] = value
            report = compare_metrics(parse_metrics(_read(args.base)), parse_metrics(_read(args.candidate)),
                                     same_scope=args.same_scope, elapsed_seconds=elapsed,
                                     same_counter_epoch=args.same_counter_epoch,
                                     metrics=set(args.metric) if args.metric else None,
                                     labels=selected_labels)
        else:
            operations = None
            if args.operation:
                if len(args.operation) > MAX_LABELS:
                    raise TelemetryError("Excessive operation selection.")
                operations = {(_string(s), _string(o)) for s, o in args.operation}
            report = compare_traces(parse_traces(_read(args.base)), parse_traces(_read(args.candidate)),
                                   same_scope=args.same_scope, operations=operations)
        output = (json.dumps(report, ensure_ascii=True, allow_nan=False, sort_keys=True)
                  if args.json else render_text(report))
        pipe = _stdout_is_pipe()
        try:
            print(output, flush=True)
        except OSError as exc:
            _discard_failed_stdout()
            if not _broken_stdout_error(exc, pipe):
                print("Cannot write telemetry report output.", file=sys.stderr)
                return 2
        return 0
    except TelemetryError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except (OSError, UnicodeError, ValueError, OverflowError):
        print("Unable to read or interpret the saved telemetry input.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
