"""Explicit bounded multi-output writer for already saved advisory reports."""
from __future__ import annotations

from base64 import b64encode
from contextlib import ExitStack
from dataclasses import dataclass
from hashlib import sha256
import html
import json
import os
from pathlib import Path
import re
import stat
import sys
from typing import Any, Mapping, Optional, cast
import uuid

from coverwhy import parse_threshold
from coverwhy_annotations import (
    HIGHLIGHT_STATES, MAX_HIGHLIGHT_FILES, MAX_HIGHLIGHT_FILE_BYTES, MAX_HIGHLIGHT_ROWS,
    SourceHighlight, SourceHighlightFile, _safe_path, project_annotations, workflow_commands,
)
from coverwhy_changed_quality import MAX_PATCH_BYTES, render_quality_output
from coverwhy_diff_review_summary import render_markdown
from coverwhy_evidence_io import EvidenceArgumentParser, MAX_OUTPUT_BYTES, _check_windows_drive, _lexical_path, read_selected_bytes
from coverwhy_workspace import safeio

MAX_INPUT = 16 * 1024 * 1024
FORMATS = {"json": (".json",), "markdown": (".md", ".markdown"), "html": (".html", ".htm"),
           "annotations": (".txt", ".log")}
ERROR = "Invalid, unsafe or unavailable report destination or saved evidence."
MAX_COORD = 2_147_483_647


class ReportWriteError(ValueError):
    """Curated diagnostic; no arbitrary target paths or source text printed."""


@dataclass(frozen=True)
class WriteReceipt:
    written: tuple[str, ...]
    analyzer_status: int


def _need(ok: bool) -> None:
    if not ok:
        raise ReportWriteError(ERROR)


def _int(value: Any, minimum: int = 0) -> int:
    _need(type(value) is int and minimum <= value <= MAX_COORD)
    return value


def _object(value: Any) -> dict:
    _need(type(value) is dict)
    return value


def _pairs(values: list[tuple[str, Any]]) -> dict:
    result = {}
    for key, value in values:
        _need(key not in result)
        result[key] = value
    return result


def _invalid_constant(value: str) -> Any:
    raise ReportWriteError(ERROR)


def _digest_field(value: Any, *, revision: bool = False) -> bool:
    return type(value) is str and re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})" if revision else r"[0-9a-f]{64}", value) is not None


def _validate_custom_receipt(report: dict) -> None:
    custom = report.get("custom_report_receipt")
    external = report.get("external_execution_receipt")
    if report.get("format") != "custom-json":
        _need(custom is None and external is None)
        return
    _need(set(report["counts"]) == {"changed","outside_changed_lines","outside_patch","unresolved"})
    receipt = _object(custom)
    _need(set(receipt) == {"schema", "report_sha256", "neutral_report_sha256", "mapping_sha256",
                          "source_revision", "configuration_sha256", "declared_inventory_files",
                          "decoded_report_complete", "report_provenance_verified"})
    _need(receipt["schema"] == "coverwhy-custom-quality-receipt-v1"
          and _digest_field(receipt["report_sha256"]) and _digest_field(receipt["neutral_report_sha256"])
          and receipt["report_provenance_verified"] is False and report.get("report_provenance_verified") is False
          and type(receipt["decoded_report_complete"]) is bool
          and report.get("report_complete") is receipt["decoded_report_complete"]
          and type(report.get("scope_attested_by_caller")) is bool
          and report.get("checker_receipt") is None)
    revision, configuration, inventory = (receipt["source_revision"], receipt["configuration_sha256"],
                                          receipt["declared_inventory_files"])
    _need(revision is None or _digest_field(revision, revision=True))
    _need(configuration is None or _digest_field(configuration))
    _need(inventory is None or 0 <= _int(inventory) <= 50_000)
    if receipt["decoded_report_complete"]:
        _need(revision is not None and configuration is not None and inventory is not None)
    mapping = receipt["mapping_sha256"]
    if mapping is None:
        _need(receipt["report_sha256"] == receipt["neutral_report_sha256"])
    else:
        _need(_digest_field(mapping) and not receipt["decoded_report_complete"]
              and revision is None and configuration is None)
    if external is not None:
        ext = _object(external)
        _need(set(ext) == {"kind", "executable_sha256", "argv_sha256", "source_file_count",
                           "source_scope_sha256", "stdout_sha256", "exit_code", "source_snapshot_verified",
                           "caller_attested_execution", "report_provenance_verified", "isolation"})
        _need(ext["kind"] == "explicit_trusted_external_executable"
              and ext["isolation"] == "copied_sources_not_os_sandbox"
              and all(_digest_field(ext[key]) for key in ("executable_sha256","argv_sha256","source_scope_sha256","stdout_sha256"))
              and ext["stdout_sha256"] == receipt["report_sha256"] and
              type(ext["exit_code"]) is int and ext["exit_code"] in (0,1)
              and ext["source_snapshot_verified"] is True and ext["caller_attested_execution"] is True
              and ext["report_provenance_verified"] is False
              and 0 < _int(ext["source_file_count"]) <= 256)
        _need(inventory is None or inventory == ext["source_file_count"])
        _need(ext["exit_code"] == 0 or sum(report["counts"].values()) > 0)
    counts = report["counts"]
    complete = report.get("status") == "complete_attested"
    if complete:
        _need(receipt["decoded_report_complete"] and inventory is not None and inventory > 0
              and report["scope_attested_by_caller"] is True and counts["unresolved"] == 0
              and _int(report.get("ambiguous_paths")) == 0
              and _int(report.get("changed_files_without_scope_evidence")) == 0
              and _int(report.get("changed_files_without_source_proof")) == 0
              and _int(report.get("opaque_files")) == 0
              and 0 < _int(report.get("source_verified_changed_files")) <= inventory)
    gate = report.get("changed_quality_gate")
    if gate is not None:
        gate = _object(gate)
        budget = gate["max_changed_findings"]
        minimum = gate["min_clean_changed_percent"]
        _need(budget is not None or minimum is not None)
        failures = []
        if budget is not None:
            _need(0 <= _int(budget) <= 50_000)
            if counts["changed"] > budget:
                failures.append("observed_changed_finding_budget_exceeded")
        threshold = None if minimum is None else parse_threshold(minimum,name="saved quality threshold",maximum=100)
        if not complete:
            failures.append("insufficient_attested_changed_line_evidence")
        elif threshold is not None:
            fraction = report["attested_clean_changed_line_fraction"]
            if 100 * fraction[0] < threshold * fraction[1]:
                failures.append("attested_clean_changed_line_percent_below_minimum")
        _need(gate["complete"] is complete and gate["failures"] == failures
              and gate["status"] == ("fail" if failures else "pass"))


def _quality_validate(report: dict) -> None:
    """Validate saved quality fields actually consumed by the human view."""
    _need(report.get("status") in ("complete_attested", "inconclusive", "no_changed_lines"))
    counts = _object(report.get("counts"))
    states = ("changed", "outside_changed_lines", "outside_patch", "unresolved")
    for key in states:
        _int(counts.get(key))
    total = _int(report.get("changed_textual_lines"))
    affected = _int(report.get("observed_affected_changed_lines"))
    _need(affected <= total)
    fraction = report.get("attested_clean_changed_line_fraction")
    if fraction is not None:
        _need(type(fraction) is list and len(fraction) == 2 and _int(fraction[0]) == total - affected
              and _int(fraction[1]) == total and total > 0 and report["status"] == "complete_attested")
    else:
        _need(report["status"] != "complete_attested")
    for key in ("changed_files_without_scope_evidence", "changed_files_without_source_proof", "opaque_files", "omitted_rows"):
        _int(report.get(key))
    rows = report.get("rows")
    _need(type(rows) is list and len(rows) <= 1000)
    observed = dict.fromkeys(states, 0)
    for raw in cast(list, rows):
        row = _object(raw)
        state = row.get("classification")
        _need(type(state) is str and state in observed)
        observed[cast(str,state)] += 1
        _need(row.get("severity") in ("error", "warning", "note", "info", "none", "unspecified"))
        alias = row.get("path")
        _need(alias is None or (type(alias) is str and re.fullmatch(r"file-[1-9][0-9]{0,9}", alias) is not None))
        for key in ("start_line", "end_line"):
            if row.get(key) is not None:
                _int(row[key], 1)
        # Existing renderer escapes and bounds opt-in path/rule strings.
        for key in ("path_text", "rule"):
            value = row.get(key)
            _need(value is None or (type(value) is str and 0 < len(value) <= 8192))
    _need(all(observed[key] <= counts[key] for key in states)
          and sum(counts[k] - observed[k] for k in states) == report["omitted_rows"])
    gate = report.get("changed_quality_gate")
    if gate is not None:
        gate = _object(gate)
        _need(gate.get("status") in ("pass", "fail") and type(gate.get("complete")) is bool)
        _need(type(gate.get("failures")) is list and all(type(f) is str for f in gate["failures"]))
        max_count = gate.get("max_changed_findings")
        minimum = gate.get("min_clean_changed_percent")
        if max_count is not None:
            _int(max_count)
        threshold = None
        if minimum is not None:
            _need(type(minimum) is str and len(minimum) <= 100)
            threshold = parse_threshold(minimum, name="saved quality threshold", maximum=100)
        if gate["status"] == "pass":
            _need(gate["complete"] and not gate["failures"] and fraction is not None
                  and (max_count is None or counts["changed"] <= max_count)
                  and (threshold is None or 100 * fraction[0] >= threshold * fraction[1]))
    _validate_custom_receipt(report)
    receipt = report.get("checker_receipt")
    if receipt is not None:
        receipt = _object(receipt)
        _need(receipt.get("tool") in ("ruff", "pyflakes", "flake8", "pycodestyle") and 0 < _int(receipt.get("source_files")) <= 128
              and type(receipt.get("snapshot_sha256")) is str and re.fullmatch(r"[0-9a-f]{64}",receipt["snapshot_sha256"]) is not None)


def _inert_html(markdown: str) -> str:
    return ('<!doctype html>\n<html lang="en"><head><meta charset="utf-8">\n'
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; base-uri \'none\'; form-action \'none\'">\n'
            '<title>CoverWhy changed review</title></head><body><main><h1>CoverWhy changed review</h1><pre>'
            + html.escape(markdown,quote=True) + '</pre></main></body></html>')



# Fixed offline script. The only source bytes are deliberately chosen by the
# person viewing the file. They are not stored, uploaded, inserted as HTML,
# or retained in the report. A sequence guard prevents stale async selection
# or a cleared page from displaying an earlier choice.
_HIGHLIGHT_SCRIPT = """(() => {
  "use strict";
  const maxBytes = 524288;
  const clears = [];
  for (const panel of document.querySelectorAll(".source-highlight-file")) {
    const input = panel.querySelector('input[type="file"]');
    const status = panel.querySelector(".source-highlight-status");
    const rows = Array.from(panel.querySelectorAll("tr[data-line]"));
    let sequence = 0;
    const clear = (message = "Source not loaded.") => {
      sequence += 1;
      input.value = "";
      for (const row of rows) row.querySelector("code").textContent = "[source withheld]";
      status.textContent = message;
    };
    clears.push(clear);
    panel.querySelector("button").addEventListener("click", () => clear());
    input.addEventListener("change", async () => {
      const file = input.files && input.files.length === 1 ? input.files[0] : null;
      clear("Checking local file...");
      const current = sequence;
      if (!file) { clear(); return; }
      try {
        if (file.size > maxBytes || !globalThis.crypto || !crypto.subtle) throw new Error();
        const data = await file.arrayBuffer();
        if (data.byteLength > maxBytes || data.byteLength !== file.size) throw new Error();
        const hash = await crypto.subtle.digest("SHA-256", data);
        const hex = Array.from(new Uint8Array(hash), n => n.toString(16).padStart(2, "0")).join("");
        if (current !== sequence) return;
        if (hex !== panel.dataset.sourceSha256) {
          clear("File does not match the verified Git source. No source displayed.");
          return;
        }
        const text = new TextDecoder("utf-8", {fatal:true}).decode(data).replace(/\\r\\n/g, "\\n");
        if (text.includes("\\r") || text.includes("\\x00")) throw new Error();
        const lines = text.split("\\n");
        if (lines[lines.length - 1] === "") lines.pop();
        const numbers = rows.map(row => Number(row.dataset.line));
        if (!numbers.every(n => Number.isSafeInteger(n) && n > 0 && n <= lines.length)) throw new Error();
        for (let i = 0; i < rows.length; i++) {
          const shown = lines[numbers[i] - 1].replace(/[\\u0001-\\u0008\\u000b-\\u001f\\u007f-\\u009f\\u061c\\u200b-\\u200f\\u202a-\\u202e\\u2060-\\u206f\\ufeff]/g,
            c => "\\\\u" + c.charCodeAt(0).toString(16).padStart(4, "0"));
          rows[i].querySelector("code").textContent = shown;
        }
        status.textContent = "Exact source bytes matched. Local display only; code may contain secrets.";
      } catch (_) {
        if (current === sequence) clear("Unable to verify this local UTF-8 file. No source displayed.");
      }
    });
  }
  window.addEventListener("pagehide", () => { for (const clear of clears) clear(); });
})();"""
_HIGHLIGHT_STYLE = """body{font-family:system-ui,sans-serif;margin:1rem;line-height:1.4}
pre{white-space:pre-wrap;overflow-wrap:anywhere}table{border-collapse:collapse;width:100%;margin:.6rem 0 1.4rem}
td,th{text-align:left;border:1px solid #9ca3af;padding:.35rem;vertical-align:top}
td:first-child{width:4rem;text-align:right}td:nth-child(2){width:11rem}
code{white-space:pre-wrap;overflow-wrap:anywhere}
.covered{background:#d1fae5;color:#064e3b}.uncovered{background:#fee2e2;color:#7f1d1d}
.unmeasured,.unknown{background:#fef3c7;color:#78350f}.non_code,.context{background:#f3f4f6;color:#1f2937}
.source-highlight-file{margin-top:1.2rem}.source-highlight-status{font-weight:bold}"""
_HIGHLIGHT_LABELS = {"covered": "Covered", "uncovered": "Uncovered", "unmeasured": "Not measured",
                     "unknown": "Unresolved", "non_code": "Proved non-code", "context": "Unchanged context"}


def _csp_hash(content: str) -> str:
    return "sha256-" + b64encode(sha256(content.encode("utf-8")).digest()).decode("ascii")


def _highlight_html(markdown: str, projection: SourceHighlight) -> str:
    """Render a fixed, no-network local-file inspector and escaped metadata."""
    _need(isinstance(projection, SourceHighlight) and type(projection.files) is tuple
          and len(projection.files) <= MAX_HIGHLIGHT_FILES)
    _need(MAX_HIGHLIGHT_FILE_BYTES == 524288)  # fixed browser bound stays coupled to the live projector.
    _int(projection.opaque_omitted)
    parts = ['<!doctype html>\n<html lang="en"><head><meta charset="utf-8">\n',
             '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
             'base-uri \'none\'; form-action \'none\'; connect-src \'none\'; script-src \''
             + _csp_hash(_HIGHLIGHT_SCRIPT) + '\'; style-src \'' + _csp_hash(_HIGHLIGHT_STYLE) + '\'">',
             '<title>CoverWhy changed review</title><style>' + _HIGHLIGHT_STYLE + '</style></head><body><main>',
             '<h1>CoverWhy changed review</h1><pre>' + html.escape(markdown, quote=True) + '</pre>',
             '<h2>Optional local source highlighting</h2><p>This report contains file paths, line locations, '
             'coverage labels and full-file SHA-256 values, but no embedded source. Reviewing source may display '
             'secrets: select only a file you intend to inspect. Do not save, copy or share the populated page '
             'or its screenshot. The exact local Git source must match; CoverWhy does not upload or write source '
             'into this generated report. Some control characters are shown as visible escapes. Clear source when '
             'finished. Source identity is not proof that the coverage report came from the same revision.</p>',
             '<p>Unchanged context rows have no coverage claim. Opaque changes omitted: '
             + str(projection.opaque_omitted) + '.</p>']
    seen = set()
    total = 0
    for item in projection.files:
        _need(isinstance(item, SourceHighlightFile) and type(item.rows) is tuple and bool(item.rows)
              and type(item.digest) is str and re.fullmatch(r"[0-9a-f]{64}", item.digest) is not None)
        path = _safe_path(item.path)
        _need(path not in seen)
        seen.add(path)
        _need(total + len(item.rows) <= MAX_HIGHLIGHT_ROWS)
        total += len(item.rows)
        parts.append('<section class="source-highlight-file" data-source-sha256="' + item.digest + '">'
                     '<h3>' + html.escape(path, quote=True) + '</h3><label>Select exact local source '
                     '<input type="file" autocomplete="off"></label> <button type="button">Clear source</button>'
                     '<p class="source-highlight-status" aria-live="polite">Source not loaded.</p>'
                     '<table><thead><tr><th scope="col">Line</th><th scope="col">Saved evidence</th>'
                     '<th scope="col">Local source</th></tr></thead><tbody>')
        prev = 0
        for n, state in item.rows:
            _need(_int(n, 1) > prev and type(state) is str and state in HIGHLIGHT_STATES)
            prev = n
            parts.append(f'<tr class="{state}" data-line="{n}"><td>{n}</td><td>{_HIGHLIGHT_LABELS[state]}</td>'
                         '<td><code>[source withheld]</code></td></tr>')
        parts.append('</tbody></table></section>')
    parts.append('</main><script>' + _HIGHLIGHT_SCRIPT + '</script></body></html>')
    return "".join(parts)

def _recorded_status(report: dict, original: Optional[int]) -> int:
    if original is not None:
        _need(type(original) is int and original in (0, 1))
    statuses = []
    for key in ("changed_line_gate", "changed_branch_gate", "fully_covered_line_gate",
                "observed_changed_line_gate", "changed_quality_gate"):
        if key in report:
            status = _object(report[key]).get("status")
            _need(status in ("pass", "fail", "not_applicable"))
            statuses.append(status)
    failed = "fail" in statuses
    _need(not (failed and original == 0))
    return 1 if failed or original == 1 else 0


def _render(report: dict, formats: tuple[str, ...], *, patch: Optional[bytes], source_root: Optional[Path],
            normalize_separators: bool, original_status: Optional[int],
            html_highlight: Optional[SourceHighlight] = None) -> tuple[dict[str, bytes], int]:
    quality = report.get("schema") == "coverwhy-changed-quality-v1"
    _need(html_highlight is None or ("html" in formats and not quality))
    if quality:
        _need(not any(key in report for key in ("changed_line_gate", "changed_line_evidence",
            "changed_branch_gate", "changed_branch_evidence", "fully_covered_line_gate",
            "fully_covered_line_evidence", "observed_changed_line_gate")))
        _quality_validate(report)
        markdown = render_quality_output(report, "markdown")
    else:
        markdown = render_markdown(report)
    status = _recorded_status(report, original_status)
    outputs: dict[str, bytes] = {}
    for fmt in formats:
        if fmt == "json":
            # Local explicit JSON output is an evidence copy; do not
            # silently remove fields or rewrite receipt/gate semantics.
            value = json.dumps(report, indent=2, ensure_ascii=True, sort_keys=True, allow_nan=False)
        elif fmt == "markdown":
            value = markdown
        elif fmt == "html":
            value = (render_quality_output(report, "html") if quality else
                     _highlight_html(markdown, html_highlight) if html_highlight is not None else _inert_html(markdown))
        else:
            _need(patch is not None and source_root is not None)
            assert patch is not None and source_root is not None
            projected = project_annotations(report, patch, source_root, normalize_separators=normalize_separators)
            value = workflow_commands(projected)
        # Legacy GitHub log command introducers must not become active if a
        # local report is later printed in CI. JSON escaping decodes to the
        # original text; annotations contain fixed messages and safe paths.
        if fmt == "json":
            value = value.replace("##[", "#\\u0023[")
        elif fmt != "annotations":
            value = value.replace("##[", "#\\u0023[")
        raw = (value+"\n").encode("utf-8")
        _need(len(raw) <= MAX_OUTPUT_BYTES)
        outputs[fmt] = raw
    return outputs, status


def _path(raw: Path, fmt: str) -> Path:
    _need(isinstance(raw,Path))
    _lexical_path(raw, windows=os.name=="nt")
    path=safeio.validate_root(raw)
    _lexical_path(path, windows=os.name=="nt")
    if os.name=="nt":
        _check_windows_drive(path)
    _need(path.suffix.lower() in FORMATS[fmt] and safeio.allowed(path.name))
    return path


def _absent(parent: Any, name: str) -> None:
    try:
        parent.stat(name)
    except FileNotFoundError:
        return
    raise ReportWriteError(ERROR)


def _same_directory(parent: Any, forbidden: Optional[os.stat_result] = None) -> None:
    # Revalidate path/descriptor identity before publication, without resolving
    # symlinks. Recheck the forbidden worktree by opened ancestor identity.
    # Anchored operations remain inside the opened directory inode.
    with safeio.directory(parent.path, forbidden=forbidden) as current:
        _need(os.path.samestat(os.fstat(parent.fd),os.fstat(current.fd)))


def _mkdir(parent: Any, name: str) -> None:
    if os.name=="nt":
        (parent.path/name).mkdir(mode=0o700)
    else:
        os.mkdir(name,mode=0o700,dir_fd=parent.fd)


def _publish(parent: Any, stage: Any, name: str, destination: str,
             forbidden: Optional[os.stat_result] = None) -> None:
    _same_directory(parent, forbidden)
    _absent(parent,destination)
    before=stage.stat(name)
    safeio.check_regular(before, MAX_OUTPUT_BYTES)
    if os.name=="nt":
        # Windows rename is no-clobber when destination already exists.
        os.rename(stage.path/name,parent.path/destination)
    else:
        # Atomic exclusive publication of a completed file, unlike opening
        # the destination itself with O_EXCL and exposing partial contents.
        os.link(name,destination,src_dir_fd=stage.fd,dst_dir_fd=parent.fd,follow_symlinks=False)
    published=parent.stat(destination)
    _need(stat.S_ISREG(published.st_mode) and not safeio.linked(published)
          and os.path.samestat(before,published))


def write_reports(report: dict[str,Any], targets: Mapping[str,Path], *, patch: Optional[bytes]=None,
                  source_root: Optional[Path]=None, normalize_separators: bool=False,
                  original_status: Optional[int]=None, html_highlight: Optional[SourceHighlight]=None,
                  forbidden_worktree: Optional[Path]=None) -> WriteReceipt:
    """Prevalidate all destinations/content; publish each file atomically and exclusively.

    Cross-directory atomic group commit is not promised: a late concurrent
    collision may leave an earlier complete file. No existing output is ever
    replaced, and no previous destination is deleted to simulate rollback.
    Native Git callers must provide the acquired worktree root, so every
    destination parent traversal excludes its opened directory identity
    (including aliases) before any output is created.
    """
    written:list[str]=[]
    try:
        _need(type(normalize_separators) is bool and 1<=len(targets)<=len(FORMATS))
        _need(all(fmt in FORMATS for fmt in targets))
        paths={fmt:_path(path,fmt) for fmt,path in targets.items()}
        _need(len({str(path).casefold() for path in paths.values()})==len(paths))
        outputs,status=_render(report,tuple(paths),patch=patch,source_root=source_root,
                               normalize_separators=normalize_separators,original_status=original_status,
                               html_highlight=html_highlight)
        with ExitStack() as stack:
            forbidden=None
            if forbidden_worktree is not None:
                # The caller has already resolved the acquired native Git
                # root. Hold the protected root and its ancestors for this
                # publication, and reject any destination traversal through
                # the same directory identity, not just the same spelling.
                _need(isinstance(forbidden_worktree, Path))
                _lexical_path(forbidden_worktree, windows=os.name=="nt")
                if os.name=="nt":
                    _check_windows_drive(forbidden_worktree)
                worktree=stack.enter_context(safeio.directory(forbidden_worktree))
                forbidden=os.fstat(worktree.fd)
            parents={fmt:stack.enter_context(safeio.directory(path.parent,forbidden=forbidden)) for fmt,path in paths.items()}
            # Alias detection uses opened parent identities as well as lexical spelling.
            identities=set()
            for fmt,path in paths.items():
                parent=parents[fmt]
                info=os.fstat(parent.fd)
                key=(info.st_dev,info.st_ino,path.name.casefold())
                _need(key not in identities)
                identities.add(key)
                _absent(parent,path.name)
            for fmt,path in paths.items():
                parent=parents[fmt]
                # Refuse a changed ancestry before even creating a staging
                # directory. Recheck again before exclusive publication.
                _same_directory(parent,forbidden)
                folder=".cw-output-"+uuid.uuid4().hex
                name="content"
                _mkdir(parent,folder)
                try:
                    with parent.child(folder,parent.stat(folder)) as stage:
                        try:
                            stage.create(name,outputs[fmt])
                            _publish(parent,stage,name,path.name,forbidden)
                            written.append(fmt)
                        finally:
                            # Windows stage directory handle prevents deleting it
                            # until context exits; remove file while still anchored.
                            if os.name=="nt":
                                (stage.path/name).unlink(missing_ok=True)
                            else:
                                try:
                                    os.unlink(name,dir_fd=stage.fd)
                                except FileNotFoundError:
                                    pass
                finally:
                    if os.name=="nt":
                        (parent.path/folder).rmdir()
                    else:
                        os.rmdir(folder,dir_fd=parent.fd)
        return WriteReceipt(tuple(written),status)
    except (ValueError,TypeError,KeyError,OSError,RecursionError,OverflowError):
        if written:
            raise ReportWriteError("Report publication failed after writing "+str(len(written))+" complete output(s); existing files were not replaced.") from None
        raise ReportWriteError(ERROR) from None


def main(argv: Optional[list[str]]=None) -> int:
    parser=EvidenceArgumentParser(description=__doc__)
    parser.add_argument("report",help="explicit saved CoverWhy changed report JSON")
    for fmt in FORMATS:
        parser.add_argument("--"+fmt,type=Path,help="new local output path (never overwritten)")
    parser.add_argument("--patch",help="explicit saved patch for annotation output")
    parser.add_argument("--source-root",type=Path,help="candidate source root for annotations")
    parser.add_argument("--normalize-separators",action="store_true")
    parser.add_argument("--analyzer-exit-code",type=int,choices=(0,1),help="retain original analyzer exit status when supplied")
    args=parser.parse_args(argv)
    try:
        report=_object(json.loads(read_selected_bytes(args.report,MAX_INPUT).decode("utf-8-sig"),object_pairs_hook=_pairs,parse_constant=_invalid_constant))
        targets={fmt:getattr(args,fmt) for fmt in FORMATS if getattr(args,fmt) is not None}
        _need((args.patch is not None)==(args.source_root is not None))
        receipt=write_reports(report,targets,patch=read_selected_bytes(args.patch,MAX_PATCH_BYTES) if args.patch is not None else None,
            source_root=args.source_root,normalize_separators=args.normalize_separators,original_status=args.analyzer_exit_code)
    except ReportWriteError as exc:
        print(str(exc),file=sys.stderr)
        return 2
    except (ValueError,TypeError,OSError,RecursionError,OverflowError):
        print(ERROR,file=sys.stderr)
        return 2
    print("Wrote "+str(len(receipt.written))+" complete new report file(s).",file=sys.stderr)
    return receipt.analyzer_status


if __name__=="__main__":
    raise SystemExit(main())
