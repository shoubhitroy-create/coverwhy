"""Advisory comparison of saved GNU gcov text or intermediate JSON v1/v2 reports.

Text mode observes only physical source-line rows. JSON mode separately counts
reported line instances and taken branch records. A positive
count with '*' is an executed row with partial evidence. Native gcov stdout
summary parity, block, branch, function and report completeness are not inferred.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
import json
import posixpath
import re
import zlib
from typing import NoReturn, Optional, Sequence

from coverwhy import Profile, compare
from coverwhy_evidence_io import EvidenceArgumentParser, EvidenceIOError, _fixed_error, emit_stdout, read_selected_bytes

FORMAT = "gcov-text"
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_SIDE_BYTES = 32 * 1024 * 1024
MAX_FILES = 128
MAX_LINES = 500_000
MAX_SOURCE_NAME = 4096
MAX_COUNTER = 2**64 - 1
_UINT = re.compile(rb"[0-9]{1,20}\Z")
_HIT = re.compile(rb"[0-9]{1,20}\*?\Z")
_HEADERS = {b"Source", b"Graph", b"Data", b"Runs", b"Working directory", b"Programs"}
_RUN_HEADERS = {b"Graph", b"Data", b"Runs"}


class GcovError(ValueError):
    """Static error without report paths, source code or untrusted metadata."""


@dataclass(frozen=True)
class Observation:
    source: str
    executed: int
    measured: int
    partial: int
    exceptional_unexecuted: int
    physical_lines: int
    run_metadata_present: bool


def _uint(token: bytes) -> int:
    if not _UINT.fullmatch(token):
        raise GcovError("invalid nonnegative integer in gcov report")
    value = int(token)
    if value > MAX_COUNTER:
        raise GcovError("gcov counter exceeds supported integer bound")
    return value


def _header_text(value: bytes) -> str:
    try:
        text = value.decode("utf-8")
    except UnicodeError:
        raise GcovError("gcov metadata must be printable UTF-8") from None
    if not text or len(text) > MAX_SOURCE_NAME or not text.isprintable():
        raise GcovError("missing or invalid gcov metadata")
    return text


def parse_gcov(data: bytes) -> Observation:
    """Read one explicit, plain per-source gcov report, never its source path.

    All source text is ignored. Contiguous physical rows and recognized
    producer headers catch malformed inputs, not a cleanly truncated tail.
    Additional detail dialects (including template instantiations) are rejected.
    """
    if not isinstance(data, bytes) or not data or len(data) > MAX_FILE_BYTES:
        raise GcovError("empty or oversized gcov report")
    if not data.endswith(b"\n"):
        raise GcovError("unterminated gcov report row")
    header = {}
    has_run_metadata = False
    physical = executed = measured = partial = exceptional = 0
    for row in data[:-1].split(b"\n"):
        # Native Windows output may use CRLF; do not split on other bytes in
        # source text. Split at the first two colons only: source may contain
        # C++ scopes, strings, or Windows drive syntax.
        if row.endswith(b"\r"):
            row = row[:-1]
        fields = row.split(b":", 2)
        if len(fields) != 3:
            raise GcovError("unsupported gcov detail or malformed text row; export plain gcov text")
        count, number, body = fields
        count, number = count.strip(b" \t"), number.strip(b" \t")
        line = _uint(number)
        if not line:
            if physical or count != b"-":
                raise GcovError("late or invalid gcov metadata row")
            key, colon, value = body.partition(b":")
            if not colon or key not in _HEADERS or key in header:
                raise GcovError("unknown or duplicate gcov metadata tag")
            header[key] = _header_text(value)
            if key in (b"Runs", b"Programs"):
                numeric = _uint(value)
                if key == b"Runs" and not numeric:
                    raise GcovError("gcov metadata reports no recorded runs")
            continue
        if not physical:
            # GCC 14's native multi-object invocation emits only Source in
            # each per-source text report. Record the distinction explicitly;
            # do not treat missing run metadata as verified run evidence.
            if b"Source" not in header:
                raise GcovError("gcov report lacks a source identity")
            source = header[b"Source"]
            if source.replace("\\", "/").rsplit("/", 1)[-1] in ("", ".", ".."):
                raise GcovError("invalid gcov source identity")
            has_run_metadata = _RUN_HEADERS.issubset(header)
            if ((not has_run_metadata and set(header) != {b"Source"})
                    or (has_run_metadata and (header[b"Graph"] == "-" or header[b"Data"] == "-"))):
                raise GcovError("gcov report has partial run metadata or no recorded data")
        if line != physical + 1 or line > MAX_LINES:
            raise GcovError("noncontiguous, duplicate or oversized gcov source line sequence")
        physical += 1
        if count == b"-":
            continue  # No measured code on this physical line.
        if count in (b"#####", b"====="):
            measured += 1
            exceptional += int(count == b"=====")
            continue
        if not _HIT.fullmatch(count):
            raise GcovError("unsupported gcov execution count; use plain decimal counts without detail flags")
        if not _uint(count.removesuffix(b"*")):
            raise GcovError("invalid zero numeric execution count in plain gcov text")
        measured += 1
        executed += 1
        partial += int(count.endswith(b"*"))
    if not physical:
        raise GcovError("gcov report has no physical source rows")
    return Observation(header[b"Source"], executed, measured, partial, exceptional, physical, has_run_metadata)


def _alias_key(source: str) -> str:
    # Detect known lexical aliases inside one report collection without a
    # filesystem lookup. Never use this to pair reports across the two sides.
    key = posixpath.normpath(source.replace("\\", "/"))
    if len(key) >= 3 and key[0].isascii() and key[0].isalpha() and key[1:3] == ":/":
        key = key[:1].lower() + key[1:]
    return key


def read_collection(paths: Sequence[str]) -> dict[str, Observation]:
    if not paths or len(paths) > MAX_FILES:
        raise GcovError("supply between 1 and 128 explicit gcov files per side")
    observations = {}
    aliases = set()
    consumed = physical = 0
    for path in paths:
        available = min(MAX_FILE_BYTES, MAX_SIDE_BYTES - consumed)
        if available <= 0:
            raise GcovError("gcov collection exceeds aggregate byte bound")
        raw = read_selected_bytes(path, available)
        consumed += len(raw)
        obs = parse_gcov(raw)
        physical += obs.physical_lines
        if physical > MAX_LINES:
            raise GcovError("gcov collection exceeds aggregate source line bound")
        alias = _alias_key(obs.source)
        if obs.source in observations or alias in aliases:
            raise GcovError("duplicate or lexically aliased gcov source identity; combine in the producer first")
        aliases.add(alias)
        observations[obs.source] = obs
    if not any(obs.measured for obs in observations.values()):
        raise GcovError("gcov collection contains no measured source lines")
    return observations


def _detail(obs: Optional[Observation]):
    if obs is None:
        return None
    return {"executed": obs.executed, "measured": obs.measured, "partial": obs.partial,
            "exceptional_unexecuted": obs.exceptional_unexecuted,
            "run_metadata_present": obs.run_metadata_present}


def compare_collections(base: dict[str, Observation], head: dict[str, Observation]):
    def profile(items):
        return Profile({key: (obs.executed, obs.measured) for key, obs in items.items()}, FORMAT, "observed physical source-line rows", {})

    report = compare(profile(base), profile(head))
    a, n = report["before"]
    b, m = report["after"]
    rate_before, rate_after = Fraction(a, n), Fraction(b, m)
    report.update(
        schema="coverwhy-gcov-text-advisory-v1",
        status="observed_only",
        metric="Observed plain GNU gcov text executed physical source-line rows",
        native_summary_parity_established=False,
        report_completeness_verified=False,
        report_provenance_verified=False,
        covered_line_delta=b - a,
        measured_line_delta=m - n,
        denominator_shrank=m < n,
        coverage_fraction_direction="up" if rate_after > rate_before else "down" if rate_after < rate_before else "unchanged",
        partial_lines_before=sum(obs.partial for obs in base.values()),
        partial_lines_after=sum(obs.partial for obs in head.values()),
        exceptional_unexecuted_before=sum(obs.exceptional_unexecuted for obs in base.values()),
        exceptional_unexecuted_after=sum(obs.exceptional_unexecuted for obs in head.values()),
        source_only_reports_before=sum(not obs.run_metadata_present for obs in base.values()),
        source_only_reports_after=sum(not obs.run_metadata_present for obs in head.values()),
        line_execution_detail=[{"source": name, "before": _detail(base.get(name)), "after": _detail(head.get(name))}
                               for name in sorted(base.keys() | head.keys())],
        limits=["Positive counts, including starred partial lines, count as executed observed text rows; unmeasured '-' rows are excluded.",
                "Native gcov stdout summaries can count repeated function or object contributions not represented by physical text rows, including shared headers; summary parity is not established.",
                "Starred lines indicate at least one unexecuted block; they are not fully executed-line or branch coverage evidence.",
                "Only explicitly selected reports and literal Source identities contribute. No alias matching or cross-shard merge.",
                "Source-only reports contain no Graph/Data/Runs metadata; presence of those fields would not authenticate a run.",
                "A syntactically valid but truncated tail, absent source report, differing run scope, or stale artifact may be undetectable.",
                "No per-line revision equivalence, branch, block, condition, statement, function or complete CI outcome is asserted.",
                "Advisory JSON only; no coverage or test gate. Keep native CI gates."],
    )
    return report


# GNU gcov -j (GCC 14): explicit, separate mode. Unlike plain text a JSON
# line record can be repeated once for each C++ function instantiation.
JSON_MAX_BYTES = 4 * 1024 * 1024  # both stored and expanded; one report per side


def _json_error(*_) -> NoReturn:
    raise GcovError("unsupported or malformed GNU gcov JSON v2 record")


def _json_object(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            _json_error()
        result[name] = value
    return result


def _json_uint(value):
    if type(value) is not int or not 0 <= value <= MAX_COUNTER:
        _json_error()
    return value


def _json_name(value):
    if not isinstance(value, str) or not value or len(value) > MAX_SOURCE_NAME or not value.isprintable():
        _json_error()
    return value


@dataclass(frozen=True)
class JsonCounts:
    executed: int
    measured: int
    physical: int
    taken: int
    arcs: int


def _json_source_keys(name, build_dir) -> set[str]:
    """Within this export only: a producer-rooted relative label also has an absolute spelling."""
    key = _alias_key(name)
    keys = {key}
    if isinstance(build_dir, str) and 0 < len(build_dir) <= MAX_SOURCE_NAME and build_dir.isprintable():
        root = _alias_key(build_dir)
        if root.startswith("/") or re.match(r"^[a-z]:/", root):
            # A drive-relative spelling (C:name), unlike a relative filename,
            # depends on the cwd of that drive, not necessarily this build.
            if not key.startswith("/") and not re.match(r"^[A-Za-z]:", key):
                keys.add(_alias_key(posixpath.join(root, key)))
    return keys


def _gcov_function_entries(source: dict, identities: set, producer: str) -> dict:
    """Observed entry counts with explicit native function/line identities.

    Neither the line records nor block counters establish function inventory
    completeness. A producer variant without usable identities stays unknown.
    """
    def refused(status, reason):
        return {"status": status, "reason": reason, "functions": {}}

    records = source.get("functions")
    if not isinstance(records, list) or not records:
        return refused("unavailable", "no explicit gcov function inventory")
    functions, scopes = {}, {}
    try:
        for record in records:
            if not isinstance(record, dict):
                _json_error()
            name = _json_name(record.get("name"))
            start, scol, end, ecol = (_json_uint(record.get(k)) for k in
                                      ("start_line", "start_column", "end_line", "end_column"))
            blocks = _json_uint(record.get("blocks"))
            covered_blocks = _json_uint(record.get("blocks_executed"))
            entered = _json_uint(record.get("execution_count")) > 0
            if (name in scopes or not all(1 <= n <= 10_000_000 for n in (start, scol, end, ecol))
                    or (start, scol) > (end, ecol) or not blocks or covered_blocks > blocks):
                _json_error()
            scopes[name] = (start, end)
            # Stable comparison identity includes native name, range, block
            # count and producer version; it does not attest the binary.
            label = json.dumps([name, scol, end, ecol, blocks, producer], ensure_ascii=True, separators=(",", ":"))
            functions[(start, label)] = entered
        named = set()
        for line, name in identities:
            if name not in scopes or not scopes[name][0] <= line <= scopes[name][1]:
                return refused("unavailable", "gcov line records do not map uniquely to declared function ranges")
            named.add(name)
        if named != set(scopes):
            return refused("unavailable", "gcov function inventory includes functions without measured line identities")
    except GcovError:
        return refused("invalid", "malformed or ambiguous gcov function inventory")
    return {"status": "measured", "reason": None, "functions": functions,
            "native_producer": producer, "native_end_line": max(end for _, end in scopes.values())}


def _parse_gcov_json(data: bytes, *, physical_lines: bool = False,
                     function_entries: bool = False, advisory_version: str = "2") -> tuple[dict[str, JsonCounts], dict, dict]:
    """Validate the selected JSON dialect; retain policy identities only for v2."""
    if advisory_version not in ("1", "2") or (advisory_version != "2" and (physical_lines or function_entries)):
        raise GcovError("policy line and function evidence requires gcov JSON format version 2")
    if not data or len(data) > JSON_MAX_BYTES:
        raise GcovError("empty or oversized gcov JSON input")
    if data.startswith(b"\x1f\x8b"):
        stream = zlib.decompressobj(16 + zlib.MAX_WBITS)
        try:
            data = stream.decompress(data, JSON_MAX_BYTES + 1)
        except zlib.error:
            raise GcovError("invalid gcov JSON gzip member") from None
        if len(data) > JSON_MAX_BYTES or not stream.eof or stream.unused_data:
            raise GcovError("oversized, truncated or multiple gcov JSON gzip members")
    try:
        root = json.loads(data.decode("utf-8"), object_pairs_hook=_json_object,
                          parse_constant=_json_error, parse_float=_json_error)
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise GcovError("invalid gcov JSON document") from None
    if not isinstance(root, dict) or root.get("format_version") != advisory_version:
        raise GcovError("expected one GNU gcov intermediate JSON format version " + advisory_version + " report")
    producer = _json_name(root.get("gcc_version"))
    files = root.get("files")
    if not isinstance(files, list) or not 1 <= len(files) <= MAX_FILES:
        _json_error()
    result = {}
    line_files: dict = {}
    function_files: dict = {}
    aliases: set[str] = set()
    for source in files:
        if not isinstance(source, dict) or not isinstance(source.get("lines"), list):
            _json_error()
        name = _json_name(source.get("file"))
        keys = _json_source_keys(name, root.get("current_working_directory"))
        if keys & aliases or name.replace("\\", "/").rsplit("/", 1)[-1] in ("", ".", ".."):
            raise GcovError("duplicate, aliased or invalid gcov JSON source identity")
        aliases.update(keys)
        identities, physical = set(), set()
        cells: dict = {}
        executed = taken = arcs = 0
        for row in source["lines"]:
            if not isinstance(row, dict):
                _json_error()
            line = _json_uint(row.get("line_number"))
            function = _json_name(row["function_name"]) if "function_name" in row else None
            if not line or (line, function) in identities:
                raise GcovError("invalid or duplicate gcov JSON source line-instance identity")
            identities.add((line, function))
            physical.add(line)
            hit = _json_uint(row.get("count")) > 0
            executed += hit
            if physical_lines:
                if line > 10_000_000 or line in cells:
                    raise GcovError("gcov JSON does not identify unique bounded physical source lines")
                cells[line] = hit
            branches = row.get("branches")
            if type(row.get("unexecuted_block")) is not bool or not isinstance(branches, list):
                _json_error()
            for branch in branches:
                if (not isinstance(branch, dict) or type(branch.get("fallthrough")) is not bool
                        or type(branch.get("throw")) is not bool):
                    _json_error()
                if advisory_version == "2":
                    _json_uint(branch.get("source_block_id"))
                    _json_uint(branch.get("destination_block_id"))
                taken += _json_uint(branch.get("count")) > 0
                arcs += 1
        result[name] = JsonCounts(executed, len(identities), len(physical), taken, arcs)
        if physical_lines:
            line_files[name] = cells
        if function_entries:
            function_files[name] = _gcov_function_entries(source, identities, producer)
    if not any(x.measured for x in result.values()):
        raise GcovError("gcov JSON report contains no measured line instances")
    return result, line_files, function_files


def parse_gcov_json(data: bytes) -> dict[str, JsonCounts]:
    """Observe one explicit v2 JSON export, raw (-j -t) or one gzip member (-j)."""
    return _parse_gcov_json(data)[0]


def parse_gcov_json_v1(data: bytes) -> dict[str, JsonCounts]:
    """Advisory-only v1 counts; no strict branch or function identity evidence."""
    return _parse_gcov_json(data, advisory_version="1")[0]


def parse_gcov_json_lines(data: bytes) -> dict[str, dict[int, bool]]:
    """Strictly retain only unique physical line identities from native v2 JSON.

    A positive count is an executed line, not full block execution. Do not
    collapse multiple C++ instantiation rows into a single line score.
    """
    return _parse_gcov_json(data, physical_lines=True)[1]


def parse_gcov_json_functions(data: bytes) -> dict:
    """Observed native entry evidence, with the unique physical line policy."""
    return _parse_gcov_json(data, physical_lines=True, function_entries=True)[2]


def _json_comparison(base, head, *, version="2"):
    def profile(side):
        return Profile({f: (x.executed, x.measured) for f, x in side.items()},
                       "gcov-json-v" + version, "reported source line instances", {})

    def detail(x):
        if x is None:
            return None
        return {"executed_line_instances": x.executed, "measured_line_instances": x.measured,
                "distinct_measured_line_numbers": x.physical,
                "taken_branch_records": x.taken if x.arcs else None,
                "branch_records": x.arcs if x.arcs else None}

    def totals(side):
        return JsonCounts(*(sum(getattr(x, field) for x in side.values())
                            for field in ("executed", "measured", "physical", "taken", "arcs")))

    report = compare(profile(base), profile(head))
    report.update(schema="coverwhy-gcov-json-v" + version + "-advisory-v1", status="observed_only",
                  observation_before=detail(totals(base)), observation_after=detail(totals(head)),
                  source_observations=[{"source": f, "before": detail(base.get(f)), "after": detail(head.get(f))}
                                       for f in sorted(base.keys() | head.keys())],
                  report_completeness_verified=False, report_provenance_verified=False,
                  limits=["Line instances are reported records, not distinct physical lines, statements or fully executed blocks.",
                          "Taken means positive count on a reported branch arc, not execution of its source. Empty arc lists supply no branch metric.",
                          "Producer flags and data availability are not attested. No branch pairing, condition coverage, revision mapping or quality gate."])
    if version == "1":
        report.update(format_version="1", branch_identity_evidence="unavailable",
                      function_entry_evidence="unavailable", policy_gate_supported=False)
        report["limits"].append("JSON v1 branch records lack native source/destination block IDs. "
                                "Only reported arc counts are observed; no function evidence or gate.")
    return report


def main(argv=None) -> int:
    parser = EvidenceArgumentParser(description=__doc__)
    parser.add_argument("--base", action="append", required=True, help="saved gcov report; repeat only for distinct text-mode sources")
    parser.add_argument("--head", action="append", required=True, help="saved gcov report; repeat only for distinct text-mode sources")
    parser.add_argument("--format", choices=("text", "json-v2", "json-v1"), default="text",
                        help="text (default), or one explicit GNU gcov JSON export of the selected version per side")
    args = parser.parse_args(argv)
    try:
        if args.format in ("json-v2", "json-v1"):
            if len(args.base) != 1 or len(args.head) != 1:
                raise GcovError("select exactly one gcov JSON report per side")
            reader = parse_gcov_json_v1 if args.format == "json-v1" else parse_gcov_json
            report = _json_comparison(*(reader(read_selected_bytes(paths[0], JSON_MAX_BYTES))
                                        for paths in (args.base, args.head)), version=args.format[-1])
        else:
            report = compare_collections(read_collection(args.base), read_collection(args.head))
        rendered = json.dumps(report, sort_keys=True, indent=2, ensure_ascii=True, allow_nan=False)
        # A report-controlled Source identifier may contain GitHub's legacy
        # workflow-command marker anywhere in a log line. Escape the second
        # hash as JSON, keeping the decoded literal identity unchanged.
        return emit_stdout(rendered.replace("##[", r"#\u0023["))
    except (GcovError, EvidenceIOError) as exc:
        _fixed_error("coverwhy-gcov: " + str(exc))
    except (ValueError, OSError, OverflowError):
        _fixed_error("coverwhy-gcov: unable to compare the selected observations")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
