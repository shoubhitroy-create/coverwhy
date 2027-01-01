"""Function/method entry evidence from native LCOV, JaCoCo and GNU gcov v2.

The metric is "functions the producer reports as entered / functions the
producer reports". It is not "fully covered functions", and it is only as
complete as the producer's function list: compilers and tools leave out code
they never instantiate or that they filter as synthetic.

One function is:

* LCOV ``FN``/``FNDA`` (LCOV 1.x/2.0): each distinct name, as ``FNF`` counts it.
  C++ instantiations and constructor variants at one line stay separate.
* LCOV 2.2 ``FNL``/``FNA``: each leader index, as ``FNF`` counts it since 2.2.
  Its aliases are one function, entered if any alias was. The name is all the
  alias names, sorted and joined by newlines, so a changed alias set is a
  different function. ``lcov --summary`` still counts aliases unless it is run
  with ``--filter function-alias``.
* JaCoCo: each ``<method>`` with its METHOD counter, named
  ``package/Class.method(descriptor)``. The line is JaCoCo's first line of the
  method's bytecode, which is not necessarily the declaration line.
* GNU gcov JSON v2: each explicit native named function with a reported
  source range, block count and producer version; entered when its native
  execution count is positive. Requires unique physical line evidence and
  explicit association of those lines with the function inventory.

Anything ambiguous or inconsistent is "invalid"; no function information is
"unavailable". Neither is 0% or 100%.
"""
from __future__ import annotations

import hashlib
import re
from typing import Any, Optional, TYPE_CHECKING
from xml.parsers import expat

if TYPE_CHECKING:
    import coverwhy

from coverwhy_java_line_profiles import parse_java_line_profile
from coverwhy_line_diff import _path, _relative
from lcov import MAX_LINE_NUMBER, parse_lcov_lines

FORMATS = ("lcov", "jacoco", "gcov-json", "jacoco-grouped")
MAX_FUNCTIONS = 1_000_000
MAX_NAME_CHARS = 65_536

# The same split lcov itself uses: FN:<start>,[<end>,]<name>. Names may contain commas.
_FN = re.compile(r"([0-9]{1,12}),(?:([0-9]{1,12}),)?(.+)")
_FNDA = re.compile(r"([0-9]{1,100}),(.+)")
_FNL = re.compile(r"([0-9]{1,12}),([0-9]{1,12})(?:,([0-9]{1,12}))?")
_FNA = re.compile(r"([0-9]{1,12}),([0-9]{1,100}),(.+)")
_NUMBER = re.compile(r"[0-9]{1,100}")
_JAVA_COUNT = re.compile(r"[0-9]{1,12}")


def _evidence(status: str, reason: Optional[str] = None,
              functions: Optional[dict[tuple[int, str], bool]] = None) -> dict[str, Any]:
    return {"status": status, "reason": reason, "functions": functions or {}}


def merge_functions(a: dict[str, Any], b: dict[str, Any]) -> tuple[dict[str, Any], Optional[str]]:
    """OR two shards that report exactly the same functions.

    A different universe (a moved, renamed, added or differently instantiated
    function, another producer or compiler) is never unioned: the result is
    "invalid" with a reason. Conflicting known LCOV source version
    declarations or line checksums also refuse OR; neither can authenticate a
    source. Invalid or unavailable input stays that way.
    """
    for status in ("invalid", "unavailable"):
        for ev in (a, b):
            if ev["status"] == status:
                reason = ev["reason"] or f"a shard has {status} function evidence"
                return _evidence(status, reason), reason
    a_producer, b_producer = a.get("native_producer"), b.get("native_producer")
    if (a_producer or b_producer) and a_producer != b_producer:
        reason = "native gcov function producer identities differ"
        return _evidence("invalid", reason), reason
    a_version, b_version = a.get("source_version_sha256"), b.get("source_version_sha256")
    if a_version and b_version and a_version != b_version:
        reason = "conflicting declared LCOV source versions"
        return _evidence("invalid", reason), reason
    a_checksum, b_checksum = a.get("line_checksum_sha256", {}), b.get("line_checksum_sha256", {})
    if any(a_checksum[n] != b_checksum[n] for n in a_checksum.keys() & b_checksum.keys()):
        reason = "conflicting LCOV line checksums"
        return _evidence("invalid", reason), reason
    first, second = a["functions"], b["functions"]
    if first.keys() != second.keys():
        reason = (f"function lists differ between shards ({len(first.keys() - second.keys())} only in the first, "
                  f"{len(second.keys() - first.keys())} only in the second)")
        return _evidence("invalid", reason), reason
    merged = _evidence("measured", functions={key: hit or second[key] for key, hit in first.items()})
    if a_producer:
        merged["native_producer"] = a_producer
        merged["native_end_line"] = max(a.get("native_end_line", 0), b.get("native_end_line", 0))
    if a_version or b_version:
        # Preserve the known version across a later unversioned shard.
        merged["source_version_sha256"] = a_version or b_version
    if a_checksum or b_checksum:
        merged["line_checksum_sha256"] = {**a_checksum, **b_checksum}
    return merged, None


def function_totals(ev: dict[str, Any], lines: Optional[set[int]] = None) -> tuple[int, int]:
    """Return (executed, total), optionally only for functions that start on ``lines``.

    Raises ValueError rather than returning (0, 0) for evidence that is not
    "measured", or for a line filter when a function has no line.
    """
    if ev["status"] != "measured":
        raise ValueError(f"function evidence is {ev['status']}: {ev['reason']}")
    functions = ev["functions"]
    if lines is None:
        selected = list(functions.values())
    else:
        if any(start == 0 for start, _ in functions):
            raise ValueError("a function has no line number, so functions cannot be selected by line")
        selected = [hit for (start, _), hit in functions.items() if start in lines]
    return sum(selected), len(selected)


class _Section:
    """Function records of one LCOV SF section."""

    def __init__(self) -> None:
        self.fn: dict[str, int] = {}
        self.fnda: dict[str, bool] = {}
        self.fnl: dict[int, int] = {}
        self.fna: dict[int, dict[str, bool]] = {}
        self.aliases: set[str] = set()
        self.summary: dict[str, int] = {}
        self.problem: Optional[str] = None

    def fail(self, reason: str) -> None:
        self.problem = self.problem or reason

    def _line(self, start: str, end: Optional[str]) -> int:
        first = int(start)
        if not 1 <= first <= MAX_LINE_NUMBER or end is not None and not first <= int(end) <= MAX_LINE_NUMBER:
            self.fail("function record has an impossible line range")
        return first

    def record(self, tag: str, value: str) -> None:
        pattern = {"FN": _FN, "FNDA": _FNDA, "FNL": _FNL, "FNA": _FNA}.get(tag, _NUMBER)
        found = pattern.fullmatch(value)
        if found is None:
            self.fail(f"malformed {tag} record")
        elif tag == "FN":
            start, end, name = found.groups()
            if name in self.fn:
                self.fail("a function name is declared more than once, so its counts are ambiguous")
            self.fn[name] = self._line(start, end)
        elif tag == "FNDA":
            hits, name = found.groups()
            if name in self.fnda:
                self.fail("a function has more than one FNDA record")
            self.fnda[name] = hits.strip("0") != ""
        elif tag == "FNL":
            index, start, end = found.groups()
            if int(index) in self.fnl:
                self.fail("duplicate FNL index")
            self.fnl[int(index)] = self._line(start, end)
        elif tag == "FNA":
            index, hits, name = found.groups()
            if int(index) not in self.fnl:
                self.fail("FNA record before or without its FNL record")
            if name in self.aliases:
                self.fail("a function alias is repeated")
            self.aliases.add(name)
            self.fna.setdefault(int(index), {})[name] = hits.strip("0") != ""
        else:
            if tag in self.summary:
                self.fail(f"repeated {tag} record")
            self.summary[tag] = int(value)

    def close(self) -> dict[str, Any]:
        functions: dict[tuple[int, str], bool] = {}
        legacy, grouped = bool(self.fn or self.fnda), bool(self.fnl or self.fna)
        if legacy and grouped:
            self.fail("FN and FNL record styles are mixed in one section")
        elif legacy:
            if self.fnda.keys() - self.fn.keys():
                self.fail("FNDA without a matching FN record")
            if self.fn.keys() - self.fnda.keys():
                self.fail("FN without an FNDA record, so whether it ran is unknown")
            functions = {(start, name): self.fnda.get(name, False) for name, start in self.fn.items()}
        elif grouped:
            if self.fnl.keys() != self.fna.keys():
                self.fail("FNL and FNA records do not match")
            functions = {(start, "\n".join(sorted(self.fna[index]))): any(self.fna[index].values())
                         for index, start in self.fnl.items() if index in self.fna}
        for tag, actual in (("FNF", len(functions)), ("FNH", sum(functions.values()))):
            if tag in self.summary and self.summary[tag] != actual:
                self.fail(f"{tag} says {self.summary[tag]} but the function records give {actual}")
        if self.problem:
            return _evidence("invalid", self.problem)
        if "FNF" not in self.summary:
            # Without the declared count, lost records would read as full coverage.
            return _evidence("unavailable", "no function records" if not functions else "no FNF total")
        return _evidence("measured", functions=functions)


def _lcov(data: bytes) -> dict[str, Any]:
    text = data.decode("utf-8-sig")
    # Whole-report validation and the exact file keys and line splitting of the line parser.
    checksums: dict = {}
    profile, files, uncertain = parse_lcov_lines(text, check_source_versions=True, line_checksums=checksums)
    return _validated_lcov_metrics(text, profile, files, uncertain, checksums)


def _validated_lcov_metrics(text: str, profile: coverwhy.Profile, files: dict,
                            uncertain: frozenset, checksums: dict) -> dict[str, Any]:
    """Consume only exact text, lines and checksums from successful LCOV validation."""
    checksum_tokens: dict[str, dict[int, str]] = {}
    aliases: dict[tuple[str, int], str] = {}
    checksum_conflicts: set[str] = set()
    for (raw, number), checksum in checksums.items():
        alias = raw.replace("\\", "/")
        token = hashlib.sha256(checksum.encode("utf-8")).hexdigest()
        checksum_tokens.setdefault(raw, {})[number] = token
        if aliases.setdefault((alias, number), token) != token:
            checksum_conflicts.add(alias)
    if text.startswith("\ufeff"):
        text = text[1:]
    found: dict[str, dict[str, Any]] = {}
    versions: dict[str, str] = {}
    version_conflicts: set[str] = set()
    section_version: Optional[str] = None
    path = ""
    section = _Section()
    count = 0
    for raw in text.split("\n"):
        line = raw.rstrip("\r")
        if not line.strip() or line.startswith("#"):
            continue
        tag, colon, value = line.partition(":")
        if tag == "SF":
            path, section, section_version = value, _Section(), None
        elif tag == "VER" and path and value.strip():
            # Compare opaque producer declarations; slash aliases are a
            # possible identity for conflict detection only, never a merge.
            key, declared = path.replace("\\", "/"), value.rstrip(" \t")
            if versions.setdefault(key, declared) != declared:
                version_conflicts.add(key)
            if section_version is None:
                section_version = declared
        elif not colon:  # end_of_record; the line parser rejected anything else
            ev = section.close()
            if ev["status"] == "measured" and section_version is not None:
                # Keep an optional stable comparison token, not raw untrusted
                # metadata or a claim of authenticated source provenance.
                ev["source_version_sha256"] = hashlib.sha256(section_version.encode("utf-8")).hexdigest()
            found[path] = merge_functions(found[path], ev)[0] if path in found else ev
            path = ""
        elif tag in ("FN", "FNDA", "FNL", "FNA", "FNF", "FNH"):
            count += 1
            if count > 4 * MAX_FUNCTIONS or len(value) > MAX_NAME_CHARS:
                raise ValueError("LCOV function record limit exceeded")
            section.record(tag, value.rstrip(" \t"))
    incomplete = {name for name, _ in profile.incomplete}
    for name in files:
        if name.replace("\\", "/") in version_conflicts:
            # Withhold *all* possible aliases regardless of record order.
            found[name] = _evidence("invalid", "conflicting declared LCOV source versions")
            continue
        if name.replace("\\", "/") in checksum_conflicts:
            found[name] = _evidence("invalid", "conflicting line checksums for possible aliases of the same source")
            continue
        if found[name]["status"] == "invalid":
            continue  # keep the more specific function-record reason
        if name in uncertain:
            found[name] = _evidence("invalid", "source identity or version is ambiguous in this report")
        elif name in incomplete:
            found[name] = _evidence("invalid", "the report section is incomplete")
        elif found[name]["status"] == "measured" and name in checksum_tokens:
            found[name]["line_checksum_sha256"] = checksum_tokens[name]
    return {name: found[name] for name in files}


class _Jacoco:
    """Collect METHOD counters. The line adapter has already validated the XML."""

    def __init__(self, *, grouped_paths: bool = False) -> None:
        self.stack: list[str] = []
        self.grouped_paths = grouped_paths
        self.groups: tuple[str, ...] = ()
        self.group_counters: dict[tuple[str, ...], tuple[int, int]] = {}
        self.group_actual: dict[tuple[str, ...], list[int]] = {}
        self.package = ""
        self.classes: list[dict[str, Any]] = []
        self.class_names: set[str] = set()
        self.sources: dict[str, Optional[tuple[int, int]]] = {}
        self.package_counter: Optional[tuple[int, int]] = None
        self.source = ""
        self.method: Optional[dict[str, Any]] = None
        self.total = [0, 0]  # missed, covered over all <method> elements
        self.report_counter: Optional[tuple[int, int]] = None
        self.count = 0
        self.files: dict[str, dict[str, Any]] = {}
        self.unmatched = False  # methods that belong to no source file in the report

    def start(self, name: str, attrs: dict[str, str]) -> None:
        parent = self.stack[-1] if self.stack else None
        self.stack.append(name)
        if name == "group" and self.grouped_paths:
            # The matching line adapter has validated the exact group labels
            # and their hierarchy before this counters-only pass.
            self.groups += (attrs["name"],)
            self.group_actual[self.groups] = [0, 0]
        elif name == "package":
            package = attrs.get("name", "")
            self.package = _relative(_path(package, False)) if package else ""
            self.classes, self.sources, self.package_counter = [], {}, None
            self.class_names = set()
        elif name == "class":
            if parent != "package":
                raise ValueError("jacoco: class outside package")
            classname = attrs.get("name")
            if classname and classname in self.class_names:
                raise ValueError("jacoco: duplicate class identity")
            if classname:
                self.class_names.add(classname)
            self.classes.append({"name": attrs.get("name"), "source": attrs.get("sourcefilename"),
                                 "methods": [], "counter": None, "problem": None})
        elif name == "method":
            if parent != "class" or not self.classes:
                raise ValueError("jacoco: method outside class")
            self.count += 1
            label = f"{self.classes[-1]['name']}.{attrs.get('name')}{attrs.get('desc')}"
            if self.count > MAX_FUNCTIONS or len(label) > MAX_NAME_CHARS:
                raise ValueError("jacoco: method limit exceeded")
            number = attrs.get("line")
            self.method = {"name": label, "line": 0, "counters": [], "problem": None}
            if not (self.classes[-1]["name"] and attrs.get("name") and attrs.get("desc")):
                self.method["problem"] = "method without a full class, name and descriptor identity"
            if number is not None:
                if _JAVA_COUNT.fullmatch(number) and 1 <= int(number) <= MAX_LINE_NUMBER:
                    self.method["line"] = int(number)
                else:
                    self.method["problem"] = "invalid method line number"
        elif name == "sourcefile" and parent == "package":
            filename = _relative(_path(attrs.get("name", ""), False))
            self.source = self.source_path(filename)
            self.sources[self.source] = None
        elif name == "counter" and attrs.get("type") == "METHOD":
            self.counter(attrs, parent)

    def source_path(self, filename: str) -> str:
        path = (self.package + "/" if self.package else "") + filename
        if self.grouped_paths:
            path = "@group/" + "/".join(self.groups) + "/@source/" + path
        return path

    def counter(self, attrs: dict[str, str], parent: Optional[str]) -> None:
        missed, covered = attrs.get("missed", ""), attrs.get("covered", "")
        if not (_JAVA_COUNT.fullmatch(missed) and _JAVA_COUNT.fullmatch(covered)):
            raise ValueError("jacoco: invalid METHOD counter")
        value = (int(missed), int(covered))
        if parent == "method" and self.method is not None:
            self.method["counters"].append(value)
            return
        duplicate = False
        if parent == "class":
            duplicate = self.classes[-1]["counter"] is not None
            self.classes[-1]["counter"] = value
        elif parent == "sourcefile":
            duplicate = self.sources[self.source] is not None
            self.sources[self.source] = value
        elif parent == "package":
            duplicate = self.package_counter is not None
            self.package_counter = value
        elif parent == "report":
            duplicate = self.report_counter is not None
            self.report_counter = value
        elif parent == "group" and self.grouped_paths:
            duplicate = self.groups in self.group_counters
            self.group_counters[self.groups] = value
        if duplicate:
            raise ValueError("jacoco: duplicate METHOD counter")

    def end(self, name: str) -> None:
        self.stack.pop()
        if name == "method" and self.method is not None:
            method, self.method = self.method, None
            if method["counters"] not in ([(1, 0)], [(0, 1)]):
                method["problem"] = "method without exactly one METHOD counter of 0 or 1"
            else:
                method["hit"] = method["counters"][0] == (0, 1)
                self.total[method["hit"]] += 1
                if self.grouped_paths:
                    for depth in range(1, len(self.groups) + 1):
                        self.group_actual[self.groups[:depth]][method["hit"]] += 1
            self.classes[-1]["methods"].append(method)
        elif name == "package":
            self.close_package()
        elif name == "group" and self.grouped_paths:
            self.groups = self.groups[:-1]

    def close_package(self) -> None:
        functions: dict[str, dict[tuple[int, str], bool]] = {path: {} for path in self.sources}
        problems: dict[str, str] = {}
        shared: Optional[str] = None  # a problem that cannot be pinned on one file
        package = [0, 0]
        for cls in self.classes:
            filename = cls["source"]
            path = self.source_path(filename) if filename else None
            actual = [0, 0]
            for method in cls["methods"]:
                if "hit" in method:
                    actual[method["hit"]] += 1
                    package[method["hit"]] += 1
            problem = next((m["problem"] for m in cls["methods"] if m["problem"]), None)
            if cls["methods"] and cls["counter"] is None or cls["counter"] not in (None, tuple(actual)):
                problem = problem or "class METHOD counter disagrees with its method records"
            if path not in functions:
                if cls["methods"] or cls["counter"] is not None:
                    self.unmatched = True
                continue
            if problem:
                problems[path] = problem
            signatures: set[str] = set()
            for method in cls["methods"]:
                key = (method["line"], method["name"])
                # JVM method identity is class + name + descriptor, not a
                # source/debug location. Changing line cannot mint a method.
                if method["name"] in signatures or key in functions[path]:
                    problems[path] = "duplicate method identity"
                signatures.add(method["name"])
                functions[path][key] = method.get("hit", False)
        if self.package_counter not in (None, tuple(package)):
            shared = "package METHOD counter disagrees with its method records"
        elif self.grouped_paths and sum(package, 0) and self.package_counter is None:
            shared = "package METHOD counter is missing"
        for path, counter in self.sources.items():
            found = functions[path]
            expected = (len(found) - sum(found.values()), sum(found.values()))
            if shared or path in problems:
                self.files[path] = _evidence("invalid", shared or problems[path])
            elif counter is None and not found:
                self.files[path] = _evidence("unavailable", "no METHOD counters for this source file")
            elif counter != expected:
                self.files[path] = _evidence("invalid", "sourcefile METHOD counter disagrees with its method records")
            else:
                self.files[path] = _evidence("measured", functions=found)


def _jacoco(data: bytes, *, grouped_paths: bool = False) -> dict[str, Any]:
    # The matching line adapter validates XML and supplies exact file keys.
    profile = parse_java_line_profile(data, "jacoco", grouped_paths=grouped_paths)
    reader = _Jacoco(grouped_paths=grouped_paths)
    parser = expat.ParserCreate()
    parser.StartElementHandler = reader.start
    parser.EndElementHandler = reader.end
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    parser.Parse(data.decode("utf-8-sig"), True)
    if reader.report_counter not in (None, tuple(reader.total)):
        raise ValueError("jacoco: report METHOD counter disagrees with the method records")
    if grouped_paths and any((sum(actual, 0) and group not in reader.group_counters)
                             or reader.group_counters.get(group, tuple(actual)) != tuple(actual)
                             for group, actual in reader.group_actual.items()):
        raise ValueError("jacoco: group METHOD counter missing or disagrees with method records")
    incomplete = {name for name, _ in profile.profile.incomplete}
    files = {}
    for path in profile.lines:
        ev = reader.files[path]
        if reader.unmatched:
            ev = _evidence("invalid", "the report has methods that cannot be matched to a source file")
        elif path in profile.uncertain:
            ev = _evidence("invalid", "grouped modules have unresolved source-root identity")
        elif path in incomplete:
            ev = _evidence("invalid", "the source file's line or branch records are incomplete")
        elif grouped_paths and profile.profile.notes:
            ev = _evidence("invalid", "grouped report line or branch records are incomplete")
        elif reader.report_counter is None and ev["status"] == "measured":
            ev = _evidence("invalid", "no report METHOD counter to check completeness against")
        files[path] = ev
    return files


def parse_functions(data: bytes, fmt: str) -> dict[str, Any]:
    """Return {"files": {raw_path: evidence}} with the line parsers' file keys.

    LCOV measured evidence may include a SHA-256 comparison token of an
    explicitly declared VER value, and per-line tokens of reported nonempty
    DA checksums. These are not authenticated source identity.
    Raises ValueError when the report as a whole is malformed or truncated,
    including when the matching line parser rejects it (for example a report
    with no measurable lines).
    """
    if fmt not in FORMATS:
        raise ValueError("function evidence requires lcov, jacoco, jacoco-grouped or gcov-json")
    if not isinstance(data, bytes):
        raise ValueError("function evidence requires report bytes")
    if fmt == "gcov-json":
        from coverwhy_gcov import parse_gcov_json_functions

        return {"files": parse_gcov_json_functions(data)}
    return {"files": _lcov(data) if fmt == "lcov" else _jacoco(data, grouped_paths=fmt == "jacoco-grouped")}
