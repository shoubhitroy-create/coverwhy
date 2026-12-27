"""Parse Cobertura XML coverage reports into a coverwhy Profile (stdlib only).

Unit: lines, identified by (class filename, line number). Branches, functions
and complexity are never counted. Filenames are kept as written and <source>
entries are never joined to them, opened or resolved.

Which line records count, per <class>: the class-level <lines>. Lines under
<methods> repeat them; Istanbul also lists function declaration lines there
that its own lines-valid excludes. A method record can mark a class-level line
as covered but never adds a line. Only a class with no class-level records
falls back to its method records. Classes sharing a filename are merged,
with one exception. coverage.py names each class after its file. With more than
one <source>, such a (package name, class name, filename) that occurs in several
<class> elements is possibly several files. Nothing
says which root each belongs to, so the root's lines-valid and lines-covered
decide: if only separate counting matches both, the counts are added and shown
under the one filename; if merging matches both, they are merged; otherwise
they are merged and the file is marked incomplete, so that thresholds fail.

DOCTYPE: several producers (Cobertura, Istanbul, gcovr, PHPUnit) emit one, so
exactly one form is accepted: an external identifier for root `coverage` with
no internal subset. It is never fetched. Because expat silently drops unknown
entities in attribute values once an external DTD is named, a file with a
DOCTYPE may not contain any `&` other than the five predefined entities and
numeric character references (comments and CDATA included).
"""
from __future__ import annotations

import re
from fractions import Fraction
from typing import NoReturn, Optional
from xml.parsers import expat

import coverwhy

MAX_BYTES = 32 * 1024 * 1024
MAX_DEPTH = 32
MAX_ELEMENTS = 2_000_000
MAX_FILES = 100_000
MAX_LINE = 10_000_000
MAX_PATH = 4096
MAX_NAMESPACE = 256
_MAX_NAMED = 5
_PARSE_CHUNK = 64 * 1024
# Backlog of an unfinished XML token between feeds, not a process-memory cap.
_MAX_PENDING_BYTES = 256 * 1024
_SMALLER_PAIR = "export the same smaller project or module on both revisions"

# Producers round or truncate line-rate to as few as four decimals.
_RATE_TOLERANCE = Fraction(1, 10_000)
_ENCODINGS = {"utf-8", "utf-16", "utf-16le", "utf-16be", "us-ascii", "iso-8859-1", "windows-1252"}
_UNSAFE_AMP = re.compile(r"&(?!(?:amp|lt|gt|quot|apos|#[0-9]+|#x[0-9A-Fa-f]+);)")
_DIGITS = re.compile(r"[0-9]{1,20}\Z")
_RATE = re.compile(r"(?:[0-9]{1,10}(?:\.[0-9]{0,30})?|\.[0-9]{1,30})(?:[eE][+-]?[0-9]{1,2})?\Z")

_CHILDREN = {
    "coverage": {"sources", "packages"},
    "sources": {"source"},
    "packages": {"package"},
    "package": {"classes"},
    "classes": {"class"},
    "class": {"methods", "lines"},
    "methods": {"method"},
    "method": {"lines"},
    "lines": {"line"},
}
# Finding one of these anywhere else means records would be silently lost.
_STRUCTURAL = {"packages", "package", "classes", "class", "methods", "method", "lines", "line"}


def _fail(message: str) -> NoReturn:
    raise ValueError(f"Cobertura XML: {message}")


# Expat copies a namespace URI into every name that uses it, before any handler can object.
_LONG_NAMESPACE = r"""\sxmlns(?::[^\s=]*)?\s*=\s*(?:"[^"]{%d}|'[^']{%d})""" % (MAX_NAMESPACE + 1, MAX_NAMESPACE + 1)


def _has_long_namespace(data: bytes) -> bool:
    codec = _codec(data)
    if codec.startswith("utf-16"):
        return re.search(_LONG_NAMESPACE, data.decode(codec, "replace"), re.ASCII) is not None
    return re.search(_LONG_NAMESPACE.encode("ascii"), data) is not None


def _codec(data: bytes) -> str:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return "utf-16"
    if data[:2] == b"<\x00":
        return "utf-16-le"
    if data[:2] == b"\x00<":
        return "utf-16-be"
    return "latin-1"  # any ASCII-compatible encoding, for finding '&'


class _Reader:
    """Expat event handler; keeps line records only, never a tree or text."""

    def __init__(self, data: bytes):
        self.data = data
        self.stack: list[Optional[str]] = []  # None marks an ignored subtree
        self.namespace = ""
        self.elements = 0
        self.sources = 0
        self.has_packages = False
        self.root: dict[str, str] = {}
        self.files: dict[str, dict[int, bool]] = {}
        self.classes: dict[str, int] = {}
        self.package = ""
        self.classname = ""
        # (package, class, filename) -> [classes, covered, measured]; only with several roots.
        self.keys: dict[tuple[str, str, str], list[int]] = {}
        self.untracked = False  # a class ended before a second <source> was seen
        self.file_named: set[str] = set()  # files with a class named after them
        self.filename = ""
        self.class_lines: dict[int, bool] = {}
        self.method_lines: dict[int, bool] = {}
        self.branches = False

    def xml_decl(self, _version: str, encoding: Optional[str], _standalone: int) -> None:
        if encoding and encoding.lower() not in _ENCODINGS:
            _fail(f"unsupported encoding {encoding[:40]!r}; re-save the report as UTF-8")

    def doctype(self, name: str, system_id: Optional[str], _public_id: Optional[str],
                has_internal_subset: int) -> None:
        if has_internal_subset:
            _fail("DOCTYPE internal subsets and entity declarations are forbidden")
        if name == "report":
            _fail("this is a JaCoCo XML report, which is not supported; convert it to Cobertura XML "
                  "(for example with cover2cover)")
        if name.lower() == "html":
            _fail("this is an HTML page, not a coverage report; pass the coverage report file")
        if name != "coverage" or system_id is None:
            _fail("only a bare external DOCTYPE for <coverage> is accepted")
        try:
            text = self.data.decode(_codec(self.data))
        except UnicodeError:
            _fail("malformed text encoding")
        if _UNSAFE_AMP.search(text):
            _fail("entity references are forbidden")

    def forbidden(self, *_args: object) -> NoReturn:
        _fail("DTD declarations, entities and external references are forbidden")

    def start(self, name: str, attrs: dict[str, str]) -> None:
        self.elements += 1
        if self.elements > MAX_ELEMENTS or len(self.stack) >= MAX_DEPTH:
            _fail("element count or nesting depth limit exceeded")
        namespace, _, local = name.rpartition(" ")
        if not self.stack:
            if local in ("testsuite", "testsuites"):
                _fail(f"root element is <{local}>: this looks like JUnit test results, not coverage. "
                      "Compare test results with coverwhy-tests BASE.xml HEAD.xml, or add "
                      "--tests BASE.xml HEAD.xml to a comparison of two coverage reports")
            if local == "CoverageSession":
                _fail("root element is <CoverageSession>: this looks like OpenCover XML (not supported); "
                      "if using Coverlet, export Cobertura XML or LCOV instead")
            if local != "coverage":
                _fail(f"root element is <{local[:40]}>, expected <coverage>")
            self.namespace = namespace
            self.root = {k: attrs[k] for k in ("lines-valid", "lines-covered", "line-rate") if k in attrs}
            self.stack.append(local)
            return
        parent = self.stack[-1]
        if parent is None or namespace != self.namespace:
            self.stack.append(None)
            return
        if local not in _CHILDREN.get(parent, ()):
            if local in _STRUCTURAL:
                _fail(f"<{local}> is not allowed inside <{parent}> (line {self.parser.CurrentLineNumber})")
            self.stack.append(None)
            return
        self.stack.append(local)
        if local == "line":
            self.line(attrs)
        elif local == "class":
            self.begin_class(attrs)
        elif local == "package":
            self.package = attrs.get("name", "")
        elif local == "packages":
            self.has_packages = True
        elif local == "source":
            self.sources += 1

    def begin_class(self, attrs: dict[str, str]) -> None:
        filename = attrs.get("filename", "")
        if not filename or len(filename) > MAX_PATH or not filename.isprintable():
            _fail(f"<class> needs a printable filename of at most {MAX_PATH} characters "
                  f"(line {self.parser.CurrentLineNumber})")
        self.filename = filename
        self.classname = attrs.get("name", "")
        self.class_lines = {}
        self.method_lines = {}

    def line(self, attrs: dict[str, str]) -> None:
        where = self.parser.CurrentLineNumber
        number, hits = attrs.get("number", ""), attrs.get("hits", "")
        if not _DIGITS.match(number) or not 0 < int(number) <= MAX_LINE:
            _fail(f"<line> number must be an integer from 1 to {MAX_LINE} (line {where})")
        if not _DIGITS.match(hits):
            _fail(f"<line> hits must be a nonnegative integer (line {where})")
        if attrs.get("branch", "").lower() == "true" or "condition-coverage" in attrs:
            self.branches = True
        # stack ends: class|method, lines, line
        target = self.class_lines if self.stack[-3] == "class" else self.method_lines
        key = int(number)
        target[key] = target.get(key, False) or int(hits) > 0

    def end(self, _name: str) -> None:
        if self.stack.pop() != "class":
            return
        records = self.class_lines
        if records:
            for number, covered in self.method_lines.items():
                if covered and number in records:
                    records[number] = True
        else:
            records = self.method_lines
        # Count before the merge below, which may take over or change `records`.
        if self.sources > 1:
            entry = self.keys.setdefault((self.package, self.classname, self.filename), [0, 0, 0])
            entry[0] += 1
            entry[1] += sum(records.values())
            entry[2] += len(records)
        else:
            self.untracked = True
            if _named_after_file(self.classname, self.filename):
                self.file_named.add(self.filename)
        merged = self.files.get(self.filename)
        if merged is None:
            if len(self.files) >= MAX_FILES:
                _fail(f"file count limit exceeded; {_SMALLER_PAIR}")
            # The finished class owns this dictionary. Transfer rather than copy
            # it; many ordinary producers emit exactly one class per filename.
            self.files[self.filename] = records
        else:
            for number, covered in records.items():
                merged[number] = merged.get(number, False) or covered
        self.class_lines = {}
        self.method_lines = {}
        self.classes[self.filename] = self.classes.get(self.filename, 0) + 1

    def start_namespace(self, _prefix: Optional[str], uri: Optional[str]) -> None:
        # Expat copies the URI into every element name, so a long one is quadratic work.
        if uri and len(uri) > MAX_NAMESPACE:
            _fail("XML namespace exceeds the length limit")

    def parse(self) -> None:
        self.parser = parser = expat.ParserCreate(namespace_separator=" ", intern=None)
        parser.XmlDeclHandler = self.xml_decl
        parser.StartNamespaceDeclHandler = self.start_namespace
        parser.StartDoctypeDeclHandler = self.doctype
        parser.EntityDeclHandler = self.forbidden
        parser.ExternalEntityRefHandler = self.forbidden
        parser.SkippedEntityHandler = self.forbidden
        parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
        parser.StartElementHandler = self.start
        parser.EndElementHandler = self.end
        try:
            # Chunking avoids giving Expat a second report-sized input buffer.
            # CurrentByteIndex is the boundary up to which it consumed input.
            for start in range(0, len(self.data), _PARSE_CHUNK):
                end = min(start + _PARSE_CHUNK, len(self.data))
                parser.Parse(self.data[start:end], end == len(self.data))
                if end - parser.CurrentByteIndex > _MAX_PENDING_BYTES:
                    _fail("XML contains an unusually long unfinished tag or text section; "
                          "re-export as a standard Cobertura line report without embedded data")
        except expat.ExpatError as exc:
            _fail(f"malformed or truncated XML ({exc})")
        except (LookupError, UnicodeError):
            _fail("unsupported or malformed text encoding")
        finally:
            # Handlers reference this reader. Do not keep the report and all its
            # per-line mappings alive until cyclic GC runs in directory mode.
            del self.parser


def _summary_notes(root: dict[str, str], covered: int, total: int) -> list[str]:
    notes = []
    for name, actual in (("lines-valid", total), ("lines-covered", covered)):
        value = root.get(name)
        if value is not None and not (_DIGITS.match(value) and int(value) == actual):
            notes.append(f"{name}={value[:40]!r} disagrees with line records ({actual}); using line records")
    value = root.get("line-rate")
    if value is not None and total:
        if not _RATE.match(value) or abs(Fraction(value) - Fraction(covered, total)) > _RATE_TOLERANCE:
            notes.append(f"line-rate={value[:40]!r} disagrees with line records ({covered}/{total}); "
                         "using line records")
    return notes


def _named_after_file(classname: str, filename: str) -> bool:
    """coverage.py's shape. Other producers name classes after types, which may repeat."""
    name, path = classname.replace("\\", "/"), filename.replace("\\", "/")
    # [xml] package_depth leaves folders in the class name.
    return bool(name) and (path == name or path.endswith("/" + name))


def _resolve_roots(reader: _Reader, files: dict[str, tuple[int, int]]):
    """Handle classes that may be different files under different <source> roots.

    Returns (notes, incomplete) and replaces the counts in `files` when the root
    totals show that the classes were counted separately.
    """
    notes: list[str] = []
    if reader.sources <= 1:
        return notes, []
    shared = {name for name, count in reader.classes.items() if count > 1}
    separate: Optional[dict[str, tuple[int, int]]] = None
    if reader.untracked:
        # <source> came after some classes, so their names were not recorded.
        unsure = sorted(shared & reader.file_named)
    else:
        unsure = sorted({key[2] for key, entry in reader.keys.items()
                         if entry[0] > 1 and _named_after_file(key[1], key[2])})
        sums = {key[2]: (entry[1], entry[2]) for key, entry in reader.keys.items()}
        keys_per_file: dict[str, int] = {}
        for key in reader.keys:
            keys_per_file[key[2]] = keys_per_file.get(key[2], 0) + 1
        # Beside a differently named class there is no telling which file that one belongs to.
        if all(keys_per_file[name] == 1 for name in unsure):
            separate = {name: sums[name] for name in unsure}
    incomplete: list[tuple[str, str]] = []
    if unsure:
        merged_pair = (sum(c for c, _ in files.values()), sum(n for _, n in files.values()))
        root = [reader.root.get(name, "") for name in ("lines-covered", "lines-valid")]
        stated = (int(root[0]), int(root[1])) if all(map(_DIGITS.match, root)) else None
        apart = None
        if separate is not None:
            apart = (merged_pair[0] + sum(c - files[name][0] for name, (c, _) in separate.items()),
                     merged_pair[1] + sum(n - files[name][1] for name, (_, n) in separate.items()))
        if separate is not None and stated == apart and stated != merged_pair:
            for name in unsure[:_MAX_NAMED]:
                count = reader.classes[name]
                notes.append(f"{count} files share the name {name!r} under different source roots; "
                             "their lines are counted separately and shown as one row")
            if len(unsure) > _MAX_NAMED:
                notes.append(f"{len(unsure) - _MAX_NAMED} more shared file names are counted the same way")
            files.update(separate)
            shared.difference_update(unsure)
        # Equal pairs mean that no line number repeats, so both readings give the same counts.
        elif stated != merged_pair and (apart is None or apart != merged_pair):
            incomplete = [(name, f"{name}: several <class> entries under {reader.sources} <source> roots "
                                 "share this name, and the report's totals do not show whether they are one "
                                 "file, so the counts may be wrong. Use coverage JSON or LCOV, or a single "
                                 "source root, or exclude this file") for name in unsure]
    # coverage.py before 7.18.0 totals same-named files but writes only one <class> for them.
    valid = reader.root.get("lines-valid", "")
    if _DIGITS.match(valid) and int(valid) > sum(n for _, n in files.values()):
        named = reader.file_named | {key[2] for key in reader.keys if _named_after_file(key[1], key[2])}
        lost = (f"the report totals more lines than it lists under {reader.sources} <source> roots, so a "
                "same-named file is probably missing. Use coverage.py JSON or LCOV, a single source root, "
                "or coverage.py 7.18+")
        incomplete += [(name, lost) for name in sorted(named - {name for name, _ in incomplete})]
    # A producer such as PHPUnit can name classes after PHP types rather than
    # their filenames. A conflicting explicit summary plus an unresolved shared
    # name is not proof of a coverage gain: the merged count may hide a file.
    # Keep the observed line union for diagnostics, but fail closed on gates.
    actual = (sum(c for c, _ in files.values()), sum(n for _, n in files.values()))
    if shared and _summary_notes(reader.root, *actual):
        recorded = {name for name, _ in incomplete}
        incomplete += [
            (name, f"{name}: classes share a filename under several source roots and the report's "
                   "totals disagree with the merged line records. Export unambiguous paths or use "
                   "a single source root before applying coverage thresholds")
            for name in sorted(shared - recorded)
        ]
    if shared:
        notes.append(f"{reader.sources} <source> roots and {len(shared)} filename(s) in several classes: "
                     "classes were merged by filename, though they could be different files")
    return notes, incomplete


def _parse_cobertura(data: bytes, reader: Optional[_Reader] = None) -> tuple[coverwhy.Profile, dict[str, dict[int, bool]], frozenset[str]]:
    """Return validated aggregate profile and line identity maps."""
    if len(data) > MAX_BYTES:
        _fail(f"report exceeds the {MAX_BYTES}-byte limit; {_SMALLER_PAIR}")
    if not data or data.isspace():
        _fail("report is empty")
    if _has_long_namespace(data):
        _fail(f"XML namespace exceeds {MAX_NAMESPACE} characters")
    reader = _Reader(data) if reader is None else reader
    reader.parse()
    if not reader.has_packages:
        _fail("no <packages> element; not a Cobertura report (Clover also uses <coverage>)")
    files = {name: (sum(lines.values()), len(lines)) for name, lines in reader.files.items()}
    root_notes, incomplete = _resolve_roots(reader, files)
    covered = sum(c for c, _ in files.values())
    total = sum(n for _, n in files.values())
    if not total:
        _fail("no line records, so no measurable lines (summary attributes are not used as counts)")
    notes = _summary_notes(reader.root, covered, total) + root_notes
    profile = coverwhy.Profile(
        files=files,
        format="cobertura",
        unit=coverwhy.UNITS["cobertura"],
        excluded={},
        branch_data_present=reader.branches,
        notes=tuple(notes),
        incomplete=tuple(incomplete),
    )

    # Multiple source roots and duplicate file names cannot establish a single
    # line identity, even where aggregate totals legitimately count both files.
    uncertain = frozenset(
        name for name, times in reader.classes.items()
        if reader.sources > 1 and times > 1
    )
    return profile, reader.files, uncertain


def parse_cobertura(data: bytes) -> coverwhy.Profile:
    """Return a lines Profile. Raises ValueError; reads nothing but data."""
    return _parse_cobertura(data)[0]


def parse_cobertura_lines(data: bytes) -> tuple[coverwhy.Profile, dict[str, dict[int, bool]], frozenset[str]]:
    """Return aggregate profile, line hit maps, and potentially ambiguous paths."""
    return _parse_cobertura(data)
