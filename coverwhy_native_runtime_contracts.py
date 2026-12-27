"""Additional diagnostics over explicit saved native producer receipts.

No namespace, file descriptor, database or certificate probe is performed.
The analyzer reads selected local evidence and never executes a producer.
"""
from __future__ import annotations

import bisect
from collections import Counter
import json
import re
import sys
from typing import Any, Optional

from coverwhy_evidence_io import EvidenceArgumentParser, EvidenceIOError, emit_stdout, read_selected_bytes
from coverwhy_native_runtime import LIMIT, U64, bad, base, decimal, hexadecimal, lossless, records, status_fields

# Linux asm-generic fcntl.h. Never use the analyzer's host os.O_* values
# to interpret saved evidence from a potentially different source ABI.
ACCESS = {0: "read_only", 1: "write_only", 2: "read_write", 3: "other"}
FD_FLAGS = {"append": 0o2000, "nonblocking": 0o4000, "close_on_exec": 0o2000000}
PATH_ONLY = 0o10000000
EVENT_BITS = {"read": 0x1, "write": 0x4, "peer_half_close": 0x2000,
              "one_shot": 1 << 30, "edge_triggered": 1 << 31}
NS_PREFIXES = {"cgroup": "cgroup", "ipc": "ipc", "mnt": "mnt", "net": "net",
               "pid": "pid", "pid_for_children": "pid", "time": "time",
               "time_for_children": "time", "user": "user", "uts": "uts"}
MAX_ID_END = (1 << 32) - 1  # exclusive; all-ones UID/GID is reserved.
TRUST_CODES = {2: "issuer_certificate_unavailable",
               7: "certificate_signature_verification_failure",
               18: "depth_zero_self_signed",
               19: "self_signed_in_chain",
               20: "local_issuer_certificate_unavailable",
               21: "leaf_signature_unverifiable",
               25: "path_length_exceeded",
               27: "certificate_untrusted",
               79: "invalid_ca"}


def octal_flags(value: str) -> int:
    if not re.fullmatch(r"[0-7]{1,22}", value):
        raise bad()
    result = int(value, 8)
    if result > U64:
        raise bad()
    return result


def fd_mode(raw: bytes, generic_abi: bool, expected: dict[str, Any]) -> dict[str, Any]:
    fields = status_fields(raw, {"pos", "flags", "mnt_id", "ino"})
    flags = octal_flags(fields["flags"]) if "flags" in fields else None
    pos = decimal(fields["pos"]) if "pos" in fields else None
    for name in ("mnt_id", "ino"):
        if name in fields:
            decimal(fields[name])
    if not expected:
        raise bad()
    observed: dict[str, Any] = {name: None for name in ("access", *FD_FLAGS)}
    if flags is not None and generic_abi:
        observed["access"] = "path_only" if flags & PATH_ONLY else ACCESS[flags & 3]
        for name, mask in FD_FLAGS.items():
            observed[name] = bool(flags & mask)
    rows = []
    for name, required in expected.items():
        rows.append({"setting": name, "expected": required, "observed": observed[name],
                     "matches": None if observed[name] is None else observed[name] == required})
    return base("native-fd-mode-contract",
                evidence="observed" if generic_abi and flags is not None else "inconclusive",
                caller_attests_asm_generic_flag_abi=generic_abi, position_recorded=pos is not None,
                recorded_position_value=pos,
                observed_settings=observed, contract_rows=rows,
                mismatching_expectation_count=None if flags is None or not generic_abi else sum(row["matches"] is False for row in rows),
                limitation="A saved descriptor's flags and position do not establish current identity, permissions, successful operation or shared file description. Position may be an opaque cookie rather than a byte offset.")


def epoll_interest(raw: bytes, fd: int, expected: dict[str, bool], complete: bool) -> dict[str, Any]:
    if not expected or not 0 <= fd <= 2**31-1:
        raise bad()
    # A repeated tfd number can represent different open file descriptions;
    # it is ambiguous, not a duplicate to overwrite.
    target_masks: list[int] = []
    header: set[str] = set()
    supported = unsupported = 0
    for row in records(raw):
        match = re.fullmatch(r"tfd:\s*(\d{1,10})\s+events:\s*([0-9A-Fa-f]{1,8})\s+data:\s*([0-9A-Fa-f]{1,16})\s+pos:\s*(-?\d{1,20})\s+ino:\s*([0-9A-Fa-f]{1,16})\s+sdev:\s*([0-9A-Fa-f]{1,16})\s*", row)
        if match:
            observed_fd = decimal(match[1], 2**31-1)
            mask = hexadecimal(match[2])
            decimal(match[4].lstrip("-"))
            supported += 1
            if observed_fd == fd:
                target_masks.append(mask)
            continue
        key, sep, val = row.partition(":")
        if sep and key in {"pos", "flags", "mnt_id", "ino"}:
            if key in header:
                raise bad()
            header.add(key)
            octal_flags(val.strip()) if key == "flags" else decimal(val.strip())
        else:
            unsupported += 1
    unique = len(target_masks) == 1 and not unsupported
    comparable = complete and unique
    rows = []
    for name, required in expected.items():
        # Even a lone matched tfd may be nonunique if capture is incomplete.
        observed = bool(target_masks[0] & EVENT_BITS[name]) if comparable else None
        rows.append({"interest": name, "expected": required, "observed": observed,
                     "matches": None if observed is None else observed == required})
    return base("native-epoll-interest-contract",
                evidence="observed" if complete and not unsupported and len(target_masks) <= 1 else "inconclusive",
                caller_attests_complete_epoll_fdinfo=complete,
                supported_interest_records=supported, unsupported_records=unsupported,
                matching_literal_target_records=len(target_masks),
                selected_target_spelling_absent=None if not complete or unsupported else not target_masks,
                required_interest_rows=rows,
                mismatching_expectation_count=sum(row["matches"] is False for row in rows) if comparable else None,
                limitation="A recorded tfd number and mask do not identify the original open file description or show readiness, delivery, callbacks or why an event was missed.")


def namespace_records(raw: bytes) -> dict[str, int]:
    out: dict[str, int] = {}
    for row in records(raw):
        m = re.fullmatch(r"([a-z_]{2,20})\t([a-z_]{2,20}):\[(\d{1,20})\]", row)
        if not m or m[1] not in NS_PREFIXES or NS_PREFIXES[m[1]] != m[2] or m[1] in out:
            raise bad()
        out[m[1]] = decimal(m[3])
        if out[m[1]] == 0:
            raise bad()
    return out


def namespace_membership(first: bytes, second: bytes, same_boot_overlap: bool) -> dict[str, Any]:
    a, b = namespace_records(first), namespace_records(second)
    common = set(a) & b.keys()
    same = sorted(k for k in common if a[k] == b[k])
    different = sorted(k for k in common if a[k] != b[k])
    return base("native-namespace-membership",
                evidence="observed" if same_boot_overlap and common and a.keys() == b.keys() else "inconclusive",
                caller_attests_same_kernel_boot_and_overlapping_namespace_lifetimes=same_boot_overlap,
                same_recorded_namespace_kinds=same if same_boot_overlap else None,
                different_recorded_namespace_kinds=different if same_boot_overlap else None,
                only_in_first_kind_records=sorted(set(a) - b.keys()),
                only_in_second_kind_records=sorted(set(b) - a.keys()),
                common_recorded_kind_count=len(common),
                limitation="Namespace link IDs are compared only by literal kind under caller-attested same boot and overlapping lifetimes; no privilege, communication, visibility or containment conclusion follows.")


def parse_namespace_map(raw: bytes) -> list[tuple[int, int, int]]:
    if not raw:
        return []
    rows = records(raw)
    intervals: list[tuple[int, int, int]] = []
    for row in rows:
        m = re.fullmatch(r"\s*(\d{1,10})\s+(\d{1,10})\s+(\d{1,10})\s*", row)
        if not m:
            raise bad()
        inner, outer, count = (decimal(v, MAX_ID_END) for v in m.groups())
        if count == 0 or inner + count > MAX_ID_END or outer + count > MAX_ID_END:
            raise bad()
        intervals.append((inner, outer, count))
    for axis in (0, 1):
        last = 0
        for interval in sorted(intervals, key=lambda row: row[axis]):
            start, count = interval[axis], interval[2]
            if start < last:
                raise bad()
            last = start + count
    return intervals


def namespace_map(raw: bytes, map_type: str, direction: str, requested: list[int],
                  complete: bool, reveal: bool) -> dict[str, Any]:
    if not requested or len(requested) > 100 or len(requested) != len(set(requested)):
        raise bad()
    if any(type(x) is not int or not 0 <= x < MAX_ID_END for x in requested):
        raise bad()
    if map_type not in {"uid", "gid"} or direction not in {"inside_to_recorded_outside", "recorded_outside_to_inside"}:
        raise bad()
    entries = parse_namespace_map(raw)
    axis = 0 if direction == "inside_to_recorded_outside" else 1
    ordered = sorted(entries, key=lambda row: row[axis])
    starts = [row[axis] for row in ordered]
    rows = []
    for slot, value in enumerate(requested, 1):
        index = bisect.bisect_right(starts, value) - 1
        translation: Optional[int] = None
        if index >= 0:
            interval = ordered[index]
            offset = value - interval[axis]
            if offset < interval[2]:
                translation = interval[1 - axis] + offset
        result: dict[str, Any] = {"query_slot": slot,
                                  "mapped_in_observed_records": True if translation is not None else False if complete else None}
        if reveal:
            result.update(query_id=value, translated_id=translation)
        rows.append(result)
    return base("native-namespace-id-range-translation",
                evidence="observed" if complete else "inconclusive",
                map_kind=map_type, direction=direction,
                caller_attests_complete_same_map=complete, interval_count=len(entries),
                observed_mapped_id_capacity=sum(row[2] for row in entries),
                reveals_literal_numeric_ids=reveal, query_rows=rows,
                limitation="The outside column is relative to the kernel's capture context; this is literal recorded numeric translation, not effective ownership, permissions or current map authorization.")


def duplicate_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, val in pairs:
        if name in out:
            raise bad()
        out[name] = val
    return out


def sqlite_integrity(raw: bytes, method: str, complete: bool) -> dict[str, Any]:
    if method not in {"integrity_check", "quick_check"}:
        raise bad()
    def reject_num(_text: str) -> Any:
        raise bad()
    obj = json.loads(raw.decode("utf-8", errors="strict"), object_pairs_hook=duplicate_pairs,
                     parse_int=reject_num, parse_float=reject_num, parse_constant=reject_num)
    if not isinstance(obj, list) or len(obj) > 10_000:
        raise bad()
    ok = findings = 0
    for row in obj:
        if not isinstance(row, dict) or set(row) != {method}:
            raise bad()
        val = row[method]
        if not isinstance(val, str) or not val or len(val) > 8192 or "\0" in val:
            raise bad()
        if val == "ok":
            ok += 1
        else:
            findings += 1
    consistent = ok == 0 or (ok == 1 and findings == 0)
    result = "recorded_issue_rows" if findings and not ok else "recorded_ok" if ok == 1 and consistent and complete else "inconclusive"
    return base("native-sqlite-structural-integrity",
                evidence="observed" if complete and obj and consistent else "inconclusive",
                check_method=method, caller_attests_complete_result=complete,
                recorded_result_category=result, result_rows=len(obj),
                exact_ok_rows=ok, other_recorded_result_rows=findings,
                mixed_ok_or_duplicate_ok_rows=not consistent,
                limitation="A saved SQLite result is not current database verification. quick_check omits some integrity_check work; neither establishes foreign-key, application or crash durability correctness.")


VERIFY_ERROR = re.compile(r"error (\d{1,5}) at (\d{1,5}) depth lookup: .+")
VERIFY_FAILED = re.compile(r"error .+: verification failed")
VERIFY_OK = re.compile(r".+: OK")


def chain_verification(raw: bytes, exit_code: int, single_complete: bool) -> dict[str, Any]:
    if not 0 <= exit_code <= 255:
        raise bad()
    failures: Counter[tuple[int, int]] = Counter()
    ok = failed = context = 0
    for row in records(raw):
        if (m := VERIFY_ERROR.fullmatch(row)) is not None:
            code, depth = decimal(m[1], 65535), decimal(m[2], 65535)
            if code == 0:
                raise bad()
            failures[(code, depth)] += 1
        elif VERIFY_FAILED.fullmatch(row):
            failed += 1
        elif VERIFY_OK.fullmatch(row):
            ok += 1
        else:
            # Subject/context text may be present in verifier diagnostics.
            # It is not parsed or output; not accepted in a clean result.
            context += 1
    good = single_complete and exit_code == 0 and ok == 1 and not failed and not failures and not context
    bad_chain = single_complete and exit_code != 0 and not ok and failed == 1 and bool(failures)
    issue_rows = [{"recorded_error_code": code, "recorded_chain_depth": depth,
                   "fixed_chain_category": TRUST_CODES.get(code, "other_verifier_error"),
                   "records": count} for (code, depth), count in sorted(failures.items())[:200]]
    return base("native-openssl-chain-verification",
                evidence="observed" if good or bad_chain else "inconclusive",
                caller_attests_single_complete_offline_verification=single_complete,
                recorded_exit_code=exit_code, recorded_ok_lines=ok, recorded_failure_summary_lines=failed,
                decoded_verification_error_records=sum(failures.values()), unclassified_context_rows=context,
                result_category="recorded_ok" if good else "recorded_verifier_error" if bad_chain else "inconclusive",
                chain_related_error_records=sum(n for (code, _), n in failures.items() if code in TRUST_CODES),
                error_rows=issue_rows, error_rows_limited=len(failures) > len(issue_rows),
                limitation="This is the recorded OpenSSL verifier outcome, not a new signature or trust-policy evaluation. Certificate, CA, validation time, hostname and invocation context are not independently verified.")


def yes(value: str) -> bool:
    return value == "yes"


def parse_uint(text: str) -> int:
    return decimal(text)


def main(argv: Optional[list[str]] = None) -> int:
    parser = EvidenceArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="workflow", required=True)
    p = subs.add_parser("native-fd-mode-contract")
    p.add_argument("evidence")
    p.add_argument("--asm-generic-abi", action="store_true")
    p.add_argument("--access", choices=[*ACCESS.values(), "path_only"])
    for name in FD_FLAGS:
        p.add_argument("--" + name.replace("_", "-"), choices=["yes", "no"])
    p = subs.add_parser("native-epoll-interest-contract")
    p.add_argument("evidence")
    p.add_argument("--target-fd", type=parse_uint, required=True)
    p.add_argument("--complete-epoll-capture", action="store_true")
    p.add_argument("--require", choices=sorted(EVENT_BITS), action="append", default=[])
    p.add_argument("--forbid", choices=sorted(EVENT_BITS), action="append", default=[])
    p = subs.add_parser("native-namespace-membership")
    p.add_argument("evidence")
    p.add_argument("other")
    p.add_argument("--same-boot-overlap", action="store_true")
    p = subs.add_parser("native-namespace-id-range-translation")
    p.add_argument("evidence")
    p.add_argument("--map-kind", choices=["uid", "gid"], required=True)
    p.add_argument("--direction", choices=["inside_to_recorded_outside", "recorded_outside_to_inside"], required=True)
    p.add_argument("--id", type=parse_uint, action="append", required=True)
    p.add_argument("--complete-map", action="store_true")
    p.add_argument("--show-numeric-translation", action="store_true")
    p = subs.add_parser("native-sqlite-structural-integrity")
    p.add_argument("evidence")
    p.add_argument("--method", choices=["integrity_check", "quick_check"], required=True)
    p.add_argument("--complete-result", action="store_true")
    p = subs.add_parser("native-openssl-chain-verification")
    p.add_argument("evidence")
    p.add_argument("--recorded-exit-code", type=parse_uint, required=True)
    p.add_argument("--single-complete-verification", action="store_true")
    try:
        a = parser.parse_args(argv)
        raw = read_selected_bytes(a.evidence, LIMIT)
        if a.workflow == "native-fd-mode-contract":
            expected: dict[str, Any] = {}
            if a.access is not None:
                expected["access"] = a.access
            for name in FD_FLAGS:
                value = getattr(a, name)
                if value is not None:
                    expected[name] = yes(value)
            report = fd_mode(raw, a.asm_generic_abi, expected)
        elif a.workflow == "native-epoll-interest-contract":
            if set(a.require) & set(a.forbid):
                raise bad()
            report = epoll_interest(raw, a.target_fd, {**dict.fromkeys(a.require, True), **dict.fromkeys(a.forbid, False)}, a.complete_epoll_capture)
        elif a.workflow == "native-namespace-membership":
            report = namespace_membership(raw, read_selected_bytes(a.other, LIMIT), a.same_boot_overlap)
        elif a.workflow == "native-namespace-id-range-translation":
            report = namespace_map(raw, a.map_kind, a.direction, a.id, a.complete_map, a.show_numeric_translation)
        elif a.workflow == "native-sqlite-structural-integrity":
            report = sqlite_integrity(raw, a.method, a.complete_result)
        else:
            report = chain_verification(raw, a.recorded_exit_code, a.single_complete_verification)
        return emit_stdout(json.dumps(lossless(report), ensure_ascii=True, sort_keys=True, indent=2))
    except (EvidenceIOError, ValueError, UnicodeError, OverflowError, RecursionError):
        try:
            sys.stderr.write("Invalid or unsupported saved native runtime contract evidence.\n")
            sys.stderr.flush()
        except (OSError, ValueError):
            pass
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
