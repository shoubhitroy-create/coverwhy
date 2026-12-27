"""Saved native ABI binding contract evidence (not linker simulation)."""

from __future__ import annotations

from typing import Any

from . import common as c


def libraries(raw: Any) -> dict[str, tuple[int, dict[str, Any]]]:
    values = c.index(c.array(raw, 256))
    for _, item in values.values():
        lib = c.obj(
            item, {"id", "identity", "architecture", "exports_complete", "exports"}
        )
        c.ident(lib["identity"])
        c.ident(lib["architecture"])
        c.boolean(lib["exports_complete"])
        exports = c.index(c.array(lib["exports"], 2000))
        for _, row in exports.values():
            sym = c.obj(row, {"id", "visible", "binding", "version", "abi_sha256"})
            c.boolean(sym["visible"])
            c.label(sym["binding"], ("strong", "weak", "unknown"))
            if sym["version"] is not None:
                c.ident(sym["version"])
            if sym["abi_sha256"] is not None:
                c.digest(sym["abi_sha256"])
    return values


def analyze(data: Any) -> dict[str, Any]:
    d = c.obj(
        data,
        {
            "schema",
            "same_abi_context",
            "baseline_complete",
            "candidate_complete",
            "baseline",
            "candidate",
            "requirements",
            "exclusive_groups",
        },
    )
    if d["schema"] != "coverwhy-linkage-contract-v1":
        raise c.EvidenceError("unsupported linkage contract")
    report = c.Report("linkage")
    same = c.boolean(d["same_abi_context"])
    old_complete = c.boolean(d["baseline_complete"])
    current_complete = c.boolean(d["candidate_complete"])
    old, new = libraries(d["baseline"]), libraries(d["candidate"])
    exports_by_lib = {k: c.index(v[1]["exports"]) for k, v in new.items()}
    if not same or not (old_complete and current_complete):
        report.add("abi_comparison_scope_not_established", unknown=True)
    for ri, raw in enumerate(c.array(d["requirements"], 512), 1):
        row = c.obj(raw, {"provider", "expected_identity", "architecture", "symbols"})
        provider = c.ident(row["provider"])
        identity = c.ident(row["expected_identity"])
        architecture = c.ident(row["architecture"])
        required = c.index(c.array(row["symbols"], 512))
        for _, r in required.values():
            c.obj(r, {"id", "binding", "version", "abi_sha256"})
            c.label(r["binding"], ("strong", "any"))
            if r["version"] is not None:
                c.ident(r["version"])
            if r["abi_sha256"] is not None:
                c.digest(r["abi_sha256"])
        if provider not in new:
            report.add(
                "required_library_not_in_complete_supplied_bundle"
                if current_complete
                else "required_library_observation_unknown",
                ri,
                unknown=not current_complete,
            )
            continue
        li, lib = new[provider]
        if lib["identity"] != identity:
            report.add("selected_library_identity_conflicts_with_contract", ri, li)
            continue
        if lib["architecture"] != architecture:
            report.add("selected_library_architecture_conflicts_with_contract", ri, li)
        symbols = exports_by_lib[provider]
        for name, (si, wanted) in required.items():
            if name not in symbols or not symbols[name][1]["visible"]:
                full = lib["exports_complete"] or name in symbols
                report.add(
                    "required_visible_symbol_not_recorded"
                    if full
                    else "required_symbol_observation_unknown",
                    ri,
                    si,
                    unknown=not full,
                )
                continue
            _, found = symbols[name]
            if wanted["binding"] == "strong":
                if found["binding"] == "weak":
                    report.add("required_strong_symbol_has_only_weak_binding", ri, si)
                elif found["binding"] == "unknown":
                    report.add("required_symbol_binding_unknown", ri, si, unknown=True)
            for key, code in (
                ("version", "required_symbol_version_differs"),
                ("abi_sha256", "required_symbol_abi_fingerprint_differs"),
            ):
                if wanted[key] is not None:
                    if found[key] is None:
                        report.add(
                            "required_symbol_metadata_unknown", ri, si, unknown=True
                        )
                    elif found[key] != wanted[key]:
                        report.add(code, ri, si)
    if same:
        for lib_id, (oi, lib) in old.items():
            if lib_id not in new:
                continue
            ni, current = new[lib_id]
            if (lib["identity"], lib["architecture"]) != (
                current["identity"],
                current["architecture"],
            ):
                report.add(
                    "common_library_identity_or_architecture_not_comparable",
                    oi,
                    ni,
                    unknown=True,
                )
                continue
            former = c.index(lib["exports"])
            now = exports_by_lib[lib_id]
            for name, (si, sym) in former.items():
                if not sym["visible"]:
                    continue
                if name not in now or not now[name][1]["visible"]:
                    if (
                        old_complete
                        and current_complete
                        and lib["exports_complete"]
                        and current["exports_complete"]
                    ):
                        report.add(
                            "previous_visible_export_not_recorded_visible", oi, si, ni
                        )
                    else:
                        report.add(
                            "visible_export_absence_uncertain", oi, si, ni, unknown=True
                        )
                    continue
                _, other = now[name]
                if sym["abi_sha256"] is None or other["abi_sha256"] is None:
                    report.add(
                        "public_symbol_abi_comparison_unknown", oi, si, ni, unknown=True
                    )
                elif sym["abi_sha256"] != other["abi_sha256"]:
                    report.add(
                        "common_visible_export_abi_fingerprint_changed", oi, si, ni
                    )
                if sym["version"] != other["version"]:
                    # A null version may be unversioned or simply not recorded.
                    if sym["version"] is None or other["version"] is None:
                        report.add(
                            "public_symbol_version_comparison_unknown",
                            oi,
                            si,
                            ni,
                            unknown=True,
                        )
                    else:
                        report.add(
                            "common_visible_export_recorded_version_changed", oi, si, ni
                        )
    work = 0
    for gi, raw_group in enumerate(c.array(d["exclusive_groups"], 128), 1):
        group = c.unique(c.array(c.obj(raw_group, {"libraries"})["libraries"], 64))
        if len(group) < 2:
            raise c.EvidenceError("exclusive link group requires distinct libraries")
        claims: dict[str, int] = {}
        if group - new.keys():
            report.add("exclusive_link_group_incomplete", gi, unknown=True)
        for lib_id in sorted(group & new.keys()):
            li, lib = new[lib_id]
            if not lib["exports_complete"]:
                report.add("exclusive_link_exports_partial", gi, li, unknown=True)
            for name, (_, sym) in exports_by_lib[lib_id].items():
                work += 1
                if work > 200_000:
                    raise c.EvidenceError("link group work limit exceeded")
                if sym["visible"] and sym["binding"] == "strong":
                    if name in claims:
                        report.add(
                            "exclusive_link_group_has_competing_strong_exports",
                            gi,
                            claims[name],
                            li,
                        )
                    else:
                        claims[name] = li
    return report.output()
