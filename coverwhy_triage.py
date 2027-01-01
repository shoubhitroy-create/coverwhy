"""Explain one, two or several local JUnit reports. Pure functions: no network, no AI, no file writes.

The reader here is tolerant: a problem in the report becomes a note next to the result.
Gates must keep using testhealth.read_report(), which rejects the same problems.
docs/index.html carries a port of everything except history; tests check that both agree.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import re
import stat
from typing import Dict, List, NoReturn, Optional, Sequence, Tuple, Union
from xml.parsers import expat

import testhealth
from testhealth import Case, Identity, ReportError, Suite

MAX_BYTES = testhealth.MAX_BYTES
MAX_TOTAL_BYTES = 4 * MAX_BYTES
MAX_FILES = 10_000
MAX_CASES = testhealth.MAX_CASES
MAX_TEXT = 8192  # characters kept of one message or body while it is read
MAX_LINE = 300
MAX_EXAMPLE = 1500
FAILING = ("failure", "error")

# ---------------------------------------------------------------- text

_CONTROL = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029]")
# Invisible and direction-changing characters: they can make a name read as something else.
_INVISIBLE = re.compile("[\u00ad\u061c\u180e\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\ufff9-\ufffb"
                        "\ud800-\udfff\U000e0000-\U000e007f]")
_COLOUR = re.compile(r"\x1b?\[[0-9]{1,3}(?:;[0-9]{1,3}){0,4}m(?!\])")
_SPACES = re.compile("[ \u00a0]+")


def _line(value: str) -> str:
    """One clean display line."""
    text = _INVISIBLE.sub("", _CONTROL.sub(" ", _COLOUR.sub("", value)))
    return _SPACES.sub(" ", text).strip(" ")


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit - 3] + "..."


def _lines(value: str) -> List[str]:
    """Clean nonblank lines. pytest marks error lines with "E" and three spaces; two are kept to tell them apart."""
    result = []
    for raw in re.split("\r\n|\r|\n", value):
        line = _line(raw) if raw else ""
        if line:
            result.append("E  " + line[2:] if raw.startswith("E  ") and line.startswith("E ") else line)
    return result


# Applied in this order. ASCII only, so that the browser's regular expressions agree.
_MASKS: Tuple[Tuple[str, str, str], ...] = (
    ("id", r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", "<id>"),
    ("time", r"\b[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:[.,][0-9]{1,9})?)?"
             r"(?:Z|[+-][0-9]{2}:?[0-9]{2})?", "<time>"),
    ("temporary path", r"(?:/private)?/(?:tmp|var/folders)/[^ \"'(),;]{1,1000}", "<temporary path>"),
    ("temporary path", r"\b[a-z]:\\(?:[^\\ \"']{1,100}\\){1,12}te?mp\\[^ \"'(),;]{1,1000}", "<temporary path>"),
    ("address", r"\b0x[0-9a-f]{6,16}\b", "<address>"),
    ("address", r"@[0-9a-f]{5,16}\b", "@<address>"),
    ("port", r"\b(localhost|(?:[0-9]{1,3}\.){3}[0-9]{1,3}):[0-9]{2,5}\b", r"\1:<port>"),
    ("duration", r"\b[0-9]{1,12}(?:\.[0-9]{1,12})? ?(?:ms|us|ns|s|secs?|seconds?|milliseconds?|minutes?)\b",
     "<duration>"),
    ("line number", r"(\.[a-z]{1,5}):[0-9]{1,7}(?::[0-9]{1,7})?\b", r"\1:<line>"),
    ("id", r"\b(?=[0-9a-f]{0,63}[0-9])[0-9a-f]{12,64}\b", "<id>"),
    ("long number", r"\b[0-9]{6,20}\b", "<number>"),
)
_MASK_RES = tuple((label, re.compile(pattern, re.ASCII | re.IGNORECASE), new) for label, pattern, new in _MASKS)


# In a comparison these are the values that failed, not noise.
_VALUES = re.compile(r"==|!=|\b(?:expected|expecting|actual|got|want|asserting|but was|which is)\b|\b(?:received|left|right):", re.ASCII | re.IGNORECASE)
_WAITED = re.compile(r"\b(after|in|took|within|timeout:) [0-9]{1,12}(?:\.[0-9]{1,12})? ?(?:ms|us|ns|s|secs?|seconds?|milliseconds?|minutes?)\b",
                     re.ASCII | re.IGNORECASE)
_VALUE_MASKS = ("duration", "long number", "time")


def _mask(text: str) -> Tuple[str, Tuple[str, ...]]:
    used: List[str] = []
    keep = bool(_VALUES.search(text))
    for label, pattern, new in _MASK_RES:
        if keep and label in _VALUE_MASKS:
            if label != "duration":
                continue
            text, count = _mask_waits(text)
        else:
            text, count = pattern.subn(new, text)
        if count and label not in used:
            used.append(label)
    return text, tuple(used)


def _mask_waits(text: str) -> Tuple[str, int]:
    """In a comparison, "timed out after 4050 ms: expected 5 s" has a waiting time and then a value."""
    parts, total = text.split(" | "), 0
    for index, part in enumerate(parts):
        value = _VALUES.search(part)
        end = value.start() if value else len(part)
        waited, count = _WAITED.subn(r"\1 <duration>", part[:end])
        parts[index] = waited + part[end:]
        total += count
    return " | ".join(parts), total


def _condense(text: str) -> str:
    """For display only: the first and last of many joined lines."""
    parts = text.split(" | ")
    return text if len(parts) <= 8 else " | ".join(parts[:4] + ["..."] + parts[-3:])


# ---------------------------------------------------------------- error signatures

_GENERIC_TYPES = {"", "failure", "failed", "fail", "error", "none", "null", "testcodefailure"}
_GENERIC_MESSAGES = {"", "failure", "failed", "fail", "error", "none", "null", "true", "false",
                     "test failed", "test failure", "skipped", "skip"}
_PHASES = {"collection failure": "collection", "build error": "build"}
_ERROR_NAME = re.compile(
    r"(?:Uncaught |Unhandled |Caused by: |cause: )?([A-Za-z_$][A-Za-z0-9_$]{0,120}(?:\.[A-Za-z_$][A-Za-z0-9_$]{0,120}){0,12})"
    r"(?: \[[A-Z0-9_]{1,60}\])?(?: ?: ?(.*))?\Z")
_ERROR_WORD = re.compile(r"(?:Error|Exception|Failure|Failed|Timeout|Interrupt|Exit|Fault|Panic|Throwable)[A-Za-z0-9_$]{0,20}\Z")
_FRAME = re.compile(r"(?:at [^ ]|File \"|\u276f |\u2771 |\.\.\. [0-9]|Traceback \(|=== |--- (?:FAIL|PASS|SKIP)|goroutine [0-9])")
_RULE = re.compile("[ =_*~^+\u2010-\u2015\u23af\u2500-\u257f.-]+\\Z")
_PYTEST_E = re.compile(r"E  ([^ ].*)\Z")
_TESTIFY = re.compile(r"Error: +([^ ].*)\Z")
_GO_LINE = re.compile(r"[A-Za-z0-9_.\-/]{1,300}\.go:[0-9]{1,7}: (.*)\Z")
_CRASH_LINE = re.compile(r"(?:panic: |fatal error: |Segmentation fault|Fatal Python error: )")
_PHASE = re.compile(r"failed on (setup|teardown) with \"(.*)\Z")
# These first lines only name the matcher; the values are on the lines below.
_MATCHER = re.compile(r"(?:(?:[A-Za-z]{1,40}Error: )?expect\(|Assert\.|[Ee]xpected\b|Expecting\b|Value of:|assertion `|Multiple Failures \(|.{0,290}:\Z)")
# First lines that only say where it failed; the error is on the next line, or in the body.
_HEADER = re.compile(r"(?:[^ ]{1,300}:[0-9]{1,7}(?::[0-9]{1,7})?:?|unknown file:?|thread '.{0,250}' (?:\([0-9]{1,20}\) )?panicked at .{1,300})\Z")
_JAVA_FRAME = re.compile(r"at ([A-Za-z0-9_.$<>/@]{1,250})\(")
_FRAMEWORK = re.compile(r"(?:org\.junit|junit\.|org\.opentest4j|org\.assertj|org\.hamcrest|org\.testng|java\.|jdk\.|sun\."
                        r"|java\.base/)")

_LOCATED = re.compile(r"[^ ]{1,300}:[0-9]{1,7}:[0-9]{1,7} ")

_TIMEOUT = re.compile(r"\btimed out\b|\btimeout (?:of|\()|exceeded timeout|deadline exceeded|time limit exceeded", re.ASCII | re.IGNORECASE)
_CRASH = re.compile(r"\bpanic: |\bfatal error: |segmentation fault|\bSIG(?:SEGV|ABRT|KILL|BUS|ILL)\b|core dumped"
                    r"|\bcrashed while running\b|\bVM terminated\b|\bVM crash", re.ASCII | re.IGNORECASE)
_ASSERT_TYPE = re.compile(r"assert|comparisonfailure|^expect\.|^Xunit\.Sdk\.", re.ASCII | re.IGNORECASE)
_ASSERT_TEXT = re.compile(r"(?:assert |expect\(|Assert\.|Expected values to be |Failed asserting )")


@dataclass(frozen=True)
class Signature:
    """What the report says about one failure, with volatile details masked."""
    type: Optional[str]
    text: str
    phase: Optional[str]
    kind: str
    masked: Tuple[str, ...] = ()
    whole: str = ""  # digest of the full text, so that shortening for display never joins two errors

    @property
    def key(self) -> Tuple[str, str, str]:
        return self.type or "", self.whole, self.phase or ""

    @property
    def title(self) -> str:
        body = f"{self.type}: {self.text}" if self.type and self.text else self.type or self.text
        if not body:
            return "No error message recorded"
        return f"[{self.phase}] {body}" if self.phase else body


def _only_names(line: str, name: str) -> bool:
    """Playwright and PHPUnit start with a line that only says which test it was."""
    before, found, after = line.partition("::" + name)
    data_set = bool(found) and " " not in before and after.startswith((" with data set ", " ("))
    return len(name) >= 2 and name in line and bool(
        line == name or " \u203a " in line or line.endswith("::" + name) or data_set
        or (_LOCATED.match(line) and line.endswith(" " + name)))


def _is_noise(line: str) -> bool:
    return bool(_FRAME.match(line) or _RULE.match(line))


def _split_type(text: str) -> Tuple[Optional[str], str]:
    match = _ERROR_NAME.match(text)
    if match and _ERROR_WORD.search(match.group(1)):
        return match.group(1), (match.group(2) or "").strip(" ")
    return None, text


def _from_body(lines: List[str], name: str) -> Tuple[str, List[str]]:
    """The line of a failure body that states the error, and the lines after it."""
    for index, line in enumerate(lines):
        match = _PYTEST_E.match(line)
        if match:
            return match.group(1), [m.group(1) for m in map(_PYTEST_E.match, lines[index + 1:index + 12]) if m]
    if any(line.startswith("Error Trace:") for line in lines):
        for index, line in enumerate(lines):
            match = _TESTIFY.match(line)
            if match:
                return match.group(1), lines[index + 1:index + 12]
    for line in lines:
        if _CRASH_LINE.match(line):
            return line, []
    # A Go log line looks just like a failure line, so all of them are kept.
    located = [m.group(1) for m in map(_GO_LINE.match, lines) if m and m.group(1)]
    if located:
        return " | ".join(dict.fromkeys(located)), []
    if lines and lines[0].startswith("Traceback ("):
        for index, line in enumerate(lines):
            if _split_type(line)[0]:
                return line, lines[index + 1:index + 12]
    useful = [(index, line) for index, line in enumerate(lines) if not _is_noise(line)]
    named = [(index, line) for index, line in useful if not _only_names(line, name)]
    for index, line in named or useful:
        return line, lines[index + 1:index + 12]
    return "", []


def _kind(error_type: Optional[str], text: str, phase: Optional[str]) -> str:
    if phase:
        return phase
    if "test timed out" in text.lower():
        return "timeout"
    if _CRASH.search(text):
        return "crash"
    if error_type and "timeout" in error_type.lower():
        return "timeout"
    if (error_type and _ASSERT_TYPE.search(error_type)) or _ASSERT_TEXT.match(text):
        return "assertion"
    if _TIMEOUT.search(text):
        return "timeout"
    return "exception" if error_type else "unclassified"


def sign(type_attr: str, message: str, body: str, name: str) -> Tuple[Signature, str]:
    """Return the signature and the unmasked line it came from."""
    message_lines = _lines(message)
    body_lines = _lines(body)
    first = message_lines[0] if message_lines else ""
    rest = message_lines[1:]
    if _is_noise(first):  # the message holds the test's whole output
        found, following = _from_body(message_lines, name)
        if found:
            first, rest = found, following
    phase = _PHASES.get(first.lower())
    # Some tools put only the test's own name, or a fixed word, in the message.
    if phase or first.lower() in _GENERIC_MESSAGES or _only_names(first, name):
        found, following = _from_body(body_lines, name)
        if found or first.lower() in _GENERIC_MESSAGES or phase:
            first, rest = found, following
    if _HEADER.match(first):
        if not rest:
            start = next((i for i, line in enumerate(body_lines) if _HEADER.match(line)), -1)
            rest = body_lines[start + 1:start + 12]
        useful = [line for line in rest if not _is_noise(line) and not _HEADER.match(line) and line.lower() not in _GENERIC_MESSAGES]
        if useful:
            first, rest = useful[0], rest[rest.index(useful[0]) + 1:]
    if first.lower() in _GENERIC_MESSAGES:
        first = ""
    wrapped = _PHASE.match(first)
    if wrapped:
        phase = wrapped.group(1)
        first = wrapped.group(2)
        if first.endswith('"') and not rest:
            first = first[:-1]
    given = _line(type_attr)[:250]
    # "Error" is the plain JavaScript error; "error" only repeats the element's name.
    if given.lower() in _GENERIC_TYPES and given != "Error":
        given = ""
    found_type, text = _split_type(first)
    if given and found_type and not (given == found_type or given.endswith("." + found_type) or found_type.endswith("." + given)):
        # Two different names: keep the text whole and believe the type attribute.
        text = first
    if found_type and not text:
        # "SomeError:" alone on the first line, as AssertJ and JUnit write it: the error is below.
        for index, line in enumerate(rest):
            if _FRAME.match(line):
                break
            if not _is_noise(line):
                text, rest = line, rest[index + 1:]
                break
    error_type = given or found_type
    if text and not error_type:
        # Mocha and Node repeat the message further down with its error name in front.
        for line in body_lines[:60]:
            if "[ERR_TEST_FAILURE]" in line:
                continue  # Node's wrapper; the real error follows as "cause:".
            other, tail = _split_type(line)
            if other and tail and (tail == text or text.startswith(tail)):
                error_type = other
                break
    if text and "with expansion:" in body_lines:  # Catch2 puts the values here
        values = body_lines[body_lines.index("with expansion:") + 1:][:40]
        end = next((i for i, line in enumerate(values) if line.startswith("at ")), len(values))
        text += " | " + " ".join(values[:end])
    elif text and (_MATCHER.match(text) or (error_type and _ASSERT_TYPE.search(error_type)) or _ASSERT_TEXT.match(text)):
        # One line of a failed comparison often leaves out the values, so keep the lines that belong to it.
        extra: List[str] = []
        for line in rest:
            if _is_noise(line):
                if _FRAME.match(line):
                    break
                continue
            if text in line:
                break  # Mocha prints the whole message a second time.
            if _HEADER.match(line) or line.startswith("Use -v to get "):
                continue
            extra.append(line)
            if len(extra) == 12:
                break
        text = " | ".join([text] + extra)
    if not text and error_type:
        for line in body_lines:
            frame = _JAVA_FRAME.match(line)
            if frame and not _FRAMEWORK.match(frame.group(1)):
                text = "(no message) at " + frame.group(1)
                break
    # Mask before shortening: otherwise a longer port number would move the cut.
    masked_text, masked = _mask(text)
    whole = hashlib.sha256(masked_text.encode("utf-8", "replace")).hexdigest() if masked_text else ""
    raw, masked_text = _clip(_condense(text), MAX_LINE), _clip(_condense(masked_text), MAX_LINE)
    signature = Signature(error_type or None, masked_text, phase, _kind(error_type or None, masked_text, phase), masked, whole)
    return signature, raw


def _skip_reason(type_attr: str, message: str, body: str) -> str:
    lines = _lines(message)
    first = lines[0] if lines else ""
    if _is_noise(first):  # gotestsum puts the test's whole output in the message
        first = _from_body(lines, "")[0] or first
    if first.lower() in _GENERIC_MESSAGES:
        first = _from_body(_lines(body), "")[0]
    if first.lower() in _GENERIC_MESSAGES:
        first = ""
    if type_attr == "pytest.xfail":
        return _clip("expected failure" + (": " + first if first else ""), 200)
    return _clip(first, 200)


# ---------------------------------------------------------------- reader

@dataclass(frozen=True)
class Detail:
    signature: Optional[Signature] = None
    message: str = ""   # the unmasked line behind the signature
    reason: str = ""    # why a test was skipped


@dataclass
class Run:
    """One test run: a report file, or several files written by one run."""
    cases: List[Case] = field(default_factory=list)
    details: List[Detail] = field(default_factory=list)
    problems: Counter = field(default_factory=Counter)
    short_tests: int = 0     # tests that single files declare and do not list
    short_failing: int = 0
    outcome_mismatches: List[Tuple[str, int, int]] = field(default_factory=list)
    examples: Dict[Tuple[str, str, str], str] = field(default_factory=dict)
    declared_tests: Optional[int] = None
    declared_failing: Optional[int] = None
    suite_errors: List[str] = field(default_factory=list)
    crash_lines: List[str] = field(default_factory=list)
    cuts: List[Tuple[str, int, str]] = field(default_factory=list)  # what happened, tests read, file name
    unread: List[str] = field(default_factory=list)
    ignored: int = 0
    links: int = 0
    files: int = 0
    timestamps: List[str] = field(default_factory=list)
    digest: str = ""
    identity_chars: int = 0
    file_paths: Dict[str, str] = field(default_factory=dict, repr=False)


_PASS_WORDS = {"passed", "pass", "success", "successful", "ok"}
_EXECUTION_WORDS = {"run", "completed", "executed"}
_COUNTED_OUTCOMES = ("failure", "error", "skipped")
_FAIL_WORDS = {"failed", "failure", "fail"}
_ERROR_WORDS = {"error", "errored", "broken"}
_SKIP_WORDS = {"skipped", "skip", "disabled", "notrun", "ignored", "pending", "suppressed", "todo"}
_THOUSANDS = re.compile(r"[1-9][0-9]{0,2}(?:,[0-9]{3}){1,4}(?:\.[0-9]{1,20})?\Z")
_COUNT = re.compile(r"[0-9]{1,9}\Z")
_ROOT_HINTS = {
    "coverage": "this is a coverage report, not test results. Compare coverage with: coverwhy OLD NEW",
    "report": "this looks like a JaCoCo coverage report, not test results",
    "TestRun": "this is a Visual Studio TRX report. Write JUnit XML instead, for example with the JunitXml.TestLogger package: "
               "dotnet test --logger junit",
    "test-run": "this is an NUnit 3 report. Write JUnit XML instead, for example with the JunitXml.TestLogger package",
    "test-results": "this is an NUnit 2 report. Write JUnit XML instead",
    "assemblies": "this is an xUnit.net report. Write JUnit XML instead, for example with the JunitXml.TestLogger package",
    "testng-results": "this is a TestNG report. TestNG also writes JUnit XML, in the junitreports folder",
    "html": "this is an HTML page. Choose the XML file that the test runner wrote",
}


@dataclass
class _Node:
    kind: str
    suites: Suite = ()
    tests: Optional[int] = None
    failing: Optional[int] = None
    recorded: int = 0
    recorded_failing: int = 0
    outcome_totals: Tuple[Optional[int], Optional[int], Optional[int]] = (None, None, None)
    recorded_outcomes: List[int] = field(default_factory=lambda: [0, 0, 0])
    # Totals of the suites directly below, for tools that leave them off the root.
    below_tests: int = 0
    below_failing: int = 0
    below_known: bool = False
    # A lossy name anywhere in the suite ancestry cannot prove identity.
    suite_whole: bool = True
    suite_escaped: bool = False
    # testcase only
    attrs: Dict[str, str] = field(default_factory=dict)
    outcomes: List[str] = field(default_factory=list)
    flaky: bool = False
    retried: bool = False
    odd: bool = False
    first: Optional[List[str]] = None  # type, message, body of the first outcome
    text: Optional[List[str]] = None   # where character data of this element goes
    room: int = 0


class _Collector:
    """Expat handler. Structure it does not know is passed through, never read as a result."""

    def __init__(self, run: Run, file_root: Optional[str] = None, encoding: Optional[str] = None):
        self.run = run
        self.root = testhealth._root(file_root)
        self.stack: List[_Node] = []
        self.elements = 0
        self.top: Optional[_Node] = None
        self.parser = expat.ParserCreate(encoding)
        self.parser.buffer_text = True
        self.parser.StartElementHandler = self.start
        self.parser.EndElementHandler = self.end
        self.parser.CharacterDataHandler = self.data
        self.parser.StartDoctypeDeclHandler = self.doctype
        self.parser.EntityDeclHandler = self.forbidden
        self.parser.ExternalEntityRefHandler = self.forbidden
        self.parser.SkippedEntityHandler = self.forbidden
        self.parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)

    def doctype(self, name: str, *_args: object) -> NoReturn:
        if name in _ROOT_HINTS:
            raise ReportError(_ROOT_HINTS[name])
        self.forbidden()

    @staticmethod
    def forbidden(*_args: object) -> NoReturn:
        raise ReportError("the XML declares a document type or entities, which are not read for safety")

    def data(self, data: str) -> None:
        if self.stack:
            node = self.stack[-1]
            if node.text is not None and node.room > 0:
                node.text.append(data[:node.room])
                node.room -= len(data)

    def name(self, value: str) -> Tuple[str, bool, bool]:
        """Bound display text; indicate truncation and non-injective escaping separately."""
        escaped = bool(_CONTROL.search(value))
        if escaped:
            value = _CONTROL.sub(lambda m: {"\n": "\\n", "\t": "\\t", "\r": "\\r"}.get(m.group(), f"\\x{ord(m.group()):02x}"), value)
        if len(value) > testhealth.MAX_IDENTITY:
            return value[:testhealth.MAX_IDENTITY], False, escaped
        return value, True, escaped

    def count(self, attrs: Dict[str, str], *names: str) -> Optional[int]:
        for name in names:
            if name in attrs:
                if _COUNT.match(attrs[name]):
                    return int(attrs[name])
                self.run.problems["bad_total"] += 1
        return None

    def start(self, tag: str, attrs: Dict[str, str]) -> None:
        self.elements += 1
        if self.elements > testhealth.MAX_ELEMENTS:
            raise ReportError(f"the report has more than {testhealth.MAX_ELEMENTS} elements")
        if len(self.stack) >= testhealth.MAX_DEPTH:
            raise ReportError(f"the report is nested deeper than {testhealth.MAX_DEPTH} levels")
        local = tag.rsplit(":", 1)[-1]
        parent = self.stack[-1] if self.stack else None
        if parent is None and local not in ("testsuites", "testsuite"):
            hint = _ROOT_HINTS.get(local)
            raise ReportError(hint or "this is not a JUnit report: it must start with <testsuites> or <testsuite>")
        if parent is not None and parent.kind == "text":
            self.stack.append(_Node("text"))
            return
        if local in ("testsuite", "testsuites"):
            suites = parent.suites if parent else ()
            name, whole_name, escaped_name = self.name(attrs.get("name", ""))
            package, whole_package, escaped_package = self.name(attrs.get("package", ""))
            if local == "testsuite" or name or package:
                suites += ((local, name, package),)
            failures = self.count(attrs, "failures")
            errors = self.count(attrs, "errors")
            skipped = self.count(attrs, "skipped")
            node = _Node("suite", suites, tests=self.count(attrs, "tests"),
                         failing=None if failures is None and errors is None else (failures or 0) + (errors or 0),
                         outcome_totals=(failures, errors, skipped),
                         suite_whole=whole_name and whole_package and (parent is None or parent.suite_whole),
                         suite_escaped=escaped_name or escaped_package or (parent is not None and parent.suite_escaped))
            stamp = attrs.get("timestamp", "")
            if re.match(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}", stamp) and len(stamp) <= 40:
                self.run.timestamps.append(stamp)
            if parent is None:
                self.top = node
            self.stack.append(node)
            return
        assert parent is not None
        if local == "testcase":
            if parent.kind == "case":
                self.run.problems["nested_test"] += 1
            if len(self.run.cases) >= MAX_CASES:
                raise ReportError(f"the report has more than {MAX_CASES} tests")
            keep: Dict[str, str] = {str(key): attrs[key] for key in ("name", "classname", "file", "time", "status", "result",
                                                "failure", "error", "skipped", "class", "assertions") if key in attrs}
            self.stack.append(_Node("case", parent.suites, attrs=keep,
                                     suite_whole=parent.suite_whole, suite_escaped=parent.suite_escaped))
            return
        if parent.kind == "case" and local in ("failure", "error", "skipped"):
            parent.outcomes.append(local)
            first_failing = local != "skipped" and all(o == "skipped" for o in parent.outcomes[:-1])
            node = _Node("text")
            if parent.first is None or first_failing:
                node.text, node.room = [], MAX_TEXT
                parent.first = [attrs.get("type", ""), attrs.get("message", "")[:MAX_TEXT], ""]
            self.stack.append(node)
            return
        if parent.kind == "case" and local in testhealth.RETRY:
            parent.retried = True
            parent.flaky = parent.flaky or local.startswith("flaky")
            self.stack.append(_Node("text"))
            return
        if parent.kind == "suite" and local in FAILING:
            self.stack.append(_Node("text", attrs={"type": attrs.get("type", ""), "message": attrs.get("message", "")[:MAX_TEXT],
                                                   "suite_error": "1"}, text=[], room=MAX_TEXT))
            return
        if parent.kind == "suite" and local in ("system-out", "system-err"):
            self.stack.append(_Node("text", attrs={"output": "1"}, text=[], room=MAX_TEXT))
            return
        if local in testhealth.OPAQUE or parent.kind == "case":
            # For example PHPUnit's <warning>: it may well mean that the test did not pass.
            parent.odd = parent.odd or local not in testhealth.OPAQUE and local not in ("attachments", "attachment")
            self.stack.append(_Node("text"))
            return
        # An unknown element between suites: look through it, so tests inside are not lost.
        self.run.problems["unknown_element"] += 1
        self.stack.append(_Node("other", parent.suites,
                                 suite_whole=parent.suite_whole, suite_escaped=parent.suite_escaped))

    def end(self, _tag: str) -> None:
        node = self.stack.pop()
        parent = self.stack[-1] if self.stack else None
        if node.kind == "text":
            body = "".join(node.text or ())
            if parent is not None and parent.kind == "case" and node.text is not None and parent.first is not None:
                parent.first[2] = body
            elif node.attrs.get("suite_error"):
                signature, raw = sign(node.attrs["type"], node.attrs["message"], body, "")
                self.run.problems["suite_error"] += 1
                if len(self.run.suite_errors) < 20:
                    self.run.suite_errors.append(_clip(f"{signature.type}: {raw}" if signature.type and raw else raw or signature.title, MAX_LINE))
            elif node.attrs.get("output"):
                for line in _lines(body):
                    if _CRASH_LINE.match(line):
                        if len(self.run.crash_lines) < 20:
                            self.run.crash_lines.append(_clip(line, MAX_LINE))
                        break
            return
        if node.kind == "case":
            status = self.case(node)
            assert parent is not None
            parent.recorded += 1
            parent.recorded_failing += status in FAILING
            if status in _COUNTED_OUTCOMES:
                parent.recorded_outcomes[_COUNTED_OUTCOMES.index(status)] += 1
            return
        if node.kind == "suite":
            if ((node.tests is not None and node.tests != node.recorded)
                    or (node.failing is not None and node.failing != node.recorded_failing)):
                self.run.problems["suite_total"] += 1
            # Check each explicitly declared outcome in its own container.
            # Parent and child declarations can describe the same records;
            # count inconsistent declarations, never synthesize missing tests.
            mismatches = [(status, value, actual) for status, value, actual in
                          zip(_COUNTED_OUTCOMES, node.outcome_totals, node.recorded_outcomes)
                          if value is not None and value != actual]
            if mismatches:
                self.run.problems["outcome_totals"] += 1
                self.run.outcome_mismatches.extend(mismatches[:max(0, 12 - len(self.run.outcome_mismatches))])
        if parent is not None:
            parent.recorded += node.recorded
            parent.recorded_failing += node.recorded_failing
            for i, count in enumerate(node.recorded_outcomes):
                parent.recorded_outcomes[i] += count
            if node.kind == "suite":
                parent.below_tests += node.recorded if node.tests is None else node.tests
                parent.below_failing += node.recorded_failing if node.failing is None else node.failing
                parent.below_known = parent.below_known or node.tests is not None

    def case(self, node: _Node) -> str:
        run, attrs = self.run, node.attrs
        name, whole, escaped = self.name(attrs.get("name", ""))
        classname, whole_class, escaped_class = self.name(attrs.get("classname", ""))
        raw_file = attrs.get("file", "")
        if self.root is not None:
            file, whole_file, escaped_file = testhealth._map_file_path(raw_file, self.root, run.file_paths), True, False
        else:
            file, whole_file, escaped_file = self.name(raw_file)
        identifiable = testhealth._identifiable(node.suites, classname, file, attrs)
        if not name.strip():
            run.problems["unnamed"] += 1
            name, identifiable = "(unnamed test)", False
        if not (whole and whole_class and whole_file and node.suite_whole):
            run.problems["long_name"] += 1
            identifiable = False
        if escaped or escaped_class or escaped_file or node.suite_escaped:
            # A physical control character and its literal backslash spelling
            # share a display string. Never pair that lossy identity.
            run.problems["escaped_name"] += 1
            identifiable = False
        run.identity_chars += len(name) + len(classname) + len(file) + sum(len(s) + len(p) for _, s, p in node.suites)
        if run.identity_chars > testhealth.MAX_IDENTITY_TOTAL:
            raise ReportError("the test names in the report are too long in total")
        duration = None
        if "time" in attrs:
            value = attrs["time"].strip(" ")
            if _THOUSANDS.match(value):
                value = value.replace(",", "")
            try:
                duration = testhealth._number(value, "time")
            except ReportError:
                if value:
                    run.problems["bad_time"] += 1
        status = self.stated(attrs, node.outcomes)
        if node.odd and status == "passed":
            status = "unknown"
            run.problems["unknown_child"] += 1
        if node.retried and (node.flaky or status not in FAILING):
            status = "unknown"
        detail = Detail()
        if status in FAILING:
            error_type, message, body = node.first or ["", "", ""]
            signature, raw = sign(error_type, message, body, name)
            detail = Detail(signature, raw)
            if signature.key not in run.examples:
                run.examples[signature.key] = _example(message, body)
        elif status == "skipped" and node.first:
            detail = Detail(reason=_skip_reason(*node.first))
        run.cases.append(Case((node.suites, classname, file, name), status, duration, identifiable, node.retried))
        run.details.append(detail)
        return status

    def stated(self, attrs: Dict[str, str], outcomes: Sequence[str]) -> str:
        """Resolve only mutually consistent evidence of an outcome."""
        children = set(outcomes)
        attribute_outcomes = {key for key in _COUNTED_OUTCOMES if key in attrs}
        words = {attrs[key].strip(" ").lower() for key in ("status", "result") if key in attrs}
        evidence = children | attribute_outcomes
        # Execution markers such as run/completed are not explicit passes;
        # several producers combine them with a later, terminal outcome.
        for status, known in (("passed", _PASS_WORDS), ("failure", _FAIL_WORDS),
                              ("error", _ERROR_WORDS), ("skipped", _SKIP_WORDS)):
            if words & known:
                evidence.add(status)
        if len(evidence) > 1:
            self.run.problems["mixed_outcome"] += 1
            return "unknown"
        if (attribute_outcomes - children or words - _PASS_WORDS - _EXECUTION_WORDS
                - _FAIL_WORDS - _ERROR_WORDS - _SKIP_WORDS - {""}):
            self.run.problems["odd_status"] += 1
            return "unknown"
        return next(iter(evidence), "passed")


def _example(message: str, body: str) -> str:
    """The start of the longest text given for a failure, for people to read."""
    source = body if body.strip() else message
    lines = [_INVISIBLE.sub("", _CONTROL.sub(" ", _COLOUR.sub("", line))).rstrip(" ")
             for line in re.split("\r\n|\r|\n", source)]
    while lines and not lines[0].strip(" "):
        lines.pop(0)
    return _clip("\n".join(lines[:30]).rstrip(" \n"), MAX_EXAMPLE)


def _read_file(run: Run, path: Path, file_root: Optional[str], digest: "hashlib._Hash", budget: int) -> int:
    before = len(run.cases)
    cut = False
    size = 0
    with path.open("rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ReportError("not a regular file")
        # "UTF8" is a common misspelling that expat does not know.
        misspelt = re.match(rb"""(?:\xef\xbb\xbf)?<\?xml[^>]{0,200}encoding\s*=\s*["']utf_?8["']""", stream.read(400), re.IGNORECASE)
        stream.seek(0)
        collector = _Collector(run, file_root, "utf-8" if misspelt else None)
        try:
            while True:
                chunk = stream.read(65536)
                size += len(chunk)
                if size > MAX_BYTES:
                    raise ReportError(f"the file is larger than {MAX_BYTES // 1024 // 1024} MiB")
                if size > budget:
                    raise ReportError(f"the files are larger than {MAX_TOTAL_BYTES // 1024 // 1024} MiB together")
                digest.update(chunk)
                collector.parser.Parse(chunk, not chunk)
                if not chunk:
                    break
        except ReportError:
            raise
        except (expat.ExpatError, LookupError, ValueError) as error:
            if size == 0:
                raise ReportError("the file is empty") from error
            # Python cannot give expat an encoding with more than one byte per character, such as Shift_JIS.
            if not isinstance(error, expat.ExpatError) or error.code == expat.errors.codes[expat.errors.XML_ERROR_UNKNOWN_ENCODING]:
                raise ReportError("the file uses a text encoding that cannot be read here; save it as UTF-8") from error
            if len(run.cases) == before:
                raise ReportError("the file is not readable XML; a JUnit XML report was expected") from error
            node = next((n for n in reversed(collector.stack) if n.kind == "case"), None)
            line = getattr(error, "lineno", 0) or 0
            ended = getattr(error, "code", 0) in _ENDED
            text = "ends early" if ended else f"stops being valid XML at line {line}"
            if node is not None and node.attrs.get("name"):
                text += f", inside the test {_clip(_line(node.attrs['name']), 160)}"
            cut = True
            run.cuts.append((text, len(run.cases) - before, _clip(_line(path.name), 160)))
    top = collector.top
    if top is not None and not cut:
        listed = {"declared_tests": len(run.cases) - before,
                  "declared_failing": sum(case.status in FAILING for case in run.cases[before:])}
        for attribute, own, below in (("declared_tests", top.tests, top.below_tests),
                                      ("declared_failing", top.failing, top.below_failing)):
            value = own if own is not None else below if top.below_known else None
            if value is not None:
                setattr(run, attribute, (getattr(run, attribute) or 0) + value)
                # Per file: extra tests in one file must not hide missing ones in another.
                short = max(0, value - listed[attribute])
                if attribute == "declared_tests":
                    run.short_tests += short
                else:
                    run.short_failing += short
            elif len(run.cases) > before:
                run.problems["no_totals"] += attribute == "declared_tests"
    return size


_ENDED = {expat.errors.codes[text] for text in (
    expat.errors.XML_ERROR_NO_ELEMENTS, expat.errors.XML_ERROR_UNCLOSED_TOKEN,
    expat.errors.XML_ERROR_PARTIAL_CHAR, expat.errors.XML_ERROR_UNCLOSED_CDATA_SECTION)}


def _looks_like_junit(path: Path) -> bool:
    try:
        with path.open("rb") as stream:
            head = stream.read(4096)
    except OSError:
        return True  # Let the real read report it.
    text = re.sub(rb"<!--.*?-->|<\?.*?\?>", b"", head.replace(b"\0", b""), flags=re.DOTALL).split(b"<!--")[0]
    root = re.search(rb"<([A-Za-z_][A-Za-z0-9_.:-]*)[\s/>]", text)
    # Without a complete first element it may be what is left of a crashed worker, so do not skip it.
    return root is None or root.group(1).split(b":")[-1] in (b"testsuite", b"testsuites")


def _expand(paths: Sequence[Union[str, Path]], run: Run) -> List[Tuple[Path, bool]]:
    """Files to read, and whether each was named by the caller. What is left out is noted on the run."""
    found: List[Tuple[Path, bool]] = []

    def closed(error: OSError) -> None:
        run.unread.append(f"{_clip(_line(Path(error.filename or '').name), 160)}: the folder cannot be opened")

    for item in map(Path, paths):
        if not item.is_dir():
            found.append((item, True))
            continue
        inside = 0
        for folder, folders, names in os.walk(item, onerror=closed):  # does not follow links to folders
            run.links += sum(Path(folder, name).is_symlink() for name in folders)
            folders.sort()
            for name in sorted(names):
                path = Path(folder, name)
                if not name.lower().endswith(".xml"):
                    continue
                if path.is_symlink():
                    run.links += 1
                    continue
                if not path.is_file():
                    continue
                if not _looks_like_junit(path):
                    run.ignored += 1
                    continue
                inside += 1
                found.append((path, False))
                if len(found) > MAX_FILES:
                    raise ReportError(f"more than {MAX_FILES} report files; choose a smaller folder")
        if not inside and not run.unread:
            raise ReportError(f"no JUnit XML reports in the folder {_line(str(item))}")
    return found


def read_run(paths: Union[str, Path, Sequence[Union[str, Path]]], *, file_root: Optional[str] = None) -> Run:
    """Read one run from a file, several files, or folders of JUnit XML files."""
    # Root policy is global to a run, including when reports are in folders.
    file_root = testhealth._root(file_root)
    if isinstance(paths, (str, Path)):
        paths = [paths]
    run = Run()
    files = _expand(paths, run)
    if not files:
        raise ReportError(f"nothing could be read: {run.unread[0]}" if run.unread else "no report given")
    # Paths and traversal order describe the artifact layout, not the execution.
    # Keep multiplicity (two copies of a shard are not one) and file boundaries.
    file_digests: List[bytes] = []
    total = 0
    seen = set()
    for path, named in files:
        shown = _clip(_line(str(path)), 300)
        real = os.path.realpath(path)
        if real in seen:
            raise ReportError(f"{shown}: this file is listed twice")
        seen.add(real)
        try:
            if not path.is_file():
                raise ReportError("the file does not exist" if not path.exists() else "not a regular file")
            file_digest = hashlib.sha256()
            total += _read_file(run, path, file_root, file_digest, MAX_TOTAL_BYTES - total)
            file_digests.append(file_digest.digest())
            run.files += 1
        except OSError as error:
            raise ReportError(f"{shown}: {error.strerror or 'cannot be read'}") from error
        except testhealth.RootMappingError as error:
            # Partial results cannot establish unambiguous identities after a
            # mapping collision, even if the corresponding file is in a folder.
            raise ReportError(f"{shown}: {error}") from error
        except ReportError as error:
            if named or len(files) == 1 or len(run.cases) >= MAX_CASES or total >= MAX_TOTAL_BYTES:
                raise ReportError(f"{shown}: {error}") from error
            run.unread.append(f"{_clip(_line(path.name), 160)}: {error}")
    if len(file_digests) == 1:
        run.digest = file_digests[0].hex()  # Preserve the single-report content identifier.
    elif file_digests:
        digest = hashlib.sha256(b"coverwhy:junit-shard-multiset:v1\0")
        for shard in sorted(file_digests):
            digest.update(shard)  # Fixed-width records; no file-boundary ambiguity.
        run.digest = digest.hexdigest()
    return run


# ---------------------------------------------------------------- shared result pieces

def _n(count: int, noun: str, plural: str = "") -> str:
    return f"1 {noun}" if count == 1 else f"{count} {plural or noun + 's'}"


def _is(count: int) -> str:
    return "is" if count == 1 else "are"


def group_of(key: Identity) -> str:
    """The class, file or suite that a person would look for."""
    suites, classname, file, name = key
    # Some JavaScript reporters repeat the test's name, or a part of it, as its class.
    inner = next((suite for _, suite, _ in reversed(suites) if suite.strip()), "")
    repeated = classname == name or classname.endswith(" " + name) or f" {name}".endswith(f" {inner} {classname}")
    if classname.strip() and classname != "test" and not repeated:
        return _line(classname)
    for _, suite, _ in reversed(suites):
        if suite.strip():
            return _line(suite)
    return _line(classname if classname.strip() and classname != "test" else file) or "(no suite name)"


def label_of(key: Identity) -> str:
    name = _clip(_line(key[3]), MAX_LINE)
    group = group_of(key)
    if group == "(no suite name)" or name.startswith(group):
        return name
    return _clip(f"{group}::{name}", 2 * MAX_LINE)


def _test(key: Identity, status: Optional[str] = None, duration: Optional[int] = None) -> dict:
    row = {"test": label_of(key), "name": _line(key[3]), "classname": _line(key[1]) or None,
           "file": _line(key[2]) or None, "suite": [_line(name) for _, name, _ in key[0] if name.strip()]}
    if status is not None:
        row["status"] = status
        row["seconds"] = None if duration is None else testhealth._decimal(duration)
    return row


def _counts(cases: Sequence[Case]) -> dict:
    counts = Counter(case.status for case in cases)
    return {"tests": len(cases), "passed": counts["passed"], "failed": counts["failure"], "errors": counts["error"],
            "skipped": counts["skipped"], "unknown": counts["unknown"]}


_PROBLEM_TEXT = {
    "suite_error": ("{n} reported for a whole suite, not for a test", "error is", "errors are"),
    "unnamed": ("{n} no name", "test has", "tests have"),
    "long_name": ("{n} a name or suite identity longer than the limit; shortened for display and not matched", "test has", "tests have"),
    "escaped_name": ("{n} control characters in an identity; escaped for display and not matched", "test has", "tests have"),
    "bad_time": ("{n} a time that is not a number; those times are left out", "test has", "tests have"),
    "odd_status": ("{n} a status this tool does not know; counted as unknown, not as passed", "test has", "tests have"),
    "mixed_outcome": ("{n} conflicting outcome evidence; counted as unknown", "test has", "tests have"),
    "outcome_totals": ("{n} declared failure, error or skipped counts that do not match the recorded outcomes; summary counts cannot identify which test outcomes are missing or incorrect", "suite or container has", "suites or containers have"),
    "nested_test": ("{n} written inside another test; each is counted on its own", "test is", "tests are"),
    "unknown_child": ("{n} an element inside that this tool does not know; counted as unknown, not as passed", "test has", "tests have"),
    "bad_total": ("{n} not a number and ignored", "declared total is", "declared totals are"),
    "unknown_element": ("{n} not part of JUnit XML and skipped over", "element is", "elements are"),
}

# These problems prevent a reliable conclusion about the outcome changes,
# even if every listed test identity matches. Keep the observed rows intact.
_OUTCOME_CONCERNS = ("outcome_totals", "mixed_outcome", "bad_total", "odd_status",
                     "missing_tests", "missing_failures", "extra_tests", "extra_failures", "suite_totals")
_OUTCOME_WARNING = "Conflicting or missing outcome evidence prevents a complete assessment."
_OUTCOME_CHECK = "Check the declared counts and conflicting or unknown testcase outcomes against the original test log; regenerate inconsistent reports."


def _completeness(run: Run) -> dict:
    """What the report says about itself. Matching totals never prove that every test ran."""
    notes: List[dict] = []

    def note(code: str, text: str) -> None:
        notes.append({"code": code, "text": text})

    recorded = len(run.cases)
    failing = sum(case.status in FAILING for case in run.cases)
    incomplete = suspect = False
    several = run.files + len(run.unread) > 1
    for text, count, name in run.cuts[:20]:
        incomplete = True
        note("cut_off", f"The file {name + ' ' if several else ''}{text}. Only the {_n(count, 'test')} before that point could be read. "
                        "The test run may have crashed or been stopped while writing the report.")
    for text in run.unread[:20]:
        incomplete = True
        note("unread_file", f"One report file could not be read and is left out: {text}.")
    more = max(0, len(run.cuts) - 20) + max(0, len(run.unread) - 20)
    if more:
        note("unread_file", f"{_n(more, 'more file')} could not be read completely.")
    if run.links:
        suspect = True
        note("skipped_link", f"{_n(run.links, 'link')} in the folder {'was' if run.links == 1 else 'were'} not followed. "
                             "To include a linked report, give its file by name.")
    declared, declared_failing = run.declared_tests, run.declared_failing
    if not run.cuts:
        if declared is not None and run.short_tests and declared - recorded != run.short_tests:
            suspect = True
            note("missing_tests", f"Some of the files say more tests than they list: {run.short_tests} {'has' if run.short_tests == 1 else 'have'} "
                                  "no record. The run may have stopped early, or the tool may count retries or subtests differently.")
        elif declared is not None and declared > recorded:
            suspect = True
            note("missing_tests", f"The report says {_n(declared, 'test')} but lists {recorded}; {declared - recorded} "
                                  f"{'has' if declared - recorded == 1 else 'have'} no record. The run may have stopped early, "
                                  "or the tool may count retries or subtests differently.")
        elif declared is not None and declared < recorded:
            note("extra_tests", f"The report says {_n(declared, 'test')} but lists {recorded}. "
                                "Some tools count retries, subtests or skipped tests differently. The listed tests are used here.")
        if declared_failing is not None and run.short_failing and declared_failing - failing != run.short_failing:
            suspect = True
            note("missing_failures", f"Some of the files say more failures than they list: {run.short_failing} {'has' if run.short_failing == 1 else 'have'} "
                                     "no record. Check the test log.")
        elif declared_failing is not None and declared_failing > failing:
            suspect = True
            note("missing_failures", f"The report says {_n(declared_failing, 'failure')} but lists {failing}. "
                                     "Check the test log for failures that have no record here.")
        elif declared_failing is not None and declared_failing < failing:
            note("extra_failures", f"The report says {_n(declared_failing, 'failure')} but lists {failing}. The listed tests are used here.")
        if run.problems["suite_total"] and not notes:
            note("suite_totals", f"The totals of {_n(run.problems['suite_total'], 'suite')} do not match the tests listed in "
                                 f"{'it' if run.problems['suite_total'] == 1 else 'them'}, although the overall totals agree.")
    if run.crash_lines or run.problems["suite_error"] or any(run.problems[code] for code in _OUTCOME_CONCERNS):
        suspect = True
    for text in run.crash_lines:
        note("crash_output", f"A suite's output contains \u201c{text}\u201d. Tests after a crash may not have run, and may not be listed.")
    for code, (text, one, many) in _PROBLEM_TEXT.items():
        count = run.problems[code]
        if count:
            extra = ": " + "; ".join(run.suite_errors[:3]) if code == "suite_error" else ""
            if code == "outcome_totals":
                extra = ". Examples of declarations (not additive across nested containers): " + "; ".join(
                    f"{status}: {value} declared, {actual} recorded" for status, value, actual in run.outcome_mismatches)
            note(code, text.format(n=f"{count} {one if count == 1 else many}") + extra + ".")
    if incomplete:
        status = "incomplete"
    elif suspect:
        status = "possibly_incomplete"
    elif any(n["code"] in ("extra_tests", "extra_failures", "suite_totals") for n in notes):
        status = "inconsistent"
    elif declared is None or run.problems["no_totals"]:
        status = "not_declared"
    else:
        status = "consistent"
    return {"status": status, "declared_tests": declared, "recorded_tests": recorded,
            "declared_failing": declared_failing, "recorded_failing": failing, "notes": notes}


def _clusters(rows: Sequence[Tuple[Case, Detail]], examples: Dict[Tuple[str, str, str], str]) -> List[dict]:
    """Failing tests grouped by signature, largest first, then in report order."""
    groups: Dict[Tuple[str, str, str], List[Tuple[Case, Detail]]] = {}
    for case, detail in rows:
        assert detail.signature is not None
        groups.setdefault(detail.signature.key, []).append((case, detail))
    result = []
    for key, members in sorted(groups.items(), key=lambda item: (-len(item[1]), not any(item[0]))):
        signature = members[0][1].signature
        assert signature is not None
        masked = sorted({label for _, d in members if d.signature for label in d.signature.masked})
        tests = []
        for case, detail in members:
            row = _test(case.identity, case.status, case.duration)
            if masked:
                row["message"] = detail.message
            tests.append(row)
        places = Counter(group_of(case.identity) for case, _ in members)
        result.append({
            "signature": signature.title, "type": signature.type, "kind": signature.kind,
            "count": len(members), "failures": sum(c.status == "failure" for c, _ in members),
            "errors": sum(c.status == "error" for c, _ in members),
            # Without any text there is nothing to say that these failures share an error.
            "has_message": bool(signature.type or signature.text), "masked": masked,
            "groups": [{"name": name, "count": count} for name, count in sorted(places.items(), key=lambda i: -i[1])],
            "example": examples.get(key, ""), "tests": tests})
    return result


_BLOCKING = ("collection", "build", "setup", "crash")
_LIMIT_ONE = ("Based only on this report. Tests with the same error text may still have different causes, and the "
              "report cannot show tests that never started.")


def _same_error(count: int, total: int, cluster: dict) -> str:
    """'12 of them report the same error', in words that stay true for small groups."""
    if not cluster["has_message"]:
        who = "It has" if total == 1 else "They all have" if count == total else f"{count} of them have"
        return f"{who} no error message in the report."
    if total == 1:
        return f"It reports: {cluster['signature']}"
    if count == total:
        return f"{'Both' if total == 2 else 'All of them'} report the same error: {cluster['signature']}"
    if count > 1:
        return f"{count} of them report the same error: {cluster['signature']}"
    return "No two of them report the same error."


def _end(text: str) -> str:
    return text if text.endswith((".", "!", "?", "...")) else text + "."


def diagnose_run(run: Run) -> dict:
    """Explain one test run: failure groups, hot spots, skips and whether the report looks complete."""
    counts = _counts(run.cases)
    pairs = list(zip(run.cases, run.details))
    clusters = _clusters([(c, d) for c, d in pairs if c.status in FAILING], run.examples)
    completeness = _completeness(run)
    failing, total = counts["failed"] + counts["errors"], counts["tests"]
    ran = counts["passed"] + failing

    if not total:
        headline = "This report contains no tests."
    elif failing:
        headline = (f"All {total} tests failed. " if failing == total and total > 1 else
                    f"{failing} of {_n(total, 'test')} failed. ") + _end(_same_error(clusters[0]["count"], failing, clusters[0]))
    elif not ran and not counts["unknown"]:
        headline = f"No test ran: {'the only recorded test was' if total == 1 else f'all {total} recorded tests were'} skipped."
    else:
        extra = [f"{counts[key]} {text}" for key, text in (("skipped", "skipped"), ("unknown", "with an unknown outcome")) if counts[key]]
        described = "No unambiguous failures" if run.problems["mixed_outcome"] else "No failures"
        headline = f"{described} recorded in {_n(total, 'test')}" + (f" ({', '.join(extra)})" if extra else "") + "."
    if completeness["status"] == "incomplete":
        headline += " The report is incomplete."
    codes = {note["code"] for note in completeness["notes"]}
    if completeness["status"] == "possibly_incomplete" and codes & {"missing_tests", "missing_failures"}:
        headline += " The report's own totals are higher than its list of tests."
    if codes.intersection(_OUTCOME_CONCERNS):
        headline += " " + _OUTCOME_WARNING
    if run.problems["suite_error"]:
        headline += f" {_n(run.problems['suite_error'], 'error')} {_is(run.problems['suite_error'])} reported outside the tests."
    if run.crash_lines:
        headline += " The output contains a crash."
    if run.links:
        headline += f" {_n(run.links, 'linked file or folder', 'linked files or folders')} {'was' if run.links == 1 else 'were'} not read."

    places: Dict[str, Counter] = {}
    for case in run.cases:
        places.setdefault(group_of(case.identity), Counter())[case.status] += 1
    hot: List[dict] = [{"name": name, "failing": c["failure"] + c["error"], "tests": sum(c.values()), "skipped": c["skipped"]}
           for name, c in places.items() if c["failure"] + c["error"]]
    hot.sort(key=lambda row: -row["failing"])

    types: Counter = Counter()
    for cluster in clusters:
        if cluster["type"]:
            types[cluster["type"]] += cluster["count"]
    skips: Dict[str, List[dict]] = {}
    for case, detail in pairs:
        if case.status == "skipped":
            skips.setdefault(detail.reason, []).append(_test(case.identity))
    timed = [(case.duration, index) for index, case in enumerate(run.cases) if case.duration]
    timed.sort(key=lambda item: (-item[0], item[1]))

    steps: List[str] = []
    blocked = [c for c in clusters if c["kind"] in _BLOCKING]
    if blocked:
        what = {"collection": "test files that could not be loaded", "build": "code that did not build",
                "setup": "test setup that failed", "crash": "a crash"}
        kinds = [what[k] for k in _BLOCKING if any(c["kind"] == k for c in blocked)]
        steps.append(f"First look at {' and '.join(kinds)} ({_n(sum(c['count'] for c in blocked), 'test')}): "
                     "other tests may not have run because of it.")
    if clusters:
        top = clusters[0]
        if not top["has_message"]:
            steps.append("Open the test log: the report does not say why these tests failed.")
        elif top["count"] > 1:
            steps.append(f"Start with one test from the largest group, for example {top['tests'][0]['test']}. "
                         f"After a fix, run the group of {top['count']} again.")
        elif top not in blocked:
            steps.append(f"Start with {top['tests'][0]['test']}.")
    if completeness["status"] == "incomplete" or codes & {"missing_tests", "missing_failures", "crash_output", "suite_error"}:
        steps.append("Check the end of the test log for a crash, a timeout or a stopped job.")
    if codes.intersection(_OUTCOME_CONCERNS):
        steps.append(_OUTCOME_CHECK)
    if counts["unknown"]:
        steps.append(f"Check {_n(counts['unknown'], 'test')} with an unknown outcome in the log; retried tests are listed this way.")
    if not total:
        steps.append("Check that the test command selected some tests and that this is the file it wrote.")
    elif not ran and not counts["unknown"]:
        steps.append("Check why every test was skipped before you treat this run as a pass.")

    return {
        "schema": "coverwhy.tests.diagnose", "schema_version": 1, "files": run.files,
        "headline": headline, "counts": counts, "clusters": clusters,
        "error_types": [{"type": name, "count": count} for name, count in sorted(types.items(), key=lambda i: -i[1])],
        "hot_spots": hot, "completeness": completeness,
        "skips": [{"reason": reason or None, "count": len(tests), "tests": tests}
                  for reason, tests in sorted(skips.items(), key=lambda i: -len(i[1]))],
        "unknown": [_test(c.identity) for c in run.cases if c.status == "unknown"],
        "slowest": [_test(run.cases[i].identity, run.cases[i].status, run.cases[i].duration) for _, i in timed[:5]],
        "ignored_files": run.ignored, "next_steps": steps, "limits": _LIMIT_ONE,
    }


# ---------------------------------------------------------------- two runs

def _require_whole(run: Run, which: str) -> None:
    if run.cuts:
        raise ReportError(f"the {which} report is incomplete, so its missing tests would look like removed tests. "
                          f"The file {run.cuts[0][0]}. Look at it alone with: coverwhy-tests diagnose FILE")
    if run.unread:
        raise ReportError(f"a file of the {which} run could not be read: {run.unread[0]}")


def _grouped(run: Run) -> Dict[Identity, List[int]]:
    groups: Dict[Identity, List[int]] = {}
    for index, case in enumerate(run.cases):
        groups.setdefault(case.identity, []).append(index)
    return groups


def compare_runs(old: Run, new: Run, *, timing: bool = False) -> dict:
    """Explain what changed between two runs of the same tests. Never pairs tests by guesswork."""
    _require_whole(old, "older")
    _require_whole(new, "newer")
    left, right = _grouped(old), _grouped(new)
    lists: Dict[str, List[dict]] = {name: [] for name in (
        "newly_failing", "fixed", "still_failing", "message_changed", "newly_skipped", "no_longer_skipped",
        "missing", "added", "ambiguous", "unknown")}
    regressed: List[Tuple[Case, Detail]] = []
    new_errors: Counter = Counter()  # signatures of the newly failing tests alone
    absent: List[Identity] = []
    fresh: List[Identity] = []
    matched = added_failing = ambiguous_worse = ambiguous_changed = ambiguous_missing = missing_ran = unknown_failing = 0
    slower: List[dict] = []
    faster: List[dict] = []
    timed = eligible = kind_changes = 0
    policy = testhealth.TimingPolicy()
    # In report order, the newer report first, so that both programs list tests alike.
    for key in list(right) + [key for key in left if key not in right]:
        a, b = left.get(key, []), right.get(key, [])
        before, after = [old.cases[i] for i in a], [new.cases[i] for i in b]
        if len(a) > 1 or len(b) > 1 or not all(case.identifiable for case in before + after):
            worse = sum(c.status in FAILING for c in after) > sum(c.status in FAILING for c in before)
            ambiguous_worse += worse
            ambiguous_changed += not worse and sorted(c.status for c in before) != sorted(c.status for c in after)
            ambiguous_missing += not after
            lists["ambiguous"].append({**_test(key), "before": [c.status for c in before], "after": [c.status for c in after],
                                       "more_failing": worse})
            if worse:
                regressed += [(new.cases[i], new.details[i]) for i in b if new.cases[i].status in FAILING]
            continue
        if not a:
            fresh.append(key)
            added_failing += after[0].status in FAILING
            lists["added"].append(_test(key, after[0].status, after[0].duration))
            if after[0].status in FAILING:
                regressed.append((after[0], new.details[b[0]]))
            continue
        if not b:
            absent.append(key)
            missing_ran += before[0].status != "skipped"
            lists["missing"].append(_test(key, before[0].status, before[0].duration))
            continue
        matched += 1
        x, y = before[0], after[0]
        row = {**_test(key, y.status, y.duration), "before": x.status}
        old_sign, new_sign = old.details[a[0]].signature, new.details[b[0]].signature
        if new_sign:
            row["error"] = new_sign.title
        if x.status == "unknown" or y.status == "unknown":
            lists["unknown"].append(row)
            unknown_failing += y.status in FAILING
        elif y.status in FAILING and x.status not in FAILING:
            lists["newly_failing"].append(row)
            if new_sign:
                new_errors[new_sign.key] += 1 if new_sign.type or new_sign.text else 0
        elif x.status in FAILING and y.status in FAILING:
            lists["still_failing"].append(row)
            kind_changes += x.status != y.status
            if old_sign and new_sign and old_sign.key != new_sign.key:
                unseen = " (the difference is in a part that is not shown)" if old_sign.title == new_sign.title else ""
                lists["message_changed"].append({**row, "error_before": old_sign.title + unseen})
        elif x.status in FAILING and y.status == "passed":
            lists["fixed"].append(row)
        elif y.status == "skipped" and x.status != "skipped":
            lists["newly_skipped"].append(row)
        elif x.status == "skipped" and y.status != "skipped":
            lists["no_longer_skipped"].append(row)
        if y.status in FAILING and x.status not in FAILING:
            regressed.append((y, new.details[b[0]]))
        if x.status == y.status == "passed" and x.duration is not None and y.duration is not None:
            timed += 1
            if not timing or not policy.eligible_pair(x.duration, y.duration):
                continue
            eligible += 1
            change = y.duration - x.duration
            if (abs(change) >= policy.min_change
                    and abs(change) * 100 * testhealth.SCALE >= x.duration * policy.change_pct):
                (slower if change > 0 else faster).append({
                    **_test(key), "before_seconds": testhealth._decimal(x.duration), "after_seconds": testhealth._decimal(y.duration)})

    def singles(keys: List[Identity]) -> List[Identity]:
        return sorted(keys)

    shifts, _ = testhealth._identity_shifts(singles(absent), singles(fresh))
    renames = [{"before": _scope(row["baseline_scope"]), "after": _scope(row["candidate_scope"]),
                "tests": row["matching_names"], "differs": row["differs"]} for row in shifts]

    before_counts, after_counts = _counts(old.cases), _counts(new.cases)
    places_before = Counter(group_of(c.identity) for c in old.cases)
    places_after = Counter(group_of(c.identity) for c in new.cases)
    vanished: List[dict] = [{"name": name, "tests": count} for name, count in places_before.items() if name not in places_after]
    vanished.sort(key=lambda row: -row["tests"])
    n = {name: len(rows) for name, rows in lists.items()}
    added_unknown = sum(row["status"] == "unknown" for row in lists["added"])
    smaller = min(len(left), len(right))
    unreliable = not matched or 2 * matched < smaller
    failing_before = before_counts["failed"] + before_counts["errors"]
    failing_after = after_counts["failed"] + after_counts["errors"]
    ran_before = before_counts["passed"] + failing_before
    ran_after = after_counts["passed"] + failing_after
    integrity = [{"run": which, **note} for which, run in (("older", old), ("newer", new)) for note in _completeness(run)["notes"]]
    for which, run in (("older", old), ("newer", new)):
        if run.ignored:
            integrity.append({"run": which, "code": "ignored_files",
                              "text": f"{_n(run.ignored, 'other file')} in the folder {_is(run.ignored)} not a test report and left out."})
    same_file = bool(old.digest) and old.digest == new.digest
    if same_file:
        integrity.insert(0, {"run": "both", "code": "same_file", "text": "Both runs are the same report, so no change can be seen."})
    clusters = _clusters(regressed, new.examples)
    outcome_uncertain = any(note["code"] in _OUTCOME_CONCERNS for note in integrity)

    sentences: List[str] = []
    if same_file:
        sentences.append("Both runs are the same report, so there is nothing to compare.")
    elif not after_counts["tests"] or not before_counts["tests"]:
        sentences.append(f"The {'newer' if not after_counts['tests'] else 'older'} report contains no tests.")
    else:
        if unreliable and not (smaller == 1 and n["ambiguous"]):
            sentences.append(f"Only {matched} of {smaller} tests could be matched between the two reports, so the test changes are not reliable."
                             if matched else "No test could be matched between the two reports, so test changes cannot be judged.")
        if n["newly_failing"]:
            count = n["newly_failing"]
            text = f"{_n(count, 'test')} {'fails' if count == 1 else 'fail'} that did not fail before"
            top = max(new_errors.values(), default=0)
            if count > 1 and top > 1:
                text += f"; {top} of them report the same error" if top < count else ", all with the same error"
            sentences.append(text + ".")
            if n["fixed"] and failing_before == failing_after:
                sentences.append(f"The number of failing tests did not change ({failing_after}), but they are not the same tests.")
        if added_failing:
            sentences.append(f"{_n(added_failing, 'failing test')} {_is(added_failing)} only in the newer report.")
        if ambiguous_worse:
            sentences.append(f"{_n(ambiguous_worse, 'test name')} used more than once, or incomplete, {'has' if ambiguous_worse == 1 else 'have'} more failures than before.")
        if unknown_failing:
            sentences.append(f"{_n(unknown_failing, 'test')} {'fails' if unknown_failing == 1 else 'fail'} now, after an unknown outcome before.")
        if vanished:
            names = ", ".join(row["name"] for row in vanished[:2]) + (f" and {len(vanished) - 2} more" if len(vanished) > 2 else "")
            lost = sum(row["tests"] for row in vanished)
            sentences.append(f"{'The only test' if lost == 1 else f'All {lost} tests'} from {names} {_is(lost)} missing from the newer report.")
            others = n["missing"] - sum(1 for key in absent if group_of(key) not in places_after)
            if others > 0:
                sentences.append(f"{others} more {'test is' if others == 1 else 'tests are'} missing.")
        elif n["missing"]:
            sentences.append(f"{_n(n['missing'], 'test')} from the older report {_is(n['missing'])} missing.")
        if n["newly_skipped"]:
            sentences.append(f"{_n(n['newly_skipped'], 'test')} {_is(n['newly_skipped'])} newly skipped.")
        if ambiguous_changed:
            sentences.append(f"{_n(ambiguous_changed, 'test name')} used more than once, or incomplete, {'has' if ambiguous_changed == 1 else 'have'} other results than before.")
        if n["unknown"] > unknown_failing:
            count = n["unknown"] - unknown_failing
            sentences.append(f"{_n(count, 'test')} {'has' if count == 1 else 'have'} an unknown outcome in at least one of the runs.")
        if added_unknown:
            sentences.append(f"{_n(added_unknown, 'newly listed test')} {'has' if added_unknown == 1 else 'have'} an unknown outcome.")
        if n["no_longer_skipped"]:
            sentences.append(f"{_n(n['no_longer_skipped'], 'test')} {_is(n['no_longer_skipped'])} no longer skipped.")
        if n["fixed"] and not n["newly_failing"]:
            sentences.append(f"{_n(n['fixed'], 'test')} {'was' if n['fixed'] == 1 else 'were'} fixed.")
        if n["message_changed"]:
            count = n["message_changed"]
            sentences.append(f"{_n(count, 'test')} still {'fails' if count == 1 else 'fail'}, but with different error text.")
        if kind_changes:
            sentences.append(f"{_n(kind_changes, 'test')} switched between failure and error.")
        if not sentences:
            if n["added"]:
                sentences.append(f"{_n(n['added'], 'test')} {_is(n['added'])} listed only in the newer report.")
            same = n["still_failing"]
            if n["ambiguous"]:
                sentences.append((f"{_n(matched, 'test')} compared, with no change. " if matched and not outcome_uncertain else "")
                                 + f"{_n(n['ambiguous'], 'test name')} used more than once, or incomplete, cannot be compared one to one.")
            elif not outcome_uncertain:
                sentences.append(f"No test changed its outcome ({_n(matched, 'test')} compared)."
                                 if not failing_after else
                                 f"No test changed its outcome. {_n(same, 'test')} {'fails' if same == 1 else 'fail'} in both reports."
                                 if same == failing_after else
                                 f"No test changed its outcome. The newer report still has {_n(failing_after, 'failure')}.")
    if slower:
        sentences.append(f"{_n(len(slower), 'passing test')} took longer in the newer report.")
    if timing and not eligible:
        sentences.append("No matched passing tests had eligible times for a slowdown comparison.")
    if outcome_uncertain:
        sentences.append(_OUTCOME_WARNING)
    if any(note["code"] in ("missing_tests", "missing_failures") for note in integrity):
        sentences.append("A report's own totals are higher than its list of tests.")
    if any(note["code"] in ("suite_error", "crash_output") for note in integrity):
        sentences.append("A report contains an error or a crash outside its tests.")

    if n["newly_failing"] or added_failing or ambiguous_worse or unknown_failing:
        status = "worse"
    elif (outcome_uncertain or unreliable or n["missing"] or n["newly_skipped"] or n["ambiguous"] or n["unknown"] or same_file or ran_after < ran_before
          or n["message_changed"] or kind_changes or slower or added_unknown or (timing and not eligible)
          or not after_counts["tests"] or not before_counts["tests"]
          or any(note["code"] in ("missing_tests", "missing_failures", "crash_output", "suite_error", "odd_status", "unknown_child", "skipped_link") for note in integrity)):
        status = "caution"
    elif n["fixed"]:
        status = "better"
    else:
        status = "same"

    steps: List[str] = []
    if unreliable:
        steps.append("Make both runs with the same test tool, settings and folder names, so that tests keep their names.")
    if any("file" in row["differs"] for row in renames):
        steps.append("The test file paths differ between the runs. If only the project folder differs, give both folders on the command line "
                     "with --base-file-root and --head-file-root.")
    if clusters:
        steps.append(f"Look at {clusters[0]['tests'][0]['test']} first" + (f"; {clusters[0]['count'] - 1} more "
                     f"{'reports' if clusters[0]['count'] == 2 else 'report'} the same error." if clusters[0]["count"] > 1 and clusters[0]["has_message"] else "."))
    if n["missing"]:
        steps.append("Find out whether the missing tests were removed, renamed or not run. Compare the test commands and CI jobs of both runs.")
    if n["newly_skipped"]:
        steps.append("Check that the newly skipped tests are skipped on purpose.")
    if n["ambiguous"]:
        steps.append("Compare tests that share a name by hand; they cannot be matched one to one.")
    if outcome_uncertain:
        steps.append(_OUTCOME_CHECK)
    if n["unknown"] or added_unknown:
        steps.append("Check tests with an unknown outcome in the log; retried tests are listed this way.")

    return {
        "schema": "coverwhy.tests.compare", "schema_version": 1, "status": status, "headline": " ".join(sentences),
        "before": before_counts, "after": after_counts, "ran_before": ran_before, "ran_after": ran_after,
        "matched": matched, "matching_reliable": not unreliable, "counts": n,
        "added_failing": added_failing, "failing_after_unknown": unknown_failing, "ambiguous_more_failing": ambiguous_worse,
        "ambiguous_missing": ambiguous_missing, "missing_that_ran": missing_ran,
        "failure_swap": bool(n["newly_failing"] and n["fixed"] and failing_before == failing_after),
        "new_failure_groups": clusters, "outcomes": {k: lists[k] for k in (
            "newly_failing", "fixed", "still_failing", "message_changed", "newly_skipped", "no_longer_skipped", "unknown")},
        "scope": {"missing": lists["missing"], "added": lists["added"], "ambiguous": lists["ambiguous"],
                  "vanished_groups": vanished, "possible_renames": renames},
        "integrity": integrity,
        "timing": {"requested": timing, "tests_with_times_in_both": timed,
                   **({"eligible_tests": eligible} if timing else {}),
                   "slower": slower, "faster": faster},
        "next_steps": steps,
        "limits": ("Based only on the two reports. Tests are matched by exact name; a missing test may have been removed, "
                   "renamed or not run. The reports do not show why a result changed."),
    }


def _scope(scope: dict) -> str:
    key: Identity = (tuple((s["kind"], s["name"], s["package"]) for s in scope["suite"]),
                     scope["classname"] or "", scope["file"] or "", "\0")
    return group_of(key)


# ---------------------------------------------------------------- tests and coverage together

def combine(coverage: Optional[dict], tests: Optional[dict]) -> dict:
    """One verdict from a coverage comparison and a test comparison. States facts side by side, never causes.

    coverage is coverwhy.compare() output for one pair; tests is compare_runs() output. Either may be None.
    """
    import diagnose

    if coverage is None and tests is None:
        raise ValueError("nothing to explain: give coverage reports, test reports or both")
    sentences: List[str] = []
    ranked: List[Tuple[int, dict]] = []
    related: List[str] = []
    checks: List[str] = []
    cover = None
    warn = False
    cross = 0
    if coverage is not None:
        cover = diagnose.diagnose(coverage)
        uncertain = diagnose.coverage_evidence_uncertain(coverage)
        if uncertain:
            sentences.append(diagnose.COVERAGE_EVIDENCE_WARNING)
        (x, n), (y, m) = coverage["before"], coverage["after"]
        unit = coverage.get("unit", "statements")
        rows = coverage.get("files", [])
        gone = [r["file"] for r in rows if r["scope"] == "base-only"]
        came = [r["file"] for r in rows if r["scope"] == "head-only"]
        before, after = _shares(x, n, y, m)
        cross = y * n - x * m
        text = (f"Coverage {'rose' if cross > 0 else 'fell'} from {before} to {after}" if cross else f"Coverage stayed at {after}")
        if cross > 0 and y < x:
            text += f", but fewer {unit} are covered ({x} -> {y})"
        elif cross > 0 and y == x:
            text += f", but no more {unit} are covered ({y})"
        elif cross < 0 and y > x:
            text += f", although more {unit} are covered ({x} -> {y})"
        elif cross < 0 and y == x:
            text += f", although the same number of {unit} is covered ({y})"
        elif y != x:
            text += f" ({x} -> {y} covered {unit})"
        if uncertain:
            text = "Observed " + text[0].lower() + text[1:]
        sentences.append(text + ".")
        if gone or came:
            parts = ([f"{_n(len(gone), 'file')} left out"] if gone else []) + ([f"{_n(len(came), 'file')} added"] if came else [])
            sentences.append(f"The set of measured files changed ({', '.join(parts)}).")
        elif m != n:
            sentences.append(f"{'Less' if m < n else 'More'} code was measured ({n} -> {m} {unit}).")
        warn = bool(uncertain or gone or came or n != m or coverage.get("scope_changed"))
        if gone:
            ranked.append((4, {"about": "coverage", "text": "Files measured before and not now", "items": [_line(f) for f in gone]}))
        lower = [r["file"] for r in rows if r["scope"] == "both" and r["after"][0] < r["before"][0]]
        if lower and y >= x:
            sentences.append(f"{_n(len(lower), 'file')} {'has' if len(lower) == 1 else 'have'} fewer covered {unit} than before.")
            warn = warn or not cross
        if lower:
            ranked.append((5, {"about": "coverage", "text": f"Files with fewer covered {unit}", "items": [_line(f) for f in lower]}))
        checks += cover["checks"]
    if tests is not None:
        counts = tests["counts"]
        sentences.append(tests["headline"])
        for rank, text, rows in (
                (0, "Tests that fail and did not fail before", tests["outcomes"]["newly_failing"]),
                (1, "Failing tests that are only in the newer report", [r for r in tests["scope"]["added"] if r["status"] in FAILING]),
                (1, "Tests that fail now, after an unknown outcome before", [r for r in tests["outcomes"]["unknown"] if r["status"] in FAILING]),
                (1, "Test names used more than once, with more failures", [r for r in tests["scope"]["ambiguous"] if r["more_failing"]]),
                (2, "Tests in the older report only", tests["scope"]["missing"]),
                (3, "Tests newly skipped", tests["outcomes"]["newly_skipped"])):
            if rows:
                ranked.append((rank, {"about": "tests", "text": text, "items": [r["test"] for r in rows]}))
        checks = tests["next_steps"] + checks
    if coverage is not None and tests is not None and not diagnose.coverage_evidence_uncertain(coverage):
        (x, n), (y, m) = coverage["before"], coverage["after"]
        unit = coverage.get("unit", "statements")
        counts = tests["counts"]
        fewer = tests["ran_after"] + tests["after"]["unknown"] < tests["ran_before"] + tests["before"]["unknown"]
        if fewer and (y < x or m < n):
            related.append(f"The newer report lists fewer non-skipped test records and {'fewer ' + unit + ' are covered' if y < x else 'less code was measured'}.")
        if (counts["newly_failing"] or tests["added_failing"]) and y < x:
            related.append(f"The newer report lists failures not observed in the older report, and fewer {unit} are covered. A failing test can stop before it reaches all of its code.")
        if counts["added"] and y > x:
            related.append(f"Tests are listed only in the newer report and more {unit} are covered.")
        if related:
            related.append("These are differences between the supplied reports. The reports do not show that one caused the other, or that the same test selection and all shards were present.")
    lost_tests = tests is not None and bool(tests["counts"]["missing"] or tests["counts"]["newly_skipped"])
    if coverage is not None and cross > 0 and (warn or lost_tests):
        sentences.append("Find out what changed in the test setup or test selection before you treat this as a testing improvement.")
    status = "neutral"
    bad_tests = tests is not None and tests["status"] == "worse"
    if bad_tests or (cover is not None and cover["severity"] == "worse"):
        status = "worse"
    elif warn or (cover is not None and cover["severity"] == "caution") or (tests is not None and tests["status"] == "caution"):
        status = "caution"
    elif (cover is not None and cover["severity"] == "better") or (tests is not None and tests["status"] == "better"):
        status = "better"
    limits = ["Based only on the given reports."]
    if coverage is None:
        limits.append("Coverage was not compared.")
    if tests is None:
        limits.append("Test results were not compared.")
    limits.append("They do not show why something changed or whether the change is safe to merge.")
    unique: List[str] = []
    for check in checks:
        # These two point at places in the coverage output; here the files and notes are listed above.
        if check.startswith(("Review the files with fewer covered ", "Read the Note lines ")):
            continue
        if check not in unique:
            unique.append(check)
    return {"schema": "coverwhy.tests.changes", "schema_version": 1, "status": status, "headline": " ".join(sentences),
            "priority": [row for _, row in sorted(ranked, key=lambda item: item[0])], "related_observations": related, "next_steps": unique,
            "coverage": cover, "coverage_notes": [_line(note) for note in coverage.get("notes", [])] if coverage else [], "tests": tests, "limits": " ".join(limits)}


def _shares(x: int, n: int, y: int, m: int) -> Tuple[str, str]:
    from fractions import Fraction
    import diagnose

    return diagnose._percentages(Fraction(100 * x, n), Fraction(100 * y, m))


# ---------------------------------------------------------------- several runs

MIN_TREND = 3  # passing times needed in each half of the runs before two medians are compared
_CODES = {"passed": "P", "failure": "F", "error": "E", "skipped": "S", "unknown": "U"}


def _median(values: List[int]) -> int:
    ordered = sorted(values)
    middle = len(ordered) // 2
    return ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) // 2


# Keep fractional precision as text, not a rounded float/microsecond value.
_START_STAMP = re.compile(r"([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})"
                          r"(?:[.,]([0-9]{1,20}))?([Zz]|[+-][0-9]{2}:?[0-9]{2})?\Z")


def _start_stamp(value: str) -> Optional[Tuple[bool, datetime, str]]:
    match = _START_STAMP.fullmatch(value)
    if not match:
        return None
    seconds, fraction, offset = match.groups()
    zone = offset or ""
    if zone in ("Z", "z"):
        zone = "+00:00"
    elif zone:
        digits = zone[1:].replace(":", "")
        if int(digits[:2]) >= 24 or int(digits[2:]) >= 60 or zone[0] == "-" and digits == "0000":
            return None  # malformed or explicitly unknown local offset
        zone = zone[0] + digits[:2] + ":" + digits[2:]
    try:
        instant = datetime.fromisoformat(seconds + zone)
        if zone:
            instant = instant.astimezone(timezone.utc).replace(tzinfo=None)
    except (ValueError, OverflowError):
        return None
    return bool(zone), instant, (fraction or "").ljust(20, "0")


def _start_times_out_of_order(runs: Sequence[Run]) -> bool:
    # Compare the earliest recorded start of each run, only when all
    # available stamps parse and are either all naive or all timezone-aware.
    awareness = None
    starts = []
    for run in runs:
        keys = []
        for stamp in run.timestamps:
            parsed = _start_stamp(stamp)
            if parsed is None:
                return False
            aware, instant, fraction = parsed
            if awareness is None:
                awareness = aware
            elif aware != awareness:
                return False
            keys.append((instant, fraction))
        if not keys:
            return False
        starts.append(min(keys))
    return starts != sorted(starts)


def history(runs: Sequence[Run], labels: Optional[Sequence[str]] = None) -> dict:
    """Per-test outcomes over several runs, oldest first. States observations, never calls a test flaky."""
    if len(runs) < 2:
        raise ReportError("history needs at least two runs, oldest first")
    for number, run in enumerate(runs, 1):
        _require_whole(run, f"number {number}")
    names = [_clip(_line(str(label)), 160) for label in (labels or [f"run {i}" for i in range(1, len(runs) + 1)])]
    total = len(runs)
    if len(names) != total:
        raise ReportError("history requires one label per supplied run")
    # A byte-identical report can be an accidental duplicate artifact. Keep
    # its raw outcome in the matrix but do not let copies create new samples.
    # Empty digests are possible for manually constructed Run objects; without
    # evidence of equality they remain distinct, not grouped together.
    first_by_digest: Dict[str, int] = {}
    duplicate_of: Dict[int, int] = {}
    copies: Dict[int, List[int]] = {}
    for number, run in enumerate(runs):
        if not run.digest:
            continue
        first = first_by_digest.setdefault(run.digest, number)
        if first != number:
            duplicate_of[number] = first
            copies.setdefault(first, []).append(number)
    distinct_runs = [i for i in range(total) if i not in duplicate_of]
    outcomes: Dict[Identity, List[str]] = {}
    times: Dict[Identity, List[Optional[int]]] = {}
    errors: Dict[Identity, List[str]] = {}
    sets = []
    for number, run in enumerate(runs):
        groups = _grouped(run)
        sets.append(set(groups))
        for key, indexes in groups.items():
            row = outcomes.setdefault(key, ["."] * total)
            case = run.cases[indexes[0]]
            if len(indexes) > 1 or not case.identifiable:
                row[number] = "?"
                continue
            row[number] = _CODES[case.status]
            if case.status == "passed" and case.duration is not None:
                times.setdefault(key, [None] * total)[number] = case.duration
            signature = run.details[indexes[0]].signature
            if signature:
                seen = errors.setdefault(key, [])
                if signature.title not in seen:
                    seen.append(signature.title)

    notes: List[dict] = []
    for first, rest in copies.items():
        positions = [first + 1, *[i + 1 for i in rest]]
        shown = ", ".join(map(str, positions[:20]))
        if len(positions) > 20:
            shown += f", and {len(positions) - 20} more"
        notes.append({"code": "same_file", "text": f"Runs {shown} contain identical report bytes; "
                      f"only the first occurrence (run {first + 1}) contributes failure and timing trend evidence. "
                      "All supplied records remain visible."})
    for number in range(1, total):
        smaller = min(len(sets[number - 1]), len(sets[number]))
        shared = len(sets[number - 1] & sets[number])
        if smaller >= 2 and 2 * shared < smaller:
            notes.append({"code": "not_comparable", "text": f"Runs {number} and {number + 1} share only {shared} of {smaller} test names, so they may come from different test selections or tools."})
    out_of_order = _start_times_out_of_order(runs)
    if out_of_order:
        notes.append({"code": "order", "text": "The start times in the reports do not follow the order given. Give the oldest run first."})
    for number, run in enumerate(runs, 1):
        for note in _completeness(run)["notes"]:
            if note["code"] in ("missing_tests", "missing_failures", "crash_output", "suite_error", "skipped_link", "long_name", "escaped_name") + _OUTCOME_CONCERNS:
                notes.append({"code": note["code"], "text": f"Run {number}: {note['text']}"})

    for number, run in enumerate(runs, 1):
        if run.ignored:
            notes.append({"code": "ignored_files", "text": f"Run {number}: {_n(run.ignored, 'other file')} in the folder {_is(run.ignored)} not a test report and left out."})

    mixed: List[dict] = []
    started: List[dict] = []
    stopped: List[dict] = []
    uncertain: List[dict] = []
    always: List[dict] = []
    gone: List[dict] = []
    frequency: List[dict] = []
    between: list[dict] = []  # listed before and after a run that does not list them
    ambiguous = ambiguous_failing = ambiguous_gone = ambiguous_between = once = unknown = later = 0
    failing_names = [{case.identity for case in run.cases if case.status in FAILING} for run in runs]
    unknown_names = {case.identity for run in runs for case in run.cases if case.status == "unknown"}
    for key, row in outcomes.items():
        seen_in = [i for i, c in enumerate(row) if c != "."]
        later += seen_in[0] > 0
        interrupted = len(seen_in) <= seen_in[-1] - seen_in[0]
        if "?" in row:
            ambiguous += 1
            ambiguous_between += interrupted
            has_failed = any(key in names_ for names_ in failing_names)
            ambiguous_failing += has_failed
            ambiguous_gone += row[-1] == "."
            unknown += not has_failed and key in unknown_names
            continue
        text = "".join(row)
        raw_results = [(i, c) for i, c in enumerate(row) if c in "PFE"]
        results = [(i, c) for i, c in raw_results if i not in duplicate_of]
        failed = sum(c != "P" for _, c in results)
        evidence = {"distinct_report_observations": len(results),
                    "distinct_report_failures": sum(c == "F" for _, c in results),
                    "distinct_report_errors": sum(c == "E" for _, c in results),
                    "distinct_report_passes": len(results) - failed,
                    "repeated_report_observations_excluded": len(raw_results) - len(results),
                    "observed_failure_pct": testhealth._pct(failed, len(results))}
        item = {**_test(key), "outcomes": text, "observations": len(raw_results), "passed": text.count("P"), "failed": text.count("F"),
                "errors": text.count("E"), "skipped": text.count("S"), "unknown": text.count("U"), "absent": text.count("."),
                "signatures": errors.get(key, []), "trend_evidence": evidence}
        if failed:
            frequency.append({**_test(key), **evidence})
        if text[-1] == ".":
            last = max(i for i, c in enumerate(row) if c != ".")
            gone.append({**item, "last_seen": last + 1})
        if interrupted:
            between.append({**item, "missing_from_runs": [i + 1 for i in range(seen_in[0], seen_in[-1]) if row[i] == "."]})
        if not failed:
            unknown += "U" in row
            continue
        flips = [i for (_, a), (i, b) in zip(results, results[1:]) if (a == "P") != (b == "P")]
        if len(flips) >= 2:
            mixed.append({**item, "changes": len(flips)})
        elif len(flips) == 1:
            latest, latest_result = raw_results[-1]
            distinct_latest, distinct_result = results[-1]
            if (latest_result == "P") != (distinct_result == "P"):
                # A late copy with a different outcome may be a duplicate
                # artifact or a genuinely repeated execution. Its bytes do
                # not establish another independent observation, but also
                # do not establish that the earlier change persisted.
                uncertain.append({**item,
                    "latest_known_run": latest + 1, "latest_known_outcome": latest_result,
                    "latest_distinct_known_run": distinct_latest + 1, "latest_distinct_known_outcome": distinct_result})
            else:
                (started if distinct_result != "P" else stopped).append({**item, "since": flips[0] + 1})
        elif len(results) >= 2:
            always.append(item)
        else:
            once += 1
    mixed.sort(key=lambda r: (-r["changes"], -(r["trend_evidence"]["distinct_report_failures"] + r["trend_evidence"]["distinct_report_errors"])))
    always.sort(key=lambda r: (-r["trend_evidence"]["distinct_report_observations"], r["test"]))
    # Use exact ratios to rank; display rounding must not change ordering.
    from fractions import Fraction
    frequency.sort(key=lambda r: (
        -Fraction(r["distinct_report_failures"] + r["distinct_report_errors"], r["distinct_report_observations"]),
        -r["distinct_report_observations"], r["test"]))

    slower: List[dict] = []
    faster: List[dict] = []
    enough = few = zero_samples = zero_tests = ambiguous_timing_tests = 0
    # Split the ordered distinct reports, not raw supplied positions;
    # adding copies before, within or after either half must not move
    # the boundary or create/remove a timing trend.
    half = (len(distinct_runs) + 1) // 2
    earlier_runs, later_runs = distinct_runs[:half], distinct_runs[half:]
    for key, values in times.items():
        # Ambiguous identities cannot establish a continuous series. Zero
        # recorded seconds may reflect precision/rounding, not instant work;
        # neither a zero baseline nor an all-zero later half supports a ratio.
        if "?" in outcomes[key]:
            ambiguous_timing_tests += 1
            continue
        zeros = sum(values[i] == 0 for i in distinct_runs)
        if zeros:
            zero_samples += zeros
            zero_tests += 1
            continue
        early = [value for i in earlier_runs if (value := values[i]) is not None and value > 0]
        late = [value for i in later_runs if (value := values[i]) is not None and value > 0]
        if len(early) < MIN_TREND or len(late) < MIN_TREND:
            few += 1
            continue
        enough += 1
        a, b = _median(early), _median(late)
        # Every later time beyond every earlier one: a single slow run cannot do that.
        up = min(late) > max(early) and b - a >= testhealth.SCALE // 10 and 2 * b >= 3 * a
        down = max(late) < min(early) and a - b >= testhealth.SCALE // 10 and 2 * a >= 3 * b
        if up or down:
            (slower if up else faster).append({
                **_test(key), "early_samples": len(early), "late_samples": len(late),
                "early_median_seconds": testhealth._decimal(a), "late_median_seconds": testhealth._decimal(b)})

    parts = []
    if mixed:
        parts.append(f"{_n(len(mixed), 'test')} changed between passing and failing more than once in the first occurrences of distinct report contents.")
    if started:
        parts.append(f"{_n(len(started), 'test')} changed from passing to failing, without a subsequent pass among first occurrences of distinct report contents.")
    if uncertain:
        parts.append(f"{_n(len(uncertain), 'test')} {'has an uncertain pass/fail transition' if len(uncertain) == 1 else 'have uncertain pass/fail transitions'}: "
                     "the last known supplied outcome disagrees with the last distinct known outcome.")
    if always:
        parts.append(f"{_n(len(always), 'test')} failed in every distinct report with a known result.")
    if stopped:
        parts.append(f"{_n(len(stopped), 'test')} changed from failing to passing among first occurrences of distinct report contents.")
    if once:
        parts.append(f"{_n(once, 'test')} failed in its only distinct report with a known result.")
    if ambiguous_failing:
        parts.append(f"{_n(ambiguous_failing, 'test name')} used more than once, or incomplete, had failures and cannot be followed.")
    if unknown:
        if any(note["code"] == "mixed_outcome" for note in notes):
            parts.append(f"{_n(unknown, 'test')} had an unknown outcome and no unambiguous failure recorded.")
        else:
            parts.append(f"{_n(unknown, 'test')} never failed but had an unknown outcome.")
    if ambiguous_gone:
        parts.append(f"{_n(ambiguous_gone, 'test name')} used more than once, or incomplete, {_is(ambiguous_gone)} missing from the last run.")
    if any(note["code"] in ("missing_tests", "missing_failures", "crash_output", "suite_error", "skipped_link") + _OUTCOME_CONCERNS for note in notes):
        parts.append("Some of the reports have problems; see the notes.")
    empty = sum(not run.cases for run in runs)
    if empty:
        parts.append(f"{_n(empty, 'run')} {'contains' if empty == 1 else 'contain'} no tests.")
    if gone:
        parts.append(f"{_n(len(gone), 'test')} {_is(len(gone))} missing from the last run.")
    if between:
        parts.append(f"{_n(len(between), 'test')} {_is(len(between))} missing from a run in between, but listed before and after it.")
    if ambiguous_between:
        parts.append(f"{_n(ambiguous_between, 'test name')} used more than once, or incomplete, {_is(ambiguous_between)} missing from a run in between.")
    if slower:
        parts.append(f"{_n(len(slower), 'test')} became slower.")
    if not parts:
        parts.append(f"No repeated failures or missing tests in {total} runs"
                     + (f"; {_n(later, 'test')} first {'appears' if later == 1 else 'appear'} after run 1." if later else "."))
    absent: dict[int, list[str]] = {}
    for row_ in between:
        for number in row_["missing_from_runs"]:
            absent.setdefault(number, []).append(row_["test"])
    for number, tests in sorted(absent.items()):
        notes.append({"code": "missing_in_between", "text": f"Run {number} does not list {_n(len(tests), 'test')} that "
                      f"{_is(len(tests))} listed before and after it, for example {tests[0]}."})
    if copies:
        parts.insert(0, "Some supplied reports have identical content; repeated copies add no trend evidence.")
    if out_of_order:
        parts.insert(0, "The report start times are out of order; change direction is uncertain. The supplied order is retained.")
    if any(note["code"] == "not_comparable" for note in notes):
        parts.insert(0, "Some runs share few test names, so this history is not reliable.")
    if any(note["code"] in ("long_name", "escaped_name") for note in notes):
        parts.insert(0, "Some test identities were shortened or escaped and cannot be matched reliably.")
    return {
        "schema": "coverwhy.tests.history", "schema_version": 1, "headline": " ".join(parts),
        "runs": [{"label": name, **_counts(run.cases),
                  **({"duplicate_of_run": duplicate_of[i] + 1} if i in duplicate_of else {})}
                 for i, (name, run) in enumerate(zip(names, runs))],
        "tests": len(outcomes), "notes": notes,
        "trend_evidence": {"supplied_runs": total, "distinct_report_contents": total - len(duplicate_of),
                           "repeated_report_copies": len(duplicate_of),
                           "independent_executions_verified": False},
        "observed_failure_frequency": frequency,
        "mixed": mixed, "started_failing": started, "stopped_failing": stopped, "always_failing": always,
        "ambiguous_transitions": uncertain,
        "failed_in_only_observation": once, "missing_from_last_run": gone, "missing_in_between": between, "ambiguous_tests": ambiguous, "ambiguous_with_failures": ambiguous_failing, "with_unknown_outcome": unknown,
        "timing": {"method": "median of positive passing times in the earlier and later halves of the ordered first occurrences "
                             "of distinct report contents; listed only when no times overlap, with at least 50% and 0.1 s difference",
                   "minimum_samples_per_half": MIN_TREND, "tests_with_enough_samples": enough, "tests_with_too_few_samples": few,
                   "excluded_zero_duration_samples": zero_samples,
                   "tests_with_zero_duration_samples": zero_tests,
                   "tests_with_ambiguous_identity": ambiguous_timing_tests,
                   "slower": slower, "faster": faster},
        "limits": ("Based only on the given reports, in the order given. A changing result can come from the test, the code, or "
                   "the machine; the reports do not say whether those stayed the same between runs. "
                   "Distinct report contents do not establish independent executions. A disagreeing late duplicate leaves a one-way pass/fail transition uncertain. "
                   "Observed failure percentages exclude skipped, "
                   "unknown, absent, ambiguous and repeated report observations; they are descriptive, not future failure probabilities."),
    }
