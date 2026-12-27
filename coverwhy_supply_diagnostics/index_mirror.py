"""Compare saved Python Simple Repository JSON project-detail receipts offline."""

from __future__ import annotations

from typing import Any

from . import common as c
from .wheelhouse import name

STATUSES = ("active", "archived", "quarantined", "deprecated")


def text(value: Any, limit: int = 1024) -> str:
    if (
        not isinstance(value, str)
        or len(value) > limit
        or not value
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)
    ):
        raise c.EvidenceError("unsupported saved index string")
    return value


def mapping(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise c.EvidenceError("expected saved index object")
    return value


def sha(value: Any) -> str | None:
    h = mapping(value).get("sha256")
    return None if h is None else c.digest(h)


def metadata(value: Any) -> tuple[bool, str | None]:
    if type(value) is bool:
        return value, None
    m = mapping(value)
    return bool(m), sha(m)


def sidecar(
    row: dict[str, Any], report: c.Report, side: int, slot: int
) -> tuple[bool, str | None] | None:
    core = metadata(row["core-metadata"]) if "core-metadata" in row else None
    legacy = (
        metadata(row["dist-info-metadata"]) if "dist-info-metadata" in row else None
    )
    if (
        core is not None
        and legacy is not None
        and (
            core[0] != legacy[0]
            or (core[1] is not None and legacy[1] is not None and core[1] != legacy[1])
        )
    ):
        report.add("index_sidecar_alias_evidence_conflicts", side, slot, unknown=True)
        return None
    return core if core is not None else legacy


def snapshot(
    raw: Any, report: c.Report, side: int
) -> tuple[str, dict[str, dict[str, Any]], set[str] | None, str | None]:
    d = mapping(raw)
    meta = mapping(d.get("meta"))
    api = meta.get("api-version")
    if api not in ("1.0", "1.1", "1.2", "1.3", "1.4"):
        raise c.EvidenceError("unsupported Simple JSON API version")
    project = name(d.get("name"))
    status = None
    if api == "1.4":
        if "project-status" in d:
            st = mapping(d["project-status"]).get("status")
            if st is not None and st in STATUSES:
                status = st
        elif "project-status" not in meta:
            status = "active"  # default per project status specification
    versions = None
    if "versions" in d:
        values = [text(v, 128) for v in c.array(d["versions"], 4000)]
        if len(values) != len(set(values)):
            raise c.EvidenceError("duplicate index version record")
        versions = set(values)
    rows = {}
    for i, rawfile in enumerate(c.array(d.get("files"), 4000), 1):
        row = mapping(rawfile)
        fname = text(row.get("filename"), 256)
        if (
            "/" in fname
            or "\\" in fname
            or ":" in fname
            or fname in (".", "..")
            or fname in rows
        ):
            raise c.EvidenceError("unsafe or ambiguous index filename")
        text(row.get("url"), 2048)  # never opened or emitted
        h = sha(row.get("hashes"))
        yank = row.get("yanked", False)
        if type(yank) is not bool and (not isinstance(yank, str) or not yank):
            raise c.EvidenceError("unsupported recorded yanked state")
        py = row.get("requires-python")
        if py is not None:
            py = text(py, 512)
        size = None if "size" not in row else c.integer(row["size"])
        provenance = None
        if "provenance" in row:
            value = row["provenance"]
            if value is not None:
                text(value, 2048)
            provenance = value is not None
        rows[fname] = {
            "slot": i,
            "sha256": h,
            "yanked": bool(yank),
            "requires_python": py,
            "size": size,
            "sidecar": sidecar(row, report, side, i),
            "provenance": provenance,
        }
    return project, rows, versions, status


def analyze(data: Any) -> dict[str, Any]:
    d = c.obj(
        data,
        {
            "schema",
            "same_scope",
            "primary_complete",
            "mirror_complete",
            "primary",
            "mirror",
        },
    )
    if d["schema"] != "coverwhy-index-mirror-v1":
        raise c.EvidenceError("unsupported index mirror wrapper")
    report = c.Report("index-mirror")
    same = c.boolean(d["same_scope"])
    pc = c.boolean(d["primary_complete"])
    mc = c.boolean(d["mirror_complete"])
    pn, primary, pv, ps = snapshot(d["primary"], report, 1)
    mn, mirror, mv, ms = snapshot(d["mirror"], report, 2)
    if pn != mn or not same:
        report.add("index_project_or_capture_scope_not_comparable", unknown=True)
        return report.output()
    if pc and mc:
        for f in sorted(primary.keys() - mirror.keys()):
            report.add("file_inventory_asymmetric", 1, primary[f]["slot"])
        for f in sorted(mirror.keys() - primary.keys()):
            report.add("file_inventory_asymmetric", 2, mirror[f]["slot"])
    else:
        report.add("index_file_inventory_scope_partial", unknown=True)
    for fname in sorted(primary.keys() & mirror.keys()):
        a, b = primary[fname], mirror[fname]
        i, j = a["slot"], b["slot"]
        for key, code in (
            ("sha256", "same_filename_recorded_sha256_differs"),
            ("requires_python", "same_filename_requires_python_declaration_differs"),
            ("size", "same_filename_recorded_size_differs"),
            ("provenance", "same_filename_provenance_pointer_presence_differs"),
        ):
            x, y = a[key], b[key]
            if x is None or y is None:
                report.add(
                    "common_file_metadata_evidence_not_both_recorded",
                    i,
                    j,
                    unknown=True,
                )
            elif x != y:
                report.add(code, i, j)
        if a["yanked"] != b["yanked"]:
            report.add("same_filename_yanked_state_differs", i, j)
        old, new = a["sidecar"], b["sidecar"]
        if old is None or new is None:
            report.add("sidecar_availability_not_both_recorded", i, j, unknown=True)
        elif old[0] != new[0]:
            report.add("same_filename_sidecar_availability_differs", i, j)
        elif old[0] and new[0]:
            if old[1] is None or new[1] is None:
                report.add("sidecar_digest_not_both_recorded", i, j, unknown=True)
            elif old[1] != new[1]:
                report.add("same_filename_sidecar_digest_differs", i, j)
    if not (pc and mc) or pv is None or mv is None:
        report.add("index_version_inventory_comparison_unknown", unknown=True)
    elif pv != mv:
        report.add("recorded_project_version_sets_differ")
    if ps is None or ms is None:
        report.add("index_project_status_comparison_unknown", unknown=True)
    elif ps != ms:
        report.add("recorded_project_status_markers_differ")
    return report.output()
