"""Explicit source-bound policy snapshot details for a local team dashboard."""
from __future__ import annotations

from collections import OrderedDict
import base64
import hashlib
from html import escape
from pathlib import Path
import tempfile

from coverwhy_evidence_io import EvidenceIOError, read_selected_bytes

MAX_SNAPSHOTS = 32
MAX_BYTES = 8 * 1024 * 1024
MAX_TOTAL_BYTES = 32 * 1024 * 1024
MAX_FILES = 4000
MAX_CELLS = 200_000
DISPLAY_FILES = 100
DISPLAY_CELLS = 100
MAX_DISPLAY_CELLS = 10000
DISPLAY_CHANGES = 20
MAX_SOURCE_OVERLAYS = 4
MAX_SOURCE_BYTES = 64 * 1024
MAX_SOURCE_LINES = 200

# Fixed offline script only; all labels are DOM text/escaped attributes,
# never interpolated into executable source. The enclosing dashboard hashes
# this exact string into CSP only when drill-down is intentionally enabled.
SCRIPT = """document.querySelectorAll('.drill-controls').forEach(function(c){
 const root=c.parentElement, list=root.querySelector(':scope > .drill-files');
 const query=c.querySelector('input'), mode=c.querySelector('select'), live=c.querySelector('output');
 const rows=Array.from(list.children);
 function descending(a,b,k){const x=BigInt(a.dataset[k]),y=BigInt(b.dataset[k]);return x===y?0:x>y?-1:1;}
 function refresh(){
  const q=query.value.toLowerCase();
  const sorted=rows.slice().sort(function(a,b){
   if(mode.value==='uncovered') return descending(a,b,'uncovered')||Number(a.dataset.slot)-Number(b.dataset.slot);
   if(mode.value==='measured') return descending(a,b,'measured')||Number(a.dataset.slot)-Number(b.dataset.slot);
   return Number(a.dataset.slot)-Number(b.dataset.slot);
  });
  let n=0;
  sorted.forEach(function(row){row.hidden=!row.dataset.label.toLowerCase().includes(q);if(!row.hidden)n++;list.appendChild(row);});
  live.textContent=n+' of '+rows.length+' displayed files match';
 }
 query.addEventListener('input',refresh);mode.addEventListener('change',refresh);
 c.hidden=false;refresh();
});"""


# Optional direct source navigation extends only the explicit source-overlay view.
# The native fragment link remains usable with local disclosures when scripting is off.
SOURCE_SHORTCUT_SCRIPT = """
document.querySelectorAll('.source-overlay-shortcuts a').forEach(function(link){
 link.addEventListener('click',function(){
  const target=document.getElementById(link.hash.slice(1));
  if(!target)return;
  const file=target.closest('details.drill-file');
  const run=target.closest('details.drill-run');
  if(file.hidden){
   const query=run.querySelector(':scope > .drill-controls input');
   query.value='';query.dispatchEvent(new Event('input'));
  }
  for(let node=target.parentElement;node;node=node.parentElement){
   if(node.tagName==='DETAILS')node.open=true;
  }
  target.focus();
 });
});"""


def script_hash(source_overlays=False):
    script = SCRIPT + (SOURCE_SHORTCUT_SCRIPT if source_overlays else "")
    return base64.b64encode(hashlib.sha256(script.encode("utf-8")).digest()).decode("ascii")



def require(ok, message):
    if not ok:
        raise ValueError(message)


def selected(path, remaining):
    """Capture selected bytes once; invoke existing strict snapshot validator.

    It accepts a pathname, so validate a private temporary byte-for-byte copy,
    never reopen the caller's untrusted pathname or any source/report reference.
    """
    import coverwhy_policy as policy

    data = read_selected_bytes(path, min(MAX_BYTES, remaining))
    with tempfile.TemporaryDirectory(prefix="coverwhy-drilldown-") as directory:
        copy = Path(directory) / "snapshot.json"
        copy.write_bytes(data)
        snapshot = policy.load_snapshot(copy)
    return snapshot, len(data)


def file_counts(cells, go):
    if go:
        measured = sum(n for n, _ in cells.values())
        covered = sum(n for n, hit in cells.values() if hit)
    else:
        measured = len(cells)
        covered = sum(cells.values())
    return covered, measured


def bind(series, entries: list[list[str]], context):
    """Bind selected snapshot flag to an exact selected history run and counts."""
    require(1 <= len(entries) <= MAX_SNAPSHOTS, "invalid detail selection count")
    rows = {(ctx, key["run_id"]): (key, obs, status)
            for ctx, (history_rows, _, _) in series for key, obs, status, _ in history_rows}
    result = {}
    total_bytes = 0
    for entry in entries:
        ctx, run, flag, path = context(entry[:4]), *entry[4:]
        identity = (ctx, run)
        require(identity in rows and identity not in result, "unselected or duplicate detail run")
        key, obs, status = rows[identity]
        require(obs is not None and not status.startswith(("missing:", "inconclusive:"))
                and obs["coverage"]["state"] in ("observed", "incomplete"),
                "detail cannot attach to unavailable or unresolved coverage")
        snapshot, consumed = selected(path, MAX_TOTAL_BYTES - total_bytes)
        total_bytes += consumed
        require(snapshot["commit"] is not None and key["commit_sha"] == snapshot["commit"],
                "detail snapshot commit mismatch")
        require(flag in snapshot["flags"] and (ctx[3] == flag if ctx[3] is not None else len(snapshot["flags"]) == 1),
                "detail snapshot flag not explicitly compatible with selected series")
        chosen = snapshot["flags"][flag]
        require(chosen["carried"] is None, "carried evidence is not current file detail")
        go = chosen["format"] == "go"
        cov = obs["coverage"]
        require(chosen["format"] == cov["format"], "detail snapshot coverage format mismatch")
        files = chosen["files"]
        require(len(files) <= MAX_FILES and sum(len(f["cells"]) for f in files.values()) <= MAX_CELLS,
                "detail snapshot exceeds file or cell limit")
        totals = [file_counts(f["cells"], go) for f in files.values()]
        require((sum(c for c, _ in totals), sum(n for _, n in totals), len(files)) ==
                (cov["covered"], cov["measured"], cov["files"]), "detail snapshot aggregates disagree with history")
        # An incomplete snapshot may contain unverified source identity; expose
        # counts but withhold coordinate detail for such files.
        result[identity] = (snapshot["complete"], obs["complete"], cov["state"], go, files, snapshot["config_digest"])
    return result


class SourceOverlayError(ValueError):
    """Fixed ordinary selection diagnostic; never quotes selected source text or paths."""


def source_require(ok, message):
    if not ok:
        raise SourceOverlayError(message)


def source_lines(data):
    """A bounded, explicit UTF-8 LF/CRLF presentation, not language inference."""
    try:
        text = data.decode("utf-8")
    except UnicodeError:
        raise SourceOverlayError("source overlay requires plain UTF-8 text") from None
    text = text.replace("\r\n", "\n")
    source_require("\r" not in text, "source overlay requires LF or CRLF line endings")
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    source_require(1 <= len(lines) <= MAX_SOURCE_LINES, "source overlay exceeds line limit or is empty")
    source_require(all(char == "\t" or char.isprintable() for line in lines for char in line),
                   "source overlay requires printable UTF-8 source text and tabs")
    return lines


def bind_source_overlays(bound, entries, context):
    """Only explicit source selection bound to an already validated saved line snapshot."""
    source_require(1 <= len(entries) <= MAX_SOURCE_OVERLAYS, "invalid source overlay selection count")
    result = {}
    for entry in entries:
        ctx, run, path, source = context(entry[:4]), *entry[4:]
        identity = (ctx, run, path)
        chosen = bound.get((ctx, run))
        source_require(chosen is not None and identity not in result,
                       "source overlay requires a unique selected detail run/file")
        complete, attested, state, go, files, _ = chosen
        source_require(complete and attested and state == "observed" and not go,
                       "source overlay requires complete, scope-attested observed line coverage")
        source_require(path in sorted(files)[:DISPLAY_FILES],
                       "source overlay requires a displayed file in the selected snapshot")
        file = files[path]
        source_require(file["sha"] is not None and file["sha"] == file["measured"],
                       "source overlay requires matching saved source and measurement digests")
        try:
            data = read_selected_bytes(source, MAX_SOURCE_BYTES)
        except EvidenceIOError:
            raise SourceOverlayError("unable to read explicitly selected source file within byte limit") from None
        source_require(hashlib.sha256(data).hexdigest() == file["sha"],
                       "selected source bytes do not match saved measurement source digest")
        lines = source_lines(data)
        source_require(all(type(number) is int and 1 <= number <= len(lines) for number in file["cells"]),
                       "saved measured coordinates do not fit selected source line count")
        result[identity] = lines
    return result


def esc(value):
    return escape(str(value), quote=True)


def details(summary, body, css="", attrs=""):
    return f'<details class="{css}"{attrs}><summary>{esc(summary)}</summary>{body}</details>'


def table(rows, name, go):
    headers = ("Measured block", "Statements", "Reported hit") if go else ("Measured line", "Reported hit")
    body = []
    for key, value in rows:
        if go:
            coord = f"{key[0]}:{key[1]}–{key[2]}:{key[3]}"
            cells = (value[0], "Covered" if value[1] else "Uncovered")
        else:
            coord, cells = key, ("Covered" if value else "Uncovered",)
        body.append("<tr><th scope=\"row\">" + esc(coord) + "</th>" +
                    "".join("<td>" + esc(v) + "</td>" for v in cells) + "</tr>")
    return ('<div class="scroll drill-scroll" role="region" tabindex="0" aria-label="' + esc(name) +
            '"><table><caption>' + esc(name) + "</caption><thead><tr>" +
            "".join('<th scope="col">' + esc(v) + "</th>" for v in headers) +
            "</tr></thead><tbody>" + "".join(body) + "</tbody></table></div>")


def source_overlay(lines, cells, name, anchor_prefix):
    """Read-only selected text, with static navigation to measured misses only."""
    rows = []
    uncovered = sorted(number for number, hit in cells.items() if not hit)
    covered = len(cells) - len(uncovered)
    unknown = len(lines) - len(cells)
    index_id = anchor_prefix + "-uncovered-index"
    for number, line in enumerate(lines, 1):
        anchor, back = "", ""
        if number not in cells:
            status, color = "Not in measured report (unknown)", "#f0f2f5"
        elif cells[number]:
            status, color = "Covered", "#e7f4e8"
        else:
            status, color = "Measured uncovered", "#fff0dc"
            anchor = f' id="{esc(anchor_prefix)}-line-{number}" tabindex="-1"'
            back = f'<br/><a href="#{esc(index_id)}">Back to measured uncovered index</a>'
        rows.append(f'<tr data-line="{number}"{anchor}><th scope="row">{number}</th>'
                    f'<td style="background:{color}">{esc(status)}</td>'
                    '<td><code style="white-space:pre-wrap;overflow-wrap:anywhere;tab-size:4">'
                    + esc(line) + '</code>' + back + '</td></tr>')
    summary = (f'<p>Saved line status: {covered} covered; {len(uncovered)} measured uncovered; '
               f'{unknown} not in measured report (unknown).</p>')
    if uncovered:
        links = ''.join(f'<li><a href="#{esc(anchor_prefix)}-line-{number}">Line {number}</a></li>'
                        for number in uncovered)
        navigation = details(f"Jump to {len(uncovered)} measured uncovered lines",
                             f'<nav id="{esc(index_id)}" tabindex="-1" '
                             f'aria-label="Measured uncovered line index — {esc(name)}">'
                             '<ul style="display:flex;flex-wrap:wrap;gap:.35rem .8rem;list-style:none;padding:0">'
                             + links + '</ul></nav>', "source-overlay-index")
    else:
        navigation = '<p>No measured uncovered lines in this saved report; unknown rows remain visible.</p>'
    caption = name + ": selected source overlay"
    body = ('<p>Selected source text matches both saved source and measurement digests. '
            'A line not in the saved measured report is unknown, not measured uncovered or proof of '
            'an unexecuted line. This is saved coverage evidence, not proof of execution.</p>'
            + summary + navigation
            + f'<div class="scroll source-overlay-region" role="region" tabindex="0" aria-label="{esc(caption)}">'
            '<table class="source-overlay-table"><caption>' + esc(caption) + '</caption>'
            '<thead><tr><th scope="col">Line</th><th scope="col">Saved report status</th>'
            '<th scope="col">Selected source text</th></tr></thead><tbody>' + ''.join(rows) + '</tbody></table></div>')
    return ('<details class="drill-source"><summary id="' + esc(anchor_prefix) + '-summary">'
            + f"Selected local source overlay — {len(lines)} lines (text embedded)</summary>"
            + body + '</details>')


def same_source(old, new):
    return (old["sha"] is not None and old["sha"] == old["measured"] ==
            new["sha"] == new["measured"])


def changes(old, new, go):
    """Only coordinate identities on byte-identical declared source compare."""
    if not same_source(old, new):
        return None
    before, after = old["cells"], new["cells"]
    shared = set(before) & set(after)
    gained, lost, changed = 0, 0, []
    incompatible = 0
    for key in sorted(shared):
        a, b = before[key], after[key]
        if go and a[0] != b[0]:
            incompatible += 1
            continue
        weight, hit_a, hit_b = (a[0], a[1], b[1]) if go else (1, a, b)
        if hit_a != hit_b:
            gained += weight if hit_b else 0
            lost += weight if hit_a else 0
            if len(changed) < DISPLAY_CHANGES:
                changed.append((key, weight, hit_a, hit_b))
    changed_count = sum((before[k][1] != after[k][1] and before[k][0] == after[k][0]) if go
                        else before[k] != after[k] for k in shared)
    return gained, lost, len(after.keys()-before.keys()), len(before.keys()-after.keys()), incompatible, changed_count, changed


def change_html(old, new, go):
    before, after = file_counts(old["cells"], go), file_counts(new["cells"], go)
    result = changes(old, new, go)
    unit = "statements" if go else "lines"
    text = f"<p>Prior/current saved file counts: {before[0]}/{before[1]} → {after[0]}/{after[1]} {unit}.</p>"
    if result is None:
        return text + "<p>Source digest differs or is unavailable; coordinate changes withheld.</p>"
    gained, lost, added, missing, incompatible, n, rows = result
    text += (f"<p>Common measured coordinates: {gained} {unit} newly covered; {lost} {unit} newly uncovered. "
             f"{added} coordinate rows newly present; {missing} absent in current report; "
             f"{incompatible} incompatible statement weights. Absent coordinates are not uncovered.</p>")
    if rows:
        text += "<ul>"
        for key, weight, a, b in rows:
            coord = f"{key[0]}:{key[1]}–{key[2]}:{key[3]}" if go else f"Line {key}"
            text += f"<li>{esc(coord)}: {'covered' if a else 'uncovered'} → {'covered' if b else 'uncovered'}"
            text += f" ({weight} statements)" if go else ""
            text += "</li>"
        text += "</ul>"
    return text + f"<p>{n-len(rows)} changed common coordinate rows omitted.</p>"


def controls():
    return ('<div class="drill-controls" hidden><label>Filter displayed files '
            '<input type="search" placeholder="File label"></label> '
            '<label>Sort displayed files <select><option value="slot">File label</option>'
            '<option value="uncovered">Most measured uncovered</option>'
            '<option value="measured">Most measured</option></select></label> '
            '<output aria-live="polite"></output></div><noscript><p>File filter/sort requires local scripting; '
            'the saved disclosures remain usable without it.</p></noscript>')

def render(series, bound, labels, source_overlays=None):
    """Native keyboard-operable hierarchy and fixed local filter; no external assets."""
    source_overlays = source_overlays or {}
    groups = OrderedDict()
    for index, (ctx, data) in enumerate(series, 1):
        groups.setdefault(ctx[0], OrderedDict()).setdefault(ctx[1], []).append((index, ctx, data))
    repo_sections = []
    source_shortcuts = []
    remaining_cells = MAX_DISPLAY_CELLS
    for repo_index, (project, branches) in enumerate(groups.items(), 1):
        repo_name = project if labels else f"Repository {repo_index}"
        branch_sections = []
        for branch_index, (branch, scopes) in enumerate(branches.items(), 1):
            branch_name = branch if labels else f"Branch {branch_index}"
            scope_sections = []
            for index, ctx, (rows, _, _) in scopes:
                scope_name = f"{ctx[2]} / {ctx[3] or '(unflagged)'}" if labels else f"Series {index}"
                run_sections = []
                paths = sorted({p for key, _, _, _ in rows for p in
                                (bound[(ctx,key["run_id"])][4] if (ctx,key["run_id"]) in bound else {})})
                slots = {p: i for i,p in enumerate(paths, 1)}
                previous = None
                for run_index, (key, obs, status, delta) in enumerate(rows, 1):
                    run_name = key["run_id"] if labels else f"Run {run_index}"
                    detail = bound.get((ctx, key["run_id"]))
                    if detail is None:
                        reason = ("Coverage not collected for this saved run." if obs is not None and
                                  obs["coverage"]["state"] == "not_collected" else
                                  "Coverage unavailable or unresolved." if obs is None else
                                  "No selected matching file snapshot.")
                        run_sections.append(details(f"{run_name} — {status}",
                            f"<p>{esc(reason)} File inventory and missing file counts are unknown.</p>",
                            "drill-run"))
                        previous = None
                        continue
                    complete, scope_attested, state, go, files, config_digest = detail
                    comparable = (previous is not None and delta.get("status") == "observed_delta"
                                  and complete and scope_attested and state == "observed"
                                  and previous[:4] == detail[:4] and previous[5] == config_digest)
                    prior_files = previous[4] if comparable else {}
                    if comparable:
                        missing = sorted(prior_files.keys() - files.keys())
                        added = files.keys() - prior_files.keys()
                        transition = (f"<p>Adjacent saved file inventory: {len(added)} newly present; "
                                      f"{len(missing)} absent in current report. Not proof of added/deleted repository files.</p>")
                        if missing:
                            transition += "<ul>" + "".join(
                                f"<li>{esc(p if labels else 'File '+str(slots[p]))}: absent in current report</li>"
                                for p in missing[:DISPLAY_FILES]) + "</ul>"
                            transition += f"<p>{max(0,len(missing)-DISPLAY_FILES)} absent-file rows omitted.</p>"
                    else:
                        transition = "<p>Adjacent file comparison unavailable (no eligible matching snapshot, gap, or measurement identity).</p>"
                    previous = detail
                    unit = "statements" if go else "lines"
                    caveat = ("Snapshot declares complete; scope is caller-attested." if complete and scope_attested and state == "observed"
                              else "Incomplete or unattested saved evidence; not proof of complete coverage.")
                    file_sections = []
                    selected_overlays = 0
                    for path, file in sorted(files.items())[:DISPLAY_FILES]:
                        slot = slots[path]
                        name = path if labels else f"File {slot}"
                        cells = file["cells"]
                        covered, measured = file_counts(cells, go)
                        source_bound = file["sha"] is not None and file["sha"] == file["measured"]
                        selected_source = source_overlays.get((ctx, key["run_id"], path))
                        summary = f"{name} — {covered}/{measured} {unit}, {measured-covered} measured uncovered"
                        if not source_bound:
                            content = "<p>Source digest unavailable or inconsistent; coordinate evidence withheld.</p>"
                        else:
                            shown = sorted(cells.items())[:min(DISPLAY_CELLS, remaining_cells)]
                            remaining_cells -= len(shown)
                            name_for_table = f"Series {index}, run {run_index}, file {slot}: saved measured coordinates"
                            caveat_text = ("No source text or unmeasured lines inferred." if selected_source is None else
                                           "No unmeasured coverage inferred; explicit selected source below.")
                            content = ("<p>Saved source digest matches the snapshot measurement declaration. "
                                       + caveat_text + "</p>"
                                       + (table(shown, name_for_table, go) if shown else "<p>No coordinate rows displayed.</p>")
                                       + f"<p>{len(cells)-len(shown)} measured coordinate rows omitted from detail.</p>")
                            if selected_source is not None:
                                selected_overlays += 1
                                summary += "; selected source overlay"
                                anchor = f"source-overlay-{index}-{run_index}-{slot}"
                                label = f"{repo_name} / {branch_name} / {scope_name} / {run_name} / {name}"
                                source_shortcuts.append(f'<li><a href="#{anchor}-summary">{esc(label)}</a></li>')
                                content += source_overlay(selected_source, cells,
                                                          f"Series {index}, run {run_index}, file {slot}", anchor)
                        if comparable:
                            content += change_html(prior_files[path], file, go) if path in prior_files else (
                                "<p>Newly present in current saved report; no prior coordinate comparison.</p>")
                        attrs = (f' data-slot="{slot}" data-label="{esc(name)}" data-measured="{measured}"'
                                 f' data-uncovered="{measured-covered}"')
                        file_sections.append(details(summary, content, "drill-file", attrs))
                    selected_note = (f"; {selected_overlays} selected source overlay"
                                     + ("s" if selected_overlays != 1 else "") if selected_overlays else "")
                    run_sections.append(details(
                        f"{run_name} — {status}; {len(files)} saved files" + selected_note,
                        f"<p>{esc(caveat)} Snapshot commit declaration and aggregate counts matched this run. "
                        "Report provenance is unverified. Uncovered means measured but not hit, not a missing file.</p>"
                        + transition + controls() + '<div class="drill-files">' + "".join(file_sections) + "</div>"
                        + f"<p>{max(0,len(files)-DISPLAY_FILES)} saved file rows omitted. "
                        "Files missing from the supplied report inventory cannot be inferred.</p>", "drill-run"))
                scope_sections.append(details(scope_name, "".join(run_sections) or "<p>No selected runs.</p>", "drill-scope"))
            branch_sections.append(details(branch_name, "".join(scope_sections), "drill-branch"))
        repo_sections.append(details(repo_name, "".join(branch_sections), "drill-repo"))
    note = ('Explicit saved policy snapshot attachments and explicitly selected matching source text only; '
            'no repository paths are inferred or read by reference. Selected source text is embedded in this file; '
            'review before sharing. No cross-series aggregation, execution or provenance guarantee.' if source_overlays else
            'Explicit saved policy snapshot attachments only; no repository paths are read. '
            'Run and file identities are local presentation slots by default. '
            'No cross-series aggregation, source text, execution or provenance guarantee.')
    shortcuts = ('<nav class="source-overlay-shortcuts" aria-label="Selected source overlay shortcuts">'
                 '<p>Jump directly to an explicitly selected source overlay. If the selected file is filtered out, '
                 'only its run’s file filter is cleared.</p><ul>' + "".join(source_shortcuts) + '</ul></nav>'
                 if source_shortcuts else "")
    script = SCRIPT + (SOURCE_SHORTCUT_SCRIPT if source_overlays else "")
    return ('<section id="file-drilldown" class="drilldown"><h2>Repository, branch, run and file detail</h2>'
            '<p>Open the disclosure controls with Enter or Space. ' + note + '</p>'
            + shortcuts + "".join(repo_sections) + "</section><script>" + script + "</script>")
