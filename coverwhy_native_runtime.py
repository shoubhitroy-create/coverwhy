"""Offline diagnostics from explicitly saved native runtime evidence.

No report path, PID, address, descriptor annotation, command, payload, mount
source or core pattern is emitted. None of these observations is a gate.
"""
from __future__ import annotations

from collections import Counter, defaultdict
import json
import posixpath
import re
import sys
from typing import Any, Callable, Iterable, Optional

from coverwhy_evidence_io import (
    EvidenceArgumentParser, EvidenceIOError, emit_stdout, read_selected_bytes,
)

LIMIT = 4 * 1024 * 1024
LINE_LIMIT = 8192
ROW_LIMIT = 100_000
U64 = (1 << 64) - 1
MAX_SAFE_INTEGER = (1 << 53) - 1
ERROR = "Invalid or unsupported saved runtime evidence."
ERRORS = frozenset({
    "EACCES", "EAGAIN", "EBADF", "EBUSY", "ECHILD", "EEXIST", "EFBIG", "EINTR",
    "EINVAL", "EIO", "EISDIR", "EMFILE", "ENFILE", "ENOENT", "ENOMEM", "ENOSPC",
    "ENOTDIR", "ENOSYS", "ENOTSUP", "EPERM", "EPIPE", "EROFS", "ESPIPE",
    "EXDEV", "ETIMEDOUT", "ELOOP", "ENAMETOOLONG", "EOPNOTSUPP",
})



class Invalid(ValueError):
    """Fixed public error; never include native record text."""


def bad() -> Invalid:
    return Invalid(ERROR)


def decimal(value: str, maximum: int = U64) -> int:
    if not re.fullmatch(r"[0-9]{1,20}", value):
        raise bad()
    number = int(value)
    if number > maximum:
        raise bad()
    return number


def hexadecimal(value: str) -> int:
    if not re.fullmatch(r"[0-9A-Fa-f]{1,16}", value):
        raise bad()
    return int(value, 16)


def records(raw: bytes) -> list[str]:
    if not raw or len(raw) > LIMIT or b"\0" in raw:
        raise bad()
    text = raw.decode("utf-8", errors="strict")
    if any(ord(c) < 32 and c not in "\n\r\t" for c in text):
        raise bad()
    # Native examples do not contain literal line terminators in fields.
    rows = text.split("\n")
    if rows[-1] == "":
        rows.pop()
    rows = [row[:-1] if row.endswith("\r") else row for row in rows]
    if any("\r" in row for row in rows):
        raise bad()
    if not rows or len(rows) > ROW_LIMIT or any(len(row) > LINE_LIMIT for row in rows):
        raise bad()
    return rows


def status_fields(raw: bytes, known: set[str]) -> dict[str, str]:
    fields: dict[str, str] = {}
    for row in records(raw):
        key, sep, val = row.partition(":")
        if sep and key in known:
            if key in fields:
                raise bad()
            fields[key] = val.strip()
    if not fields:
        raise bad()
    return fields


def bits(mask: int) -> list[int]:
    return [number for number in range(64) if mask & (1 << number)]


def lossless(value: Any) -> Any:
    """Preserve integer facts across conventional JSON/JavaScript consumers."""
    if type(value) is int and abs(value) > MAX_SAFE_INTEGER:
        return str(value)
    if isinstance(value, dict):
        return {k: lossless(v) for k, v in value.items()}
    if isinstance(value, list):
        return [lossless(v) for v in value]
    return value


def base(route: str, **metrics: Any) -> dict[str, Any]:
    return {"schema": "coverwhy-native-runtime-v1", "workflow": route,
            "advisory_only": True, **metrics}


def signals(raw: bytes) -> dict[str, Any]:
    """Linux proc task status: private versus shared pending mask on this thread."""
    required = {"SigPnd", "ShdPnd", "SigBlk", "SigIgn", "SigCgt"}
    vals = {k: hexadecimal(v) for k, v in status_fields(raw, required).items()}
    def signal_numbers(mask: int) -> list[int]:
        return [b + 1 for b in bits(mask)]
    blk, pending, shared = vals.get("SigBlk"), vals.get("SigPnd"), vals.get("ShdPnd")
    ign, cgt = vals.get("SigIgn"), vals.get("SigCgt")
    contradictions = bool(ign is not None and cgt is not None and ign & cgt)
    # SIGKILL and SIGSTOP cannot be blocked, caught or ignored on Linux.
    # Their signal numbers differ on some architectures; do not hard-code them.
    return base("signal-delivery-evidence",
                evidence="observed" if required == vals.keys() and not contradictions else "inconclusive",
                missing_fields=sorted(required - vals.keys()),
                disposition_mask_conflict=contradictions,
                private_pending_signals=None if pending is None else signal_numbers(pending),
                shared_pending_signals=None if shared is None else signal_numbers(shared),
                private_pending_blocked_here=None if pending is None or blk is None else signal_numbers(pending & blk),
                shared_pending_blocked_here=None if shared is None or blk is None else signal_numbers(shared & blk),
                blocked_signals=None if blk is None else signal_numbers(blk),
                ignored_signals=None if ign is None else signal_numbers(ign),
                caught_signals=None if cgt is None else signal_numbers(cgt),
                limitation="A task snapshot does not establish delivery history or blocking by every thread.")


def capabilities(raw: bytes, requirements: Iterable[int]) -> dict[str, Any]:
    masks = {"CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb"}
    simple = {"NoNewPrivs", "Seccomp", "Seccomp_filters"}
    fields = status_fields(raw, masks | simple)
    vals = {k: hexadecimal(v) for k, v in fields.items() if k in masks}
    nums = {k: decimal(v) for k, v in fields.items() if k in simple}
    if nums.get("NoNewPrivs", 0) not in (0, 1) or nums.get("Seccomp", 0) not in (0, 1, 2):
        raise bad()
    req = sorted(set(requirements))
    if not req or any(type(x) is not int or not 0 <= x <= 63 for x in req):
        raise bad()
    eff, prm, inh, amb = (vals.get(k) for k in ("CapEff", "CapPrm", "CapInh", "CapAmb"))
    inconsistent = (
        eff is not None and prm is not None and bool(eff & ~prm)
        or amb is not None and prm is not None and bool(amb & ~prm)
        or amb is not None and inh is not None and bool(amb & ~inh)
    )
    return base("effective-capability-contract",
                evidence="observed" if "CapEff" in vals and not inconsistent else "inconclusive",
                required_capability_bits=req,
                required_bits_absent_from_effective=None if eff is None or inconsistent else [x for x in req if not eff & (1 << x)],
                required_bits_present_in_effective=None if eff is None or inconsistent else [x for x in req if eff & (1 << x)],
                effective_bit_count=None if eff is None else len(bits(eff)),
                permitted_bit_count=None if prm is None else len(bits(prm)),
                bounding_bit_count=None if "CapBnd" not in vals else len(bits(vals["CapBnd"])),
                ambient_bit_count=None if amb is None else len(bits(amb)),
                missing_masks=sorted(masks - vals.keys()), mask_inconsistency=inconsistent,
                no_new_privileges=nums.get("NoNewPrivs"), seccomp_mode=nums.get("Seccomp"),
                seccomp_filter_count=nums.get("Seccomp_filters"),
                limitation="These are observed kernel bit sets, not proof an operation is authorized; namespaces, resources and policy matter.")


def native_mount_path(value: str) -> str:
    if not value.startswith("/") or re.search(r"\\(?!040|011|012|134)", value):
        raise bad()
    decoded = re.sub(r"\\(040|011|012|134)", lambda m: chr(int(m[1], 8)), value)
    if any(x in (".", "..") for x in decoded.split("/")) or "//" in decoded:
        raise bad()
    return decoded


def mount_topology(raw: bytes, selected: Optional[str], complete: bool) -> dict[str, Any]:
    nodes: dict[int, tuple[int, str]] = {}
    groups: dict[str, list[int]] = defaultdict(list)
    for line in records(raw):
        left, sep, right = line.partition(" - ")
        fields = left.split()
        tail = right.split()
        if not sep or len(fields) < 6 or len(tail) != 3 or not re.fullmatch(r"\d{1,10}:\d{1,10}", fields[2]):
            raise bad()
        mount_id, parent = decimal(fields[0]), decimal(fields[1])
        if not mount_id or not parent or mount_id in nodes:
            raise bad()
        native_mount_path(fields[3])
        point = native_mount_path(fields[4])
        nodes[mount_id] = (parent, point)
        groups[point].append(mount_id)
    # An absent parent is legitimate outside the process root. A self-parent
    # (e.g. root) is kept as a root, not an alleged cycle.
    finished: set[int] = set()
    cycles = 0
    for ident in nodes:
        path: set[int] = set()
        cursor = ident
        while cursor in nodes and cursor not in finished and cursor not in path:
            path.add(cursor)
            parent = nodes[cursor][0]
            if parent == cursor:
                break
            cursor = parent
        else:
            if cursor in path:
                cycles += 1
        finished.update(path)
    stacks: list[dict[str, Any]] = []
    count = 0
    for slot, (_point, members) in enumerate(groups.items(), 1):
        if len(members) > 1:
            member_set = set(members)
            count += 1
            if len(stacks) < 200:
                stacks.append({"mountpoint_slot": slot, "record_count": len(members),
                               "same_literal_parent_links": sum(nodes[i][0] in member_set and nodes[i][0] != i for i in members)})
    chosen: Optional[dict[str, int]] = None
    if selected is not None:
        if (not selected.startswith("/") or "//" in selected
                or any(part in (".", "..") for part in selected.split("/"))
                or len(selected) > 4096 or any(ord(c) < 32 for c in selected)):
            raise bad()
        chosen = {"matching_literal_mountpoint_records": len(groups.get(selected, [])),
                  "literal_ancestor_mountpoints_observed": sum(selected == p or selected.startswith(p.rstrip("/") + "/") for p in groups)}
    return base("mount-visibility-topology",
                evidence="observed" if complete and not cycles else "inconclusive",
                mount_record_count=len(nodes), repeated_literal_mountpoint_count=count,
                repeated_mountpoint_rows=stacks, repeated_rows_limited=count > len(stacks),
                non_self_parent_ids_outside_snapshot=sum(parent not in nodes for parent, _ in nodes.values()),
                observed_parent_cycles=cycles, selected_literal_path=chosen,
                limitation="Equal mount-point spellings and parent links are recorded topology, not proof of effective path resolution or mount propagation.")


def raw_core_limit(raw: bytes) -> dict[str, tuple[Optional[int], Optional[int]]]:
    out: dict[str, tuple[Optional[int], Optional[int]]] = {}
    for line in records(raw):
        match = re.fullmatch(r"(Max core file size|Max file size)\s+(\S+)\s+(\S+)\s+bytes\s*", line)
        if match:
            key, a, b = match.groups()
            if key in out:
                raise bad()
            soft, hard = [None if value == "unlimited" else decimal(value) for value in (a, b)]
            if soft is None and hard is not None or soft is not None and hard is not None and soft > hard:
                raise bad()
            out[key] = soft, hard
        elif line.startswith(("Max core file size", "Max file size")):
            raise bad()
    return out


def core_collection(limits: bytes, pattern_raw: bytes) -> dict[str, Any]:
    vals = raw_core_limit(limits)
    if len(pattern_raw) > 4096 or b"\0" in pattern_raw:
        raise bad()
    pattern = pattern_raw.decode("utf-8", errors="strict")
    if pattern.endswith("\n"):
        pattern = pattern[:-1]
    if "\n" in pattern or "\r" in pattern or any(ord(c) < 32 and c != "\t" for c in pattern):
        raise bad()
    mode = "pipe" if pattern.startswith("|") else ("file_pattern" if pattern else "empty_pattern")
    limits_seen = "Max core file size" in vals
    size_seen = "Max file size" in vals
    core = vals.get("Max core file size", (None, None))[0]
    fsize = vals.get("Max file size", (None, None))[0]
    return base("core-collection-restrictions",
                evidence="observed" if limits_seen and size_seen and mode != "empty_pattern" else "inconclusive",
                configured_pattern_type=mode, core_limit_recorded=limits_seen,
                core_soft_limit_bytes=core, core_soft_limit_unlimited=core is None if limits_seen else None,
                file_size_limit_recorded=size_seen, file_size_soft_limit_bytes=fsize,
                zero_soft_core_limit_for_file_pattern=None if not limits_seen or mode != "file_pattern" else core == 0,
                zero_soft_file_size_limit_for_file_pattern=None if not size_seen or mode != "file_pattern" else fsize == 0,
                limitation="For pipe handlers the usual RLIMIT_CORE file-size limit is not a collection verdict. Missing limits, handler policy and crash conditions are unverified.")


def address_aperture(raw: bytes, start: int, end: int, wanted: int, complete: bool) -> dict[str, Any]:
    if any(type(x) is not int for x in (start, end, wanted)) or not 0 <= start < end <= U64 or not 0 < wanted <= U64:
        raise bad()
    intervals = []
    prev_end = 0
    for row in records(raw):
        match = re.fullmatch(r"([0-9A-Fa-f]{1,16})-([0-9A-Fa-f]{1,16}) ([r-][w-][x-][ps]) ([0-9A-Fa-f]{1,16}) [0-9A-Fa-f]{1,8}:[0-9A-Fa-f]{1,8} +([0-9]{1,20})(?: +.*)?", row)
        if not match:
            raise bad()
        a, b = hexadecimal(match[1]), hexadecimal(match[2])
        decimal(match[5])
        if a >= b or a < prev_end:
            raise bad()
        prev_end = b
        if max(a, start) < min(b, end):
            intervals.append((max(a, start), min(b, end)))
    cursor = start
    largest = 0
    holes = 0
    measured_mapped = 0
    for a, b in intervals:
        if a > cursor:
            holes += 1
            largest = max(largest, a - cursor)
        measured_mapped += b - a
        cursor = b
    if cursor < end:
        holes += 1
        largest = max(largest, end - cursor)
    return base("virtual-address-aperture",
                evidence="observed" if complete else "inconclusive",
                aperture_bytes=end - start, requested_contiguous_bytes=wanted,
                observed_mapped_bytes=measured_mapped, observed_mapping_count=len(intervals),
                unmapped_in_complete_list_bytes=end - start - measured_mapped if complete else None,
                largest_gap_in_complete_list_bytes=largest if complete else None,
                gap_count=holes if complete else None,
                requested_size_fits_observed_gap=largest >= wanted if complete else None,
                limitation="A gap in the supplied address aperture is not guaranteed allocatable; address policy, alignment, races and resource limits are unverified.")


def no_duplicate_json_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, val in pairs:
        if key in out:
            raise bad()
        out[key] = val
    return out


def sqlite_wal(raw: bytes) -> dict[str, Any]:
    # Native sqlite CLI .mode json wraps one result row in an array;
    # sqlite3.Cursor.description supplies the same three column names.
    if not raw or len(raw) > 8192:
        raise bad()
    def native_integer(val: str) -> int:
        return -1 if val == "-1" else decimal(val, 2**31 - 1)
    def reject_number(_value: str) -> Any:
        raise bad()
    obj = json.loads(raw.decode("utf-8", errors="strict"), object_pairs_hook=no_duplicate_json_pairs,
                     parse_int=native_integer, parse_float=reject_number, parse_constant=reject_number)
    if isinstance(obj, list) and len(obj) == 1:
        obj = obj[0]
    if not isinstance(obj, dict) or set(obj) != {"busy", "log", "checkpointed"}:
        raise bad()
    busy, total, done = (obj[k] for k in ("busy", "log", "checkpointed"))
    if any(type(x) is not int for x in (busy, total, done)) or busy not in (0, 1):
        raise bad()
    unknown = total == -1 and done == -1
    if not unknown and not 0 <= done <= total:
        raise bad()
    return base("sqlite-wal-checkpoint-progress",
                evidence="inconclusive" if unknown else "observed",
                checkpoint_busy_recorded=bool(busy),
                frames_in_log=None if unknown else total,
                frames_checkpointed=None if unknown else done,
                frames_not_recorded_checkpointed=None if unknown else total - done,
                remaining_frames_observed=None if unknown else done < total,
                limitation="A nonzero frame difference does not prove a particular blocker, active reader, growth rate or on-disk WAL file size. The analyzer executes no checkpoint.")

# Narrow strace (Linux) save formats. No -tt, -T, -ff or multiline/resume
# pairing is inferred, and no escaped/truncated pathname is decoded.
PREFIX = re.compile(r"(?:(\d{1,10})\s+)?(.*)")
PATH = r'"([^"\\\r\n]{1,4096})"'
FLAGS = r"(?:[A-Z][A-Z0-9_]*|[0-9]+)(?:\|(?:[A-Z][A-Z0-9_]*|[0-9]+))*"
RESULT = r"\s+=\s+(?:(\d{1,20})|-1 ([A-Z][A-Z0-9_]{0,30}) \([^\r\n]*\))"
EXIT = re.compile(r"\+\+\+ exited with (\d{1,3}) \+\+\+")
KILLED = re.compile(r"\+\+\+ killed by (SIG[A-Z0-9_]{1,30})(?: \(core dumped\))? \+\+\+")
SIGNAL_ROW = re.compile(r"--- SIG[A-Z0-9_]{1,30} (?:\{[^\r\n]*\} )?---")
OPEN = re.compile(r"open\(" + PATH + r", " + FLAGS + r"(?:, 0[0-7]{1,7})?\)" + RESULT)
OPENAT = re.compile(r"openat\((AT_FDCWD|\d{1,10}), " + PATH + r", " + FLAGS + r"(?:, 0[0-7]{1,7})?\)" + RESULT)
BUFFER = r'(?:"(?:[^"\\\r\n]|\\[^\r\n])*"(?:\.\.\.)?|0x[0-9A-Fa-f]{1,16}|NULL)'
IO = re.compile(r"(read|write)\((\d{1,10}), " + BUFFER + r", (\d{1,20})\)" + RESULT)
WAIT4 = re.compile(
    r"wait4\((-?\d{1,10}), (?:\[\{(?:(WIFEXITED\(s\) && WEXITSTATUS\(s\) == (\d{1,3}))"
    r"|(WIFSIGNALED\(s\) && WTERMSIG\(s\) == (SIG[A-Z0-9_]{1,30})(?: && WCOREDUMP\(s\))?))\}\]"
    r"|NULL|0x[0-9A-Fa-f]{1,16}|\[\]), " + FLAGS + r", NULL\)" + RESULT
)
SYNC = re.compile(r"(fsync|fdatasync)\((\d{1,10})<([^<>\r\n]{1,4096})>\)" + RESULT)
RENAME = re.compile(r"rename\(" + PATH + r", " + PATH + r"\)" + RESULT)
RENAMEAT = re.compile(r"renameat\((?:AT_FDCWD|\d{1,10}), " + PATH + r", (?:AT_FDCWD|\d{1,10}), " + PATH + r"\)" + RESULT)


def trace_rows(raw: bytes) -> list[tuple[Optional[int], str]]:
    out: list[tuple[Optional[int], str]] = []
    for row in records(raw):
        if not row.strip():
            continue
        match = PREFIX.fullmatch(row.strip())
        if not match:
            raise bad()
        out.append((decimal(match[1], 2**31 - 1) if match[1] else None, match[2]))
    if not out or any(pid == 0 for pid, _ in out):
        raise bad()
    return out


def ancillary(row: str) -> bool:
    return bool(EXIT.fullmatch(row) or KILLED.fullmatch(row) or SIGNAL_ROW.fullmatch(row))


def error_category(value: Optional[str]) -> str:
    return value if value is not None and value in ERRORS else "other_recorded_errno"


def trace_base(route: str, rows: list[tuple[Optional[int], str]], matched: int,
               unsupported: int, complete: bool, **extra: Any) -> dict[str, Any]:
    mixed_pids = any(pid is None for pid, _ in rows) and any(pid is not None for pid, _ in rows)
    return base(route, evidence="observed" if complete and matched and not unsupported and not mixed_pids else "inconclusive",
                caller_attests_complete_capture=complete, supported_call_records=matched,
                unsupported_records=unsupported, mixed_pid_prefixes=mixed_pids, **extra)


def open_lookup(raw: bytes, complete: bool) -> dict[str, Any]:
    rows = trace_rows(raw)
    groups: dict[tuple[Optional[int], str, str], list[int]] = {}
    error_counts: Counter[str] = Counter()
    matched = unsupported = absolute = relative_cwd = relative_dirfd = successes = failures = 0
    for pid, row in rows:
        direct, at = OPEN.fullmatch(row), OPENAT.fullmatch(row)
        if direct:
            path, returned, err = direct.groups()
            dirfd = "AT_FDCWD"
        elif at:
            dirfd, path, returned, err = at.groups()
        elif ancillary(row):
            continue
        else:
            unsupported += 1
            continue
        if returned is not None:
            decimal(returned, 2**31 - 1)
        matched += 1
        if path.startswith("/"):
            context = "absolute_literal"
            absolute += 1
        elif dirfd == "AT_FDCWD":
            context = "relative_cwd_unresolved"
            relative_cwd += 1
        else:
            context = "relative_dirfd_unresolved"
            relative_dirfd += 1
        # Retain only spelling + displayed PID/dirfd context; a relative path
        # has no resolved identity. Do not infer a search-path contract.
        key = (pid, context if context == "absolute_literal" else context + ":" + dirfd, path)
        vals = groups.setdefault(key, [0, 0, 0])
        if err is None:
            successes += 1
            vals[0] += 1
            if vals[1]:
                vals[2] += 1
        else:
            failures += 1
            vals[1] += 1
            error_counts[error_category(err)] += 1
    candidates = []
    ranked = sorted(enumerate(groups.items(), 1), key=lambda x: (-x[1][1][1], x[0]))
    for slot, ((_, context, _), counts) in ranked[:200]:
        candidates.append({"literal_candidate_slot": slot, "context": context.split(":")[0],
                           "successful_calls": counts[0], "failed_calls": counts[1],
                           "successes_after_earlier_failures_same_recorded_spelling": counts[2]})
    return trace_base("open-lookup-attempts", rows, matched, unsupported, complete,
                      successful_open_calls=successes, failed_open_calls=failures,
                      absolute_literal_calls=absolute, unresolved_cwd_relative_calls=relative_cwd,
                      unresolved_dirfd_relative_calls=relative_dirfd,
                      failure_categories=dict(sorted(error_counts.items())),
                      literal_candidate_groups=len(groups), candidate_rows=candidates,
                      candidate_rows_limited=len(groups) > len(candidates),
                      limitation="Literal path/descriptor spellings are not file identity, and a later successful open does not prove an earlier failure was recovered.")


def partial_io(raw: bytes, complete: bool) -> dict[str, Any]:
    rows = trace_rows(raw)
    totals = {name: {"positive_complete_calls": 0, "positive_short_calls": 0, "zero_return_calls": 0,
                     "error_calls": 0, "zero_requested_zero_returns": 0,
                     "requested_bytes_in_positive_short_calls": 0,
                     "returned_bytes_in_positive_short_calls": 0} for name in ("read", "write")}
    matched = unsupported = 0
    for _pid, row in rows:
        match = IO.fullmatch(row)
        if not match:
            if not ancillary(row):
                unsupported += 1
            continue
        kind, _fd, requested, returned, err = match.groups()
        requested_int = decimal(requested)
        matched += 1
        t = totals[kind]
        if err is not None:
            t["error_calls"] += 1
            continue
        assert returned is not None
        got = decimal(returned)
        if got > requested_int:
            raise bad()
        if got == 0:
            t["zero_return_calls"] += 1
            if requested_int == 0:
                t["zero_requested_zero_returns"] += 1
        elif got == requested_int:
            t["positive_complete_calls"] += 1
        else:
            t["positive_short_calls"] += 1
            t["requested_bytes_in_positive_short_calls"] += requested_int
            t["returned_bytes_in_positive_short_calls"] += got
    return trace_base("positive-short-io", rows, matched, unsupported, complete,
                      per_operation=totals,
                      limitation="A positive short call or zero read can be normal; no retry matching, payload-loss, stream-integrity or complete-transfer conclusion follows.")


def child_termination(raw: bytes, complete: bool) -> dict[str, Any]:
    rows = trace_rows(raw)
    parents: dict[Optional[int], dict[str, int]] = defaultdict(lambda: {
        "nonzero_child_exit_waits": 0, "zero_child_exit_waits": 0,
        "signaled_child_waits": 0, "unknown_status_positive_waits": 0,
        "wait_errors": 0, "no_child_ready_waits": 0})
    terminal: dict[Optional[int], list[tuple[int, str]]] = defaultdict(list)
    last_wait: dict[Optional[int], int] = {}
    matched = unsupported = 0
    for index, (pid, row) in enumerate(rows):
        if (done := EXIT.fullmatch(row)) is not None:
            code = decimal(done[1], 255)
            if len(terminal[pid]) < 2:
                terminal[pid].append((index, "zero_exit" if code == 0 else "nonzero_exit"))
            continue
        if KILLED.fullmatch(row):
            if len(terminal[pid]) < 2:
                terminal[pid].append((index, "signal_termination"))
            continue
        if SIGNAL_ROW.fullmatch(row):
            continue
        observed = WAIT4.fullmatch(row)
        if not observed:
            unsupported += 1
            continue
        _arg, _exit_kind, code_text, _signal_kind, sig_text, returned, error = observed.groups()
        matched += 1
        counts = parents[pid]
        last_wait[pid] = index
        if error is not None:
            counts["wait_errors"] += 1
            continue
        assert returned is not None
        child = decimal(returned, 2**31 - 1)
        if child == 0:
            counts["no_child_ready_waits"] += 1
        elif code_text is not None:
            code = decimal(code_text, 255)
            counts["nonzero_child_exit_waits" if code else "zero_child_exit_waits"] += 1
        elif sig_text is not None:
            counts["signaled_child_waits"] += 1
        else:
            counts["unknown_status_positive_waits"] += 1
    summaries: list[dict[str, Any]] = []
    concerning = 0
    unknown_terminal = 0
    unknown_waits = 0
    mixed = any(pid is None for pid, _ in rows) and any(pid is not None for pid, _ in rows)
    for slot, (pid, counts) in enumerate(parents.items(), 1):
        outcomes = terminal.get(pid, [])
        result = outcomes[0][1] if len(outcomes) == 1 and not mixed and outcomes[0][0] > last_wait[pid] else "unknown_or_ambiguous"
        concerning += int(result == "zero_exit" and bool(counts["nonzero_child_exit_waits"] or counts["signaled_child_waits"]))
        unknown_terminal += int(result == "unknown_or_ambiguous")
        unknown_waits += counts["unknown_status_positive_waits"]
        if len(summaries) < 200:
            summaries.append({"parent_record_slot": slot, "observed_parent_terminal_category": result, **counts})
    report = trace_base("child-wait-terminal-evidence", rows, matched, unsupported, complete,
                        parent_record_groups=len(parents), parent_rows=summaries,
                        parent_rows_limited=len(parents) > len(summaries),
                        parent_groups_without_unambiguous_later_terminal=unknown_terminal,
                        unknown_positive_wait_status_records=unknown_waits,
                        zero_exit_parent_groups_with_recorded_failed_child_wait=concerning if not mixed else None,
                        limitation="A single-capture displayed parent ID and decoded wait result are observations, not proof that the parent wrongly ignored a required child. PID reuse, omitted wait records and capture scope may prevent identity matching.")
    if unknown_terminal or unknown_waits:
        report["evidence"] = "inconclusive"
    return report


def absolute_trace_path(path: str) -> bool:
    return (path.startswith("/") and "\\" not in path and not path.endswith(" (deleted)")
            and "//" not in path and not any(part in (".", "..") for part in path.split("/"))
            and all(32 <= ord(c) < 127 for c in path))


def durability(raw: bytes, complete: bool) -> dict[str, Any]:
    import bisect
    rows = trace_rows(raw)
    syncs: dict[tuple[Optional[int], str], list[int]] = defaultdict(list)
    full_syncs: dict[tuple[Optional[int], str], list[int]] = defaultdict(list)
    renames: list[tuple[int, Optional[int], str, str, Optional[bool]]] = []
    last_rename: dict[tuple[Optional[int], str], int] = {}
    failed_syncs = failed_renames = unsupported = matched = 0
    for index, (pid, row) in enumerate(rows):
        sync = SYNC.fullmatch(row)
        if sync:
            kind, fd, path, returned, error = sync.groups()
            decimal(fd, 2**31 - 1)
            if not absolute_trace_path(path):
                unsupported += 1
                continue
            matched += 1
            if error is not None:
                failed_syncs += 1
            elif returned == "0":
                syncs[(pid, path)].append(index)
                if kind == "fsync":
                    full_syncs[(pid, path)].append(index)
            else:
                raise bad()
            continue
        renamed = RENAME.fullmatch(row) or RENAMEAT.fullmatch(row)
        if renamed:
            source, target, returned, error = renamed.groups()
            if not absolute_trace_path(source) or not absolute_trace_path(target):
                unsupported += 1
                continue
            matched += 1
            if error is not None:
                failed_renames += 1
            elif returned == "0":
                source_key, target_key = (pid, source), (pid, target)
                earlier = syncs.get(source_key, [])
                after = last_rename.get(source_key, -1)
                observed = bool(earlier and earlier[-1] > after)
                renames.append((index, pid, source, target, observed))
                last_rename[source_key] = last_rename[target_key] = index
            else:
                raise bad()
            continue
        if not ancillary(row):
            unsupported += 1
    rename_rows: list[dict[str, Any]] = []
    before_count = all_dir_count = both_count = 0
    mixed = any(pid is None for pid, _ in rows) and any(pid is not None for pid, _ in rows)
    comparable = complete and not unsupported and not mixed
    # Positives are literal observed associations; absences are unknown when
    # capture is partial and even complete trace does not establish file identity.
    for slot, (index, pid, source, target, before) in enumerate(renames, 1):
        dirs = sorted({posixpath.dirname(source), posixpath.dirname(target)})
        after_dir = []
        for directory in dirs:
            observed_positions = full_syncs.get((pid, directory), [])
            after_dir.append(bisect.bisect_right(observed_positions, index) < len(observed_positions))
        all_after = all(after_dir)
        before_count += int(bool(before))
        all_dir_count += int(all_after)
        both_count += int(bool(before) and all_after)
        if len(rename_rows) < 200:
            rename_rows.append({"rename_record_slot": slot,
                                "distinct_literal_parent_directories": len(dirs),
                                "earlier_successful_sync_with_source_annotation": (None if mixed else True if before else False if comparable else None),
                                "later_successful_fsync_parent_annotation_count": None if mixed else sum(after_dir),
                                "all_literal_parents_have_later_fsync": None if mixed else True if all_after else False if comparable else None})
    report = trace_base("rename-sync-order-evidence", rows, matched, unsupported, complete,
                      successful_rename_calls=len(renames), failed_rename_calls=failed_renames,
                      failed_sync_calls=failed_syncs, successful_renames_with_prior_annotated_source_sync=None if mixed else before_count,
                      successful_renames_with_later_annotated_parent_fsync=None if mixed else all_dir_count,
                      successful_renames_with_both_observations=None if mixed else both_count,
                      rename_rows=rename_rows, rename_rows_limited=len(renames) > len(rename_rows),
                      limitation="Exact annotation spellings and line order do not prove descriptor identity, final write coverage, directory type, actual storage persistence, or crash safety.")
    if not renames:
        report["evidence"] = "inconclusive"
    return report


def _uint_cli(text: str) -> int:
    return hexadecimal(text[2:]) if text.startswith("0x") else decimal(text)


def main(argv: Optional[list[str]] = None) -> int:
    parser = EvidenceArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="workflow", required=True)
    for route in ("signal-delivery-evidence", "effective-capability-contract",
                  "mount-visibility-topology", "core-collection-restrictions",
                  "virtual-address-aperture", "sqlite-wal-checkpoint-progress",
                  "open-lookup-attempts", "positive-short-io", "child-wait-terminal-evidence",
                  "rename-sync-order-evidence"):
        command = subparsers.add_parser(route)
        command.add_argument("evidence")
        if route == "effective-capability-contract":
            command.add_argument("--required-bit", action="append", type=_uint_cli, required=True)
        if route == "mount-visibility-topology":
            command.add_argument("--literal-path")
        if route == "core-collection-restrictions":
            command.add_argument("--pattern-file", required=True)
        if route == "virtual-address-aperture":
            command.add_argument("--window", type=_uint_cli, nargs=2, required=True)
            command.add_argument("--requested-bytes", type=_uint_cli, required=True)
        if route in {"mount-visibility-topology", "virtual-address-aperture", "open-lookup-attempts",
                     "positive-short-io", "child-wait-terminal-evidence", "rename-sync-order-evidence"}:
            command.add_argument("--complete-capture", action="store_true",
                                 help="Only attest this if the relevant producer output is complete.")
    try:
        args = parser.parse_args(argv)
        raw = read_selected_bytes(args.evidence, LIMIT)
        single: dict[str, Callable[[bytes], dict[str, Any]]] = {
            "signal-delivery-evidence": signals, "sqlite-wal-checkpoint-progress": sqlite_wal,
        }
        trace: dict[str, Callable[[bytes, bool], dict[str, Any]]] = {
            "open-lookup-attempts": open_lookup, "positive-short-io": partial_io,
            "child-wait-terminal-evidence": child_termination, "rename-sync-order-evidence": durability,
        }
        if args.workflow in single:
            report = single[args.workflow](raw)
        elif args.workflow in trace:
            report = trace[args.workflow](raw, args.complete_capture)
        elif args.workflow == "effective-capability-contract":
            report = capabilities(raw, args.required_bit)
        elif args.workflow == "mount-visibility-topology":
            report = mount_topology(raw, args.literal_path, args.complete_capture)
        elif args.workflow == "core-collection-restrictions":
            report = core_collection(raw, read_selected_bytes(args.pattern_file, 4096))
        else:
            report = address_aperture(raw, args.window[0], args.window[1], args.requested_bytes, args.complete_capture)
        return emit_stdout(json.dumps(lossless(report), ensure_ascii=True, sort_keys=True, indent=2))
    except (EvidenceIOError, Invalid, UnicodeError, ValueError, OverflowError, RecursionError):
        try:
            sys.stderr.write(ERROR + "\n")
            sys.stderr.flush()
        except (OSError, ValueError):
            pass
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
