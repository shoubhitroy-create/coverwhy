"""Bounded XML adapters for JaCoCo and native OpenClover line evidence.

JaCoCo measures lines with instruction counters. Clover's native TPC is not a
line metric: this adapter projects only statement records onto their physical
lines, conservatively requiring all observed statement records on a line to
be covered. Method and conditional records are never counted as lines.
Neither adapter is a branch gate or a replacement for native producer totals.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any, NoReturn, Optional
from xml.parsers import expat

from coverwhy import MAX_REPORT_BYTES, Profile
from coverwhy_line_diff import _compare_profile, _path, _relative

_MAX_NODES = 2_000_000
_MAX_FILES = 100_000
_MAX_DEPTH = 64
_INTEGER = re.compile(r"[0-9]{1,12}")
_GROUP = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_ENTITY = re.compile(r"&(?!amp;|lt;|gt;|apos;|quot;|#[0-9]+;|#x[0-9a-fA-F]+;)")


@dataclass
class JavaLineProfile:
    profile: Profile
    lines: dict[str, dict[int, bool]]
    uncertain: frozenset[str]
    # (covered, missed) independent of line metrics; do not gate on these yet.
    branches: dict[str, dict[int, tuple[int, int]]]
    # JaCoCo instruction counts or Clover statement-record counts, as labeled.
    detail: dict[str, dict[int, tuple[int, int]]]
    metric: str
    branch_incomplete: frozenset[str]
    instruction_scope_complete: bool = False
    grouped_branch_scope_complete: bool = False


def _number(value: Optional[str], *, line: bool = False) -> int:
    if value is None or not _INTEGER.fullmatch(value):
        raise ValueError("invalid or missing coverage count")
    result = int(value)
    if line and not 1 <= result <= 10_000_000:
        raise ValueError("invalid coverage line number")
    return result


def _add(table: dict[int, tuple[int, int]], number: int, found: tuple[int, int]) -> None:
    old = table.get(number, (0, 0))
    table[number] = (old[0] + found[0], old[1] + found[1])


class _Reader:
    def __init__(self, fmt: str, *, grouped_paths: bool = False) -> None:
        self.fmt = fmt
        self.grouped_paths = grouped_paths
        self.groups: tuple[str, ...] = ()
        self.group_summary: dict[tuple[str, ...], dict[str, tuple[int, int]]] = {}
        self.group_actual: dict[tuple[str, ...], dict[str, tuple[int, int]]] = {}
        self.stack: list[str] = []
        self.nodes = 0
        self.files: dict[str, dict[int, bool]] = {}
        self.branches: dict[str, dict[int, tuple[int, int]]] = {}
        self.detail: dict[str, dict[int, tuple[int, int]]] = {}
        self.uncertain: set[str] = set()
        self.incomplete: list[tuple[str, str]] = []
        self.branch_incomplete: set[str] = set()
        self.instruction_scope_incomplete: set[str] = set()
        self.package: Optional[str] = None
        self.file: Optional[str] = None
        self.summary: dict[str, tuple[int, int]] = {}
        self.seen: set[int] = set()
        self.project_count = 0
        self.global_summary: dict[str, tuple[int, int]] = {}

    def fail(self, message: str) -> NoReturn:
        raise ValueError(self.fmt + ": " + message)

    def open_file(self, path: str, grouped: bool = False) -> None:
        if self.file is not None or path in self.files:
            self.fail("duplicate or nested source file identity")
        if len(self.files) >= _MAX_FILES:
            self.fail("source file limit exceeded")
        self.file = path
        self.files[path] = {}
        self.branches[path] = {}
        self.detail[path] = {}
        self.summary = {}
        self.seen = set()
        if grouped:
            self.uncertain.add(path)

    def start(self, name: str, attrs: dict[str, str]) -> None:
        self.nodes += 1
        if self.nodes > _MAX_NODES or len(self.stack) >= _MAX_DEPTH:
            self.fail("XML structure limit exceeded")
        if len(attrs) > 128 or any(len(value) > 65536 for value in attrs.values()):
            self.fail("XML attribute limit exceeded")
        parent = self.stack[-1] if self.stack else None
        if parent is None:
            if self.fmt == "jacoco" and name != "report" or self.fmt == "clover" and (name != "coverage" or not attrs.get("clover")):
                self.fail("unexpected report root")
        if self.fmt == "jacoco":
            self.jacoco(name, attrs, parent)
        else:
            self.clover(name, attrs, parent)
        self.stack.append(name)

    def jacoco(self, name: str, attrs: dict[str, str], parent: Optional[str]) -> None:
        if name == "group" and self.grouped_paths:
            label = attrs.get("name")
            if parent not in ("report", "group") or not label or not _GROUP.fullmatch(label):
                self.fail("grouped report requires portable explicit group names")
            self.groups += (label,)
            if self.groups in self.group_summary:
                self.fail("duplicate group hierarchy identity")
            self.group_summary[self.groups] = {}
            self.group_actual[self.groups] = {k: (0, 0) for k in ("LINE", "INSTRUCTION", "BRANCH")}
        elif name == "package":
            if parent not in ("report", "group") or self.package is not None:
                self.fail("unexpected package nesting")
            package = attrs.get("name")
            if package is None:
                self.fail("missing package identity")
            self.package = _relative(_path(package, False)) if package else ""
        elif name == "sourcefile":
            if parent != "package" or self.package is None:
                self.fail("sourcefile outside package")
            filename = attrs.get("name")
            if not filename or "/" in filename or "\\" in filename:
                self.fail("invalid sourcefile basename")
            path = (self.package + "/" if self.package else "") + _relative(_path(filename, False))
            if self.grouped_paths:
                if not self.groups:
                    self.fail("grouped report requires every sourcefile to have a group hierarchy")
                # Group labels are display names, never filesystem roots. The
                # policy consumer must explicitly map this full prefix.
                path = "@group/" + "/".join(self.groups) + "/@source/" + path
            self.open_file(path, grouped="group" in self.stack and not self.grouped_paths)
        elif name == "line":
            if parent != "sourcefile" or self.file is None:
                self.fail("line outside sourcefile")
            nr = _number(attrs.get("nr"), line=True)
            if nr in self.seen:
                self.fail("duplicate JaCoCo line identity")
            self.seen.add(nr)
            mi, ci, mb, cb = (_number(attrs.get(key)) for key in ("mi", "ci", "mb", "cb"))
            if not mi + ci and mb + cb:
                self.fail("branches without instructions")
            # JaCoCo counts an instruction as hit when any outgoing edge
            # executes. File totals alone cannot detect a contradiction here.
            if cb and not ci:
                self.fail("covered branch without a covered instruction on the same line")
            if mi + ci:
                self.files[self.file][nr] = ci > 0
                self.detail[self.file][nr] = (ci, mi)
            if mb + cb:
                self.branches[self.file][nr] = (cb, mb)
        elif name == "counter" and (parent in ("sourcefile", "report")
                                    or (parent == "group" and self.grouped_paths)):
            kind = attrs.get("type")
            if kind in ("LINE", "INSTRUCTION", "BRANCH"):
                if parent == "group":
                    target = self.group_summary[self.groups]
                else:
                    target = self.summary if parent == "sourcefile" else self.global_summary
                if kind in target:
                    self.fail("duplicate source counter")
                target[kind] = (_number(attrs.get("covered")), _number(attrs.get("missed")))

    def clover(self, name: str, attrs: dict[str, str], parent: Optional[str]) -> None:
        if name == "project":
            if parent != "coverage":
                self.fail("unexpected project nesting")
            self.project_count += 1
            if self.project_count != 1:
                self.fail("multiple Clover production project identities")
        # OpenClover can include a separate testproject with the same schema.
        # It is intentionally excluded from this production-source adapter.
        if "testproject" in self.stack or name == "testproject":
            return
        if name == "file":
            if parent not in ("package", "project") or "project" not in self.stack:
                self.fail("file outside production project")
            raw = attrs.get("path")
            if not raw:
                self.fail("missing explicit file path; basename-only producer dialect is unsupported")
            path = _path(raw, False)
            if not attrs.get("name"):
                self.fail("missing file name")
            if attrs["name"].replace("\\", "/").rsplit("/", 1)[-1] != path.replace("\\", "/").rsplit("/", 1)[-1]:
                self.fail("file name conflicts with path")
            self.open_file(path)
        elif name == "line":
            if parent != "file" or self.file is None:
                self.fail("line outside production file")
            nr = _number(attrs.get("num"), line=True)
            kind = attrs.get("type")
            if kind == "stmt":
                hits = _number(attrs.get("count"))
                _add(self.detail[self.file], nr, (int(hits > 0), int(hits == 0)))
            elif kind == "cond":
                tc, fc = (_number(attrs.get(key)) for key in ("truecount", "falsecount"))
                _add(self.branches[self.file], nr, (int(tc > 0) + int(fc > 0), int(tc == 0) + int(fc == 0)))
            elif kind == "method":
                _number(attrs.get("count"))
            else:
                self.fail("unsupported Clover line record type")
        elif name == "metrics" and parent in ("file", "project"):
            for total, covered, key in (("statements", "coveredstatements", "STATEMENT"),
                                        ("conditionals", "coveredconditionals", "BRANCH")):
                if total in attrs or covered in attrs:
                    target = self.summary if parent == "file" else self.global_summary
                    if key in target:
                        self.fail("duplicate coverage metrics")
                    n, c = _number(attrs.get(total)), _number(attrs.get(covered))
                    if c > n:
                        self.fail("covered count exceeds measured count")
                    target[key] = (c, n - c)

    def end(self, name: str) -> None:
        self.stack.pop()
        if self.fmt == "jacoco" and name == "package":
            self.package = None
        if self.grouped_paths and name == "group":
            self.groups = self.groups[:-1]
        if (self.fmt == "jacoco" and name == "sourcefile") or (self.fmt == "clover" and name == "file" and "testproject" not in self.stack):
            self.close_file()

    def close_file(self) -> None:
        assert self.file is not None
        path = self.file
        if self.fmt == "clover":
            # Multiple statements on one physical line are legitimate. Preserve
            # their counts; a line is fully observed covered only if none missed.
            self.files[path] = {nr: missed == 0 for nr, (_, missed) in self.detail[path].items()}
        measured = self.files[path]
        actual = {"LINE": (sum(measured.values()), len(measured) - sum(measured.values())),
                  "INSTRUCTION": self.totals(self.detail[path]),
                  "STATEMENT": self.totals(self.detail[path]),
                  "BRANCH": self.totals(self.branches[path])}
        if self.grouped_paths:
            for depth in range(1, len(self.groups) + 1):
                totals = self.group_actual[self.groups[:depth]]
                for kind in totals:
                    totals[kind] = (totals[kind][0] + actual[kind][0],
                                    totals[kind][1] + actual[kind][1])
        for kind, expected in self.summary.items():
            if actual[kind] != expected:
                self.incomplete.append((path, f"{kind.lower()} summary disagrees with source records"))
        # JaCoCo's explicit sourcefile line branch counters are authoritative when
        # a sourcefile's branch summary is supplied for nonzero counts. Clover
        # requires conditionals metrics even when they explicitly declare zero.
        if "BRANCH" not in self.summary and (self.fmt == "clover" or self.branches[path]):
            self.branch_incomplete.add(path)
        if self.fmt == "jacoco" and measured and "INSTRUCTION" not in self.summary:
            self.instruction_scope_incomplete.add(path)
        if self.fmt == "jacoco" and "LINE" not in self.summary and measured:
            self.incomplete.append((path, "line record completeness cannot be checked without sourcefile counter"))
        if self.fmt == "clover" and "STATEMENT" not in self.summary and self.detail[path]:
            self.incomplete.append((path, "statement record completeness cannot be checked without file metrics"))
        self.file = None

    @staticmethod
    def totals(values: dict[int, tuple[int, int]]) -> tuple[int, int]:
        return sum(c for c, _ in values.values()), sum(m for _, m in values.values())

    def doctype(self, name: str, system: Optional[str], public: Optional[str], internal: int) -> None:
        if (self.fmt != "jacoco" or name != "report" or system != "report.dtd"
                or public != "-//JACOCO//DTD Report 1.1//EN" or internal):
            self.fail("unsupported or unsafe XML DOCTYPE")

    def entity(self, *_: Any) -> NoReturn:
        self.fail("XML entity declarations or references are unsupported")


def parse_java_line_profile(data: bytes | str, fmt: str, *, grouped_paths: bool = False) -> JavaLineProfile:
    """Read exact source-line records from an explicitly selected producer."""
    return _parse_java_line_profile(data, fmt, grouped_paths=grouped_paths)


def _parse_java_line_profile(data: bytes | str, fmt: str, *, grouped_paths: bool = False,
                             reader: Optional[_Reader] = None) -> JavaLineProfile:
    """Shared private parser for an explicitly constructed local reader."""
    if grouped_paths and fmt != "jacoco":
        raise ValueError("grouped paths apply only to JaCoCo")
    if fmt not in ("jacoco", "clover"):
        raise ValueError("Java line profile requires jacoco or clover")
    if isinstance(data, str):
        if len(data) > MAX_REPORT_BYTES:
            raise ValueError("XML report exceeds byte limit")
        data = data.encode("utf-8")
    if not isinstance(data, bytes) or not data or len(data) > MAX_REPORT_BYTES:
        raise ValueError("invalid or oversized XML report")
    text = data.decode("utf-8-sig")
    if "\x00" in text or _ENTITY.search(text):
        raise ValueError("unsafe XML character or unrecognized entity reference")
    declaration = re.match(r'<\?xml[^?]*\bencoding\s*=\s*["\']([^"\']+)["\']', text)
    if declaration and declaration.group(1).lower() not in ("utf-8", "utf8"):
        raise ValueError("only UTF-8 XML reports are supported")
    reader = _Reader(fmt, grouped_paths=grouped_paths) if reader is None else reader
    parser = expat.ParserCreate()
    parser.StartElementHandler = reader.start
    parser.EndElementHandler = reader.end
    parser.StartDoctypeDeclHandler = reader.doctype
    parser.EntityDeclHandler = reader.entity
    parser.ExternalEntityRefHandler = reader.entity
    parser.SkippedEntityHandler = reader.entity
    # No external entity is fetched, including the permitted JaCoCo report.dtd.
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    try:
        parser.Parse(text, True)
    except expat.ExpatError as exc:
        raise ValueError("malformed coverage XML report") from exc
    if fmt == "clover" and reader.project_count != 1:
        raise ValueError("missing production project in Clover report")
    counts = {path: (sum(values.values()), len(values)) for path, values in reader.files.items()}
    if not any(total for _, total in counts.values()):
        raise ValueError("no measurable source line records in report")
    observed = {
        "LINE": (sum(c for c, _ in counts.values()), sum(n - c for c, n in counts.values())),
        "INSTRUCTION": (sum(c for rows in reader.detail.values() for c, _ in rows.values()),
                        sum(m for rows in reader.detail.values() for _, m in rows.values())),
        "STATEMENT": (sum(c for rows in reader.detail.values() for c, _ in rows.values()),
                      sum(m for rows in reader.detail.values() for _, m in rows.values())),
        "BRANCH": (sum(c for rows in reader.branches.values() for c, _ in rows.values()),
                   sum(m for rows in reader.branches.values() for _, m in rows.values())),
    }
    notes = []
    if reader.uncertain:
        notes.append("grouped modules have unresolved source-root identity; use separate module reports")
    if any(observed[kind] != expected for kind, expected in reader.global_summary.items()):
        notes.append("report-level counters disagree with recorded source evidence")
    if grouped_paths:
        if "LINE" not in reader.global_summary:
            notes.append("grouped report lacks a report-level line counter")
        if any((sum(actual["LINE"], 0) and "LINE" not in reader.group_summary[group])
               or any(actual[kind] != expected for kind, expected in reader.group_summary[group].items())
               for group, actual in reader.group_actual.items()):
            notes.append("group-level counters disagree with recorded source evidence or lack line totals")
    # Missing file-level line totals do not establish source completeness.
    # In particular an XML report assembled from class-only counters does not
    # become safe changed-line evidence without complete sourcefile records.

    profile = Profile(files=counts, format=fmt, unit="lines", excluded={},
                      branch_data_present=any(reader.branches.values()), notes=tuple(notes),
                      incomplete=tuple(reader.incomplete))
    metric = "jacoco_instruction_line" if fmt == "jacoco" else "clover_all_statement_records_per_line"
    return JavaLineProfile(profile, reader.files, frozenset(reader.uncertain), reader.branches, reader.detail, metric,
                           frozenset(reader.branch_incomplete),
                           fmt == "jacoco" and {"LINE", "INSTRUCTION"} <= set(reader.global_summary)
                           and not reader.instruction_scope_incomplete,
                           grouped_paths and (not sum(observed["BRANCH"]) or "BRANCH" in reader.global_summary)
                           and all((not sum(actual["BRANCH"]) or "BRANCH" in reader.group_summary[group])
                                   and (not sum(actual["INSTRUCTION"]) or "INSTRUCTION" in reader.group_summary[group])
                                   for group, actual in reader.group_actual.items()))


def compare_java_changed_lines(data: bytes | str, fmt: str, diff_text: str, *,
                               source_root: Optional[Path] = None,
                               project_prefix: Optional[str] = None,
                               report_root: Optional[str] = None,
                               normalize_separators: bool = False,
                               diff_include: Optional[tuple[str, ...]] = None,
                               diff_exclude: tuple[str, ...] = ()) -> dict[str, Any]:
    """Independent Java adapter over the first-wave conservative line core.

    JaCoCo's package/file keys are relative to a source tree, not necessarily
    the Git root. Explicitly give the project prefix (empty if identical).
    Clover's path identity can instead be remapped using an explicit report root.
    """
    parsed = parse_java_line_profile(data, fmt)
    lines, uncertain = parsed.lines, parsed.uncertain
    profile = parsed.profile
    if fmt == "jacoco":
        if project_prefix is None or report_root is not None:
            raise ValueError("JaCoCo requires an explicit project prefix, not a report root")
        prefix = (_relative(_path(project_prefix, normalize_separators)) + "/") if project_prefix else ""
        lines = {prefix + path: records for path, records in lines.items()}
        uncertain = frozenset(prefix + path for path in uncertain)
        profile = profile._replace(incomplete=tuple((prefix + path, reason) for path, reason in profile.incomplete))
    elif project_prefix is not None:
        raise ValueError("Clover uses explicit report root mapping, not a project prefix")
    result = _compare_profile(profile, lines, uncertain, fmt, diff_text, source_root=source_root,
                              report_root=report_root, normalize_separators=normalize_separators,
                              diff_include=diff_include, diff_exclude=diff_exclude)
    result["metric"] = parsed.metric
    result["limits"].append("Branch/conditional outcomes are retained separately by the adapter, not included in this line percentage.")
    if fmt == "clover":
        result["limits"].append("Clover projection only compares physical lines with statement records; all statements on a line must be covered. Not native TPC.")
    return result
