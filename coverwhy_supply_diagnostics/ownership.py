"""Recorded installation ownership, import and script provider conflicts."""

from __future__ import annotations

import re
from pathlib import PurePosixPath
from typing import Any

from . import common as c

MODULE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*){0,15}\Z")


def path(value: Any) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > 256
        or "\\" in value
        or ":" in value
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)
    ):
        raise c.EvidenceError("unsupported declared relative file identity")
    p = PurePosixPath(value)
    if (
        p.is_absolute()
        or p.as_posix() != value
        or any(part in ("..", ".") for part in p.parts)
        or value == "."
    ):
        raise c.EvidenceError("unsupported declared relative file identity")
    return value


def module(value: Any) -> str:
    if not isinstance(value, str) or len(value) > 192 or not MODULE.fullmatch(value):
        raise c.EvidenceError("expected explicit import identity")
    return value


def analyze(data: Any) -> dict[str, Any]:
    d = c.obj(
        data, {"schema", "roots", "distributions", "observed_files", "expected_imports"}
    )
    if d["schema"] != "coverwhy-installed-ownership-v1":
        raise c.EvidenceError("unsupported installed ownership schema")
    report = c.Report("ownership")
    roots = c.index(c.array(d["roots"], 32))
    if not roots:
        raise c.EvidenceError("at least one explicit installation root required")
    for r, row in roots.values():
        c.obj(row, {"id", "files_complete", "providers_complete"})
        if not c.boolean(row["files_complete"]) or not c.boolean(
            row["providers_complete"]
        ):
            report.add("root_evidence_partial", r, unknown=True)
    ds = c.index(c.array(d["distributions"], 256))
    owners: dict[tuple[str, str], list[tuple[int, int, str | None]]] = {}
    imports: dict[str, list[tuple[int, int, int, str]]] = {}
    scripts: dict[str, list[tuple[int, int, str, str | None]]] = {}
    for di, raw in ds.values():
        item = c.obj(raw, {"id", "root", "files", "imports", "scripts"})
        rt = c.ident(item["root"])
        if rt not in roots:
            raise c.EvidenceError("unknown declared installation root")
        rank = roots[rt][0]
        seen_files = set()
        for fi, raw_file in enumerate(c.array(item["files"], 1024), 1):
            file = c.obj(raw_file, {"path", "sha256"})
            p = path(file["path"])
            h = None if file["sha256"] is None else c.digest(file["sha256"])
            if p in seen_files:
                raise c.EvidenceError("duplicate file ownership record")
            seen_files.add(p)
            owners.setdefault((rt, p), []).append((di, fi, h))
        seen_imports = set()
        for ii, raw_import in enumerate(c.array(item["imports"], 512), 1):
            entry = c.obj(raw_import, {"name", "kind"})
            name = module(entry["name"])
            kind = c.label(entry["kind"], ("module", "package", "namespace"))
            if name in seen_imports:
                raise c.EvidenceError("duplicate import provider")
            seen_imports.add(name)
            imports.setdefault(name, []).append((rank, di, ii, kind))
        seen_scripts = set()
        for si, raw_script in enumerate(c.array(item["scripts"], 256), 1):
            script = c.obj(raw_script, {"name", "target", "expected_provider"})
            name = c.ident(script["name"])
            target = module(script["target"])
            provider = (
                None
                if script["expected_provider"] is None
                else c.ident(script["expected_provider"])
            )
            if provider is not None and provider not in ds:
                raise c.EvidenceError("unknown declared script expected provider")
            if name in seen_scripts:
                raise c.EvidenceError("duplicate script claim")
            seen_scripts.add(name)
            scripts.setdefault(name, []).append((di, si, target, provider))
    observed = {}
    for oi, raw in enumerate(c.array(d["observed_files"], 4000), 1):
        row = c.obj(raw, {"root", "path", "sha256"})
        rt, p = c.ident(row["root"]), path(row["path"])
        if rt not in roots or (rt, p) in observed:
            raise c.EvidenceError("ambiguous observed file/root identity")
        observed[rt, p] = oi, None if row["sha256"] is None else c.digest(row["sha256"])
    for key, claims in owners.items():
        if len(claims) > 1:
            report.add(
                "multiple_distributions_claim_same_file", claims[0][0], claims[0][1]
            )
            if len({h for _, _, h in claims if h is not None}) > 1:
                report.add(
                    "file_owner_digest_claims_disagree", claims[0][0], claims[0][1]
                )
        if key not in observed:
            complete = roots[key[0]][1]["files_complete"]
            report.add(
                "declared_file_missing_from_complete_observation"
                if complete
                else "declared_file_observation_unknown",
                claims[0][0],
                claims[0][1],
                unknown=not complete,
            )
        else:
            oi, h = observed[key]
            for di, fi, expected in claims:
                if expected is None or h is None:
                    report.add("observed_file_digest_unknown", di, fi, oi, unknown=True)
                elif h != expected:
                    report.add("observed_installed_byte_digest_differs", di, fi, oi)
    for key, (oi, _) in observed.items():
        if key not in owners:
            complete = roots[key[0]][1]["providers_complete"]
            report.add(
                "observed_file_has_no_declared_owner"
                if complete
                else "file_owner_inventory_partial",
                oi,
                unknown=not complete,
            )
    provider_scope = all(row["providers_complete"] for _, row in roots.values())

    def concrete(name: str) -> list[tuple[int, int, int, str]]:
        return sorted(x for x in imports.get(name, []) if x[3] != "namespace")

    for import_claims in imports.values():
        by_root: dict[int, list[tuple[int, int, int, str]]] = {}
        for import_row in import_claims:
            by_root.setdefault(import_row[0], []).append(import_row)
        for import_group in by_root.values():
            if len(import_group) > 1 and any(x[3] != "namespace" for x in import_group):
                report.add(
                    "import_provider_collision_in_same_root",
                    import_group[0][1],
                    import_group[0][2],
                )
    for ei, raw in enumerate(c.array(d["expected_imports"], 512), 1):
        expected_import = c.obj(raw, {"name", "provider"})
        name, provider = (
            module(expected_import["name"]),
            c.ident(expected_import["provider"]),
        )
        if provider not in ds:
            raise c.EvidenceError("unknown expected import provider")
        di = ds[provider][0]
        rows = concrete(name)
        matching = [r for r in rows if r[1] == di]
        if not matching or not rows or not provider_scope:
            report.add("expected_import_precedence_unknown", ei, unknown=True)
        elif rows[0][0] < matching[0][0]:
            report.add(
                "expected_import_provider_has_earlier_concrete_provider",
                ei,
                rows[0][1],
                di,
            )
    for script_group in scripts.values():
        if len(script_group) > 1:
            report.add(
                "multiple_distributions_claim_same_script_name",
                script_group[0][0],
                script_group[0][1],
            )
        for di, si, target, provider in script_group:
            rows = concrete(target)
            if not rows:
                report.add(
                    "script_target_has_no_recorded_concrete_import"
                    if provider_scope
                    else "script_target_provider_unknown",
                    di,
                    si,
                    unknown=not provider_scope,
                )
            elif provider is not None:
                first = [row for row in rows if row[0] == rows[0][0]]
                if not provider_scope or len(first) != 1:
                    report.add("script_target_precedence_unknown", di, si, unknown=True)
                elif first[0][1] != ds[provider][0]:
                    report.add(
                        "script_target_first_provider_differs_from_contract",
                        di,
                        si,
                        first[0][1],
                    )
    return report.output()
