"""Parse LCOV tracefiles into line coverage (branches and functions are not counted)."""
import re

import coverwhy

MAX_LINE_NUMBER = 10_000_000
MAX_RECORDS = 5_000_000
MAX_FILES = 100_000
MAX_COUNT_DIGITS = 100
MAX_NOTES = 20
# A base64 MD5 without padding. coverage.py before 7.6.2 always adds one, on DA:0 that of the file's last line.
_CHECKSUM = re.compile(r"[A-Za-z0-9+/]{22}")

# Recognised records that never affect line coverage.
_IGNORED = {"TN", "VER", "MCDC", "MCF", "MCH"}
_FUNCTION_SUMMARIES = {"FNF", "FNH", "BRF", "BRH"}


# A file or line record inside another record's value, but not a C++ scope such as NSF::name.
_JOINED_SECTION = re.compile(r"SF:(?!:)|DA:[0-9]+,[0-9]+(?:,|$)")
# In a comment, "# SF:a" is only text; "...xSF:a" is a cut-off comment joined to a record.
_JOINED_COMMENT = re.compile(r"[^\s#](?:SF:(?!:)|DA:[0-9]+,[0-9]+(?:,|$))")


# Classify report text, not paths on the machine running CoverWhy. Never read or remap a source file.
_ABSOLUTE_DRIVE = re.compile(r"^[A-Za-z]:[/\\]")
_UNCERTAIN_ROOT = re.compile(r"^(?:[A-Za-z]:|[A-Za-z][A-Za-z0-9+.\-]*://)")
_RELATIVE_REPEAT_NOTE = (
    "Repeated relative source paths were merged by line number. This is expected for runs of the same file. "
    "If combining packages, give each file a project-relative path that includes its package before merging."
)
_PATH_STYLE_NOTE = (
    "One report uses absolute source paths and the other uses relative paths. "
    "Files are matched by their full reported paths, not by name alone. "
    "Generate both reports with the same project-relative paths before comparing individual files."
)


def _source_path_style(path):
    if path.startswith(("/", "\\\\")) or _ABSOLUTE_DRIVE.match(path):
        return "absolute"
    if path.startswith("\\") or _UNCERTAIN_ROOT.match(path):
        # Current-drive paths and source-map URIs need a producer-specific interpretation.
        return None
    return "relative"


def path_style_note(base_files, head_files):
    """Flag wholly different source path styles; never infer file identity from a suffix."""
    styles = [{_source_path_style(name) for name in files} for files in (base_files, head_files)]
    if styles == [{"absolute"}, {"relative"}] or styles == [{"relative"}, {"absolute"}]:
        return _PATH_STYLE_NOTE
    return None


def _is_number(value):
    return value.isascii() and value.isdigit() and len(value) <= MAX_COUNT_DIGITS


def _line_number(value):
    if not _is_number(value):
        return None
    number = int(value)
    return number if 1 <= number <= MAX_LINE_NUMBER else None


def _valid_detail(tag, value):
    """Shape check for function and branch records, which are never counted."""
    if tag in _FUNCTION_SUMMARIES:
        return _is_number(value)
    fields = value.split(",")
    if tag == "BRDA":
        # BRDA:<line>,[e]<block>,<branch or expression>,<taken or ->
        return len(fields) >= 4 and _is_number(fields[0]) and (fields[-1] == "-" or _is_number(fields[-1]))
    if tag == "FNA":
        # FNA:<index>,<hits>,<name>; names may contain commas.
        return len(fields) >= 3 and _is_number(fields[0]) and _is_number(fields[1])
    if tag == "FNL":
        # FNL:<index>,<start>[,<end>]
        return len(fields) in (2, 3) and all(_is_number(f) for f in fields)
    # FN:<start>,[<end>,]<name> and FNDA:<hits>,<name>
    return len(fields) >= 2 and _is_number(fields[0])


def _parse_lcov(text, *, line_checksums=None, check_source_versions=False, source_versions=None):
    """Return aggregate profile and the validated line identities."""
    if not isinstance(text, str):
        raise ValueError("expected LCOV text")
    limit = coverwhy.MAX_REPORT_BYTES
    if len(text) > limit or (len(text) * 4 > limit and len(text.encode("utf-8", "replace")) > limit):
        raise ValueError(f"LCOV report exceeds {limit} bytes")
    if text.startswith("\ufeff"):
        text = text[1:]
    if text.count("\n") >= MAX_RECORDS:
        raise ValueError(f"LCOV report exceeds {MAX_RECORDS} records")

    files = {}  # path -> {line: covered}
    checksums = {}  # (path, line) -> checksum
    versions_seen = {}  # possible path alias -> first nonempty VER
    versions_by_path = {}  # literal path -> first nonempty VER
    declared = set()  # paths whose summaries claim measured lines
    notes = []
    dropped_notes = 0
    noted = set()
    branches = False
    repeated_relative = False
    uncertain = set()
    path = None  # open SF section
    section = {}
    summary = {}
    records = 0  # DA records in the open section, repeats included
    zero_hit = False  # the open section has a DA:0 record
    incomplete = []

    def note(key, message):
        nonlocal dropped_notes
        if key in noted:
            return
        noted.add(key)
        if len(notes) < MAX_NOTES:
            notes.append(message)
        else:
            dropped_notes += 1

    for number, raw in enumerate(text.split("\n"), 1):
        line = raw.rstrip("\r")
        if not line.strip():
            continue
        # Plain DA lines are the bulk of a report and cannot hide a record unless they have a checksum.
        if (line.find("SF:", 1) > 0 or line.find("DA:", 1) > 0) and (
                _JOINED_COMMENT if line.startswith("#") else _JOINED_SECTION).search(line, 0 if line[0] == "#" else 3):
            note(("joined", number), f"line {number} contains another SF: or DA: record; two reports may have "
                 "been joined mid-line, so lines can be lost or counted under the wrong file")
        if line.startswith("#"):
            continue
        tag, colon, value = line.partition(":")
        if tag != "SF":
            value = value.rstrip(" \t")
        if not colon:
            if line.rstrip(" \t") != "end_of_record":
                raise ValueError(f"invalid or truncated LCOV record on line {number}: {line[:60]!r}")
            if path is None:
                raise ValueError(f"end_of_record without SF on line {number}")
            if zero_hit:
                if section:
                    raise ValueError(f"DA:0 beside other DA records before line {number}: line numbers start at 1")
                note(("zero-line",), f"{path}: ignored DA:0, which coverage.py before 7.6.2 writes for an "
                     "empty module (noted once per report)")
            merged = files[path]
            for key, hit in section.items():
                merged[key] = merged.get(key, False) or hit
            actual = {"LF": len(section), "LH": sum(section.values())}
            # LF counts measured line identities, not duplicate DA rows.
            # Repeated rows still merge by OR, but cannot conceal a missing
            # declared line. Preserve the legacy coverage.py DA:0 exception.
            if summary.get("LF", 0) > len(section) + zero_hit:
                distinct = "distinct " if records != len(section) else ""
                incomplete.append((path, f"{path}: LF declares {summary['LF']} lines but only {len(section)} "
                                         f"{distinct}DA records are present"))
            for field, claimed in summary.items():
                # The ignored DA:0 may or may not be included in LF and LH.
                if claimed != actual[field] and not (zero_hit and claimed == 1):
                    note(
                        (path, field),
                        f"{path}: {field} says {claimed} but line records give {actual[field]}; "
                        "using line records",
                    )
            path = None
        elif tag == "DA":
            if path is None:
                raise ValueError(f"DA record outside an SF section on line {number}")
            fields = value.split(",")
            # Only as coverage.py writes it: line 0, a nonzero count and a checksum.
            if (len(fields) == 3 and fields[0] == "0" and _is_number(fields[1]) and fields[1].strip("0")
                    and _CHECKSUM.fullmatch(fields[2])):
                zero_hit = True
                continue
            line_no = _line_number(fields[0])
            if len(fields) not in (2, 3) or line_no is None or not _is_number(fields[1]):
                raise ValueError(
                    f"invalid DA record on line {number}: expected DA:<line 1..{MAX_LINE_NUMBER}>,"
                    "<non-negative integer hits>[,<checksum>]"
                )
            records += 1
            section[line_no] = section.get(line_no, False) or fields[1].strip("0") != ""
            if len(fields) == 3 and fields[2]:
                if checksums.setdefault((path, line_no), fields[2]) != fields[2]:
                    uncertain.add(path)
                    note(
                        (path, "checksum"),
                        f"{path}: conflicting checksums for line {line_no}; "
                        "the records may come from different source versions",
                    )
        elif tag == "SF":
            if path is not None:
                raise ValueError(f"SF on line {number} before end_of_record for {path!r}")
            if not value.strip() or not value.isprintable():
                raise ValueError(f"empty or non-printable SF path on line {number}")
            path = value
            section = {}
            summary = {}
            records = 0
            zero_hit = False
            if path not in files:
                if len(files) >= MAX_FILES:
                    raise ValueError(f"LCOV report exceeds {MAX_FILES} source files")
                files[path] = {}
            elif _source_path_style(path) == "relative":
                repeated_relative = True
                uncertain.add(path)
        elif tag in ("LF", "LH"):
            if path is None:
                raise ValueError(f"{tag} record outside an SF section on line {number}")
            if not _is_number(value):
                raise ValueError(f"invalid {tag} record on line {number}: expected a non-negative integer")
            count = int(value)
            if tag in summary:
                # A later LF cannot erase evidence of missing measured lines.
                choice = "largest" if tag == "LF" else "last"
                note((path, "repeat", tag), f"{path}: repeated {tag} record; checking the {choice} one")
                if tag == "LF":
                    count = max(count, summary[tag])
            summary[tag] = count
            if summary[tag] > (1 if zero_hit else 0):
                declared.add(path)
        elif tag in _FUNCTION_SUMMARIES or tag in ("FN", "FNDA", "FNL", "FNA", "BRDA"):
            if path is None:
                raise ValueError(f"{tag} record outside an SF section on line {number}")
            if not _valid_detail(tag, value):
                note(("detail", tag), f"ignored malformed {tag} record (first on line {number})")
            elif tag == "BRDA" or (tag == "BRF" and value.strip("0")):
                branches = True
        elif (check_source_versions or source_versions is not None) and tag == "VER":
            # The version is producer metadata, not an authenticated commit.
            # Treat slash aliases conservatively as possible identities only
            # for detecting conflicts. Do not remap paths or merge on this key.
            if path is not None and value.strip():
                key = path.replace("\\", "/")
                versions_by_path.setdefault(path, value)
                if versions_seen.setdefault(key, value) != value:
                    uncertain.add(path)
                    note((key, "source-version"), "conflicting declared LCOV source versions for a reported path")
        elif tag not in _IGNORED:
            # "DASF:b.js" is a cut-off record joined to the next shard's SF line.
            if not (tag.isascii() and tag.isalnum() and tag.isupper()) or tag.endswith("SF"):
                raise ValueError(f"invalid or truncated LCOV record on line {number}: {line[:60]!r}")
            note(("unknown", tag), f"ignored unknown record type {tag[:20]} (first on line {number})")

    if path is not None:
        raise ValueError(f"truncated LCOV report: missing end_of_record for {path!r}")
    for name, lines in files.items():
        if name in declared and not lines:
            raise ValueError(f"{name!r}: summary declares measured lines but there are no DA records")
    counts = {name: (sum(lines.values()), len(lines)) for name, lines in files.items()}
    if not any(total for _, total in counts.values()):
        raise ValueError("no measurable lines")
    if repeated_relative:
        note(("relative-repeat",), _RELATIVE_REPEAT_NOTE)
    if dropped_notes:
        notes.append(f"{dropped_notes} further notes omitted")
    profile = coverwhy.Profile(
        files=counts,
        format="lcov",
        unit=coverwhy.UNITS["lcov"],
        excluded={},
        branch_data_present=branches,
        notes=tuple(notes),
        incomplete=tuple(incomplete),
    )

    if line_checksums is not None:
        line_checksums.clear()
        line_checksums.update(checksums)
    if source_versions is not None:
        source_versions.clear()
        source_versions.update(versions_by_path)
    return profile, files, frozenset(uncertain)


def parse_lcov(text, *, check_source_versions=False):
    """Parse an LCOV tracefile into a coverwhy.Profile of (covered, measured) lines."""
    return _parse_lcov(text, check_source_versions=check_source_versions)[0]


def parse_lcov_lines(text, *, line_checksums=None, check_source_versions=False, source_versions=None):
    """Return profile, line hits, and ambiguous paths (unchanged triple).

    Optionally replace the supplied dictionary with nonempty reported
    checksums keyed by (literal source path, positive line number), only
    after a successful parse. Checksums are producer evidence, not verified
    source hashes; a caller still has to account for ambiguous paths.
    Opt in to checking declared source versions; the optional dictionary is
    filled with explicit nonempty VER values keyed by literal path. Like
    checksums these are opaque producer evidence, not source authentication.
    """
    return _parse_lcov(text, line_checksums=line_checksums,
                       check_source_versions=check_source_versions, source_versions=source_versions)
