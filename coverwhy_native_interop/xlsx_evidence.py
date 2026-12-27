"""Inspect selected XLSX structural evidence, not formulas, values or external resources."""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any
import xml.etree.ElementTree as ET

# Reuse the exact existing no-extraction archive reader, including raw local
# filename/header consistency, link/traversal/duplicate checks and bounded inflate.
from coverwhy_package_artifacts import _zip_payload, _zip_records, _ZipRecord

from .common import EvidenceError, Report, identity

MAX_ARCHIVE = 16 * 1024 * 1024
MAX_MEMBER = 2 * 1024 * 1024
MAX_EXPANDED = 24 * 1024 * 1024
MAX_SHEETS = 128
MAX_CELLS = 50_000
MAX_NODES = 180_000
SS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"
RID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
RELTYPE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
CONTENT = "{http://schemas.openxmlformats.org/package/2006/content-types}"
CELL = re.compile(r"([A-Z]{1,3})([1-9][0-9]{0,6})\Z")
SHEET_PATH = re.compile(r"(?:/xl/)?worksheets/sheet[1-9][0-9]{0,5}\.xml\Z")


def _element(raw: bytes, tag: str) -> ET.Element:
    if len(raw) > MAX_MEMBER:
        raise EvidenceError("selected workbook XML limit")
    text = raw.decode("utf-8-sig", errors="strict")
    if "\0" in text or re.search(r"<!\s*(?:DOCTYPE|ENTITY)", text, re.IGNORECASE):
        raise EvidenceError("unsupported workbook XML declarations")
    # The parser receives only strict UTF-8 text, not bytes with auto-selected
    # UTF-16 encodings. DTDs/entity declarations are rejected before parsing.
    encoding = re.match(r"\s*<\?xml[^?]*encoding\s*=\s*['\"]([^'\"]+)['\"]", text, re.IGNORECASE)
    if encoding is not None and encoding[1].lower() not in ("utf-8", "utf8"):
        raise EvidenceError("unsupported workbook XML encoding")
    root = ET.fromstring(text)
    if root.tag != tag:
        raise EvidenceError("unexpected workbook XML root")
    stack = [(root, 0)]
    work = 0
    while stack:
        node, depth = stack.pop()
        work += 1
        if work > MAX_NODES or depth > 48 or len(node.attrib) > 128:
            raise EvidenceError("workbook XML structure limit")
        stack.extend((child, depth+1) for child in node)
    return root


def _single(parent: ET.Element, name: str) -> ET.Element | None:
    elements = parent.findall(name)
    if len(elements) > 1:
        raise EvidenceError("duplicate workbook structural element")
    return elements[0] if elements else None


class Archive:
    def __init__(self, raw: bytes) -> None:
        if len(raw) > MAX_ARCHIVE:
            raise EvidenceError("workbook archive byte limit")
        records = _zip_records(raw)
        if len(records) > 512 or sum(r.info.file_size for r in records) > MAX_EXPANDED:
            raise EvidenceError("workbook expanded size or member limit")
        self.raw = raw
        self.entries: dict[str, _ZipRecord] = {r.info.orig_filename: r for r in records if not r.info.is_dir()}
        self.read_size = 0

    def xml(self, name: str, tag: str) -> ET.Element:
        item = self.entries.get(name)
        if item is None or item.info.file_size > MAX_MEMBER:
            raise EvidenceError("missing or oversized workbook member")
        self.read_size += item.info.file_size
        if self.read_size > MAX_EXPANDED:
            raise EvidenceError("workbook selected XML budget")
        return _element(_zip_payload(self.raw, item), tag)


@dataclass
class Cell:
    slot: int
    formula: str | None
    # Unknown means a supported direct comparison is not established.
    formula_unknown: bool
    cached_error: bool
    cached_unknown: bool


@dataclass
class Sheet:
    slot: int
    state: str
    cells: dict[str, Cell] | None


@dataclass
class Workbook:
    sheets: dict[str, Sheet]
    external_links: int
    unresolved_links: int
    external_relations_not_declared: int
    total_cells: int


def _coordinate(value: str) -> tuple[str, int]:
    match = CELL.fullmatch(value)
    if not match:
        raise EvidenceError("unsupported worksheet cell coordinate")
    col = 0
    for c in match[1]:
        col = col * 26 + ord(c) - ord("A") + 1
    row = int(match[2])
    if not 1 <= row <= 1048576 or not 1 <= col <= 16384:
        raise EvidenceError("worksheet coordinate out of bounds")
    return value, row


def _cells(root: ET.Element, remaining: int) -> dict[str, Cell]:
    data = _single(root, SS+"sheetData")
    if data is None:
        raise EvidenceError("worksheet has no explicit cell data")
    result: dict[str, Cell] = {}
    rows: set[int] = set()
    for r in data:
        if r.tag != SS+"row":
            raise EvidenceError("unsupported sheet data element")
        raw_row = r.get("r", "")
        if not re.fullmatch(r"[1-9][0-9]{0,6}", raw_row):
            raise EvidenceError("unsupported row coordinate")
        row = int(raw_row)
        if row > 1048576 or row in rows:
            raise EvidenceError("ambiguous row coordinate")
        rows.add(row)
        for node in r:
            if node.tag != SS+"c":
                raise EvidenceError("unsupported row child")
            loc, coordinate_row = _coordinate(node.get("r", ""))
            if coordinate_row != row or loc in result or len(result) >= remaining:
                raise EvidenceError("ambiguous cell identity or cell budget")
            f = _single(node, SS+"f")
            v = _single(node, SS+"v")
            cell_type = node.get("t", "n")
            if cell_type not in ("n", "s", "str", "b", "e", "d", "inlineStr"):
                raise EvidenceError("unsupported cell type")
            unknown_markup = any(child.tag not in (SS+"f", SS+"v", SS+"is") for child in node)
            plain_formula = (not unknown_markup and f is not None and f.get("t", "normal") == "normal"
                             and not (set(f.attrib) - {"t"}) and bool(f.text) and len(f) == 0)
            if plain_formula and len(f.text or "") > 32768:  # type: ignore[union-attr]
                raise EvidenceError("formula length")
            # Cached markup, not computed semantics. Empty string cache may be
            # meaningful; label empty result evidence unknown rather than absent.
            cache_present = v is not None and v.text is not None and len(v) == 0
            cache_error = cell_type == "e" and cache_present
            cached_unknown = f is not None and (not cache_present or cell_type in ("s", "inlineStr"))
            result[loc] = Cell(len(result)+1, f.text if plain_formula and f is not None else None,
                               unknown_markup or (f is not None and not plain_formula), cache_error, cached_unknown)
    return result


def parse(raw: bytes) -> Workbook:
    archive = Archive(raw)
    content = archive.xml("[Content_Types].xml", CONTENT+"Types")
    workbook_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"
    main = [x for x in content if x.tag == CONTENT+"Override" and x.get("PartName") == "/xl/workbook.xml"]
    if len(main) != 1 or main[0].get("ContentType") != workbook_type:
        raise EvidenceError("only ordinary XLSX workbook content")
    if any("macroEnabled" in (x.get("ContentType") or "") or "vbaProject" in (x.get("ContentType") or "") for x in content):
        raise EvidenceError("macro-enabled workbook unsupported")
    root = archive.xml("xl/workbook.xml", SS+"workbook")
    relation_xml = archive.xml("xl/_rels/workbook.xml.rels", REL+"Relationships")
    rels: dict[str, tuple[str, str, str]] = {}
    for record in relation_xml:
        if record.tag != REL+"Relationship" or len(rels) >= 1024:
            raise EvidenceError("unsupported workbook relationship")
        ident = identity(record.get("Id"))
        relation_type = identity(record.get("Type"))
        target = identity(record.get("Target"))
        mode = record.get("TargetMode", "Internal")
        if ident in rels or mode not in ("Internal", "External"):
            raise EvidenceError("ambiguous workbook relationship")
        rels[ident] = relation_type, target, mode
    sheets = _single(root, SS+"sheets")
    if sheets is None or not 1 <= len(sheets) <= MAX_SHEETS:
        raise EvidenceError("workbook sheet count")
    result: dict[str, Sheet] = {}
    used_ids: set[str] = set()
    used_targets: set[str] = set()
    used_sheet_ids: set[str] = set()
    names: set[str] = set()
    total_cells = 0
    for record in sheets:
        if record.tag != SS+"sheet":
            raise EvidenceError("unsupported sheet declaration")
        name = identity(record.get("name"), 31)
        sid = record.get("sheetId", "")
        if not re.fullmatch(r"[1-9][0-9]{0,9}", sid) or int(sid) > 4294967295:
            raise EvidenceError("invalid sheet identity")
        rid = identity(record.get(RID))
        state = record.get("state", "visible")
        if name.casefold() in names or sid in used_sheet_ids or rid in used_ids or state not in ("visible", "hidden", "veryHidden"):
            raise EvidenceError("ambiguous sheet identity or state")
        names.add(name.casefold())
        used_ids.add(rid)
        used_sheet_ids.add(sid)
        relation = rels.get(rid)
        cells = None
        if relation is not None and relation[0] == RELTYPE+"worksheet" and relation[2] == "Internal":
            target = relation[1]
            if SHEET_PATH.fullmatch(target) is not None:
                full = target[1:] if target.startswith("/") else "xl/"+target
                if full in used_targets:
                    raise EvidenceError("multiple sheets refer to the same XML part")
                used_targets.add(full)
                cell_root = archive.xml(full, SS+"worksheet")
                cells = _cells(cell_root, MAX_CELLS-total_cells)
                total_cells += len(cells)
        result[name] = Sheet(len(result)+1, state, cells)
    refs = _single(root, SS+"externalReferences")
    declared = 0
    unresolved = 0
    seen_refs: set[str] = set()
    if refs is not None:
        for record in refs:
            if record.tag != SS+"externalReference" or len(seen_refs) >= 512:
                raise EvidenceError("unsupported external link declaration")
            rid = identity(record.get(RID))
            if rid in seen_refs:
                raise EvidenceError("duplicate external link declaration")
            seen_refs.add(rid)
            relation = rels.get(rid)
            if relation is None or relation[0] != RELTYPE+"externalLink":
                unresolved += 1
            else:
                declared += 1
            # External link XML, external workbook, external path and URL are
            # intentionally not read/resolved/exposed, even if a member exists.
    orphan = sum(1 for key, row in rels.items() if row[0] == RELTYPE+"externalLink" and key not in seen_refs)
    return Workbook(result, declared, unresolved, orphan, total_cells)


def analyze(old_raw: bytes, new_raw: bytes, same: bool) -> dict[str, Any]:
    old, new = parse(old_raw), parse(new_raw)
    r = Report("xlsx-evidence")
    for side, wb in ((1, old), (2, new)):
        for sheet in wb.sheets.values():
            if sheet.state != "visible":
                r.add("workbook_declares_hidden_sheet", side, sheet.slot)
            if sheet.cells is None:
                r.add("sheet_cell_scope_unreviewed", side, sheet.slot, uncertain=True)
                continue
            for cell in sheet.cells.values():
                if cell.formula_unknown:
                    r.add("formula_form_not_compared", side, sheet.slot, cell.slot, uncertain=True)
                if cell.cached_error:
                    r.add("cell_has_recorded_error_cache_type", side, sheet.slot, cell.slot)
                if cell.cached_unknown:
                    r.add("formula_cached_result_not_established", side, sheet.slot, cell.slot, uncertain=True)
        for slot in range(1, wb.external_links+1):
            r.add("workbook_records_external_workbook_link", side, slot)
        for slot in range(1, wb.unresolved_links+wb.external_relations_not_declared+1):
            r.add("external_link_relationship_scope_unestablished", side, slot, uncertain=True)
    if not same:
        r.add("worksheet_cell_comparison_scope_unattested", 1, 2, uncertain=True)
    else:
        for name, a in old.sheets.items():
            b = new.sheets.get(name)
            if b is None:
                r.add("prior_sheet_not_observed_at_exact_candidate_name", a.slot, uncertain=True)
                continue
            if a.state != b.state:
                r.add("matched_sheet_visibility_declaration_changed", a.slot, b.slot)
            if a.cells is None or b.cells is None:
                r.add("paired_sheet_formula_comparison_unavailable", a.slot, b.slot, uncertain=True)
                continue
            # An unsupported array/shared/opaque formula anchor can govern
            # other cells without a separate <f> element at those addresses.
            # Until the complete range semantics are supported, avoid claiming
            # scalar absence or introduction anywhere in this paired sheet.
            if any(cell.formula_unknown for cell in a.cells.values()) or any(cell.formula_unknown for cell in b.cells.values()):
                r.add("paired_sheet_contains_unsupported_formula_scope", a.slot, b.slot, uncertain=True)
                continue
            for key, before in a.cells.items():
                after = b.cells.get(key)
                if before.formula_unknown or (after is not None and after.formula_unknown):
                    continue
                if before.formula is not None:
                    if after is None:
                        r.add("prior_scalar_formula_cell_not_recorded_at_same_address", a.slot, before.slot, b.slot)
                    elif after.formula is None:
                        # Do not call it overwritten: this is literal evidence at
                        # the same explicitly declared comparable address.
                        r.add("prior_scalar_formula_not_declared_at_matching_cell", a.slot, before.slot, b.slot, after.slot)
                    elif before.formula != after.formula:
                        r.add("same_cell_scalar_formula_text_changed", a.slot, before.slot, b.slot, after.slot)
            for key, after in b.cells.items():
                prior = a.cells.get(key)
                if after.formula is not None and (prior is None or (prior.formula is None and not prior.formula_unknown)):
                    r.add("candidate_scalar_formula_new_at_recorded_address", b.slot, after.slot)
        for name, b in new.sheets.items():
            if name not in old.sheets:
                r.add("candidate_sheet_not_observed_at_exact_prior_name", b.slot, uncertain=True)
    return r.result(sheet_counts=[len(old.sheets), len(new.sheets)], parsed_cell_counts=[old.total_cells,new.total_cells],
                    recorded_external_link_counts=[old.external_links,new.external_links],
                    scope_attested_by_caller=same, calculated_or_rendered_workbook=False,
                    external_workbook_resources_read=False)
