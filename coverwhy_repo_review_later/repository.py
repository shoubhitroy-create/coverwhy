"""Native saved repository integrity/storage/attestation/ref observations."""
from __future__ import annotations

from collections import Counter
import re
from .common import OID, Report, integer, lines, need, nul_records, oid_width

_FIELDS = {b"count": "loose_object_count", b"size": "loose_kib", b"in-pack": "packed_object_count",
           b"packs": "pack_count", b"size-pack": "packed_kib", b"prune-packable": "prune_packable_count",
           b"garbage": "garbage_file_count", b"size-garbage": "garbage_kib"}

def object_sizes(data: bytes) -> tuple[dict[str, int], int]:
    result: dict[str, int] = {}; alternates = 0
    for row in lines(data):
        key, sep, value = row.partition(b": ")
        need(bool(sep))
        if key == b"alternate":
            need(bool(value)); alternates += 1
        else:
            need(key in _FIELDS and _FIELDS[key] not in result)
            result[_FIELDS[key]] = integer(value)
    need(set(result) == set(_FIELDS.values()))
    return result, alternates

def storage_drift(before: bytes, after: bytes, r: Report) -> None:
    a, ax = object_sizes(before); b, bx = object_sizes(after)
    for key in _FIELDS.values():
        r.counts[f"before_{key}"] = a[key]; r.counts[f"after_{key}"] = b[key]
        if a[key] != b[key]:
            r.detail("recorded_storage_counter_changed", counter=key, before=a[key], after=b[key], delta=b[key]-a[key],
                     review=b[key] > a[key] and key.endswith("_kib"))
    if ax or bx:
        r.detail("alternate_object_store_presence_not_compared", unknown=True, before_alternates=ax, after_alternates=bx)

_FSCK_OBJECT = re.compile(rb"(dangling|unreachable|missing) (blob|tree|commit|tag) ([0-9a-f]{40}|[0-9a-f]{64})")
_FSCK_FROM = re.compile(rb"broken link from +(?:blob|tree|commit|tag) +([0-9a-f]{40}|[0-9a-f]{64})")
_FSCK_TO = re.compile(rb" +to +(?:blob|tree|commit|tag) +([0-9a-f]{40}|[0-9a-f]{64})")
def object_integrity(data: bytes, r: Report, exit_code: int | None) -> None:
    counts: Counter[str] = Counter(); pending = False; ids: set[bytes] = set()
    for slot, row in enumerate(lines(data), 1):
        if not row.strip(): continue
        m = _FSCK_OBJECT.fullmatch(row)
        fm = _FSCK_FROM.fullmatch(row); tm = _FSCK_TO.fullmatch(row)
        if pending and not tm:
            r.detail("broken_link_target_not_recognized", unknown=True, input_line=slot); pending = False
        if m:
            kind, subtype, oid = m.groups()
            ids.add(oid); state = {b"dangling": "dangling_object", b"unreachable": "unreachable_object", b"missing": "missing_object"}[kind]
            counts[state] += 1
            r.detail(state, review=kind == b"missing", input_line=slot,
                     object_kind=subtype.decode("ascii"))
        elif fm:
            ids.add(fm[1]); pending = True; counts["broken_link"] += 1
            r.detail("broken_object_link_reported", review=True, input_line=slot)
        elif tm:
            ids.add(tm[1]); need(pending); pending = False
        elif row.startswith((b"error:", b"error in ", b"fatal:")):
            counts["producer_error_or_fatal"] += 1
            r.detail("producer_reported_error_or_fatal", review=True, input_line=slot)
        elif row.startswith((b"warning:", b"notice:")):
            counts["producer_warning_or_notice"] += 1
            r.detail("producer_warning_or_notice_not_interpreted", unknown=True, input_line=slot)
        else:
            counts["unsupported_message_rows"] += 1
            r.detail("other_fsck_output_not_interpreted", unknown=True, input_line=slot)
    oid_width(ids)
    if pending: r.detail("broken_link_target_missing", unknown=True)
    if exit_code is None: r.detail("recorded_command_exit_not_supplied", unknown=True)
    elif exit_code != 0:
        r.detail("recorded_fsck_nonzero_exit", review=True, observed_exit=exit_code)
    elif counts["missing_object"] or counts["broken_link"] or counts["producer_error_or_fatal"]:
        r.detail("zero_exit_conflicts_with_reported_integrity_errors", unknown=True)
    r.counts = {k: counts[k] for k in ("dangling_object", "unreachable_object", "missing_object",
        "broken_link", "producer_error_or_fatal", "producer_warning_or_notice", "unsupported_message_rows")}
    if exit_code is not None: r.counts["caller_recorded_exit"] = exit_code

_SIG = {b"G": "recorded_good", b"B": "recorded_bad", b"U": "recorded_validity_unknown",
        b"X": "recorded_signature_expired", b"Y": "recorded_key_expired", b"R": "recorded_key_revoked",
        b"E": "recorded_cannot_check", b"N": "recorded_unsigned"}

def commit_attestation(data: bytes, r: Report, require_signoff: bool, require_good: bool) -> None:
    fields = nul_records(data); need(len(fields) % 3 == 0)
    ids: set[bytes] = set(); counts: Counter[str] = Counter()
    for i in range(0, len(fields), 3):
        oid, sig, trailers = fields[i:i+3]
        need(bool(OID.fullmatch(oid)) and oid not in ids and sig in _SIG)
        ids.add(oid); state = _SIG[sig]; counts[state] += 1
        entries = [] if not trailers else trailers.split(b"\x1f")
        need(len(entries) <= 64 and all(x.strip() and len(x) <= 2048 for x in entries))
        if entries: counts["records_with_signoff_trailer"] += 1
        else: counts["records_without_signoff_trailer"] += 1
        if (require_signoff and not entries) or (require_good and sig != b"G") or sig == b"B":
            r.detail("recorded_commit_attestation_review", review=True, commit_slot=i//3+1,
                     signature_state=state, signoff_trailer_present=bool(entries))
        if sig in (b"U", b"X", b"Y", b"R", b"E"):
            r.detail("signature_validity_not_established", unknown=True, commit_slot=i//3+1, signature_state=state)
    oid_width(ids)
    if not ids: r.detail("no_commit_records_supplied", unknown=True)
    r.counts = {k: counts[k] for k in (*_SIG.values(), "records_with_signoff_trailer", "records_without_signoff_trailer")}
    r.counts["listed_commits"] = len(ids)

def ref_name(value: bytes) -> bool:
    return (value.startswith(b"refs/") and b"//" not in value and b".." not in value and b"@{" not in value
        and not value.endswith((b"/", b".")) and not any(c <= 32 or c == 127 or c in b"~^:?*[\\" for c in value)
        and all(p and not p.startswith(b".") and not p.endswith(b".lock") for p in value.split(b"/")))

def ref_shorthand(data: bytes, r: Report) -> None:
    refs: set[bytes] = set(); ids: set[bytes] = set()
    groups: dict[bytes, list[tuple[int, bytes, str]]] = {}
    namespaces = {b"refs/heads/": "local_branch", b"refs/tags/": "tag", b"refs/remotes/": "remote_tracking"}
    other = 0
    for slot, row in enumerate(lines(data), 1):
        oid, sep, ref = row.partition(b" ")
        need(bool(sep) and bool(OID.fullmatch(oid)) and ref_name(ref) and ref not in refs)
        refs.add(ref); ids.add(oid)
        for prefix, kind in namespaces.items():
            if ref.startswith(prefix):
                name = ref[len(prefix):]; need(bool(name)); groups.setdefault(name, []).append((slot, oid, kind)); break
        else: other += 1
    oid_width(ids)
    collisions = 0
    for items in groups.values():
        if len(items) > 1:
            collisions += 1
            r.detail("exact_short_ref_name_present_in_multiple_namespaces", review=True,
                     input_ref_lines=[item[0] for item in items], namespaces=[item[2] for item in items],
                     distinct_recorded_object_ids=len({item[1] for item in items}))
    if not refs: r.detail("no_reference_records_supplied", unknown=True)
    r.counts = {"listed_full_refs": len(refs), "selected_namespace_names": len(groups),
                "other_namespace_refs_not_compared": other, "ambiguous_shorthand_groups": collisions}
