"""Offline environment-drift evidence and explicit version compatibility checks.

Snapshot captures a small, safe runtime allowlist. Nothing enumerates installed
packages, environment variables, paths, hostnames, users, processes or IPs.
Saved descriptors are unverified evidence and comparisons are advisory only.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import suppress
import errno
import json
import locale
import os
import re
import stat
import struct
import sys
import warnings
from typing import Any, NoReturn, Optional, Sequence

from coverwhy_workspace.safeio import allowed, directory, validate_root

SCHEMA = "coverwhy-environment-v1"
DECLARED = "coverwhy-environment-declared-v1"
REQUIREMENTS = "coverwhy-environment-requirements-v1"
REPORT = "coverwhy-environment-review-v1"
MAX_BYTES = 256 * 1024
MAX_ALIASES = 64
MAX_REQUIREMENTS = 256
_ALIAS = re.compile(r"[a-z][a-z0-9._-]{0,39}\Z", re.ASCII)
_CREDENTIAL_NAME = re.compile(r"secret|credential|password|passwd|token|api[-_.]?key|private[-_.]?key", re.I)
_DIGEST = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
# Opaque version labels may be compared for exact spelling but not ordering.
# Deliberately forbid whitespace, slashes, URLs, arbitrary free text and labels
# that do not begin with an explicit numeric version.
_VERSION = re.compile(r"v?[0-9][A-Za-z0-9.+_-]{0,63}\Z", re.ASCII)
_NUM = r"(?:0|[1-9][0-9]{0,5})"
_ORDERED = re.compile(rf"v?({_NUM}(?:\.{_NUM}){{0,3}})(?:(a|b|rc|dev)({_NUM})|-(alpha|beta|rc|dev)\.({_NUM}))?\Z", re.ASCII)
_STAGE = {"dev": 0, "a": 1, "alpha": 1, "b": 2, "beta": 2, "rc": 3, "final": 4}
_OS = {"linux", "windows", "darwin", "freebsd", "openbsd", "netbsd", "aix", "sunos", "emscripten", "wasi"}
_ARCH = {"x86_64", "x86", "arm64", "arm", "ppc64le", "ppc64", "s390x", "riscv64", "wasm32", "wasm64"}
_IMPL = {"cpython", "pypy", "graalpy", "jython", "ironpython", "micropython", "rustpython"}
_PATH = {"posix", "windows"}
_ERRORS = {"strict", "surrogateescape", "surrogatepass", "replace", "backslashreplace"}
_ENCODINGS = {"utf-8", "utf-16", "utf-16-le", "utf-16-be", "utf-32", "utf-32-le", "utf-32-be", "ascii", "mbcs", "oem",
              "latin-1", "iso8859-1", "gb18030", "gbk", "gb2312", "big5", "shift-jis", "euc-jp", "euc-kr", "koi8-r", "koi8-u", "mac-roman"}
_ENCODINGS.update(f"cp{n}" for n in (37, 437, 500, 720, 737, 775, 850, 852, 855, 857, 858, 860, 861, 862, 863, 864, 865, 866,
                                     869, 874, 932, 949, 950, 1026, 1125, 1140, 1250, 1251, 1252, 1253, 1254, 1255, 1256, 1257, 1258))
_ENCODINGS.update(f"iso8859-{n}" for n in range(2, 17) if n != 12)
_LOCALE = re.compile(r"[a-z]{2,3}(?:_[A-Z]{2})?(?:\.[a-z0-9-]{1,16})?\Z", re.ASCII)
_BOOL_FLAGS = ("isolated", "ignore_environment", "no_site", "dont_write_bytecode", "dev_mode", "hash_randomization", "utf8_mode")
_FLAG_NAMES = (*_BOOL_FLAGS, "optimize")
_DECLARED_FIELDS = ("tools", "artifacts", "locks", "configs")
_RUNTIME_FIELDS = ("os_family", "interpreter_architecture", "pointer_bits", "byte_order", "path_style", "python_implementation", "python_version",
                   "filesystem_encoding", "filesystem_errors", "preferred_encoding", "stdout_encoding", "locale_ctype", "locale_numeric", "locale_time", "flags")
_LIMITS = [
    "These are saved descriptors, not authenticated measurements. No current host is queried during compare or check.",
    "An interpreter build target is not necessarily the physical machine architecture; path style does not establish filesystem case sensitivity.",
    "Declared tools, artifact digests and scope labels are user assertions. No resolver, package inspection, install, deployment or vulnerability checks run.",
    "Matching facts do not prove reproducibility or compatibility. A difference can guide reproduction, but never establishes the cause of a failure.",
    "All outcomes are advisory; an exit code is not a build or compatibility gate.",
]


class EnvironmentInputError(ValueError):
    """Private/curated invalid input message, never a raw parser error."""


def _encoding(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    text = value.lower().replace("_", "-")
    normalized = {"utf8": "utf-8", "utf16": "utf-16", "utf32": "utf-32", "us-ascii": "ascii", "ansi-x3.4-1968": "ascii",
                  "latin1": "latin-1", "iso-8859-1": "iso8859-1", "windows-1252": "cp1252", "cp65001": "utf-8"}.get(text, text)
    if re.fullmatch(r"iso-8859-[0-9]{1,2}", normalized):
        normalized = normalized.replace("iso-", "iso", 1)
    return normalized if normalized in _ENCODINGS else None


def _locale_fact(category: int) -> Optional[str]:
    # Query the process's CURRENT locale. Never use getdefaultlocale() or
    # setlocale(category, ""), which inspect ambient configuration / change it.
    try:
        raw = locale.setlocale(category)
        if raw in ("C", "POSIX"):
            return "C"
        if raw.lower() in ("c.utf-8", "c.utf8"):
            return "C.UTF-8"
        name, charset = locale.getlocale(category)
        if not name:
            return None
        match = re.fullmatch(r"([a-zA-Z]{2,3})(?:_([a-zA-Z]{2}))?", name, re.ASCII)
        norm = _encoding(charset)
        if not match or charset and norm is None:
            return None
        result = match[1].lower() + ("_" + match[2].upper() if match[2] else "")
        return result + ("." + norm if norm else "")
    except (locale.Error, ValueError, TypeError):
        return None


def _os_family(platform: str) -> Optional[str]:
    if platform in ("win32", "cygwin", "msys"):
        return "windows"
    for name in _OS - {"windows"}:
        if platform == name or platform.startswith(name) and platform[len(name):].isdigit():
            return name
    return None


def _build_architecture(tag: Any) -> Optional[str]:
    # The allowlisted interpreter build/ABI tag does not read uname or
    # platform.machine(), which may consult hostname-bearing host APIs.
    if not isinstance(tag, str):
        return None
    low = tag.lower()
    if low in ("win-amd64", "win64-amd64"):
        return "x86_64"
    if low in ("win32", "win-x86"):
        return "x86"
    if low == "win-arm64":
        return "arm64"
    for prefix, result in (("x86_64", "x86_64"), ("amd64", "x86_64"), ("aarch64", "arm64"), ("arm64", "arm64"),
                           ("i386", "x86"), ("i486", "x86"), ("i586", "x86"), ("i686", "x86"), ("x86", "x86"),
                           ("armv7l", "arm"), ("arm", "arm"), ("ppc64le", "ppc64le"), ("powerpc64le", "ppc64le"),
                           ("ppc64", "ppc64"), ("powerpc64", "ppc64"), ("s390x", "s390x"), ("riscv64", "riscv64"),
                           ("wasm32", "wasm32"), ("wasm64", "wasm64")):
        if low == prefix or low.startswith(prefix + "-"):
            return result
    return None


def _bool_flag(name: str) -> Optional[bool]:
    bit = getattr(sys.flags, name, None)
    return bool(bit) if type(bit) in (bool, int) and bit in (0, 1) else None


def _runtime_version() -> str:
    info = sys.version_info
    suffix = {"alpha": "a", "beta": "b", "candidate": "rc", "final": ""}.get(info.releaselevel)
    if suffix is None:
        # Unknown release level cannot be expressed as a known numeric stage.
        return f"{info.major}.{info.minor}.{info.micro}-unknown"
    return f"{info.major}.{info.minor}.{info.micro}" + (suffix + str(info.serial) if suffix else "")


def capture_runtime() -> dict[str, Any]:
    """Explicit small stdlib allowlist, no env or host enumeration."""
    implementation = getattr(sys.implementation, "name", None)
    try:
        # This is the effective preferred encoding, including Python UTF-8
        # mode, on all supported versions. Passing False avoids setlocale.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            preferred = locale.getpreferredencoding(False)
    except (ValueError, locale.Error):
        preferred = None
    flags = {name: _bool_flag(name) for name in _BOOL_FLAGS}
    opt = getattr(sys.flags, "optimize", None)
    return {
        "os_family": _os_family(sys.platform),
        "interpreter_architecture": _build_architecture(getattr(sys.implementation, "_multiarch", None)),
        "pointer_bits": struct.calcsize("P") * 8,
        "byte_order": sys.byteorder if sys.byteorder in ("little", "big") else None,
        "path_style": "windows" if os.name == "nt" else "posix" if os.name == "posix" else None,
        "python_implementation": implementation if implementation in _IMPL else None,
        "python_version": _runtime_version(),
        "filesystem_encoding": _encoding(sys.getfilesystemencoding()),
        "filesystem_errors": sys.getfilesystemencodeerrors() if sys.getfilesystemencodeerrors() in _ERRORS else None,
        "preferred_encoding": _encoding(preferred),
        "stdout_encoding": _encoding(getattr(sys.stdout, "encoding", None)),
        "locale_ctype": _locale_fact(locale.LC_CTYPE),
        "locale_numeric": _locale_fact(locale.LC_NUMERIC),
        "locale_time": _locale_fact(locale.LC_TIME),
        "flags": {**flags, "optimize": opt if type(opt) is int and 0 <= opt <= 2 else None},
    }


def _alias(value: Any) -> str:
    if not isinstance(value, str) or not _ALIAS.fullmatch(value) or _CREDENTIAL_NAME.search(value):
        raise EnvironmentInputError("use short portable aliases/labels, not paths, credentials or free text")
    return value


def _version(value: Any) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str) or not _VERSION.fullmatch(value) or _CREDENTIAL_NAME.search(value):
        raise EnvironmentInputError("version must be a bounded numeric-leading version label or null")
    return value


def _ordered(value: Optional[str]) -> Optional[tuple[int, ...]]:
    if value is None:
        return None
    match = _ORDERED.fullmatch(value)
    if not match:
        return None
    parts = tuple(int(n) for n in match[1].split("."))
    release = parts + (0,) * (4 - len(parts))
    stage = match[2] or match[4] or "final"
    serial = int(match[3] or match[5] or 0)
    return (*release, _STAGE[stage], serial)


def _digest(value: Any) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str) or not _DIGEST.fullmatch(value):
        raise EnvironmentInputError("artifact and lock evidence must be a full lowercase SHA-256 or null")
    return value


def _obj(value: Any, required: set[str], optional: Optional[set[str]] = None) -> dict[str, Any]:
    if not isinstance(value, dict) or not required <= value.keys() or value.keys() - required - (optional or set()):
        raise EnvironmentInputError("invalid or unsupported environment evidence schema")
    return value


def _enum(value: Any, values: set[str]) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str) or value not in values:
        raise EnvironmentInputError("recorded runtime category is unsupported; use a documented value or null")
    return value


def _locale_value(value: Any) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise EnvironmentInputError("invalid locale category")
    if value in ("C", "C.UTF-8"):
        return value
    if not _LOCALE.fullmatch(value) or "." in value and value.rsplit(".", 1)[1] not in _ENCODINGS:
        raise EnvironmentInputError("unsupported normalized locale category; use null if unknown")
    return value


def _bool_or_unknown(value: Any) -> Optional[bool]:
    if value is None or type(value) is bool:
        return value
    raise EnvironmentInputError("runtime flag must be true, false or null")


def _num_or_unknown(value: Any, allowed_values: set[int]) -> Optional[int]:
    if value is None or type(value) is int and value in allowed_values:
        return value
    raise EnvironmentInputError("runtime numeric category is unsupported")


def _validate_runtime(raw: Any) -> dict[str, Any]:
    doc = _obj(raw, set(_RUNTIME_FIELDS))
    flags = _obj(doc["flags"], set(_FLAG_NAMES))
    return {
        "os_family": _enum(doc["os_family"], _OS), "interpreter_architecture": _enum(doc["interpreter_architecture"], _ARCH),
        "pointer_bits": _num_or_unknown(doc["pointer_bits"], {16, 32, 64, 128}), "byte_order": _enum(doc["byte_order"], {"little", "big"}),
        "path_style": _enum(doc["path_style"], _PATH), "python_implementation": _enum(doc["python_implementation"], _IMPL),
        "python_version": _version(doc["python_version"]), "filesystem_encoding": _enum(doc["filesystem_encoding"], _ENCODINGS),
        "filesystem_errors": _enum(doc["filesystem_errors"], _ERRORS), "preferred_encoding": _enum(doc["preferred_encoding"], _ENCODINGS),
        "stdout_encoding": _enum(doc["stdout_encoding"], _ENCODINGS), "locale_ctype": _locale_value(doc["locale_ctype"]),
        "locale_numeric": _locale_value(doc["locale_numeric"]), "locale_time": _locale_value(doc["locale_time"]),
        "flags": {**{name: _bool_or_unknown(flags[name]) for name in _BOOL_FLAGS}, "optimize": _num_or_unknown(flags["optimize"], {0, 1, 2})},
    }


def _validate_declared(raw: Any) -> dict[str, Any]:
    doc = _obj(raw, {"schema"}, set(_DECLARED_FIELDS))
    if doc["schema"] != DECLARED:
        raise EnvironmentInputError("unsupported declared environment schema")
    result: dict[str, Any] = {"schema": DECLARED}
    for field in _DECLARED_FIELDS:
        values = doc.get(field, {})
        if not isinstance(values, dict) or len(values) > MAX_ALIASES:
            raise EnvironmentInputError("declared evidence map exceeds its alias budget")
        result[field] = {}
        for raw_alias, value in sorted(values.items()):
            alias = _alias(raw_alias)
            result[field][alias] = (_version(value) if field == "tools" else _alias(value) if field == "configs" and value is not None
                                    else None if field == "configs" else _digest(value))
    return result


def snapshot(declared: Any = None) -> dict[str, Any]:
    return {"schema": SCHEMA, "runtime": _validate_runtime(capture_runtime()),
            "declared": _validate_declared({"schema": DECLARED} if declared is None else declared)}


def _validate_descriptor(raw: Any) -> dict[str, Any]:
    doc = _obj(raw, {"schema", "runtime", "declared"})
    if doc["schema"] != SCHEMA:
        raise EnvironmentInputError("unsupported saved environment descriptor schema")
    return {"schema": SCHEMA, "runtime": _validate_runtime(doc["runtime"]), "declared": _validate_declared(doc["declared"])}


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise EnvironmentInputError("duplicate JSON object key")
        result[key] = value
    return result


def _integer(raw: str) -> int:
    if len(raw) > 7:
        raise EnvironmentInputError("JSON numeric token exceeds limit")
    return int(raw)


def _unsupported_number(_raw: str) -> NoReturn:
    raise EnvironmentInputError("floating-point and non-finite JSON values are unsupported")


def _load_json(path: str) -> Any:
    # Reuse the local regular-file/reparse/no-follow boundary from workspace
    # discovery. Inputs are explicit saved JSON files, no directory discovery.
    try:
        target = validate_root(path)
        if not allowed(target.name):
            raise EnvironmentInputError("select a local regular JSON file with a non-private name")
        with directory(target.parent) as folder:
            data = folder.read(target.name, folder.stat(target.name), MAX_BYTES)
        return json.loads(data.decode("utf-8-sig"), object_pairs_hook=_unique, parse_int=_integer,
                          parse_float=_unsupported_number, parse_constant=_unsupported_number)
    except EnvironmentInputError:
        raise
    except (OSError, ValueError, OverflowError, RecursionError):
        raise EnvironmentInputError("could not read a bounded, valid local JSON evidence file") from None


def _display_version(value: Optional[str]) -> Optional[str]:
    # Keep opaque user tool/version labels private in review output. Only
    # recognized bounded numeric forms are useful as a displayed version.
    return None if value is None else value if _ordered(value) is not None else "opaque-version"


def _state(left: Any, right: Any) -> str:
    return "unknown" if left is None or right is None else "same" if left == right else "changed"


def _direction(left: Optional[str], right: Optional[str]) -> str:
    a, b = _ordered(left), _ordered(right)
    if a is None or b is None:
        return "unknown"
    return "higher" if b > a else "lower" if b < a else "equal-numeric-order"


def _observed_row(field: str, left: Any, right: Any) -> dict[str, Any]:
    result = {"field": field, "evidence": "saved-runtime-record", "status": _state(left, right), "baseline": left, "candidate": right}
    if field == "python_version":
        result.update(baseline=_display_version(left), candidate=_display_version(right), direction=_direction(left, right))
    return result


def _declared_rows(field: str, left: dict[str, Any], right: dict[str, Any], local: bool) -> list[dict[str, Any]]:
    rows = []
    for index, alias in enumerate(sorted(set(left) | set(right)), 1):
        a, b = left.get(alias), right.get(alias)
        state = ("missing-baseline" if alias not in left else "missing-candidate" if alias not in right else _state(a, b))
        value = {"id": index, "kind": field, "evidence": "user-declared", "status": state}
        if local:
            value["alias"] = alias
        if field == "tools":
            value.update(baseline=_display_version(a), candidate=_display_version(b), direction=_direction(a, b))
        # Artifact/lock SHA and configuration labels are equality-only; never
        # expose raw values, even in local-view review output.
        rows.append(value)
    return rows


def _counts(rows: list[dict[str, Any]]) -> dict[str, int]:
    counter = Counter(row["status"] for row in rows)
    return {key: counter[key] for key in ("same", "changed", "unknown", "missing-baseline", "missing-candidate")}


def compare(base: Any, candidate: Any, *, local: bool = False) -> dict[str, Any]:
    left, right = _validate_descriptor(base), _validate_descriptor(candidate)
    a, b = left["runtime"], right["runtime"]
    observed = [_observed_row(key, a[key], b[key]) for key in _RUNTIME_FIELDS if key != "flags"]
    observed += [_observed_row("flag." + key, a["flags"][key], b["flags"][key]) for key in _FLAG_NAMES]
    declared = {field: _declared_rows(field, left["declared"][field], right["declared"][field], local) for field in _DECLARED_FIELDS}
    provenance = [r for field in ("artifacts", "locks", "configs") for r in declared[field]]
    # Empty provenance maps are unknown, not an equality assertion of all inputs.
    missing_categories = [field for field in ("artifacts", "locks", "configs") if not declared[field]]
    counts = {"runtime": _counts(observed), "tools": _counts(declared["tools"]), "provenance": _counts(provenance),
              "provenance_categories_not_declared": len(missing_categories)}
    review = []
    changed_runtime = {r["field"] for r in observed if r["status"] == "changed"}
    if changed_runtime & {"os_family", "interpreter_architecture", "pointer_bits", "byte_order", "path_style"}:
        review.append("Platform/build-target facts changed. Reproduce with the same runtime platform and file-path settings before blaming the code.")
    if changed_runtime & {"python_implementation", "python_version"} or any(r["status"] not in ("same", "unknown") for r in declared["tools"]):
        review.append("Interpreter or declared tool versions changed. Confirm exact toolchain compatibility and dependency requirements.")
    if changed_runtime & {"filesystem_encoding", "filesystem_errors", "preferred_encoding", "stdout_encoding", "locale_ctype", "locale_numeric", "locale_time"}:
        review.append("Encoding/locale facts changed. Check text decoding, output encoding, locale-sensitive formatting and tests.")
    if any(name.startswith("flag.") for name in changed_runtime):
        review.append("Runtime flags changed. Compare equivalent interpreter invocation, optimization, isolation and UTF-8 mode.")
    if any(r["status"] != "same" for r in provenance) or missing_categories:
        review.append("Artifact, lock or configuration evidence differs or is absent. Confirm the same immutable inputs and declared test/build scope.")
    if any(r["status"] == "unknown" for r in observed + declared["tools"]) or not declared["tools"]:
        review.append("Some runtime or tool facts are unknown or not supplied; do not infer equality from missing evidence.")
    all_rows = observed + declared["tools"] + provenance
    drift = any(r["status"] in {"changed", "missing-baseline", "missing-candidate"} for r in all_rows)
    unknown = any(r["status"] == "unknown" for r in all_rows) or bool(missing_categories) or not declared["tools"]
    status = "recorded-drift" if drift else "inconclusive" if unknown else "no-recorded-drift"
    provenance_status = ("recorded-mismatch-or-missing" if any(r["status"] in {"changed", "missing-baseline", "missing-candidate"} for r in provenance)
                         else "inconclusive" if missing_categories or any(r["status"] == "unknown" for r in provenance)
                         else "matching-declared-facts")
    return {"schema": REPORT, "kind": "compare", "status": status, "advisory_only": True,
            "counts": counts, "runtime": observed, "declared": declared,
            "provenance_status": provenance_status,
            "missing_provenance_categories": missing_categories, "comparison_scope_proven": False,
            "review_reasons": review, "limitations": _LIMITS}


_VERSION_OPS = {"exact", "==", "!=", "<", "<=", ">", ">="}
_CATEGORY_TARGETS: dict[str, set[str]] = {"os_family": _OS, "interpreter_architecture": _ARCH, "python_implementation": _IMPL,
                                         "path_style": _PATH, "filesystem_encoding": _ENCODINGS, "preferred_encoding": _ENCODINGS}


def _validate_requirement(raw: Any) -> dict[str, Any]:
    doc = _obj(raw, {"target", "op", "value"}, {"alias"})
    target, op, value = doc["target"], doc["op"], doc["value"]
    if not isinstance(target, str) or not isinstance(op, str):
        raise EnvironmentInputError("unsupported requirement target or operator")
    if target in ("python", "tool"):
        if op not in _VERSION_OPS or value is None:
            raise EnvironmentInputError("unsupported version requirement; use an exact or numeric comparison")
        value = _version(value)
        if op != "exact" and _ordered(value) is None:
            raise EnvironmentInputError("numeric requirements need a documented numeric version, not an opaque version label")
    elif target in _CATEGORY_TARGETS:
        if op not in ("==", "!=") or value is None:
            raise EnvironmentInputError("category requirements support only == or != with a known value")
        value = _enum(value, _CATEGORY_TARGETS[target])
    else:
        raise EnvironmentInputError("unsupported requirement target")
    if target == "tool":
        alias = _alias(doc.get("alias"))
    elif "alias" in doc:
        raise EnvironmentInputError("only declared tool requirements use an alias")
    else:
        alias = None
    return {"target": target, "op": op, "value": value, "alias": alias}


def _relation(op: str, left: Optional[str], right: str, version: bool) -> str:
    if left is None:
        return "unknown"
    if not version or op == "exact":
        match = left == right
        return "met" if (not match if op == "!=" else match) else "not-met"
    a, b = _ordered(left), _ordered(right)
    if a is None or b is None:
        return "unknown"
    # A deliberately specified numeric comparison, not a PEP 440/npm resolver.
    okay = {"==": a == b, "!=": a != b, "<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]
    return "met" if okay else "not-met"


def check(descriptor: Any, raw_requirements: Any, *, local: bool = False) -> dict[str, Any]:
    env = _validate_descriptor(descriptor)
    req = _obj(raw_requirements, {"schema", "requirements"})
    if req["schema"] != REQUIREMENTS or not isinstance(req["requirements"], list) or not 1 <= len(req["requirements"]) <= MAX_REQUIREMENTS:
        raise EnvironmentInputError("requirements must be a bounded nonempty list of explicit supported predicates")
    rows = []
    seen = set()
    for i, raw in enumerate(req["requirements"], 1):
        rule = _validate_requirement(raw)
        target, op, value, alias = (rule[x] for x in ("target", "op", "value", "alias"))
        unique = (target, op, value, alias)
        if unique in seen:
            raise EnvironmentInputError("duplicate requirement predicate")
        seen.add(unique)
        version = target in ("python", "tool")
        actual = env["declared"]["tools"].get(alias) if target == "tool" else env["runtime"]["python_version" if target == "python" else target]
        status = _relation(op, actual, value, version)
        row = {"id": i, "target": target, "operator": op, "status": status,
               "evidence": "user-declared" if target == "tool" else "saved-runtime-record",
               "recorded": _display_version(actual) if version else actual,
               "required": _display_version(value) if version else value}
        if local and alias is not None:
            row["alias"] = alias
        rows.append(row)
    counter = Counter(row["status"] for row in rows)
    counts = {key: counter[key] for key in ("met", "not-met", "unknown")}
    status = "recorded-requirement-mismatch" if counts["not-met"] else "inconclusive" if counts["unknown"] else "recorded-requirements-met"
    review = ["Predicates are explicitly supplied numeric/equality checks, not package resolver or runtime compatibility guarantees."]
    if counts["not-met"]:
        review.append("At least one recorded value does not meet its declared predicate. Reproduce with matching declared requirements before debugging code.")
    if counts["unknown"]:
        review.append("Some required facts are missing or have unsupported numeric ordering. Record an explicit supported version rather than guessing.")
    if any(row["evidence"] == "user-declared" for row in rows):
        review.append("Tool version results compare user assertions only; the tool was not executed or inspected.")
    return {"schema": REPORT, "kind": "check", "status": status, "advisory_only": True,
            "counts": counts, "requirements": rows, "review_reasons": review, "limitations": _LIMITS}


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        super().error("invalid environment evidence arguments; review --help")


def _parser() -> _Parser:
    p = _Parser(prog="coverwhy-environment", description=__doc__, allow_abbrev=False)
    sub = p.add_subparsers(dest="action", required=True)
    take = sub.add_parser("snapshot", help="emit safe local runtime facts as a private JSON descriptor")
    take.add_argument("--declared", help="explicit saved JSON manifest of asserted tool and provenance facts")
    diff = sub.add_parser("compare", help="compare two explicitly saved descriptors; do not query this host")
    diff.add_argument("baseline"); diff.add_argument("candidate")
    req = sub.add_parser("check", help="evaluate explicit numeric/category predicates against one saved descriptor")
    req.add_argument("descriptor"); req.add_argument("requirements")
    for action in (diff, req):
        action.add_argument("--json", action="store_true")
        action.add_argument("--local-view", action="store_true", help="show declared private aliases (never digest or config values)")
    return p


def _render(result: dict[str, Any]) -> str:
    lines = ["Environment evidence: " + result["status"] + " (advisory only)",
             "Recorded counts: " + json.dumps(result["counts"], ensure_ascii=True, sort_keys=True)]
    rows = (result["runtime"] + [row for group in result["declared"].values() for row in group]
            if result["kind"] == "compare" else result["requirements"])
    observed = [r for r in rows if r["status"] not in ("same", "met")]
    for row in observed[:20]:
        lines.append("Review: " + json.dumps(row, ensure_ascii=True, sort_keys=True))
    if len(observed) > 20:
        lines.append(f"{len(observed) - 20} more review rows; use --json for the full bounded evidence.")
    lines += ["Next: " + text for text in result["review_reasons"]]
    lines.append("Limits: " + " ".join(result["limitations"]))
    return "\n".join(lines)


def _quarantine_stdout() -> None:
    prior = sys.stdout
    with suppress(OSError, ValueError):
        sink = open(os.devnull, "w", encoding="utf-8")
        with suppress(AttributeError, OSError, ValueError):
            os.dup2(sink.fileno(), prior.fileno())
        with suppress(OSError, ValueError):
            prior.flush()
        sys.stdout = sink
        if sys.__stdout__ is prior:
            sys.__stdout__ = sink  # type: ignore[misc]  # keep a functioning replacement through shutdown
        with suppress(OSError, ValueError):
            prior.close()


def _emit(output: str, status: int) -> int:
    pipe = False
    with suppress(AttributeError, OSError, ValueError):
        pipe = stat.S_ISFIFO(os.fstat(sys.stdout.fileno()).st_mode)
    try:
        print(output, flush=True)
    except OSError as error:
        _quarantine_stdout()
        if not (isinstance(error, BrokenPipeError) or error.errno == errno.EPIPE or os.name == "nt" and pipe and (
                error.errno == errno.EINVAL or getattr(error, "winerror", None) in (109, 232, 233))):
            with suppress(OSError, ValueError):
                print("Environment evidence: could not write output.", file=sys.stderr, flush=True)
            return 2
    return status


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.action == "snapshot":
            result = snapshot(_validate_declared(_load_json(args.declared)) if args.declared else None)
        elif args.action == "compare":
            result = compare(_load_json(args.baseline), _load_json(args.candidate), local=args.local_view)
        else:
            result = check(_load_json(args.descriptor), _load_json(args.requirements), local=args.local_view)
    except EnvironmentInputError as error:
        result = {"schema": REPORT, "kind": args.action, "status": "invalid-input", "advisory_only": True, "error": str(error)}
        return _emit(json.dumps(result, ensure_ascii=True, sort_keys=True), 2)
    return _emit(json.dumps(result, ensure_ascii=True, sort_keys=True, indent=2) if args.action == "snapshot" or args.json else _render(result), 0)


if __name__ == "__main__":
    raise SystemExit(main())
