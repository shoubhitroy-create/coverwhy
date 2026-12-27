"""Explicit saved native event, terminal job-control and argv evidence.

No process attachment, shell, watch setup, terminal control or file lookup
named by evidence is performed by the analyzer.
"""
from __future__ import annotations

from collections import Counter, defaultdict
import json
import re
import struct
import sys
from typing import Any, Optional

from coverwhy_evidence_io import EvidenceArgumentParser, EvidenceIOError, emit_stdout, read_selected_bytes
from coverwhy_native_runtime import LIMIT, ROW_LIMIT, bad, base, decimal, lossless, records

MASKS = {
    "access": 0x1, "modify": 0x2, "attrib": 0x4, "close_write": 0x8,
    "close_nowrite": 0x10, "open": 0x20, "moved_from": 0x40,
    "moved_to": 0x80, "create": 0x100, "delete": 0x200, "delete_self": 0x400,
    "move_self": 0x800, "unmount": 0x2000, "queue_overflow": 0x4000,
    "ignored_watch": 0x8000, "directory": 0x40000000,
}
KNOWN_MASK = sum(MASKS.values())


def inotify_stream(raw: bytes, byte_order: str, complete: bool) -> dict[str, Any]:
    if byte_order not in {"little", "big"} or len(raw) > LIMIT:
        raise bad()
    header = struct.Struct(("<" if byte_order == "little" else ">") + "iIII")
    pos = segment = total = unsupported = zero_cookie_moves = 0
    counts: Counter[str] = Counter()
    cookies: dict[tuple[int, int], list[tuple[int, str]]] = defaultdict(list)
    watch_numbers: set[int] = set()
    while pos < len(raw):
        if total >= ROW_LIMIT or len(raw) - pos < header.size:
            raise bad()
        wd, mask, cookie, size = header.unpack_from(raw, pos)
        pos += header.size
        if size > 4096 or size % 4 or size > len(raw) - pos:
            raise bad()
        name = raw[pos:pos+size]
        pos += size
        if size:
            cut = name.find(b"\0")
            if cut <= 0 or any(name[cut:]) or b"/" in name[:cut]:
                raise bad()
        total += 1
        if mask == MASKS["queue_overflow"]:
            if wd != -1 or cookie or size:
                raise bad()
            counts["queue_overflow"] += 1
            segment += 1
            continue
        if mask & MASKS["queue_overflow"] or wd < 0 or not mask & ~MASKS["directory"]:
            # IN_ISDIR is only a modifier, not a standalone event. An
            # unknown primary bit still goes through the unsupported-mask
            # path below, rather than being silently accepted as directory.
            raise bad()
        watch_numbers.add(wd)
        if mask & ~KNOWN_MASK:
            unsupported += 1
            # Unknown events are not evidence of a supported rename pair.
            if cookie:
                cookies[(segment,cookie)].append((total,"unsupported"))
            continue
        for name_key, bit in MASKS.items():
            if mask & bit:
                counts[name_key] += 1
        from_move = bool(mask & MASKS["moved_from"])
        to_move = bool(mask & MASKS["moved_to"])
        if from_move and to_move:
            raise bad()
        if from_move or to_move:
            if not cookie:
                zero_cookie_moves += 1
            else:
                cookies[(segment, cookie)].append((total, "from" if from_move else "to"))
        elif cookie:
            raise bad()
    pairs = ambiguous = only_one_direction = 0
    for events in cookies.values():
        if any(kind == "unsupported" for _, kind in events):
            ambiguous += 1
        elif len(events) == 2 and events[0][1] == "from" and events[1][1] == "to":
            pairs += 1
        elif len(events) == 1:
            only_one_direction += 1
        else:
            ambiguous += 1
    # Same numeric cookie appearing on both sides of an overflow is not paired
    # across the gap. Segment-local unpaired groups do not prove a lost rename.
    return base("native-inotify-event-stream",
                evidence="observed" if complete and total and not unsupported and not segment and not ambiguous and not zero_cookie_moves and not only_one_direction else "inconclusive",
                caller_attests_complete_selected_stream=complete,
                captured_event_records=total, unsupported_mask_records=unsupported,
                observed_event_bit_record_counts=dict(sorted(counts.items())),
                distinct_literal_watch_numbers=len(watch_numbers),
                exact_ordered_single_from_to_cookie_groups=pairs if complete and not unsupported else None,
                ambiguous_or_reversed_cookie_groups=ambiguous,
                cookie_groups_with_only_one_observed_move_record=only_one_direction,
                move_records_without_nonzero_cookie=zero_cookie_moves,
                observed_queue_overflow_records=segment,
                capture_has_observed_overflow=bool(segment),
                limitation="Observed rename cookie pairings never cross an overflow. A captured overflow or unmatched move leaves scope uncertain; no file identity, lost-event count, watch re-registration or complete directory state is inferred.")


def signed(value: str, low: int, high: int) -> int:
    if not re.fullmatch(r"-?[0-9]{1,20}", value):
        raise bad()
    result = int(value)
    if not low <= result <= high:
        raise bad()
    return result


def terminal_group(raw: bytes) -> dict[str, Any]:
    seen: set[int] = set()
    outputs: list[dict[str, Any]] = []
    counts: Counter[str] = Counter()
    max_pid = 2**31-1
    for row in records(raw):
        head = re.match(r"(\d{1,10}) \(", row)
        close = row.rfind(") ")
        if not head or close < head.end():
            raise bad()
        pid = decimal(head[1], max_pid)
        if not pid or pid in seen:
            raise bad()
        seen.add(pid)
        fields = row[close+2:].split()
        # Fields after comm: state, ppid, pgrp, session, tty_nr, tpgid.
        if len(fields) < 6 or not re.fullmatch(r"[A-Za-z]", fields[0]):
            raise bad()
        # Later kernel fields are numeric and not interpreted. Reject altered
        # structural records instead of accidentally aligning to fake fields.
        if any(not re.fullmatch(r"-?[0-9]{1,20}", f) for f in fields[6:]):
            raise bad()
        decimal(fields[1], max_pid)
        pgrp, session = decimal(fields[2], max_pid), decimal(fields[3], max_pid)
        tty = signed(fields[4], -(2**31), max_pid)
        foreground = signed(fields[5], -1, max_pid)
        if tty == 0:
            category = "no_controlling_terminal_reported" if foreground == -1 else "inconsistent_or_unknown"
        elif pgrp <= 0 or session <= 0 or foreground <= 0:
            category = "inconsistent_or_unknown"
        elif pgrp == foreground:
            category = "foreground_group_recorded"
        else:
            category = "background_group_recorded"
        counts[category] += 1
        if len(outputs) < 200:
            outputs.append({"task_record_slot": len(seen), "terminal_group_observation": category})
    return base("native-terminal-job-control",
                evidence="observed" if not counts["inconsistent_or_unknown"] else "inconclusive",
                selected_task_records=len(seen),
                terminal_group_record_counts=dict(sorted(counts.items())),
                task_rows=outputs, task_rows_limited=len(seen) > len(outputs),
                limitation="This checks fields within individual saved Linux proc stat rows, not a complete process tree or shared capture identity. It does not prove terminal I/O, signal delivery, process stoppage or tty mode behavior.")


def expected_arguments(raw: bytes) -> list[bytes]:
    def reject_num(_text: str) -> Any:
        raise bad()
    obj = json.loads(raw.decode("utf-8", errors="strict"),
                     parse_int=reject_num, parse_float=reject_num, parse_constant=reject_num)
    if not isinstance(obj, list) or not 0 < len(obj) <= 10_000:
        raise bad()
    out: list[bytes] = []
    budget = 0
    for value in obj:
        if not isinstance(value, str) or "\0" in value:
            raise bad()
        encoded = value.encode("utf-8", errors="strict")
        budget += len(encoded)+1
        if len(encoded) > 65536 or budget > LIMIT:
            raise bad()
        out.append(encoded)
    return out


def command_arguments(raw: bytes, expectation: bytes, complete: bool) -> dict[str, Any]:
    expected = expected_arguments(expectation)
    final_nul = bool(raw and raw.endswith(b"\0"))
    if raw.count(b"\0") > 10_000:
        raise bad()
    pieces = raw.split(b"\0")
    observed = pieces[:-1]
    if any(len(t) > 65536 for t in pieces):
        raise bad()
    comparable = complete and final_nul and bool(observed)
    result = base("native-argv-boundary-contract",
                  evidence="observed" if comparable else "inconclusive",
                  caller_attests_complete_cmdline=complete, input_has_final_nul=final_nul,
                  observed_complete_argument_records=len(observed),
                  observed_complete_empty_argument_records=sum(not t for t in observed),
                  expected_argument_records=len(expected),
                  exact_vector_match=None, mismatched_aligned_position_count=None,
                  mismatched_aligned_position_slots=None, aligned_position_slots_limited=None,
                  net_observed_argument_count_excess=None, net_observed_argument_count_shortfall=None,
                  middle_observed_tokens_one_space_join_equals_expected_single=None,
                  middle_expected_tokens_one_space_join_equals_observed_single=None,
                  aligned_literal_quote_wrapper_observations=None,
                  limitation="Expected UTF-8 argument bytes include argv[0]. NUL boundaries are compared literally, not shell syntax or proof of original execve arguments; live proc cmdline content can be mutable. No raw argument, token length, environment or command execution.")
    if not comparable:
        return result
    mismatches = [i+1 for i, (a,b) in enumerate(zip(observed, expected)) if a != b]
    prefix = 0
    while prefix < min(len(observed), len(expected)) and observed[prefix] == expected[prefix]:
        prefix += 1
    suffix = 0
    while suffix < min(len(observed)-prefix, len(expected)-prefix) and observed[-suffix-1] == expected[-suffix-1]:
        suffix += 1
    actual_mid = observed[prefix:len(observed)-suffix]
    expected_mid = expected[prefix:len(expected)-suffix]
    result.update(exact_vector_match=observed==expected,
                  mismatched_aligned_position_count=len(mismatches),
                  mismatched_aligned_position_slots=mismatches[:200],
                  aligned_position_slots_limited=len(mismatches)>200,
                  net_observed_argument_count_excess=max(0, len(observed)-len(expected)),
                  net_observed_argument_count_shortfall=max(0, len(expected)-len(observed)),
                  middle_observed_tokens_one_space_join_equals_expected_single=(
                      len(actual_mid)>1 and len(expected_mid)==1 and b" ".join(actual_mid)==expected_mid[0]),
                  middle_expected_tokens_one_space_join_equals_observed_single=(
                      len(expected_mid)>1 and len(actual_mid)==1 and b" ".join(expected_mid)==actual_mid[0]),
                  aligned_literal_quote_wrapper_observations=(sum(
                      a in (b'"'+b+b'"', b"'"+b+b"'") for a,b in zip(observed,expected) if a!=b)
                      if len(observed)==len(expected) else None))
    return result


def main(argv: Optional[list[str]] = None) -> int:
    parser = EvidenceArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="workflow", required=True)
    p = subs.add_parser("native-inotify-event-stream")
    p.add_argument("evidence")
    p.add_argument("--byte-order", choices=["little", "big"], required=True)
    p.add_argument("--complete-stream", action="store_true")
    p = subs.add_parser("native-terminal-job-control")
    p.add_argument("evidence")
    p = subs.add_parser("native-argv-boundary-contract")
    p.add_argument("evidence")
    p.add_argument("--expected-json", required=True)
    p.add_argument("--complete-cmdline", action="store_true")
    try:
        args = parser.parse_args(argv)
        raw = read_selected_bytes(args.evidence, LIMIT)
        if args.workflow == "native-inotify-event-stream":
            report = inotify_stream(raw, args.byte_order, args.complete_stream)
        elif args.workflow == "native-terminal-job-control":
            report = terminal_group(raw)
        else:
            report = command_arguments(raw, read_selected_bytes(args.expected_json,LIMIT), args.complete_cmdline)
        return emit_stdout(json.dumps(lossless(report),ensure_ascii=True,sort_keys=True,indent=2))
    except (EvidenceIOError, ValueError, UnicodeError, OverflowError, RecursionError, struct.error):
        try:
            sys.stderr.write("Invalid or unsupported saved native runtime event evidence.\n")
            sys.stderr.flush()
        except (OSError, ValueError):
            pass
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
