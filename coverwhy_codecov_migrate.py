"""``coverwhy-migrate``: dry-run translation of codecov.yml into coverwhy.json.

Offline. Reads one local file, sends nothing, runs nothing from it. A Codecov
setting is translated only when the resulting CoverWhy policy is the same or
stricter; everything else is reported with its YAML path. See
docs/codecov-migration.md for the rules and what could not be verified.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from fractions import Fraction
from pathlib import Path
from typing import Any, Optional

import coverwhy
import coverwhy_policy

MAX_CONFIG_BYTES = 1024 * 1024
MAX_DEPTH = 32


class MigrationError(ValueError):
    """Unusable input or command line (exit 2)."""


# ------------------------------------------------------------ strict YAML subset

_BOOLS = {"true": True, "yes": True, "on": True, "false": False, "no": False, "off": False}
_ESCAPES = {"\\": "\\", '"': '"', "/": "/", "n": "\n", "t": "\t"}


def _fail(number: int, reason: str) -> "MigrationError":
    return MigrationError(f"line {number}: {reason}")


def _quoted(text: str, start: int, number: int) -> tuple:
    """(value, index after the closing quote) for a quoted scalar at text[start]."""
    quote, i, out = text[start], start + 1, []
    while i < len(text):
        char = text[i]
        if char == quote:
            if quote == "'" and text[i + 1:i + 2] == "'":
                out.append("'")
                i += 2
                continue
            return "".join(out), i + 1
        if char == "\\" and quote == '"':
            code = text[i + 1:i + 2]
            if code == "u" and re.fullmatch(r"[0-9a-fA-F]{4}", text[i + 2:i + 6]):
                out.append(chr(int(text[i + 2:i + 6], 16)))
                i += 6
                continue
            if code not in _ESCAPES:
                raise _fail(number, "unsupported escape in a double-quoted string")
            out.append(_ESCAPES[code])
            i += 2
            continue
        out.append(char)
        i += 1
    raise _fail(number, "unterminated or multiline quoted string")


def _strip_comment(text: str, number: int) -> str:
    """Drop a trailing comment. Quotes count only where a scalar may start."""
    i, fresh, flow = 0, True, 0
    while i < len(text):
        char = text[i]
        if char == "#" and (i == 0 or text[i - 1] == " "):
            return text[:i].rstrip()
        if fresh and char in "\"'":
            i = _quoted(text, i, number)[1]
            fresh = False
            continue
        if char == "[" and fresh:
            flow += 1
        elif char == "]" and flow:
            flow -= 1
            fresh = False
        elif char == "," and flow:
            fresh = True
        elif char != " ":
            # A new scalar follows a sequence marker or a mapping ": ".
            fresh = text[i + 1:i + 2] == " " and (char == ":" or char == "-" and not text[:i].strip(" -"))
        i += 1
    return text.rstrip()


def _plain(text: str, number: int, flow: bool = False) -> Any:
    if text[0] in "&*":
        raise _fail(number, "anchors and aliases are not supported (quote a pattern that starts with * or &)")
    if text[0] == "!":
        raise _fail(number, "tags are not supported (quote a value that starts with !)")
    if text[0] in "|>":
        raise _fail(number, "block (multiline) scalars are not supported")
    if text[0] in "{}[]%@`,#" or text in ("-", "?", ":") or text.startswith(("- ", "? ", ": ")):
        raise _fail(number, "unsupported YAML syntax (flow maps and complex keys are not accepted)")
    if ": " in text or text.endswith(":") or (flow and any(c in text for c in "[]{}:?")):
        raise _fail(number, "ambiguous ':' or bracket in an unquoted value")
    if text in ("~", "null", "Null", "NULL"):
        return None
    lowered = text.lower()
    if lowered in _BOOLS and text in (lowered, lowered.title(), lowered.upper()):
        return _BOOLS[lowered]
    return text  # numbers stay text; each setting validates its own


def _scalar(text: str, number: int) -> Any:
    if text[0] in "\"'":
        value, end = _quoted(text, 0, number)
        if text[end:].strip():
            raise _fail(number, "unexpected text after a quoted string")
        return value
    if text[0] == "[":
        return _flow_list(text, number)
    if text == "{}":
        return {}
    return _plain(text, number)


def _flow_list(text: str, number: int) -> list:
    if not text.endswith("]"):
        raise _fail(number, "a flow list must open and close on one line")
    body, out, i = text[1:-1].strip(), [], 0
    while i < len(body):
        if body[i] in "\"'":
            value, i = _quoted(body, i, number)
        else:
            end = body.find(",", i)
            end = len(body) if end < 0 else end
            piece = body[i:end].strip()
            if not piece:
                raise _fail(number, "empty item in a flow list")
            value, i = _plain(piece, number, flow=True), end
        out.append(value)
        rest = body[i:].lstrip()
        if not rest:
            break
        if rest[0] != ",":
            raise _fail(number, "expected ',' in a flow list")
        rest = rest[1:].lstrip()
        i = len(body) - len(rest)
    return out


def _split_key(text: str, number: int) -> Optional[tuple]:
    """(key, value text) when this is a mapping entry, else None."""
    if text[0] in "\"'":
        key, end = _quoted(text, 0, number)
        rest = text[end:].lstrip()
        if rest == ":" or rest.startswith(": "):
            return key, rest[1:].strip()
        return None
    if text[0] in "[{":
        return None
    found = re.search(r":(?= |$)", text)
    if not found:
        return None
    key = text[:found.start()].rstrip()
    if key == "<<":
        raise _fail(number, "merge keys are not supported")
    if not key:
        raise _fail(number, "missing key before ':'")
    if not isinstance(_plain(key, number), str):  # also rejects anchors, tags, complex keys
        raise _fail(number, "an unquoted null or boolean key is ambiguous; quote it")
    return key, text[found.end():].strip()


def _is_item(text: str) -> bool:
    return text == "-" or text.startswith("- ")


def _block(lines: list, index: int, indent: int, depth: int) -> tuple:
    """Parse the block starting at lines[index]; return (value, next index)."""
    number = lines[index][0]
    if depth > MAX_DEPTH:
        raise _fail(number, "nesting is too deep")
    if _is_item(lines[index][2]):
        items: list = []
        while index < len(lines) and lines[index][1] == indent and _is_item(lines[index][2]):
            number, _, text = lines[index]
            rest = text[1:].strip()
            index += 1
            if not rest:
                if index < len(lines) and lines[index][1] > indent:
                    value, index = _block(lines, index, lines[index][1], depth + 1)
                else:
                    value = None
            elif _is_item(rest):
                raise _fail(number, "nested inline sequences are not supported")
            elif _split_key(rest, number) is not None:
                # "- key: value": the mapping's column is that of the key.
                column = indent + len(text) - len(rest)
                lines[index - 1] = (number, column, rest)
                value, index = _block(lines, index - 1, column, depth + 1)
            else:
                value = _scalar(rest, number)
            if index < len(lines) and lines[index][1] > indent:
                raise _fail(lines[index][0], "unexpected indentation (multiline scalars are not supported)")
            items.append(value)
        return items, index
    if _split_key(lines[index][2], number) is None:
        value = _scalar(lines[index][2], number)
        return value, index + 1
    mapping: dict = {}
    while index < len(lines) and lines[index][1] == indent and not _is_item(lines[index][2]):
        number, _, text = lines[index]
        entry = _split_key(text, number)
        if entry is None:
            raise _fail(number, "expected 'key: value'")
        key, rest = entry
        if key in mapping:
            raise _fail(number, f"duplicate key {key!r}")
        index += 1
        if rest:
            value = _scalar(rest, number)
            if index < len(lines) and lines[index][1] > indent:
                raise _fail(lines[index][0], "unexpected indentation (multiline scalars are not supported)")
        elif index < len(lines) and (lines[index][1] > indent
                                     or lines[index][1] == indent and _is_item(lines[index][2])):
            value, index = _block(lines, index, lines[index][1], depth + 1)
        else:
            value = None
        mapping[key] = value
    return mapping, index


def parse_yaml(text: str) -> Any:
    """Parse the accepted YAML subset. Anything else raises, never guesses."""
    lines: list = []
    started = False
    for number, raw in enumerate(text.lstrip("\ufeff").replace("\r\n", "\n").split("\n"), 1):
        if "\t" in raw:
            raise _fail(number, "tab characters are not supported")
        if not raw.isprintable():
            raise _fail(number, "unprintable character")
        content = _strip_comment(raw.strip(" "), number)
        if not content:
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        if indent == 0 and content == "---" and not started:
            started = True
            continue
        if indent == 0 and (content in ("---", "...") or content.startswith(("--- ", "%"))):
            raise _fail(number, "multiple documents and directives are not supported")
        started = True
        lines.append((number, indent, content))
    if not lines:
        return {}
    value, index = _block(lines, 0, lines[0][1], 0)
    if index < len(lines):
        raise _fail(lines[index][0], "inconsistent indentation or unsupported syntax")
    return value


def _from_json(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _from_json(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_from_json(v) for v in value]
    return repr(value) if type(value) in (int, float) else value


def load_source(path: Path) -> dict:
    if not path.is_file():
        raise MigrationError(f"not a readable regular file: {path}")
    with path.open("rb") as handle:
        data = handle.read(MAX_CONFIG_BYTES + 1)
    if len(data) > MAX_CONFIG_BYTES:
        raise MigrationError(f"file exceeds {MAX_CONFIG_BYTES} bytes: {path}")
    text = data.decode("utf-8-sig")
    if text.lstrip().startswith("{"):
        try:
            value = _from_json(coverwhy._decode_json(text))
        except RecursionError:
            raise MigrationError("JSON is nested too deeply") from None
    else:
        value = parse_yaml(text)
    if not isinstance(value, dict):
        raise MigrationError("the Codecov configuration must be a mapping")
    return value


# ------------------------------------------------------------------- translation

_NAME = re.compile(r"[\w.\-]{1,45}", re.ASCII)
_NUMBER = re.compile(r"(0|[1-9][0-9]{0,2})(\.[0-9]{1,12})?%?\Z", re.ASCII)
_SEGMENT = re.compile(r"[A-Za-z0-9_\-.@ ]*(\*[A-Za-z0-9_\-.]*)*\Z", re.ASCII)
_EVERYTHING = ("**", "**/*")


class Translator:
    def __init__(self, source: dict, reports: dict, expected: dict, assert_no_partials: bool):
        self.source = source
        self.reports = reports  # {flag: (format, [paths])}
        self.expected = expected
        self.assert_no_partials = assert_no_partials
        self.diagnostics: list = []
        self.gates: list = []  # (scope, kind, key, value, yaml path)
        self.blockers: list = []  # reasons that block every numeric gate
        self.flag_blockers: dict = {}  # flag -> reasons blocking its gates
        self.aggregate_blockers: list = []  # reasons blocking total and component gates
        self.components: dict = {}  # name -> globs
        self.component_blockers: dict = {}
        self.declared_flags: dict = {}  # name -> yaml path of first mention
        self.carry: set = set()
        self.ignore: list = []
        self.fixes: list = []
        self.refused = 0  # blocking Codecov statuses that will not be enforced
        self.precision = 2

    def say(self, level: str, path: str, message: str) -> None:
        entry = {"level": level, "path": path, "message": message}
        if entry not in self.diagnostics:
            self.diagnostics.append(entry)

    def unsupported(self, path: str, message: str) -> None:
        self.say("unsupported", path, message)

    def mapping(self, value: Any, path: str) -> dict:
        if value is None:
            return {}
        if not isinstance(value, dict):
            self.unsupported(path, "expected a mapping; ignored")
            return {}
        return value

    def unknown(self, value: dict, known: tuple, path: str) -> None:
        for key in value:
            if key not in known:
                self.unsupported(f"{path}.{key}" if path else key, "unknown or unsupported key; not translated")

    def number(self, raw: Any, path: str) -> Optional[str]:
        """A percentage as CoverWhy's decimal string, or None with a diagnostic."""
        found = _NUMBER.fullmatch(raw.replace(" ", "")) if isinstance(raw, str) else None
        if not found:
            self.unsupported(path, "expected a plain percentage such as 80 or 80%")
            return None
        text = found.group(1) + (found.group(2) or "")
        if Fraction(text) > 100:
            self.unsupported(path, "a percentage above 100 is not translated")
            return None
        if len((found.group(2) or ".")[1:].rstrip("0")) > self.precision:
            self.unsupported(path, "has more decimals than coverage.precision; rounding would differ")
            return None
        return text

    # -- paths

    def globs(self, raw: Any, path: str, *, ignore: bool) -> Optional[list]:
        """CoverWhy globs with the same meaning as one Codecov pattern, or None."""
        if not isinstance(raw, str) or not raw:
            self.unsupported(path, "expected a non-empty path pattern")
            return None
        # Global ignore supports regexes, but the status/flag path docs
        # conflict on regex vs glob semantics. Bare .* could select dotfiles.
        if raw == ".*":
            if ignore:
                return ["**"]
            self.unsupported(path, "ambiguous bare '.*': regex-all or dotfile glob; "
                                   "use an explicit '**' for all paths")
            return None
        if raw in _EVERYTHING:
            return ["**"]
        pattern = raw[:-1] if raw.endswith("/") else raw
        parts = pattern.split("/")
        reason = None
        if raw.startswith("!"):
            reason = "negation is not supported"
        elif any(p in ("", ".", "..") or (p != "**" and ("**" in p or not _SEGMENT.fullmatch(p))) for p in parts):
            reason = "looks like a regex or an unsupported pattern (Codecov accepts regexes; CoverWhy only globs)"
        elif any(".*" in p for p in parts):
            reason = "'.*' is regex syntax with a different meaning as a glob"
        elif "*" in pattern and len(parts) == 1 and pattern != "**":
            reason = "whether Codecov anchors a wildcard without '/' to the root is unverified; write it as **/..."
        elif not ignore and len(parts) > 1 and parts[-1] != "**" and parts[-1].endswith("*") and "**" not in parts:
            reason = "a trailing * is ambiguous between glob and regex here; use dir/**"
        last = parts[-1]
        if (not reason and "*" in last and last not in ("*", "**") and not raw.endswith("/")
                and not pattern.endswith("**/*") and not re.search(r"\.[A-Za-z0-9]+\Z", last)):
            reason = "whether a trailing * also covers deeper folders is unverified; use dir/** or *.ext"
        if reason:
            self.unsupported(path, f"pattern {raw!r}: {reason}")
            return None
        if "*" in pattern:
            found = pattern[:-2] if pattern.endswith("**/*") else pattern
            if raw.endswith("/"):  # a folder: its contents, never a file of that name
                return [found if found.endswith("**") else f"{found}/**"]
            # A literal last segment names a file or a folder, as below.
            return [found] if "*" in parts[-1] else [found, f"{found}/**"]
        # A literal names a file or a whole folder at exactly this place.
        return [f"{pattern}/**"] if raw.endswith("/") else [pattern, f"{pattern}/**"]

    def path_list(self, raw: Any, path: str) -> Optional[list]:
        """Translate a whole paths list; one untranslatable entry refuses it all."""
        if isinstance(raw, str):
            raw = [raw]
        if not isinstance(raw, list) or not raw:
            self.unsupported(path, "expected a non-empty list of paths")
            return None
        found = [self.globs(value, f"{path}[{i}]", ignore=False) for i, value in enumerate(raw)]
        if any(f is None for f in found):
            return None
        return [g for f in found for g in (f or [])]

    def read_ignore(self) -> None:
        raw = self.source.get("ignore")
        if raw is None:
            return
        if not isinstance(raw, list):
            self.unsupported("ignore", "expected a list")
            self.blockers.append("ignore is not translated")
            return
        for index, value in enumerate(raw):
            found = self.globs(value, f"ignore[{index}]", ignore=True)
            if found is None:
                self.blockers.append(f"ignore[{index}] is not translated, so a different set of files would be measured")
            else:
                self.ignore.extend(g for g in found if g not in self.ignore)

    def read_fixes(self) -> None:
        raw = self.source.get("fixes")
        if raw is None:
            return
        if not isinstance(raw, list):
            self.unsupported("fixes", "expected a list")
            self.blockers.append("fixes is not translated")
            return
        literal = re.compile(r"(?:[A-Za-z]:)?[A-Za-z0-9_\-./@ ]*/\Z", re.ASCII)
        for index, value in enumerate(raw):
            where = f"fixes[{index}]"
            parts = value.split("::") if isinstance(value, str) else []
            if (len(parts) != 2 or not literal.match(parts[0]) or parts[1] and not literal.match(parts[1])):
                self.unsupported(where, "only quoted literal 'dir/::other/' or 'dir/::' prefixes are translated "
                                        "(not '::add/', regexes or wildcards)")
                self.blockers.append(f"{where} is not translated, so report paths could map differently")
                continue
            before, after = parts
            if any(before.startswith(b) or b.startswith(before) for b, _ in self.fixes):
                self.unsupported(where, "overlapping prefixes: Codecov's rule order is unverified")
                self.blockers.append(f"{where} overlaps another fix")
                continue
            self.fixes.append((before, after))

    # -- statuses

    def status(self, raw: Any, kind: str, scope: str, path: str) -> None:
        """One Codecov status definition applied to one CoverWhy scope."""
        if raw is False:
            self.say("note", path, "status is disabled; no gate")
            return
        entry = {} if raw is True or raw is None else self.mapping(raw, path)
        known = ("target", "threshold", "base", "branches", "if_ci_failed", "if_not_found", "informational",
                 "only_pulls", "flags", "paths", "removed_code_behavior", "type", "name_prefix",
                 "flag_coverage_not_uploaded_behavior")
        self.unknown(entry, known, path)
        informational = entry.get("informational", False)
        if informational is True:
            self.say("note", f"{path}.informational", "never blocks in Codecov; no gate emitted")
            return
        if informational is not False:
            self.unsupported(f"{path}.informational", "expected true or false; treated as blocking")
        for key, message in (
            ("base", "deprecated; CoverWhy compares with the snapshot you pass as --baseline"),
            ("branches", "no branch filter; an emitted gate applies to every run"),
            ("only_pulls", "no pull-request filter; an emitted gate applies to every run"),
            ("if_ci_failed", "CoverWhy does not see CI results; make the CI job fail on test failure yourself"),
            ("name_prefix", "status names are not used"),
            ("flag_coverage_not_uploaded_behavior", "a missing flag report is always inconclusive (stricter)"),
        ):
            if key in entry:
                self.unsupported(f"{path}.{key}", message)
        if "if_not_found" in entry:
            if entry["if_not_found"] == "failure":
                self.say("note", f"{path}.if_not_found", "a missing report never passes in CoverWhy")
            else:
                self.say("approximate", f"{path}.if_not_found",
                         "stricter: CoverWhy never passes a missing report")

        gate = self.gate_for(entry, kind, path)
        if gate is None:
            self.refused += 1
        else:
            self.gates.append((scope, kind, gate[0], gate[1], path))

    def gate_for(self, entry: dict, kind: str, path: str) -> Optional[tuple]:
        target = entry.get("target")
        target = "auto" if target is None else target
        threshold = None
        if entry.get("threshold") is not None:
            threshold = self.number(entry["threshold"], f"{path}.threshold")
            if threshold is None and target == "auto":
                return None
        if target != "auto":
            value = self.number(target, f"{path}.target")
            if value is None:
                return None
            if entry.get("threshold") is not None and (threshold is None or Fraction(threshold)):
                self.say("approximate", f"{path}.threshold",
                         f"stricter: not applied; the gate requires the full target {value}. CoverWhy has no "
                         "slack below a fixed minimum (max_drop_pp compares with a baseline, which is different)")
            return "min", value
        if kind == "patch":
            self.unsupported(f"{path}.target",
                             "patch target 'auto' (the default) has no equivalent; set a numeric patch target")
            return None
        behavior = entry.get("removed_code_behavior", "adjust_base")
        if behavior not in (False, "off", "removals_only", "fully_covered_patch"):
            self.unsupported(f"{path}.removed_code_behavior",
                             "target 'auto' with adjust_base (Codecov's default) can fail where a plain drop "
                             "limit passes; no gate emitted. Set removed_code_behavior: off if a plain "
                             "comparison is what you want, then migrate again")
            return None
        if behavior not in (False, "off"):
            self.say("approximate", f"{path}.removed_code_behavior",
                     "stricter: CoverWhy does not excuse drops caused by removed code")
        value = threshold if threshold is not None else "0"
        self.say("note", path, f"target auto becomes project.max_drop_pp {value} (percentage points) against "
                               "the baseline snapshot you supply")
        return "max_drop_pp", value

    def status_scope(self, entry: Any, name: str, kind: str, path: str) -> Optional[str]:
        """Scope for a coverage.status entry with flags/paths, or None (refused)."""
        if not isinstance(entry, dict):
            return "total"
        flags, paths = entry.get("flags"), entry.get("paths")
        if flags is not None:
            flags = [flags] if isinstance(flags, str) else flags
            if not isinstance(flags, list) or not flags or not all(isinstance(f, str) for f in flags):
                self.unsupported(f"{path}.flags", "expected a list of flag names")
                return None
            for flag in flags:
                self.declare(flag, f"{path}.flags")
        if paths is not None:
            if flags is not None:
                self.unsupported(f"{path}.paths", "flags and paths together have no equivalent scope")
                return None
            globs = self.path_list(paths, f"{path}.paths")
            if globs is None:
                return None
            component = f"status-{name}"
            if self.components.get(component, globs) != globs:
                component = f"status-{kind}-{name}"
            if not _NAME.fullmatch(component) or self.components.get(component, globs) != globs:
                self.unsupported(path, "status name cannot be used as a component name")
                return None
            self.components[component] = globs
            return f"component:{component}"
        if flags is None:
            return "total"
        if len(set(flags)) == 1:
            return f"flag:{flags[0]}"
        if set(flags) == set(self.reports) | set(self.declared_flags):
            self.say("note", f"{path}.flags", "lists every flag, so it applies to the total")
            return "total"
        self.unsupported(f"{path}.flags", "combined coverage of a subset of flags has no equivalent scope "
                                          "(separate per-flag gates are not the same)")
        return None

    def read_statuses(self, coverage: dict) -> None:
        if coverage.get("status") is False:
            self.say("note", "coverage.status", "all statuses are disabled")
            return
        status = self.mapping(coverage.get("status"), "coverage.status")
        self.unknown(status, ("project", "patch", "changes", "default_rules"), "coverage.status")
        rules = self.mapping(status.get("default_rules"), "coverage.status.default_rules")
        self.unknown(rules, ("flag_coverage_not_uploaded_behavior",), "coverage.status.default_rules")
        if "flag_coverage_not_uploaded_behavior" in rules:
            self.unsupported("coverage.status.default_rules.flag_coverage_not_uploaded_behavior",
                             "a missing flag report is always inconclusive (stricter)")
        if status.get("changes") not in (None, False):
            self.unsupported("coverage.status.changes",
                             "not translated; indirect.max_lost_lines is related but not the same check")
            # Do not suggest a gate-less policy for an enabled unsupported status.
            self.refused += 1
        for kind in ("project", "patch"):
            path = f"coverage.status.{kind}"
            section = status.get(kind)
            if section is False:
                self.say("note", path, "disabled; no gate")
                continue
            entries = {} if section is None or section is True else self.mapping(section, path)
            if "default" not in entries:
                # Codecov posts a default status (target auto) unless it is disabled.
                self.unsupported(f"{path}.default",
                                 "Codecov's implied default status (target auto) is not translated; "
                                 "state it explicitly, or disable it with 'default: off'")
                self.refused += 1
            for name, entry in entries.items():
                where = f"{path}.{name}"
                if entry is not None and not isinstance(entry, (bool, dict)):
                    self.unsupported(where, "expected a status definition")
                    self.refused += 1
                    continue
                scope = self.status_scope(entry, name, kind, where)
                if scope is None:
                    if not (isinstance(entry, dict) and entry.get("informational") is True):
                        self.refused += 1
                else:
                    self.status(entry, kind, scope, where)

    def typed_statuses(self, raw: Any, scope: str, path: str) -> None:
        """flag_management / component_management ``statuses`` lists."""
        if raw is None:
            return
        if not isinstance(raw, list):
            self.unsupported(path, "expected a list of statuses")
            self.refused += 1
            return
        for index, entry in enumerate(raw):
            where = f"{path}[{index}]"
            kind = entry.get("type") if isinstance(entry, dict) else None
            if kind not in ("project", "patch"):
                self.unsupported(where, "only type project or patch is translated")
                self.refused += 1
                continue
            for key in ("flags", "paths"):
                if key in entry:
                    break
            else:
                self.status(entry, kind, scope, where)
                continue
            self.unsupported(f"{where}.{key}", "a nested filter has no equivalent scope; status not translated")
            self.refused += 1

    # -- flags and components

    def declare(self, name: str, path: str) -> None:
        if not _NAME.fullmatch(name):
            raise MigrationError(f"{path}: invalid flag name {name!r}")
        self.declared_flags.setdefault(name, path)

    def flag_settings(self, name: str, entry: dict, path: str) -> None:
        paths = entry.get("paths")
        if paths is not None:
            values = [paths] if isinstance(paths, str) else paths
            if isinstance(values, list) and ".*" in values:
                reason = f"{path}.paths contains ambiguous bare '.*' (regex-all or dotfile glob)"
                self.unsupported(f"{path}.paths", reason + "; use explicit '**' for all paths")
                self.flag_blockers.setdefault(name, []).append(reason)
                self.aggregate_blockers.append(reason)
            elif not (isinstance(values, list) and (values and all(v in _EVERYTHING for v in values))):
                self.unsupported(f"{path}.paths", "CoverWhy flags have no path filter; this flag's gates "
                                                  "are not emitted (upload a report limited to these paths, "
                                                  "then remove the key, or use a component)")
                self.flag_blockers.setdefault(name, []).append(f"{path}.paths is not translated")
        carry = entry.get("carryforward")
        if carry is True:
            self.carry.add(name)
            self.say("approximate", f"{path}.carryforward",
                     "stricter: CoverWhy shows carried evidence as history only; it never satisfies a gate, "
                     "so every gated run needs this flag's report")
        elif carry not in (None, False):
            self.unsupported(f"{path}.carryforward", "expected true or false")
        if entry.get("joined") is False:
            self.unsupported(f"{path}.joined", "CoverWhy totals include every flag; total and component "
                                               "gates are not emitted")
            self.aggregate_blockers.append(f"{path}.joined: false is not translated")
        elif "joined" in entry:
            self.say("note", f"{path}.joined", "flags are part of CoverWhy totals")

    def read_flags(self) -> None:
        flags = self.mapping(self.source.get("flags"), "flags")
        settings: dict = {}
        for name, raw in flags.items():
            self.declare(name, f"flags.{name}")
            entry = self.mapping(raw, f"flags.{name}")
            self.unknown(entry, ("paths", "carryforward", "joined"), f"flags.{name}")
            settings[name] = [(entry, f"flags.{name}")]

        management = self.mapping(self.source.get("flag_management"), "flag_management")
        self.unknown(management, ("default_rules", "individual_flags"), "flag_management")
        defaults_path = "flag_management.default_rules"
        defaults = self.mapping(management.get("default_rules"), defaults_path)
        self.unknown(defaults, ("carryforward", "statuses", "paths", "joined"), defaults_path)
        individual: dict = {}
        raw_list = management.get("individual_flags")
        if raw_list is not None and not isinstance(raw_list, list):
            self.unsupported("flag_management.individual_flags", "expected a list")
            self.refused += 1
            raw_list = None
        for index, raw in enumerate(raw_list or []):
            where = f"flag_management.individual_flags[{index}]"
            entry = self.mapping(raw, where)
            flag_name = entry.get("name")
            if not isinstance(flag_name, str):
                self.unsupported(where, "a flag needs a name")
                self.refused += 1
                continue
            self.declare(flag_name, f"{where}.name")
            if flag_name in individual:
                raise MigrationError(f"{where}.name: repeated individual flag {flag_name!r}; "
                                     "cannot establish which settings apply")
            self.unknown(entry, ("name", "carryforward", "statuses", "paths", "joined"), where)
            individual[flag_name] = (entry, where)

        for name in sorted(set(self.reports) | set(self.declared_flags)):
            entry, where = individual.get(name, ({}, ""))
            merged = {key: (value, defaults_path) for key, value in defaults.items()}
            merged.update({key: (value, where) for key, value in entry.items()})
            for old, old_path in settings.get(name, []):
                for key, value in old.items():
                    if key in ("paths", "joined") and key in merged:
                        effective, modern_path = merged[key]
                        same = value == effective
                        if key == "paths":
                            left = [value] if isinstance(value, str) else value
                            right = [effective] if isinstance(effective, str) else effective
                            same = left == right or (
                                isinstance(left, list) and bool(left)
                                and isinstance(right, list) and bool(right)
                                and all(v in _EVERYTHING for v in left + right))
                        if not same:
                            reason = (f"{old_path}.{key} conflicts with {modern_path}.{key}; "
                                      "review legacy and modern flag scope settings")
                            self.unsupported(f"{old_path}.{key}", reason)
                            self.flag_blockers.setdefault(name, []).append(reason)
                            self.aggregate_blockers.append(reason)
                    merged.setdefault(key, (value, old_path))
            for key in ("paths", "carryforward", "joined"):
                if key in merged:
                    self.flag_settings(name, {key: merged[key][0]}, merged[key][1])
            if "statuses" in merged:
                self.typed_statuses(merged["statuses"][0], f"flag:{name}", f"{merged['statuses'][1]}.statuses")

    def read_components(self) -> None:
        management = self.mapping(self.source.get("component_management"), "component_management")
        self.unknown(management, ("default_rules", "individual_components"), "component_management")
        base = "component_management.default_rules"
        defaults = self.mapping(management.get("default_rules"), base)
        keys = ("paths", "flag_regexes", "statuses")
        self.unknown(defaults, keys, base)
        raw_list = management.get("individual_components")
        if raw_list is not None and not isinstance(raw_list, list):
            self.unsupported("component_management.individual_components", "expected a list")
            self.refused += 1
            return
        for index, raw in enumerate(raw_list or []):
            where = f"component_management.individual_components[{index}]"
            entry = self.mapping(raw, where)
            self.unknown(entry, ("component_id", "name", *keys), where)
            name = entry.get("component_id")
            merged = {k: (defaults[k], f"{base}.{k}") for k in keys if k in defaults}
            merged.update({k: (entry[k], f"{where}.{k}") for k in keys if k in entry})
            globs, reason = None, None
            if not isinstance(name, str) or not _NAME.fullmatch(name) or name in self.components:
                reason = "component_id is missing, repeated or not a valid CoverWhy name"
                self.unsupported(f"{where}.component_id", reason)
            elif merged.get("flag_regexes", (None,))[0]:
                reason = "flag_regexes filtering has no equivalent"
                self.unsupported(merged["flag_regexes"][1], reason + "; component not translated")
            elif "paths" not in merged:
                reason = "no paths"
                self.unsupported(where, "a component without paths is not translated")
            else:
                globs = self.path_list(*merged["paths"])
            statuses = merged.get("statuses")
            if globs is None:
                if statuses and statuses[0] is not None:
                    listed = statuses[0] if isinstance(statuses[0], list) else [statuses[0]]
                    self.refused += sum(not (isinstance(s, dict) and s.get("informational") is True)
                                        for s in listed)
                continue
            assert isinstance(name, str)
            self.components[name] = globs
            if statuses:
                self.typed_statuses(statuses[0], f"component:{name}", statuses[1])

    # -- other sections

    def read_parsers(self) -> dict:
        """{format: True} where Codecov counts partial lines as hits."""
        parsers = self.mapping(self.source.get("parsers"), "parsers")
        as_hits: dict = {}
        for name, raw in parsers.items():
            path = f"parsers.{name}"
            entry = self.mapping(raw, path)
            if name in ("lcov", "cobertura", "go", "jacoco"):
                for key, value in entry.items():
                    if key == "partials_as_hits" and isinstance(value, bool):
                        if name in ("lcov", "cobertura"):
                            as_hits[name] = value
                            self.say("note", f"{path}.{key}", "used to decide whether line gates are comparable")
                        else:
                            self.unsupported(f"{path}.{key}", f"{name} gates are not made equivalent by this key")
                    else:
                        self.unsupported(f"{path}.{key}", "report parser setting has no equivalent")
            elif name in ("gcov", "javascript"):
                self.unsupported(path, "parser for a format CoverWhy does not read here; not translated")
            else:
                self.unsupported(path, "changes what is measured; numeric gates are not emitted")
                self.blockers.append(f"{path} is not translated")
        return as_hits

    def read_other(self, coverage: dict) -> None:
        self.unknown(self.source, ("codecov", "coverage", "parsers", "ignore", "fixes", "flags", "flag_management",
                                   "component_management", "comment", "slack_app", "github_checks"), "")
        self.unknown(coverage, ("precision", "round", "range", "status", "notify"), "coverage")
        precision = coverage.get("precision")
        if precision is not None:
            if precision in ("0", "1", "2", "3", "4", "5"):
                self.precision = int(precision)
                self.say("note", "coverage.precision", "CoverWhy compares exact counts and displays two decimals")
            else:
                self.unsupported("coverage.precision", "expected 0..5")
        rounding = coverage.get("round")
        if rounding == "down":
            self.say("note", "coverage.round", "CoverWhy also never rounds up")
        elif rounding is not None:
            self.say("approximate", "coverage.round", "stricter: CoverWhy never rounds up before comparing")
        if "range" in coverage:
            self.unsupported("coverage.range", "colour range only; CoverWhy has no equivalent")
        if "notify" in coverage:
            self.unsupported("coverage.notify", "CoverWhy sends no notifications")
        for key in ("comment", "slack_app", "github_checks"):
            if key in self.source:
                self.unsupported(key, "CoverWhy posts no comments, annotations or notifications")
        codecov = self.mapping(self.source.get("codecov"), "codecov")
        messages = {
            "token": "secret, not copied; CoverWhy needs none (rotate it if this file was shared)",
            "max_report_age": "no report age check; make CI produce fresh reports and remove old ones",
            "require_ci_to_pass": "CoverWhy does not see CI results; order the CI job after your tests",
            "disable_default_path_fixes": "Codecov's built-in path fixes are not replicated; unmapped paths "
                                          "are inconclusive",
            "strict_yaml_branch": "protect coverwhy.json in code review instead",
        }
        for key, value in codecov.items():
            if key == "notify":
                for inner in self.mapping(value, "codecov.notify"):
                    self.unsupported(f"codecov.notify.{inner}",
                                     "no notification control (for after_n_builds see expected_reports)")
            else:
                self.unsupported(f"codecov.{key}", messages.get(key, "no equivalent; not translated"))

    # -- assembly

    def partial_blocker(self, fmt: str, as_hits: dict) -> Optional[str]:
        if fmt == "go":
            return ("Go: Codecov scores lines with partials; CoverWhy scores statements and its own line "
                    "mapping, so the numbers are not comparable")
        if as_hits.get(fmt) is True or self.assert_no_partials:
            return None
        hint = f"parsers.{fmt}.partials_as_hits: true or " if fmt in ("lcov", "cobertura") else ""
        return (f"{fmt}: Codecov counts partially covered lines as not covered; CoverWhy line gates count them "
                f"as covered. Needs {hint}--assert-no-partials (only if the reports hold no branch data)")

    def translate(self) -> Optional[dict]:
        coverage = self.mapping(self.source.get("coverage"), "coverage")
        self.read_other(coverage)  # first: sets precision
        as_hits = self.read_parsers()
        self.read_ignore()
        self.read_fixes()
        self.read_components()
        # Flags named by statuses must be known before subsets are compared.
        status = coverage.get("status")
        for kind in ("project", "patch"):
            section = status.get(kind) if isinstance(status, dict) else None
            for name, entry in (section.items() if isinstance(section, dict) else ()):
                flags = entry.get("flags") if isinstance(entry, dict) else None
                for flag in flags if isinstance(flags, list) else []:
                    if isinstance(flag, str):
                        self.declare(flag, f"coverage.status.{kind}.{name}.flags")
        self.read_flags()
        self.read_statuses(coverage)

        for name, (fmt, _) in sorted(self.reports.items()):
            reason = self.partial_blocker(fmt, as_hits)
            if reason:
                self.flag_blockers.setdefault(name, []).append(reason)
                self.aggregate_blockers.append(reason)
            elif self.assert_no_partials and as_hits.get(fmt) is not True:
                self.say("note", "--assert-no-partials",
                         f"flag {name}: relies on your statement that its reports have no branch data; "
                         "with branch data the gates would be weaker than Codecov's")

        kept: list = []
        for scope, kind, key, value, path in self.gates:
            if scope.startswith("flag:"):
                reasons = self.blockers + self.flag_blockers.get(scope[5:], [])
            else:
                reasons = self.blockers + self.aggregate_blockers
            if reasons:
                self.unsupported(path, "gate NOT emitted: " + "; ".join(dict.fromkeys(reasons)))
                self.refused += 1
            else:
                kept.append((scope, kind, key, value))

        missing = sorted(set(self.declared_flags) - set(self.reports))
        for name in missing:
            self.unsupported(self.declared_flags[name],
                             f"report paths are not in codecov.yml; add --flag-report {name}=FORMAT:PATH")
        if not self.reports:
            self.unsupported("flags", "no reports given; add --flag-report NAME=FORMAT:PATH for every upload")
        if missing or not self.reports:
            return None
        if self.refused and not kept:
            self.unsupported("coverage.status", "no blocking status could be translated; no config is emitted "
                                                "because a gate-less policy would pass everything")
            return None
        return self.build(kept)

    def build(self, gates: list) -> dict:
        flags: dict = {}
        for name, (fmt, paths) in self.reports.items():
            flags[name] = {"format": fmt, "reports": list(paths)}
            if name in self.expected:
                flags[name]["expected_reports"] = self.expected[name]
            if name in self.carry:
                flags[name]["carryforward"] = True
        config: dict = {"schema_version": coverwhy_policy.SCHEMA_VERSION, "flags": flags}
        if self.components:
            config["components"] = {n: {"paths": p} for n, p in self.components.items()}
        if self.ignore:
            config["ignore"] = self.ignore
        if self.fixes:
            config["path_fixes"] = [{"from": a, "to": b} for a, b in self.fixes]
        for scope, kind, key, value in gates:
            if scope == "total":
                owner = config
            elif scope.startswith("flag:"):
                owner = flags[scope[5:]]
            else:
                owner = config["components"][scope[10:]]
            gate = owner.setdefault(kind, {})
            if key in gate:  # several statuses on one scope: all must pass, keep the strictest
                pick = max if key == "min" else min
                value = pick(gate[key], value, key=Fraction)
            gate[key] = value
        if not gates:
            self.say("note", "coverage.status", "no blocking status in the source; the policy only checks evidence")
        return config


def migrate(source: dict, reports: dict, expected: Optional[dict] = None,
            assert_no_partials: bool = False) -> dict:
    """Return {"config", "diagnostics", "exit_code"} for a parsed Codecov mapping."""
    # A repeated literal cannot represent two independent uploads. Do not
    # resolve paths or expand globs here: the policy may be used on another
    # machine, and the runtime check is responsible for physical aliases.
    seen: dict[str, str] = {}
    for name, (_, paths) in reports.items():
        for path in paths:
            if not isinstance(path, str):
                continue  # Existing policy config validation checks path types.
            if path in seen:
                raise MigrationError(f"duplicate report path {path!r} declared for flags {seen[path]!r} and {name!r}")
            seen[path] = name
    translator = Translator(source, reports, expected or {}, assert_no_partials)
    config = translator.translate()
    if config is not None:
        _validate(config)
    clean = config is not None and all(d["level"] == "note" for d in translator.diagnostics)
    return {"config": config, "diagnostics": translator.diagnostics, "exit_code": 0 if clean else 1}


def _validate(config: dict) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary) / "coverwhy.json"
        path.write_text(json.dumps(config), encoding="utf-8")
        coverwhy_policy.load_config(path)


# ------------------------------------------------------------------------- CLI

def _reports(specs: list, expected_specs: list) -> tuple:
    reports: dict = {}
    for spec in specs:
        name, equals, rest = spec.partition("=")
        fmt, colon, path = rest.partition(":")
        if not (equals and colon and path and _NAME.fullmatch(name) and fmt in coverwhy_policy.FORMATS):
            raise MigrationError(f"--flag-report must be NAME=FORMAT:PATH with FORMAT one of "
                                 f"{', '.join(coverwhy_policy.FORMATS)}: {spec!r}")
        have = reports.setdefault(name, (fmt, []))
        if have[0] != fmt:
            raise MigrationError(f"flag {name} is given two report formats")
        have[1].append(path)
    expected: dict = {}
    for spec in expected_specs:
        name, _, count = spec.partition("=")
        if name not in reports or name in expected or not re.fullmatch(r"[1-9][0-9]{0,3}", count):
            raise MigrationError(f"--expected-reports must be NAME=COUNT for a --flag-report flag: {spec!r}")
        expected[name] = int(count)
    return reports, expected


def render(result: dict) -> str:
    lines = ["CoverWhy migration (dry run): "
             + ("fully translated" if result["exit_code"] == 0 else
                "nothing runnable" if result["config"] is None else "translated with unsupported items")]
    for item in result["diagnostics"]:
        lines.append(f"  {item['level'].upper():<12} {item['path']}: {item['message']}")
    lines = [coverwhy._printable(line) for line in lines]
    if result["config"] is None:
        lines.append("No coverwhy.json is suggested.")
    else:
        lines.append("Suggested coverwhy.json (keep it at the repository root; list every report Codecov received):")
        # ensure_ascii keeps the JSON free of control characters.
        lines.append(_config_text(result["config"]))
    return "\n".join(lines)


def _config_text(config: dict) -> str:
    return json.dumps(config, indent=2, sort_keys=True).replace("##[", "#\\u0023[")


def _run(args: argparse.Namespace) -> int:
    reports, expected = _reports(args.flag_report, args.expected_reports)
    result = migrate(load_source(Path(args.config)), reports, expected, args.assert_no_partials)
    if args.write and result["config"] is not None:
        try:
            with open(args.write, "x", encoding="utf-8") as handle:
                handle.write(_config_text(result["config"]) + "\n")
        except FileExistsError:
            raise MigrationError(f"refusing to overwrite {args.write}") from None
    if args.json:
        print(json.dumps({"schema_version": 1, "tool": "coverwhy-migrate", **result}, indent=2,
                         sort_keys=True).replace("##[", "#\\u0023["))
    else:
        print(render(result))
    return result["exit_code"]


def _cli(argv: Optional[list] = None) -> int:
    class SafeParser(argparse.ArgumentParser):
        def error(self, message):
            super().error(coverwhy._printable(message))

    parser = SafeParser(
        prog="coverwhy-migrate",
        description="Translate codecov.yml into a suggested coverwhy.json, offline (dry run unless --write).",
        epilog="Exit 0: fully translated configuration (reports not inspected). "
               "1: unsupported or stricter items, or nothing runnable. 2: unusable input.")
    parser.add_argument("config", help="codecov.yml (YAML subset) or an equivalent JSON file")
    parser.add_argument("--flag-report", action="append", default=[], metavar="NAME=FORMAT:PATH",
                        help="a report of one flag; repeat for shards and flags. Formats: "
                             f"{', '.join(coverwhy_policy.FORMATS)}. For jacoco-grouped, review full "
                             "group-to-source path_fixes and declare expected_groups for inventory checks")
    parser.add_argument("--expected-reports", action="append", default=[], metavar="NAME=COUNT",
                        help="shard count, required when a report path is a glob")
    parser.add_argument("--assert-no-partials", action="store_true",
                        help="you state that no line-format report holds branch data")
    parser.add_argument("--write", metavar="FILE", help="also save the suggested config (never overwrites)")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args(argv)
    try:
        return _run(args)
    except (ValueError, OSError, UnicodeError) as error:
        print(f"coverwhy-migrate: error: {coverwhy._printable(error)}", file=sys.stderr)
        return 2


def main(argv: Optional[list] = None) -> int:
    coverwhy._escape_unprintable_output()
    return coverwhy._exit_code(lambda: _cli(argv), "coverwhy-migrate: error")


if __name__ == "__main__":
    sys.exit(main())
