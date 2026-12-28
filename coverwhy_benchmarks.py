"""Compare saved pytest-benchmark or Google Benchmark JSON, offline.

Only like-for-like reported timing measures are compared. A percentage
threshold labels candidates for investigation, not statistical significance
or a CI gate. The default output omits benchmark names and machine details.
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, localcontext
import json
import os
import re
import stat
import sys
from typing import Any, Optional

from coverwhy_safe_output import (
    broken_stdout_error as _broken_stdout_error,
    discard_failed_stdout as _discard_failed_stdout,
    stdout_is_pipe as _stdout_is_pipe,
)

MAX_BYTES = 16 * 1024 * 1024
MAX_ROWS = 20_000
MAX_IDENTITIES = 2000
MAX_RAW_SAMPLES = 500_000
MAX_NAME = 1024
MAX_COUNT = 1_000_000_000_000_000
TOP = 20
_MAX_SECONDS = Decimal("31622400")
_MIN_SECONDS = Decimal("1e-24")
_UNIT_EXP = {"ns": -9, "us": -6, "ms": -3, "s": 0}
_PYTEST_ELAPSED_TIMERS = {
    "perf_counter": "perf_counter", "time.perf_counter": "perf_counter",
    "monotonic": "monotonic", "time.monotonic": "monotonic",
    "time": "time", "time.time": "time",
}
_BASIS = (
    "Only saved timing evidence is compared. Percentage changes use the previous observed value as denominator. "
    "Threshold crossings are descriptive candidates, not proof of a code regression or statistical significance. "
    "Standard deviations describe measurements or repeated-run averages; spread bands are not confidence intervals. "
    "Different clocks, measurement bases and incomplete repetitions are not compared. Explicit machine metadata drift makes regression classification inconclusive. "
    "Matching requires exact unique benchmark identities; absence from a file does not prove a benchmark was deleted."
)


class InputError(ValueError):
    """Safe diagnostic. Messages contain only fixed text and supported limits."""


@dataclass
class Measurement:
    identity: tuple[str, ...]
    slot: int
    name: str
    seconds: Optional[Decimal]
    spread: Optional[Decimal]
    samples: Optional[int]
    statistic: str
    issue: Optional[str] = None


@dataclass
class Snapshot:
    kind: str
    clock: str
    entries: list[Measurement]
    context: dict[str, Any]
    issues: dict[str, int]
    rows: int
    clocks: dict[str, Any]  # Momentary readings, never identity.
    hardware_recorded: bool
    processor_evidence: frozenset[str]  # "name" and/or "caches"; kinds only, never values.


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    output: dict[str, Any] = {}
    for key, value in pairs:
        if key in output:
            raise InputError("Duplicate JSON object key.")
        output[key] = value
    return output


def _parse_integer(value: str) -> int:
    if len(value) > 24:
        raise InputError("JSON integer exceeds supported length.")
    return int(value)


def _parse_decimal(value: str) -> Decimal:
    if len(value) > 64:
        raise InputError("JSON number exceeds supported length.")
    try:
        number = Decimal(value)
    except InvalidOperation:
        raise InputError("Invalid JSON number.") from None
    if not number.is_finite() or abs(number.adjusted()) > 50:
        raise InputError("JSON number exceeds supported range.")
    return number


def _bad_constant(_value: str) -> Any:
    raise InputError("Non-finite JSON numbers are unsupported.")


def _guard_structure(raw: bytes) -> None:
    # Explicit limit, independent of Python recursion limit. ASCII syntax bytes
    # cannot occur inside UTF-8 continuation bytes.
    quoted = escaped = False
    depth = tokens = 0
    for byte in raw:
        if quoted:
            if escaped:
                escaped = False
            elif byte == 92:
                escaped = True
            elif byte == 34:
                quoted = False
        elif byte == 34:
            quoted = True
        elif byte in (91, 123):
            depth += 1
            tokens += 1
            if depth > 64:
                raise InputError("JSON exceeds 64 nesting levels.")
        elif byte in (93, 125):
            depth -= 1
            tokens += 1
            if depth < 0:
                raise InputError("Invalid JSON structure.")
        elif byte in (44, 58):
            tokens += 1
        if tokens > 2_000_000:
            raise InputError("JSON exceeds 2 million structural elements.")


def parse_json(raw: bytes) -> Any:
    if len(raw) > MAX_BYTES:
        raise InputError("Input exceeds 16 MiB.")
    _guard_structure(raw)
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs,
                          parse_float=_parse_decimal, parse_int=_parse_integer,
                          parse_constant=_bad_constant)
    except (UnicodeError, json.JSONDecodeError, RecursionError, OverflowError):
        raise InputError("Expected valid UTF-8 JSON within supported limits.") from None


def read_saved(path: str) -> Any:
    """Explicit local regular file or stdin; no URLs, discovery or subprocesses."""
    try:
        if path == "-":
            raw = sys.stdin.buffer.read(MAX_BYTES + 1)
        else:
            if not path or path.startswith(("//", "\\\\")) or "://" in path:
                raise InputError("Select one local regular JSON file or '-'.")
            old = os.lstat(path)
            if not stat.S_ISREG(old.st_mode) or getattr(old, "st_file_attributes", 0) & getattr(
                stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0
            ):
                raise InputError("Select a regular file, not a link or device.")
            if old.st_size > MAX_BYTES:
                raise InputError("Input exceeds 16 MiB.")
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
            flags |= getattr(os, "O_NONBLOCK", 0)
            with os.fdopen(os.open(path, flags), "rb") as stream:
                before = os.fstat(stream.fileno())
                if not stat.S_ISREG(before.st_mode) or not os.path.samestat(before, old):
                    raise InputError("Input changed while opening.")
                raw = stream.read(MAX_BYTES + 1)
                after = os.fstat(stream.fileno())
                if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                    after.st_size, after.st_mtime_ns, after.st_ctime_ns
                ):
                    raise InputError("Input changed while reading.")
    except OSError:
        raise InputError("Cannot read the selected JSON file.") from None
    return parse_json(raw)


def _name(value: Any) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_NAME:
        raise InputError("Missing or invalid bounded benchmark identity.")
    return value


def _count(value: Any, zero: bool = False) -> int:
    if type(value) is not int or not (0 if zero else 1) <= value <= MAX_COUNT:
        raise InputError("Invalid count in benchmark evidence.")
    return value


def _number(value: Any) -> Decimal:
    # bool is not timing or variance, and strings are not producer JSON numbers.
    if type(value) is int:
        if value < 0 or value > 10**50:
            raise InputError("Timing number outside supported range.")
        d = Decimal(value)
    elif isinstance(value, Decimal):
        d = value
    elif type(value) is float:
        d = Decimal(str(value))
    else:
        raise InputError("Expected a numeric timing/statistic field.")
    if (not d.is_finite() or d.is_signed() and d != 0 or
            len(d.as_tuple().digits) > 32 or abs(d.adjusted()) > 50):
        raise InputError("Timing number outside supported range.")
    return abs(d) if d == 0 else d


def _seconds(value: Any, unit: str) -> Decimal:
    if unit not in _UNIT_EXP:
        raise InputError("Unsupported time unit. Expected ns, us, ms or s.")
    d = _number(value)
    with localcontext() as ctx:
        ctx.prec = 100
        d = d.scaleb(_UNIT_EXP[unit])
    if d > _MAX_SECONDS or (d != 0 and d < _MIN_SECONDS):
        raise InputError("Duration outside supported range.")
    return d


def _maybe_time(obj: dict[str, Any], field: str, unit: str) -> Optional[Decimal]:
    return None if obj.get(field) is None else _seconds(obj[field], unit)


def _context(obj: dict[str, Any], kind: str) -> dict[str, Any]:
    # Compare a small set of metadata fields internally. Never output values,
    # host names, repository/commit IDs, paths, or arbitrary subobjects.
    name = "machine_info" if kind == "pytest-benchmark" else "context"
    info = obj.get(name)
    if info is None:
        return {}
    if not isinstance(info, dict):
        raise InputError("Invalid benchmark machine/context metadata.")
    if kind == "pytest-benchmark":
        keys = ["cpu", "system", "release", "machine", "python_implementation", "python_version",
                "python_build", "python_compiler"]
    else:
        keys = ["num_cpus", "cpu_scaling_enabled", "caches", "library_build_type"]
    selected = {field: info[field] for field in keys if field in info and info[field] is not None}
    if kind == "pytest-benchmark" and isinstance(selected.get("cpu"), dict):
        cpu = {k: v for k, v in selected.pop("cpu").items() if not k.startswith("hz_")}
        if cpu:
            selected["cpu"] = cpu
    return selected


def _clock_readings(obj: dict[str, Any], kind: str) -> tuple[dict[str, Any], bool]:
    """Private clock readings, and whether anything else describes the processor.

    py-cpuinfo hz_* and Google mhz_per_cpu can be sampled when the report is
    written, so they can vary on one machine and cannot identify it.
    """
    info = obj.get("machine_info" if kind == "pytest-benchmark" else "context") or {}
    if kind != "pytest-benchmark":
        clocks = {k: v for k, v in info.items() if k == "mhz_per_cpu" and v is not None}
        return clocks, any(info.get(k) is not None for k in ("num_cpus", "caches"))
    cpu = info.get("cpu")
    if not isinstance(cpu, dict):
        return {}, cpu is not None
    clocks = {k: v for k, v in cpu.items() if k.startswith("hz_") and v is not None}
    producer = ("python_version", "cpuinfo_version", "cpuinfo_version_string")
    return clocks, any(v is not None and k not in producer and not k.startswith("hz_") for k, v in cpu.items())


def _processor_evidence(obj: dict[str, Any], kind: str) -> frozenset[str]:
    """Which recorded details can tell one processor model from another."""
    info = obj.get("machine_info" if kind == "pytest-benchmark" else "context") or {}
    if kind != "pytest-benchmark":
        return frozenset({"caches"} if info.get("caches") else ())
    cpu = info.get("cpu")
    if not isinstance(cpu, dict):
        return frozenset()
    caches = ("l1_data_cache_size", "l1_instruction_cache_size", "l2_cache_size", "l3_cache_size")
    return frozenset(({"name"} if cpu.get("brand_raw") or cpu.get("brand") else set())
                     | ({"caches"} if any(cpu.get(k) for k in caches) else set()))


def _pytest(rows: list[Any], issues: Counter[str]) -> list[Measurement]:
    entries = []
    raw_count = 0
    for slot, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise InputError("Every pytest-benchmark row must be an object.")
        # fullname is the pytest node ID, including parameters and module path;
        # short names do not identify equal functions in separate modules.
        fullname = _name(row.get("fullname"))
        stats = row.get("stats")
        if not isinstance(stats, dict):
            raise InputError("Missing pytest-benchmark statistics object.")
        unit = row.get("unit", stats.get("unit", "s"))
        if unit != "s":
            raise InputError("Native pytest-benchmark statistics must be in seconds.")
        if "unit" in stats and stats["unit"] != "s":
            raise InputError("Incompatible pytest-benchmark statistics unit.")
        median = _seconds(stats.get("median"), "s")
        lo = _seconds(stats.get("min"), "s")
        hi = _seconds(stats.get("max"), "s")
        mean = _seconds(stats.get("mean"), "s")
        stddev = _maybe_time(stats, "stddev", "s")
        rounds = _count(stats.get("rounds"))
        _count(stats.get("iterations"))
        # Native floating averages may round a last bit beyond identical bounds.
        with localcontext() as ctx:
            ctx.prec = 100
            tolerance = max(hi, mean, median) * Decimal("1e-12")
            if hi < lo or not lo - tolerance <= median <= hi + tolerance or not lo - tolerance <= mean <= hi + tolerance:
                raise InputError("Inconsistent pytest-benchmark min/median/mean/max.")
        quartiles = {key: _maybe_time(stats, key, "s") for key in ("q1", "q3", "iqr")}
        q1, q3 = quartiles["q1"], quartiles["q3"]
        if q1 is not None and q3 is not None and q3 < q1:
            raise InputError("Inconsistent pytest-benchmark quartiles.")
        data = stats.get("data")
        if data is not None:
            if not isinstance(data, list):
                raise InputError("pytest-benchmark sample data must be a list or absent.")
            if data:  # Some exporters omit raw samples as an empty list.
                if len(data) != rounds:
                    raise InputError("pytest-benchmark raw sample count and rounds disagree.")
                raw_count += len(data)
                if raw_count > MAX_RAW_SAMPLES:
                    raise InputError("Input exceeds 500,000 raw pytest-benchmark samples.")
                observed = sorted(_seconds(sample, "s") for sample in data)
                with localcontext() as ctx:
                    ctx.prec = 100
                    middle = len(observed) // 2
                    sample_median = (observed[middle] if len(observed) % 2 else
                                     (observed[middle] + observed[middle - 1]) / 2)
                    for recorded, computed in ((lo, observed[0]), (hi, observed[-1]), (median, sample_median)):
                        if abs(recorded - computed) > max(recorded, computed) * Decimal("1e-9"):
                            raise InputError("pytest-benchmark raw samples disagree with reported bounds or median.")
        options = row.get("options")
        if options is not None and not isinstance(options, dict):
            raise InputError("Invalid pytest-benchmark options metadata.")
        timer = options.get("timer") if options is not None else None
        if timer is not None and not isinstance(timer, str):
            raise InputError("Invalid pytest-benchmark timer metadata.")
        statistic = "pytest_round_median_seconds"
        problem = None
        if timer in _PYTEST_ELAPSED_TIMERS:
            statistic = "pytest_round_median_" + _PYTEST_ELAPSED_TIMERS[timer] + "_seconds"
        else:
            problem = "pytest_elapsed_timer_unverified"
            issues[problem] += 1
            statistic = "pytest_reported_median_unknown_clock"
        if stddev is None or rounds < 2:
            issues["spread_unavailable"] += 1
            stddev = None
        entries.append(Measurement((fullname,), slot, fullname, median, stddev, rounds,
                                   statistic, problem))
    return entries


@dataclass
class _GoogleRow:
    slot: int
    name: str
    threads: Optional[int]
    repetitions: Optional[int]
    repetition_index: Optional[int]
    kind: str
    aggregate: Optional[str]
    seconds: Optional[Decimal]
    error: bool


def _google(rows: list[Any], clock: str, issues: Counter[str]) -> list[Measurement]:
    groups: dict[tuple[str, ...], list[_GoogleRow]] = {}
    identity: tuple[str, ...]
    value_field = "real_time" if clock == "wall" else "cpu_time"
    for slot, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise InputError("Every Google Benchmark row must be an object.")
        name = _name(row.get("name"))
        kind = row.get("run_type", "iteration")
        if kind not in ("iteration", "aggregate"):
            raise InputError("Unknown Google Benchmark run_type.")
        run_name = row.get("run_name")
        if kind == "aggregate" and run_name is None:
            raise InputError("Aggregate rows need an explicit run_name.")
        identity_name = _name(run_name) if run_name is not None else name
        if kind == "iteration" and run_name is not None and name != identity_name:
            raise InputError("Google iteration name and run_name disagree.")
        threads = None if row.get("threads") is None else _count(row["threads"])
        identity = (identity_name, str(threads) if threads is not None else "unknown-thread-count")
        repetitions = None if row.get("repetitions") is None else _count(row["repetitions"])
        repetition_index = None if row.get("repetition_index") is None else _count(row["repetition_index"], True)
        if repetitions is not None and repetition_index is not None and repetition_index >= repetitions:
            raise InputError("Google Benchmark repetition index is out of range.")
        errored = row.get("error_occurred", False)
        skipped = row.get("skipped", False)
        if type(errored) is not bool or type(skipped) is not bool:
            raise InputError("Invalid Google Benchmark error/skip flag.")
        error = errored or skipped
        aggregate = None
        row_seconds = None
        if kind == "iteration":
            if row.get("aggregate_name") is not None:
                raise InputError("Iteration row unexpectedly declares an aggregate.")
            if not error:
                _count(row.get("iterations"))
        else:
            aggregate = _name(row.get("aggregate_name"))
        if not error:
            # Complexity coefficients and RMS fit diagnostics are not per-op
            # durations and can omit real_time, cpu_time or time_unit.
            if kind == "aggregate" and (aggregate in ("BigO", "RMS") or "big_o" in row or "rms" in row):
                for field in ("real_coefficient", "cpu_coefficient", "rms"):
                    if row.get(field) is not None:
                        _number(row[field])
                issues["non_time_aggregates_ignored"] += 1
                continue
            unit = _name(row.get("time_unit"))
            if unit not in _UNIT_EXP:
                raise InputError("Unsupported time unit. Expected ns, us, ms or s.")
            aggregate_unit = row.get("aggregate_unit", "time")
            if kind == "aggregate" and aggregate_unit == "percentage":
                # Coefficient of variation / percentage aggregates are not
                # durations. Verify numbers, never treat them as seconds.
                for field in ("real_time", "cpu_time"):
                    if row.get(field) is not None:
                        _number(row[field])
                issues["non_time_aggregates_ignored"] += 1
            elif aggregate_unit == "time":
                row_seconds = _seconds(row.get(value_field), unit)
                # Validate even the unselected clock when it appears.
                other = "cpu_time" if clock == "wall" else "real_time"
                _maybe_time(row, other, unit)
            else:
                raise InputError("Unsupported Google Benchmark aggregate unit.")
        else:
            issues["errored_rows"] += 1
        groups.setdefault(identity, []).append(_GoogleRow(slot, identity_name, threads, repetitions,
                                                           repetition_index, kind, aggregate, row_seconds, error))
        if len(groups) > MAX_IDENTITIES:
            raise InputError("Input exceeds 2,000 benchmark identities.")
    entries = []
    for identity, items in groups.items():
        first = items[0]
        runs = [r for r in items if r.kind == "iteration"]
        aggregates = [r for r in items if r.kind == "aggregate" and r.seconds is not None]
        by_type: dict[str, list[_GoogleRow]] = {}
        for item in aggregates:
            assert item.aggregate is not None
            by_type.setdefault(item.aggregate, []).append(item)
        rep_counts = {r.repetitions for r in items if r.repetitions is not None}
        indices = [r.repetition_index for r in runs]
        problem = None
        seconds: Optional[Decimal] = None
        spread: Optional[Decimal] = None
        samples: Optional[int] = None
        statistic = "unavailable"
        if len(rep_counts) > 1 or len(indices) > 1 and (
            any(i is None for i in indices) or len(set(indices)) != len(indices)
        ) or any(len(v) > 1 for v in by_type.values()):
            problem = "ambiguous_google_rows"
        elif any(r.error for r in items):
            problem = "errored_google_benchmark"
        else:
            declared = next(iter(rep_counts), None)
            if runs:
                complete = (
                    len(runs) == declared and (declared == 1 or set(indices) == set(range(len(runs))))
                    if declared is not None else len(runs) == 1 and indices[0] in (None, 0)
                )
                if not complete:
                    problem = "incomplete_google_repetitions"
                elif any(r.seconds is None for r in runs):
                    problem = "missing_google_duration"
                else:
                    values = sorted(r.seconds for r in runs if r.seconds is not None)
                    samples = len(values)
                    with localcontext() as ctx:
                        ctx.prec = 100
                        mid = len(values) // 2
                        seconds = values[mid] if len(values) % 2 else (values[mid - 1] + values[mid]) / 2
                        if samples >= 2:
                            mean = sum(values, Decimal(0)) / samples
                            spread = (sum(((x - mean) * (x - mean) for x in values), Decimal(0)) / (samples - 1)).sqrt()
                            statistic = "google_repetition_median_of_averages"
                        else:
                            statistic = "google_single_iteration_average"
                    reported = by_type.get("median")
                    if reported and samples >= 2:
                        # Google's JSON serialization and decimal unit conversion
                        # can round slightly. An inconsistent aggregate is not
                        # silently trusted or used to overwrite raw evidence.
                        rep = reported[0].seconds
                        assert rep is not None
                        with localcontext() as ctx:
                            ctx.prec = 100
                            if abs(rep - seconds) > max(rep, seconds) * Decimal("1e-8"):
                                problem = "inconsistent_google_median"
            elif "median" in by_type and declared is not None and declared >= 2:
                # Native --benchmark_report_aggregates_only provides the
                # median of repetition averages; raw iterations aren't present.
                seconds = by_type["median"][0].seconds
                samples = declared
                spread = by_type["stddev"][0].seconds if "stddev" in by_type else None
                statistic = "google_repetition_median_of_averages"
                issues["aggregate_only_benchmarks"] += 1
            else:
                problem = "missing_google_iteration_or_median"
        if problem is not None:
            issues[problem] += 1
            seconds = spread = None
            statistic = "unavailable"
        if spread is None:
            issues["spread_unavailable"] += 1
        if first.threads is None:
            # Even equal unknown thread counts are not proof of comparability.
            issues["google_thread_count_unavailable"] += 1
        entries.append(Measurement(identity, first.slot, first.name, seconds, spread, samples, statistic, problem))
    entries.sort(key=lambda x: x.slot)
    return entries


def parse_snapshot(obj: Any, kind: str, clock: str = "wall") -> Snapshot:
    if kind not in ("pytest-benchmark", "google-benchmark") or clock not in ("wall", "cpu"):
        raise InputError("Choose a supported benchmark format and timing clock.")
    if kind == "pytest-benchmark" and clock != "wall":
        raise InputError("Native pytest-benchmark statistics are elapsed timings, not CPU timings.")
    if not isinstance(obj, dict) or not isinstance(obj.get("benchmarks"), list):
        raise InputError("Expected native benchmark JSON with a benchmarks array.")
    rows = obj["benchmarks"]
    if len(rows) > MAX_ROWS:
        raise InputError("Input exceeds 20,000 benchmark rows.")
    if kind == "pytest-benchmark" and len(rows) > MAX_IDENTITIES:
        raise InputError("Input exceeds 2,000 pytest-benchmark records.")
    issues: Counter[str] = Counter()
    entries = _pytest(rows, issues) if kind == "pytest-benchmark" else _google(rows, clock, issues)
    counts = Counter(entry.identity for entry in entries)
    duplicates = sum(n > 1 for n in counts.values())
    if duplicates:
        issues["ambiguous_identity_groups"] = duplicates
    context = _context(obj, kind)
    if not context:
        issues["machine_context_unavailable"] += 1
    if not entries:
        issues["no_benchmark_records"] += 1
    clocks, hardware = _clock_readings(obj, kind)
    return Snapshot(kind, clock, entries, context, dict(issues), len(rows), clocks, hardware,
                    _processor_evidence(obj, kind))


def _decimal_text(value: Optional[Decimal]) -> Optional[str]:
    # JSON numeric strings preserve decimal conversions without float loss.
    if value is None:
        return None
    if value == 0:
        return "0"
    with localcontext() as ctx:
        ctx.prec = 100
        return str(value.normalize())


def _threshold(value: str) -> Decimal:
    if not re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,6})?", value):
        raise InputError("Threshold must be a decimal percentage (0 to 10000).")
    d = Decimal(value)
    if d > 10000:
        raise InputError("Threshold must be a decimal percentage (0 to 10000).")
    return d


def _entry(item: Measurement, names: bool) -> dict[str, Any]:
    result = {"slot": item.slot, "seconds": _decimal_text(item.seconds), "spread_seconds": _decimal_text(item.spread),
              "sample_count": item.samples, "statistic": item.statistic, "issue": item.issue}
    if names:
        result["private_name"] = item.name
    return result


def summary(snapshot: Snapshot, show_names: bool = False) -> dict[str, Any]:
    counts = Counter(x.identity for x in snapshot.entries)
    usable = [x for x in snapshot.entries if x.seconds is not None and x.issue is None
              and counts[x.identity] == 1
              and not (snapshot.kind == "google-benchmark" and x.identity[1] == "unknown-thread-count")]
    usable.sort(key=lambda x: (x.seconds or Decimal(0), -x.slot), reverse=True)
    return {"format": snapshot.kind, "clock": snapshot.clock, "basis": _BASIS, "rows": snapshot.rows,
            "benchmark_entries": len(snapshot.entries), "usable_entries": len(usable),
            "issues": snapshot.issues, "machine_context_available": bool(snapshot.context),
            "privacy": "includes private benchmark names" if show_names else "benchmark names and machine values withheld",
            "entries": [_entry(x, show_names) for x in snapshot.entries],
            "longest_reported": {"count": len(usable), "rows": [_entry(x, show_names) for x in usable[:TOP]]}}


def _context_change(first: Snapshot, second: Snapshot) -> dict[str, Any]:
    common = set(first.context) & set(second.context)
    changed = sorted(key for key in common if first.context[key] != second.context[key])
    missing = sorted(set(first.context) ^ set(second.context))
    clock_only = any(x.clocks and not x.hardware_recorded for x in (first, second))
    if not first.clocks and not second.clocks:
        clocks = "not_recorded"
    elif first.clocks.keys() != second.clocks.keys():
        clocks = "recorded_fields_differ"
    else:
        clocks = "same" if first.clocks == second.clocks else "different"
    # A moved clock is only harmless when something else ties both runs to one processor model.
    unidentified = (clocks in ("different", "recorded_fields_differ")
                    and not first.processor_evidence & second.processor_evidence)
    return {"status": "changed" if changed else ("partial" if missing or not common or clock_only or unidentified
                                                 else "no_change_in_shared_metadata"),
            "clock_readings": clocks, "processor_known_only_by_clock_reading": clock_only,
            "clock_change_without_processor_identity": unidentified,
            "changed_fields": changed, "one_side_only_fields": missing, "shared_fields": len(common),
            "basis": "Shared selected metadata only. Equal metadata does not establish equal machine load, clocks or environment."}


def _pct_text(value: Decimal) -> str:
    with localcontext() as ctx:
        ctx.prec = 100
        return format(value.quantize(Decimal("0.000001")), "f")


def compare(before: Snapshot, after: Snapshot, threshold_percent: Decimal,
            show_names: bool = False) -> dict[str, Any]:
    if before.kind != after.kind or before.clock != after.clock:
        raise InputError("Compare the same producer format and timing clock.")
    # Enforce caller/API bound as well as the CLI input validation.
    threshold = _number(threshold_percent)
    if threshold > 10000:
        raise InputError("Threshold exceeds 10000 percent.")
    machine_context = _context_change(before, after)
    environment_drift = machine_context["status"] == "changed"
    left: dict[tuple[str, ...], list[Measurement]] = {}
    right: dict[tuple[str, ...], list[Measurement]] = {}
    for collection, snap in ((left, before), (right, after)):
        for item in snap.entries:
            collection.setdefault(item.identity, []).append(item)
    matches: list[dict[str, Any]] = []
    unavailable = []
    ambiguous = []
    absent_before = []
    absent_after = []
    ranked_regressions: list[tuple[Decimal, int, dict[str, Any]]] = []
    ranked_improvements: list[tuple[Decimal, int, dict[str, Any]]] = []
    ranked_environment_observations: list[tuple[Decimal, int, dict[str, Any]]] = []
    for key in sorted(set(left) | set(right)):
        a, b = left.get(key, []), right.get(key, [])
        if len(a) > 1 or len(b) > 1 or any(x.issue == "ambiguous_google_rows" for x in a + b):
            ambiguous.append({"before_slots": [x.slot for x in a], "after_slots": [x.slot for x in b]})
            continue
        if not a:
            absent_before.append(_entry(b[0], show_names))
            continue
        if not b:
            absent_after.append(_entry(a[0], show_names))
            continue
        first, second = a[0], b[0]
        common: dict[str, Any] = {"before_slot": first.slot, "after_slot": second.slot}
        if show_names:
            common["private_name"] = first.name
        issue = None
        if first.issue or second.issue or first.seconds is None or second.seconds is None:
            issue = ("pytest_elapsed_timer_unverified" if first.issue == "pytest_elapsed_timer_unverified" or
                     second.issue == "pytest_elapsed_timer_unverified" else "unusable_timing_evidence")
        elif first.statistic != second.statistic:
            issue = "incompatible_statistic_basis"
        elif before.kind == "google-benchmark" and key[1] == "unknown-thread-count":
            issue = "unavailable_google_thread_count"
        elif first.seconds == 0:
            issue = "zero_baseline_percentage_undefined"
        elif second.seconds == 0:
            # The saved result cannot distinguish a sub-resolution measurement.
            issue = "zero_candidate_duration_unverified"
        if issue:
            unavailable.append({**common, "reason": issue, "before": _entry(first, show_names),
                                "after": _entry(second, show_names)})
            continue
        assert first.seconds is not None and second.seconds is not None
        with localcontext() as ctx:
            ctx.prec = 100
            difference = second.seconds - first.seconds
            # Threshold classification via exact decimal products rather than
            # the rounded percentage displayed to the user.
            crossing = abs(difference) * 100 >= first.seconds * threshold
            pct = difference * 100 / first.seconds
            state = "within_threshold"
            if crossing and difference > 0:
                state = "regression_candidate"
            elif crossing and difference < 0:
                state = "improvement_candidate"
            observed_direction = "increase" if difference > 0 else "decrease" if difference < 0 else "equal"
            if environment_drift:
                state = "environment_drift_inconclusive"
            variability = "spread_unavailable"
            if first.spread is not None and second.spread is not None:
                lo1 = max(Decimal(0), first.seconds - first.spread)
                hi1 = first.seconds + first.spread
                lo2 = max(Decimal(0), second.seconds - second.spread)
                hi2 = second.seconds + second.spread
                variability = ("descriptive_spread_bands_overlap" if max(lo1, lo2) <= min(hi1, hi2)
                               else "descriptive_spread_bands_separate")
            record = {**common, "state": state, "observed_direction": observed_direction,
                      "observed_effect_threshold_crossed": crossing and difference != 0,
                      "change_percent": _pct_text(pct),
                      "change_seconds": _decimal_text(difference),
                      "variability": variability, "statistic": first.statistic,
                      "before_seconds": _decimal_text(first.seconds), "after_seconds": _decimal_text(second.seconds),
                      "before_spread_seconds": _decimal_text(first.spread), "after_spread_seconds": _decimal_text(second.spread),
                      "before_sample_count": first.samples, "after_sample_count": second.samples}
            matches.append(record)
            if state == "regression_candidate":
                ranked_regressions.append((pct, -first.slot, record))
            elif state == "improvement_candidate":
                ranked_improvements.append((-pct, -first.slot, record))
            elif environment_drift and difference != 0:
                ranked_environment_observations.append((abs(pct), -first.slot, record))
    ranked_regressions.sort(reverse=True)
    ranked_improvements.sort(reverse=True)
    ranked_environment_observations.sort(reverse=True)
    counts = Counter(r["state"] for r in matches)
    return {"format": before.kind, "clock": before.clock, "threshold_percent": format(threshold, "f"),
            "basis": _BASIS, "before": summary(before, show_names), "after": summary(after, show_names),
            "machine_context": machine_context,
            "observed_pairs": len(matches),
            "compared_pairs": len(matches) - counts["environment_drift_inconclusive"],
            "environment_drift_inconclusive": counts["environment_drift_inconclusive"],
            "regression_candidates": counts["regression_candidate"],
            "improvement_candidates": counts["improvement_candidate"],
            "within_threshold": counts["within_threshold"],
            "pairs": sorted(matches, key=lambda x: x["before_slot"]),
            "unavailable_pairs": sorted(unavailable, key=lambda x: x["before_slot"]),
            "ambiguous_identity_groups": ambiguous,
            "only_before": sorted(absent_after, key=lambda x: x["slot"]),
            "only_after": sorted(absent_before, key=lambda x: x["slot"]),
            "largest_regressions": {"count": len(ranked_regressions), "rows": [x[2] for x in ranked_regressions[:TOP]]},
            "largest_improvements": {"count": len(ranked_improvements), "rows": [x[2] for x in ranked_improvements[:TOP]]},
            "largest_environment_drift_observations": {"count": len(ranked_environment_observations),
                "rows": [x[2] for x in ranked_environment_observations[:TOP]]},
            "interpretation": ("Google wall selects producer-reported real_time, including manually defined timing if used. "
                               "A Google iteration value is one run's per-operation average; repeated-run median compares "
                               "a median of those averages, not the distribution of individual operations. "
                               "pytest-benchmark median is the producer's round median.")}


def _format_time(value: Optional[str]) -> str:
    if value is None:
        return "unavailable"
    with localcontext() as ctx:
        ctx.prec = 100
        d = Decimal(value)
        if d == 0:
            return "0 s"
        for unit, exp in (("s", 0), ("ms", -3), ("us", -6), ("ns", -9)):
            if abs(d) >= Decimal(1).scaleb(exp) or unit == "ns":
                n = d.scaleb(-exp)
                return f"{n:.6g} {unit}"
    return "unavailable"


def _safe_name(row: dict[str, Any]) -> str:
    if "private_name" not in row:
        return ""
    # Escape C0/C1, Unicode bidi and terminal controls. Prefix keeps runner
    # workflow-command syntax inside a quoted string, not a command line.
    return " " + json.dumps(row["private_name"], ensure_ascii=True)


def render_single(report: dict[str, Any]) -> str:
    lines = [f"{report['format']} / {report['clock']} clock: {report['benchmark_entries']} benchmark entries, "
             f"{report['usable_entries']} usable timing values.",
             f"Input rows: {report['rows']}; {report['privacy']}.",
             "Largest reported timing values (not total suite execution):"]
    for item in report["longest_reported"]["rows"][:5]:
        lines.append(f"  Slot {item['slot']}{_safe_name(item)}: {_format_time(item['seconds'])} "
                     f"({item['statistic']}; spread {_format_time(item['spread_seconds'])}; samples {item['sample_count']}).")
    if report["issues"]:
        lines.append("Evidence limitations: " + ", ".join(f"{k.replace('_', ' ')} ({v})"
                                                        for k, v in sorted(report["issues"].items())))
    lines.append(report["basis"])
    return "\n".join(lines)


def render_comparison(report: dict[str, Any]) -> str:
    lines = [f"{report['format']} / {report['clock']} clock; threshold {report['threshold_percent']}%.",
             f"Comparable pairs: {report['compared_pairs']}; regression candidates: {report['regression_candidates']}; "
             f"improvement candidates: {report['improvement_candidates']}; within threshold: {report['within_threshold']}.",
             f"Environment-drift inconclusive pairs: {report['environment_drift_inconclusive']}; "
             f"observed timing pairs including those: {report['observed_pairs']}.",
             f"Unavailable pairs: {len(report['unavailable_pairs'])}; ambiguous groups: "
             f"{len(report['ambiguous_identity_groups'])}; only in before/after: {len(report['only_before'])}/"
             f"{len(report['only_after'])}.",
             f"Machine metadata: {report['machine_context']['status'].replace('_', ' ')}."]
    if report["machine_context"]["status"] == "changed":
        lines.append("Explicit machine metadata differences make regression and improvement classification inconclusive.")
        rankings = [("largest_environment_drift_observations", "Largest recorded timing differences (observation only)")]
    else:
        rankings = [("largest_regressions", "Largest relative increases"),
                    ("largest_improvements", "Largest relative decreases")]
    for field, label in rankings:
        lines.append(label + ":")
        rows = report[field]["rows"]
        if not rows:
            lines.append("  No recorded timing differences." if report["machine_context"]["status"] == "changed"
                         else "  No threshold-crossing comparable observations.")
        for row in rows[:5]:
            lines.append(f"  Slot {row['before_slot']} -> {row['after_slot']}{_safe_name(row)}: "
                         f"{_format_time(row['before_seconds'])} -> {_format_time(row['after_seconds'])}, "
                         f"{row['change_percent']}%; {row['variability'].replace('_', ' ')}. "
                         f"Samples {row['before_sample_count']} -> {row['after_sample_count']}; "
                         f"spread {_format_time(row['before_spread_seconds'])} -> "
                         f"{_format_time(row['after_spread_seconds'])}.")
    if report["machine_context"]["clock_readings"] in ("different", "recorded_fields_differ"):
        lines.append("Recorded processor clock readings differ or are recorded on one side only (values withheld). They "
                     "can vary on one machine, so they are not treated as a machine change; throttling or frequency "
                     "scaling may still explain a timing difference.")
    if report["machine_context"]["clock_change_without_processor_identity"]:
        lines.append("No processor name or cache details are recorded on both sides; the runs may come from different machines.")
    if report["machine_context"]["processor_known_only_by_clock_reading"]:
        lines.append("At least one side records no processor details beyond a clock reading; "
                     "whether both runs used the same hardware is unknown.")
    if report["unavailable_pairs"]:
        lines.append("Unavailable evidence (first five):")
        for row in report["unavailable_pairs"][:5]:
            lines.append(f"  Slot {row['before_slot']} -> {row['after_slot']}: {row['reason'].replace('_', ' ')}.")
    lines.extend([report["machine_context"]["basis"], report["interpretation"], report["basis"]])
    if report["before"]["privacy"] == "includes private benchmark names":
        lines.append("This local diagnostic contains private benchmark names; review before sharing.")
    return "\n".join(lines)


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    p.add_argument("--format", required=True, choices=["pytest-benchmark", "google-benchmark"])
    p.add_argument("--clock", choices=["wall", "cpu"], default="wall",
                   help="Google wall uses the producer's real_time field; pytest supports elapsed timings only")
    p.add_argument("--threshold", metavar="PERCENT",
                   help="required for comparisons; relative percentage threshold (0 to 10000)")
    p.add_argument("--show-names", action="store_true", help="include private benchmark names for local debugging")
    p.add_argument("--json", action="store_true")
    p.add_argument("files", metavar="FILE", nargs="+", help="one saved result, or BEFORE AFTER; '-' for stdin")
    args = p.parse_args(argv)
    if not 1 <= len(args.files) <= 2 or args.files.count("-") > 1:
        p.error("select one or two saved result files (stdin at most once)")
    if (len(args.files) == 2) != (args.threshold is not None):
        p.error("use an explicit --threshold PERCENT with two files, not with a single file")
    try:
        snaps = [parse_snapshot(read_saved(f), args.format, args.clock) for f in args.files]
        if len(snaps) == 1:
            report = summary(snaps[0], args.show_names)
            text = render_single(report)
        else:
            report = compare(snaps[0], snaps[1], _threshold(args.threshold), args.show_names)
            text = render_comparison(report)
        output = json.dumps(report, indent=2, ensure_ascii=True, allow_nan=False) if args.json else text
        pipe = _stdout_is_pipe()
        try:
            print(output, flush=True)
        except OSError as exc:
            _discard_failed_stdout()
            if not _broken_stdout_error(exc, pipe):
                print("Benchmark evidence: Cannot write report output.", file=sys.stderr)
                return 2
        return 0  # diagnostic only: no gate, including threshold crossings
    except InputError as error:
        print(f"Benchmark evidence: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
