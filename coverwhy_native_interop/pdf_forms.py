"""Review selected explicit native PDF AcroForm field declaration inventories."""

from __future__ import annotations

from typing import Any

from .common import EvidenceError, Report, identity, json_object, obj

MAX_FIELDS = 10_000
TYPES = {"/Btn", "/Tx", "/Ch", "/Sig"}


def parse(raw: bytes) -> tuple[dict[str, tuple[int, str, int | None]], bool]:
    d = json_object(raw)
    if (
        set(d) != {"schema", "producer", "complete_flat_field_inventory", "fields"}
        or d["schema"] != "pypdf-acroform-fields-v1"
    ):
        raise EvidenceError("unsupported PDF form receipt")
    identity(d["producer"], 128)
    if type(d["complete_flat_field_inventory"]) is not bool:
        raise EvidenceError("explicit supported inventory scope")
    rows = d["fields"]
    if not isinstance(rows, list) or len(rows) > MAX_FIELDS:
        raise EvidenceError("field inventory bound")
    result: dict[str, tuple[int, str, int | None]] = {}
    for slot, row in enumerate(rows, 1):
        item = obj(row)
        if set(item) != {"fully_qualified_name", "field_type", "flags"}:
            raise EvidenceError("unsupported field record")
        name = identity(item["fully_qualified_name"])
        kind = identity(item["field_type"], 32)
        if kind not in TYPES or name in result:
            raise EvidenceError("duplicate field identity or unsupported field type")
        flags = item["flags"]
        if flags is not None and (
            type(flags) is not int or not 0 <= flags <= 4294967295
        ):
            raise EvidenceError("invalid or unsupported field flags")
        result[name] = slot, kind, flags
    return result, d["complete_flat_field_inventory"]


def analyze(old_raw: bytes, new_raw: bytes, same: bool) -> dict[str, Any]:
    old, a_complete = parse(old_raw)
    new, b_complete = parse(new_raw)
    r = Report("pdf-forms")
    if not (a_complete and b_complete):
        r.add(
            "form_field_inventory_scope_partial_or_unestablished", 1, 2, uncertain=True
        )
    if not same:
        r.add("form_field_comparison_scope_unattested", 1, 2, uncertain=True)
    else:
        for name, (oi, kind, flags) in old.items():
            if name not in new:
                r.add(
                    "prior_form_field_not_observed_in_candidate_inventory",
                    oi,
                    uncertain=not b_complete,
                )
                continue
            ni, new_kind, new_flags = new[name]
            type_changed = kind != new_kind
            if type_changed:
                r.add("matched_form_field_type_declaration_changed", oi, ni)
            if flags is None or new_flags is None:
                r.add(
                    "matched_form_field_flag_evidence_unavailable",
                    oi,
                    ni,
                    uncertain=True,
                )
            else:
                # General AcroForm field flags: read-only, required, no-export.
                # Higher type-specific flags are not interpreted by this route.
                for bit, code in ((1, "read_only"), (2, "required"), (4, "no_export")):
                    if bool(flags & bit) != bool(new_flags & bit):
                        r.add(
                            "matched_form_field_" + code + "_declaration_changed",
                            oi,
                            ni,
                        )
                if flags & ~7 != new_flags & ~7 or (
                    type_changed and (flags & ~7 or new_flags & ~7)
                ):
                    r.add(
                        "matched_form_field_other_flag_semantics_unreviewed",
                        oi,
                        ni,
                        uncertain=True,
                    )
        for name, (ni, _, _) in new.items():
            if name not in old:
                r.add(
                    "candidate_form_field_not_observed_in_prior_inventory",
                    ni,
                    uncertain=not a_complete,
                )
    return r.result(
        field_counts=[len(old), len(new)],
        scope_attested_by_caller=same,
        actual_pdf_rendering_widget_interaction_or_signature_verified=False,
    )
