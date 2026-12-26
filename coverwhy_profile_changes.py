"""Compare explicitly saved folded stack weights, offline; advisory only."""
from __future__ import annotations

import argparse
from collections import Counter
import contextlib
from dataclasses import dataclass
from decimal import Decimal, localcontext
import errno
from fractions import Fraction
import json
import os
import re
import stat
import sys
from typing import Any, NoReturn, Optional
import unicodedata

MAX_BYTES = 8 * 1024 * 1024
MAX_ROWS = 50_000
MAX_STACKS = 25_000
MAX_UNIQUE_FRAMES = 50_000
MAX_DEPTH = 128
MAX_FRAME_BYTES = 1024
MAX_LINE_BYTES = 64 * 1024
MAX_FRAME_OCCURRENCES = 500_000
MAX_JSON_DEPTH = 8
MAX_JSON_TOKENS = 1_500_000
MAX_WEIGHT = (1 << 53) - 1
MAX_DETAILS = 100
SCHEMA = "coverwhy-folded-profile-v1"
METRICS = {
    "samples": "observed sample counts (not elapsed time)",
    "cpu-time-ns": "reported CPU-time nanoseconds (not wall time)",
    "allocated-bytes": "reported cumulative allocated bytes",
    "allocated-count": "reported cumulative allocation event count",
    "retained-bytes": "reported live/retained bytes at capture",
    "retained-count": "reported live/retained allocation count at capture",
}
_WEIGHT = re.compile(r"[0-9]{1,16}", re.ASCII)
_THRESHOLD = re.compile(r"[0-9]{1,7}(?:\.[0-9]{1,6})?", re.ASCII)
_SCOPE_NOTE = (
    "Scope, workload, sampling settings, collection duration/exposure, producer accuracy, and revision identity "
    "were not independently verified. Caller attestation must cover comparable measurement and identity scope. "
    "Differences describe the supplied snapshots, not proven causal regressions."
)
_SHARE_NOTE = (
    "Share is recorded weight divided by that snapshot's total. It is not measured wall time, statistical "
    "significance, or comparable work completed. More recorded samples alone do not establish a slowdown."
)
_FRAME_NOTE = (
    "Self means the explicitly reported leaf frame; inclusive means any occurrence in a stack, counted once "
    "per frame per stack even with recursion. Inclusive frame shares overlap and must not be added. "
    "Exact frame spellings may conflate different functions or separate renamed ones; no source resolution."
)
_STACK_NOTE = (
    "Stacks match exact ordered frame spellings, root to leaf. Newly observed/absent means a positive record "
    "appeared/disappeared from these exports, not that execution began/stopped. Partial stacks, inline/merged "
    "symbols, omitted stacks, sampling variability and changed unwind conventions can alter evidence."
)
_MEMORY_NOTE = (
    "Allocated and retained metrics are explicit caller/producer semantics, never inferred or mixed. "
    "Live bytes at a capture do not establish a memory leak or peak resident set size."
)
_PRIVACY_NOTE = (
    "Original file paths and frame spellings are withheld by default; aliases are local to this comparison, "
    "not durable IDs. With --show-frames original names can be sensitive. Even stack shape, counts, metric "
    "values and ordering may reveal operational context; review before sharing."
)


class ProfileInputError(ValueError):
    """A safe diagnostic without untrusted paths, frames or arguments."""


@dataclass(frozen=True)
class Profile:
    metric: str
    stacks: dict[tuple[str, ...], int]
    rows: int
    complete: bool
    source_format: str

    @property
    def total(self) -> int:
        return sum(self.stacks.values())


class _Arguments(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        del message
        self.exit(2, "Invalid arguments. Use --help for supported profile options.\n")


def _fail(row: int, message: str) -> NoReturn:
    raise ProfileInputError(f"Record {row}: {message}")


def _frame(value: Any, row: int) -> str:
    if not isinstance(value, str) or not value or len(value) > MAX_FRAME_BYTES or value.strip() != value:
        _fail(row, "empty or ambiguous frame name")
    if any(unicodedata.category(ch) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for ch in value):
        _fail(row, "unsupported frame control characters")
    if len(value.encode("utf-8")) > MAX_FRAME_BYTES:
        _fail(row, "frame exceeds supported size")
    return value


def read_saved(path: str) -> bytes:
    """Read one explicitly supplied bounded, regular local file; no execution."""
    if (not path or path == "-" or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", path)
            or path.replace("\\", "/").startswith(("//", "/??/"))):
        raise ProfileInputError("Choose an explicit local regular profile file")
    try:
        before = os.lstat(path)
        if (not stat.S_ISREG(before.st_mode) or
                getattr(before, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)):
            raise ProfileInputError("Links, directories and special files are unsupported")
        if before.st_size > MAX_BYTES:
            raise ProfileInputError("Saved profile exceeds 8 MiB")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(before, opened):
                raise ProfileInputError("Profile changed while opening")
            data = stream.read(MAX_BYTES + 1)
            end = os.fstat(stream.fileno())
            if (opened.st_size, opened.st_mtime_ns, opened.st_ctime_ns) != (
                    end.st_size, end.st_mtime_ns, end.st_ctime_ns):
                raise ProfileInputError("Profile changed during reading")
    except ProfileInputError:
        raise
    except (OSError, ValueError):
        raise ProfileInputError("Could not read the selected profile") from None
    if len(data) > MAX_BYTES:
        raise ProfileInputError("Saved profile exceeds 8 MiB")
    return data


class _Accumulator:
    def __init__(self) -> None:
        self.stacks: dict[tuple[str, ...], int] = {}
        self.rows = 0
        self.total = 0
        self.frames = 0
        self.unique_frames: set[str] = set()

    def add(self, values: list[Any], weight: Any) -> None:
        self.rows += 1
        row = self.rows
        if row > MAX_ROWS:
            _fail(row, "profile exceeds record limit")
        if not values or len(values) > MAX_DEPTH:
            _fail(row, "unsupported stack depth")
        if type(weight) is not int or not 0 < weight <= MAX_WEIGHT:
            _fail(row, "weight must be a positive safe integer")
        self.frames += len(values)
        if self.frames > MAX_FRAME_OCCURRENCES:
            _fail(row, "profile exceeds frame occurrence limit")
        stack = tuple(_frame(value, row) for value in values)
        self.unique_frames.update(stack)
        if len(self.unique_frames) > MAX_UNIQUE_FRAMES:
            _fail(row, "profile exceeds unique frame limit")
        if stack not in self.stacks and len(self.stacks) >= MAX_STACKS:
            _fail(row, "profile exceeds unique stack limit")
        self.total += weight
        if self.total > MAX_WEIGHT:
            _fail(row, "profile total exceeds safe integer range")
        self.stacks[stack] = self.stacks.get(stack, 0) + weight


def _check_metric(metric: Optional[str]) -> str:
    if metric is None or metric not in METRICS:
        raise ProfileInputError("Folded text requires an explicit supported metric")
    return metric


def parse_folded(raw: bytes, metric: str, *, partial: bool = False) -> Profile:
    """Strict root-to-leaf semicolon-separated folded stacks with integer weights."""
    metric = _check_metric(metric)
    if len(raw) > MAX_BYTES:
        raise ProfileInputError("Saved profile exceeds 8 MiB")
    if not raw or not raw.endswith(b"\n"):
        raise ProfileInputError("Empty or incomplete folded text profile; export complete newline-terminated records")
    if raw.count(b"\n") > MAX_ROWS:
        raise ProfileInputError("Profile exceeds record limit")
    acc = _Accumulator()
    for row, record in enumerate(raw.split(b"\n")[:-1], 1):
        if len(record) > MAX_LINE_BYTES:
            _fail(row, "oversized folded record")
        if record.endswith(b"\r"):
            record = record[:-1]
        try:
            line = record.decode("utf-8")
        except UnicodeDecodeError:
            _fail(row, "expected UTF-8 text")
        # Scan the final ASCII decimal and delimiter in linear time.
        end = len(line)
        start = end
        while start and "0" <= line[start - 1] <= "9":
            start -= 1
        weight = line[start:end]
        split = start
        while split and line[split - 1] in " \t":
            split -= 1
        if not split or split == start or not _WEIGHT.fullmatch(weight):
            _fail(row, "expected root-to-leaf folded stack followed by positive integer weight")
        stack = line[:split]
        if stack.count(";") >= MAX_DEPTH:
            _fail(row, "unsupported stack depth")
        acc.add(stack.split(";"), int(weight))
    return Profile(metric, acc.stacks, acc.rows, not partial, "folded")


def _integer(token: str) -> int:
    if not _WEIGHT.fullmatch(token):
        raise ProfileInputError("Expected nonnegative safe JSON integer")
    number = int(token)
    if number > MAX_WEIGHT:
        raise ProfileInputError("JSON integer exceeds safe range")
    return number


def _bad_number(token: str) -> NoReturn:
    del token
    raise ProfileInputError("Non-integer and non-finite JSON numbers are unsupported")


def _pairs(values: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in values:
        if key in result:
            raise ProfileInputError("Duplicate JSON object key")
        result[key] = value
    return result


def _json_preflight(raw: bytes) -> None:
    depth = tokens = 0
    quoted = escaped = False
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
            tokens += 1
        elif byte in (91, 123):
            depth += 1
            tokens += 1
            if depth > MAX_JSON_DEPTH:
                raise ProfileInputError("JSON nesting exceeds supported depth")
        elif byte in (93, 125):
            depth -= 1
            if depth < 0:
                raise ProfileInputError("Invalid JSON structural evidence")
        elif byte in (44, 58):
            tokens += 1
        if tokens > MAX_JSON_TOKENS:
            raise ProfileInputError("JSON structural complexity exceeds supported limit")


def parse_json_profile(raw: bytes, metric: Optional[str] = None, *, partial: bool = False) -> Profile:
    """Read the documented, strict CoverWhy JSON profile interchange only."""
    if len(raw) > MAX_BYTES:
        raise ProfileInputError("Saved profile exceeds 8 MiB")
    _json_preflight(raw)
    try:
        obj = json.loads(raw.decode("utf-8"), parse_int=_integer, parse_float=_bad_number,
                         parse_constant=_bad_number, object_pairs_hook=_pairs)
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise ProfileInputError("Invalid UTF-8 JSON profile") from None
    if (not isinstance(obj, dict) or set(obj) != {"schema", "metric", "complete", "stacks"}
            or obj["schema"] != SCHEMA or type(obj["complete"]) is not bool
            or not isinstance(obj["stacks"], list)
            or not isinstance(obj["metric"], str) or obj["metric"] not in METRICS):
        raise ProfileInputError("Expected the documented CoverWhy folded profile JSON schema")
    if metric is not None and metric != obj["metric"]:
        raise ProfileInputError("Selected metric conflicts with the JSON profile")
    if len(obj["stacks"]) > MAX_ROWS:
        raise ProfileInputError("Profile exceeds record limit")
    acc = _Accumulator()
    for row, item in enumerate(obj["stacks"], 1):
        if not isinstance(item, dict) or set(item) != {"frames", "weight"} or not isinstance(item["frames"], list):
            _fail(row, "expected an explicit frames list and weight")
        acc.add(item["frames"], item["weight"])
    return Profile(obj["metric"], acc.stacks, acc.rows, obj["complete"] and not partial, "json")


def parse_profile(raw: bytes, metric: Optional[str] = None, *, report_format: str = "auto",
                  partial: bool = False) -> Profile:
    if len(raw) > MAX_BYTES:
        raise ProfileInputError("Saved profile exceeds 8 MiB")
    if report_format == "auto":
        report_format = "json" if raw.lstrip().startswith(b"{") else "folded"
    if report_format == "json":
        return parse_json_profile(raw, metric, partial=partial)
    if report_format == "folded":
        return parse_folded(raw, _check_metric(metric), partial=partial)
    raise ProfileInputError("Unsupported saved profile format")


def _percent(weight: int, total: int) -> Optional[Fraction]:
    return 100 * Fraction(weight, total) if total else None


def _difference(base: Optional[Fraction], head: Optional[Fraction]) -> Optional[Fraction]:
    return head - base if base is not None and head is not None else None


def _decimal(value: Optional[Fraction]) -> Optional[str]:
    if value is None:
        return None
    with localcontext() as ctx:
        ctx.prec = 60
        number = Decimal(value.numerator) / Decimal(value.denominator)
        result = f"{number:.6f}"
        return "0.000000" if result == "-0.000000" else result


def _threshold(value: Optional[str], limit: int) -> Optional[Fraction]:
    if value is None:
        return None
    if not isinstance(value, str) or not _THRESHOLD.fullmatch(value):
        raise ProfileInputError("Threshold must be a bounded nonnegative decimal")
    number = Fraction(value)
    if number > limit:
        raise ProfileInputError("Threshold exceeds supported range")
    return number


def _frame_weights(profile: Profile) -> tuple[Counter[str], Counter[str]]:
    self_weights: Counter[str] = Counter()
    inclusive: Counter[str] = Counter()
    for stack, weight in profile.stacks.items():
        self_weights[stack[-1]] += weight
        for frame in set(stack):
            inclusive[frame] += weight
    return self_weights, inclusive


def _movement(before: int, after: int, total_before: int, total_after: int) -> tuple[dict[str, Any], Optional[Fraction]]:
    share_before = _percent(before, total_before)
    share_after = _percent(after, total_after)
    delta_share = _difference(share_before, share_after)
    evidence = {
        "baseline_weight": before, "candidate_weight": after, "weight_delta": after - before,
        "baseline_share_percent": _decimal(share_before), "candidate_share_percent": _decimal(share_after),
        "share_delta_pp": _decimal(delta_share),
    }
    return evidence, delta_share


def _snapshot(profile: Profile) -> dict[str, Any]:
    return {"format": profile.source_format, "total_recorded_weight": profile.total,
            "records": profile.rows, "unique_stacks": len(profile.stacks),
            "aggregated_duplicate_records": profile.rows - len(profile.stacks),
            "declared_complete": profile.complete}


def _advisory(scope: bool, metric: str, total_change: Optional[Fraction],
              share_growth: Optional[Fraction], total_limit: Optional[Fraction],
              share_limit: Optional[Fraction]) -> dict[str, Any]:
    def decision(value: Optional[Fraction], limit: Optional[Fraction], *, applicable: bool = True) -> dict[str, Any]:
        state = ("not_requested" if limit is None else "not_applicable" if not applicable
                 else "inconclusive" if not scope or value is None
                 else "review_requested" if value > limit else "within_selected_threshold")
        return {"status": state, "threshold": _decimal(limit), "observed_change": _decimal(value)}

    result = {
        "total_increase_percent": decision(total_change, total_limit, applicable=metric != "samples"),
        "max_stack_share_increase_pp": decision(share_growth, share_limit),
    }
    states = {entry["status"] for entry in result.values()}
    overall = ("review_requested" if "review_requested" in states else
               "inconclusive" if states.intersection({"inconclusive", "not_applicable"}) else
               "within_selected_threshold" if "within_selected_threshold" in states else "not_requested")
    return {"status": overall, **result, "gate": False}


def compare_profiles(base: Profile, candidate: Profile, *, attest_comparable_scope: bool = False,
                     total_increase_percent: Optional[str] = None,
                     stack_share_increase_pp: Optional[str] = None, top: int = 10,
                     show_frames: bool = False) -> dict[str, Any]:
    """Compare parsed profiles. Thresholds are advisory and never change exit status."""
    if base.metric != candidate.metric or base.metric not in METRICS:
        raise ProfileInputError("Profiles use different or unsupported metrics; do not compare unlike units")
    if type(top) is not int or not 1 <= top <= MAX_DETAILS:
        raise ProfileInputError("Detail count must be between 1 and 100")
    total_limit = _threshold(total_increase_percent, 1_000_000)
    share_limit = _threshold(stack_share_increase_pp, 100)
    btotal, ctotal = base.total, candidate.total
    comparable = attest_comparable_scope and base.complete and candidate.complete
    shares_defined = btotal > 0 and ctotal > 0

    bself, binc = _frame_weights(base)
    cself, cinc = _frame_weights(candidate)
    frames = sorted(binc.keys() | cinc.keys())
    aliases = {name: f"frame-{idx:06d}" for idx, name in enumerate(frames, 1)}
    frame_ranking: list[tuple[Fraction, int, str]] = []
    zero = Fraction(0)
    for name in frames:
        self_shift = _difference(_percent(bself[name], btotal), _percent(cself[name], ctotal))
        inc_shift = _difference(_percent(binc[name], btotal), _percent(cinc[name], ctotal))
        self_delta, inc_delta = cself[name] - bself[name], cinc[name] - binc[name]
        if self_delta or inc_delta or self_shift or inc_shift:
            frame_ranking.append((max(abs(self_shift if self_shift is not None else zero),
                                      abs(inc_shift if inc_shift is not None else zero)),
                                  max(abs(self_delta), abs(inc_delta)), name))
    frame_ranking.sort(key=lambda row: (-row[0], -row[1], row[2]))
    frame_rows = [
        {"frame_id": aliases[name], "self": _movement(bself[name], cself[name], btotal, ctotal)[0],
         "inclusive": _movement(binc[name], cinc[name], btotal, ctotal)[0]}
        for _, _, name in frame_ranking[:top]
    ]

    stack_ids = sorted(base.stacks.keys() | candidate.stacks.keys())
    growth: list[tuple[Fraction, int, tuple[str, ...], int]] = []
    weight_growth: list[tuple[Fraction, int, tuple[str, ...], int]] = []
    stack_ranking: list[tuple[Fraction, int, tuple[str, ...], int]] = []
    paired = newly = absent = 0
    max_growth: Optional[Fraction] = Fraction(0) if shares_defined else None
    # Rank exact share changes, then observed integer movement, never by rounded text.
    for index, stack in enumerate(stack_ids, 1):
        before, after = base.stacks.get(stack, 0), candidate.stacks.get(stack, 0)
        if before and after:
            paired += 1
        elif after:
            newly += 1
        else:
            absent += 1
        shift = _difference(_percent(before, btotal), _percent(after, ctotal))
        delta = after - before
        if shift is not None and max_growth is not None:
            max_growth = max(max_growth, shift)
        if delta or shift:
            stack_ranking.append((abs(shift if shift is not None else zero), abs(delta), stack, index))
        if (shift is not None and shift > 0) or (shift is None and delta > 0):
            growth.append((shift if shift is not None else zero, delta, stack, index))
        if delta > 0:
            weight_growth.append((shift if shift is not None else zero, delta, stack, index))
    stack_ranking.sort(key=lambda row: (-row[0], -row[1], row[2]))
    growth.sort(key=lambda row: (-row[0], -row[1], row[2]))
    weight_growth.sort(key=lambda row: (-row[1], -row[0], row[2]))

    used_names = {row[2] for row in frame_ranking[:top]}
    def stack_row(entry: tuple[Fraction, int, tuple[str, ...], int]) -> dict[str, Any]:
        _, _, stack, index = entry
        used_names.update(stack)
        before, after = base.stacks.get(stack, 0), candidate.stacks.get(stack, 0)
        evidence, _ = _movement(before, after, btotal, ctotal)
        return {"stack_id": f"stack-{index:06d}", "frames_root_to_leaf": [aliases[name] for name in stack],
                "observation": "paired" if before and after else "newly_observed" if after else "no_longer_observed",
                **evidence}

    stack_rows = [stack_row(entry) for entry in stack_ranking[:top]]
    hot_rows = [stack_row(entry) for entry in growth[:top]]
    weight_growth_rows = [stack_row(entry) for entry in weight_growth[:top]]
    total_change = 100 * Fraction(ctotal - btotal, btotal) if btotal else None
    advisory = _advisory(comparable, base.metric, total_change, max_growth, total_limit, share_limit)
    verdict = (
        "Scope inconclusive; observations only" if not comparable else
        "Review requested by selected advisory threshold" if advisory["status"] == "review_requested" else
        "Selected threshold evidence unavailable or inapplicable" if advisory["status"] == "inconclusive" else
        "Within selected applicable advisory thresholds; not a safety verdict" if advisory["status"] == "within_selected_threshold" else
        "Recorded profile change; no advisory threshold selected"
    )
    return {
        "schema_version": 1, "metric": base.metric, "metric_meaning": METRICS[base.metric],
        "baseline": _snapshot(base), "candidate": _snapshot(candidate),
        "total_weight_delta": ctotal - btotal, "total_weight_change_percent": _decimal(total_change),
        "comparison_scope": "caller_attested" if comparable else "inconclusive",
        "caller_scope_attestation": attest_comparable_scope, "shares_defined_for_both": shares_defined,
        "verdict": verdict,
        "frame_summary": {"baseline_frames": len(binc), "candidate_frames": len(cinc),
                          "changed_frames": len(frame_ranking), "detail_rows_omitted": max(0, len(frame_ranking) - top)},
        "frame_changes": frame_rows,
        "stack_summary": {"paired": paired, "newly_observed": newly, "no_longer_observed": absent,
                          "changed_stacks": len(stack_ranking), "detail_rows_omitted": max(0, len(stack_ranking) - top),
                          "hot_growth_rows_omitted": max(0, len(growth) - top),
                          "weight_growth_rows_omitted": max(0, len(weight_growth) - top),
                          "growth_basis": "share_delta_pp" if shares_defined else "observed_weight_delta_only"},
        "stack_changes": stack_rows, "hot_stack_growth": hot_rows,
        "stack_weight_growth": weight_growth_rows,
        "frame_catalog": ([{"frame_id": aliases[name], "frame": name} for name in sorted(used_names)]
                          if show_frames else []),
        "advisory": advisory,
        "notes": [_SCOPE_NOTE, _SHARE_NOTE, _FRAME_NOTE, _STACK_NOTE, _MEMORY_NOTE, _PRIVACY_NOTE,
                  "Percentages are rounded to six decimals for display; ordering and thresholds use exact ratios."],
    }


def render_text(report: dict[str, Any]) -> str:
    b, c = report["baseline"], report["candidate"]
    s, f = report["stack_summary"], report["frame_summary"]
    rows = [
        f"Profile comparison: {report['metric']} ({report['metric_meaning']})",
        report["verdict"],
        f"Recorded weight: {b['total_recorded_weight']} -> {c['total_recorded_weight']} "
        f"(delta {report['total_weight_delta']:+d})",
        f"Unique stacks: {b['unique_stacks']} -> {c['unique_stacks']}; "
        f"{s['newly_observed']} newly observed; {s['no_longer_observed']} no longer observed",
        f"Frames with changed weight/share: {f['changed_frames']}; detail rows omitted: {f['detail_rows_omitted']}",
        "Hot stacks (observed share increases; weight only if shares unavailable):",
    ]
    for row in report["hot_stack_growth"]:
        rows.append(f"  {row['stack_id']} {';'.join(row['frames_root_to_leaf'])} "
                    f"{row['baseline_weight']} -> {row['candidate_weight']} "
                    f"(share change pp {row['share_delta_pp']}; {row['observation']})")
    rows.append(f"  Omitted hot-growth rows: {s['hot_growth_rows_omitted']}")
    rows.append("Largest recorded weight increases (sample counts are not elapsed time):")
    for row in report["stack_weight_growth"]:
        rows.append(f"  {row['stack_id']} {';'.join(row['frames_root_to_leaf'])} "
                    f"{row['baseline_weight']} -> {row['candidate_weight']} "
                    f"(weight change {row['weight_delta']:+d}; {row['observation']})")
    rows.append(f"  Omitted weight-growth rows: {s['weight_growth_rows_omitted']}")
    rows.append("Largest frame changes (self / inclusive):")
    for row in report["frame_changes"]:
        self_evidence, inc = row["self"], row["inclusive"]
        rows.append(f"  {row['frame_id']} self {self_evidence['baseline_weight']} -> "
                    f"{self_evidence['candidate_weight']} ({self_evidence['share_delta_pp']}pp); "
                    f"inclusive {inc['baseline_weight']} -> {inc['candidate_weight']} ({inc['share_delta_pp']}pp)")
    rows.append("Largest exact stack movements (including drops):")
    for row in report["stack_changes"]:
        rows.append(f"  {row['stack_id']} {';'.join(row['frames_root_to_leaf'])} "
                    f"{row['baseline_weight']} -> {row['candidate_weight']} "
                    f"(share change pp {row['share_delta_pp']}; {row['observation']})")
    rows.append(f"  Omitted stack-change rows: {s['detail_rows_omitted']}")
    rows.append(f"Advisory: {report['advisory']['status']}; no gate")
    for key in ("total_increase_percent", "max_stack_share_increase_pp"):
        decision = report["advisory"][key]
        if decision["status"] != "not_requested":
            rows.append(f"  {key}: {decision['status']}; recorded change {decision['observed_change']}; "
                        f"threshold {decision['threshold']}")
    if report["frame_catalog"]:
        rows.append("Explicitly requested original frame names (private):")
        for item in report["frame_catalog"]:
            rows.append(f"  {item['frame_id']} {json.dumps(item['frame'], ensure_ascii=True)}")
    rows.extend(f"Note: {note}" for note in report["notes"])
    return "\n".join(rows) + "\n"


def _stdout_is_pipe() -> bool:
    try:
        return stat.S_ISFIFO(os.fstat(sys.stdout.fileno()).st_mode)
    except (AttributeError, OSError, ValueError):
        return False


def _discard_failed_stdout() -> None:
    old = sys.stdout
    sink = open(os.devnull, "w", encoding="utf-8")
    with contextlib.suppress(AttributeError, OSError, ValueError):
        os.dup2(sink.fileno(), old.fileno())
    with contextlib.suppress(OSError, ValueError):
        old.flush()
    sys.stdout = sink
    if sys.__stdout__ is old:
        sys.__stdout__ = sink  # type: ignore[misc]  # replace failed stream before shutdown
    with contextlib.suppress(OSError, ValueError):
        old.close()


def _broken_stdout_error(error: OSError, pipe: bool) -> bool:
    return (isinstance(error, BrokenPipeError) or error.errno == errno.EPIPE
            or os.name == "nt" and pipe and (
                error.errno == errno.EINVAL or getattr(error, "winerror", None) in (109, 232, 233)))


def main(argv: Optional[list[str]] = None) -> int:
    parser = _Arguments(description=__doc__)
    parser.add_argument("baseline")
    parser.add_argument("candidate")
    parser.add_argument("--metric", choices=list(METRICS), help="Required for folded text; JSON specifies its own")
    parser.add_argument("--format", choices=("auto", "folded", "json"), default="auto")
    parser.add_argument("--baseline-partial", action="store_true")
    parser.add_argument("--candidate-partial", action="store_true")
    parser.add_argument("--attest-comparable-scope", action="store_true",
                        help="Caller attests comparable workload, collection/exposure, units and identity scope")
    parser.add_argument("--total-increase-percent", help="Optional advisory percentage, not a gate")
    parser.add_argument("--stack-share-increase-pp", help="Optional largest stack share increase advisory, not a gate")
    parser.add_argument("--top", type=int, default=10, help="Rows per detail ranking (1-100)")
    parser.add_argument("--show-frames", action="store_true", help="Opt in to private frame names")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        base = parse_profile(read_saved(args.baseline), args.metric, report_format=args.format,
                             partial=args.baseline_partial)
        candidate = parse_profile(read_saved(args.candidate), args.metric, report_format=args.format,
                                  partial=args.candidate_partial)
        report = compare_profiles(base, candidate, attest_comparable_scope=args.attest_comparable_scope,
                                  total_increase_percent=args.total_increase_percent,
                                  stack_share_increase_pp=args.stack_share_increase_pp,
                                  top=args.top, show_frames=args.show_frames)
    except ProfileInputError as error:
        if args.json:
            output = json.dumps({"status": "inconclusive", "error": str(error)}, ensure_ascii=True) + "\n"
        else:
            print(f"Profile comparison unavailable: {error}", file=sys.stderr)
            return 2
        code = 2
    else:
        output = json.dumps(report, ensure_ascii=True, indent=2) + "\n" if args.json else render_text(report)
        code = 0
    pipe = _stdout_is_pipe()
    try:
        sys.stdout.write(output)
        sys.stdout.flush()
    except OSError as error:
        if _broken_stdout_error(error, pipe):
            _discard_failed_stdout()
            return code
        _discard_failed_stdout()
        print("Could not write profile comparison", file=sys.stderr)
        return 2
    return code


if __name__ == "__main__":
    raise SystemExit(main())
