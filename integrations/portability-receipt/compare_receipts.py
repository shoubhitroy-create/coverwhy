#!/usr/bin/env python3
"""Compare three explicit saved local provider outputs, without executing CI."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
from typing import Any

PROVIDERS = {"buildkite", "gitlab-ci", "jenkins"}
VERSION = "0.8.0"
WHEEL = "e9fa8fd8c50bc62f0ee829223977741e0d1ae0476a1bc7d386c21da51388c40b"
STATUS_FIELDS = {"schema", "provider", "coverwhy_version", "wheel_sha256", "report_kind", "mode", "format",
                 "native_exit_code", "coverage_exit_code", "junit_exit_code", "diagnostic_status",
                 "effective_exit_code", "baseline_ref", "errors"}
DIAGNOSTICS = {"ok", "coverage_failed", "junit_failed", "coverage_error", "junit_error",
               "missing_artifact", "invalid_input"}
KINDS = {"coverage", "junit", "both"}
MODES = {"advisory", "strict"}
FORMATS = {"auto", "go", "coverage-py", "lcov", "cobertura", "jacoco", "clover"}
MAX_STATUS = 64 * 1024
MAX_JSON = 4 * 1024 * 1024


class Invalid(ValueError):
    """Fixed privacy-safe reason."""


def require(ok: bool, reason: str) -> None:
    if not ok:
        raise Invalid(reason)


def pairs(items: list[tuple[str, Any]]) -> dict:
    out: dict = {}
    for k, v in items:
        require(k not in out, "duplicate_json_key")
        out[k] = v
    return out


def bad_constant(_: str) -> Any:
    raise Invalid("invalid_json")


def canonical(value: Any) -> bytes:
    try:
        return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")
    except (ValueError, TypeError, OverflowError, RecursionError):
        raise Invalid("invalid_json") from None


def strict_json(data: bytes) -> dict:
    try:
        value = json.loads(data.decode("utf-8"), object_pairs_hook=pairs, parse_constant=bad_constant)
    except Invalid:
        raise
    except (ValueError, UnicodeError, OverflowError, RecursionError):
        raise Invalid("invalid_json") from None
    require(type(value) is dict, "invalid_json")
    return value


def same_inode(a: os.stat_result, b: os.stat_result) -> bool:
    return (a.st_dev, a.st_ino, a.st_mode, a.st_size, a.st_mtime_ns, a.st_ctime_ns) == (
        b.st_dev, b.st_ino, b.st_mode, b.st_size, b.st_mtime_ns, b.st_ctime_ns)


def read_member(directory: Path, name: str, limit: int, *, required: bool) -> bytes | None:
    path = directory / name
    try:
        before = path.lstat()
    except FileNotFoundError:
        require(not required, "required_artifact_missing")
        return None
    except OSError:
        raise Invalid("unreadable_artifact") from None
    require(stat.S_ISREG(before.st_mode) and before.st_nlink == 1, "unsafe_artifact_type")
    require(0 <= before.st_size <= limit, "artifact_size_limit")
    # Do not follow links or block on substituted FIFOs; compare stable file
    # identity/size/timestamps before, during and after the bounded read.
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
        with os.fdopen(fd, "rb") as f:
            current = os.fstat(f.fileno())
            require(same_inode(before, current) and stat.S_ISREG(current.st_mode), "artifact_changed")
            data = f.read(limit + 1)
            require(len(data) == before.st_size and len(data) <= limit
                    and same_inode(current, os.fstat(f.fileno())), "artifact_changed")
        require(same_inode(before, path.lstat()), "artifact_changed")
    except Invalid:
        raise
    except OSError:
        raise Invalid("unreadable_artifact") from None
    return data


def positive_dir(path: Path) -> Path:
    try:
        lexical = path.absolute()
        real = lexical.resolve(strict=True)
        require(real == lexical and real.is_dir(), "unsafe_artifact_directory")
    except Invalid:
        raise
    except (OSError, RuntimeError):
        raise Invalid("unsafe_artifact_directory") from None
    return real


def is_exit(value: Any, nullable: bool = False) -> bool:
    return (nullable and value is None) or (type(value) is int and 0 <= value <= 255)


def count_pair(value: Any) -> bool:
    return (type(value) is list and len(value) == 2 and all(type(x) is int for x in value)
            and 0 <= value[0] <= value[1])


def junit_summary(value: Any) -> bool:
    keys = ("tests", "passed", "failed", "errors", "skipped", "unknown")
    return (type(value) is dict and all(type(value.get(k)) is int and value[k] >= 0 for k in keys)
            and value["tests"] == sum(value[k] for k in keys[1:]))


def expected_outcome(status: dict) -> int:
    native = status["native_exit_code"]
    if native:
        return native
    if status["diagnostic_status"] in ("invalid_input", "missing_artifact", "coverage_error", "junit_error"):
        return 2
    if status["mode"] == "strict" and any(status[k] not in (None, 0) for k in ("coverage_exit_code", "junit_exit_code")):
        return 1
    return 0


def read_status(directory: Path) -> dict:
    raw = read_member(directory, "status.json", MAX_STATUS, required=True)
    assert raw is not None
    return parse_status(raw)


def parse_status(raw: bytes) -> dict:
    """Validate already-pinned exact status bytes without reading them again."""
    require(len(raw) <= MAX_STATUS, "artifact_size_limit")
    s = strict_json(raw)
    require(set(s) == STATUS_FIELDS and s["schema"] == "coverwhy-provider-status-v1", "status_schema")
    require(type(s["provider"]) is str and s["provider"] in PROVIDERS, "unsupported_provider")
    require(s["coverwhy_version"] == VERSION and s["wheel_sha256"] == WHEEL, "unpinned_provider_release")
    require(type(s["report_kind"]) is str and s["report_kind"] in KINDS
            and type(s["mode"]) is str and s["mode"] in MODES
            and type(s["format"]) is str and s["format"] in FORMATS
            and type(s["diagnostic_status"]) is str and s["diagnostic_status"] in DIAGNOSTICS, "status_schema")
    require(is_exit(s["native_exit_code"]) and is_exit(s["effective_exit_code"])
            and is_exit(s["coverage_exit_code"], True) and is_exit(s["junit_exit_code"], True), "invalid_status_exit")
    require(type(s["baseline_ref"]) is str and len(s["baseline_ref"]) <= 4096
            and type(s["errors"]) is list and all(type(x) is str for x in s["errors"]), "status_schema")
    diag = s["diagnostic_status"]
    cov, junit = s["coverage_exit_code"], s["junit_exit_code"]
    if diag in ("invalid_input", "missing_artifact"):
        require(cov is None and junit is None, "contradictory_status")
    else:
        require((cov is not None) == (s["report_kind"] in ("coverage", "both"))
                and (junit is not None) == (s["report_kind"] in ("junit", "both")), "contradictory_status")
        actual = ("coverage_error" if cov is not None and cov >= 2 else
                  "junit_error" if junit is not None and junit >= 2 else
                  "coverage_failed" if cov == 1 else "junit_failed" if junit == 1 else "ok")
        require(diag == actual, "contradictory_status")
    require(s["effective_exit_code"] == expected_outcome(s), "contradictory_status_exit")
    return s


def family(directory: Path, status: dict, which: str) -> tuple[str, str | None]:
    rc = status[which + "_exit_code"]
    name = which + ".json"
    available = rc in (0, 1)
    raw = read_member(directory, name, MAX_JSON, required=available)
    if rc is None:
        # A missing/invalid preflight (or unselected family) must not acquire
        # apparently successful evidence from a previous reused output dir.
        require(raw is None, "unexpected_diagnostic_artifact")
        return "not_produced", None
    if not available:
        # Failed CLI may create a zero-byte stdout file. Do not interpret a
        # nonempty failed stdout stream as either valid or missing evidence.
        require(raw in (None, b""), "nonempty_failed_diagnostic_artifact")
        return "unavailable", None
    assert raw is not None
    j = strict_json(raw)
    if which == "coverage":
        require(count_pair(j.get("before")) and count_pair(j.get("after"))
                and type(j.get("scope_changed")) is bool and type(j.get("format")) is str
                and j["format"] in FORMATS - {"auto"} and type(j.get("unit")) is str
                and bool(j["unit"]), "invalid_coverage_artifact")
        require(status["format"] == "auto" or j["format"] == status["format"], "format_mismatch")
    else:
        require(j.get("schema") == "coverwhy.tests.compare" and type(j.get("schema_version")) is int
                and j["schema_version"] == 1 and junit_summary(j.get("before")) and junit_summary(j.get("after"))
                and type(j.get("counts")) is dict and type(j.get("status")) is str, "invalid_junit_artifact")
    # Compare entire valid decoded JSON, not a selected percentage. Keep
    # the content-derived digest strictly local to process memory.
    return "observed", hashlib.sha256(canonical(j)).hexdigest()


def compare(dirs: list[Path]) -> dict:
    require(len(dirs) == 3, "three_directories_required")
    roots = [positive_dir(d) for d in dirs]
    require(len({(p.stat().st_dev, p.stat().st_ino) for p in roots}) == 3, "duplicate_artifact_directory")
    records: dict[str, tuple[dict, dict[str, tuple[str, str | None]]]] = {}
    for d in roots:
        s = read_status(d)
        require(s["provider"] not in records, "duplicate_provider")
        records[s["provider"]] = (s, {n: family(d, s, n) for n in ("coverage", "junit")})
    require(set(records) == PROVIDERS, "provider_set_mismatch")
    order = sorted(records)
    first, first_diagnostics = records[order[0]]
    status_fields = ("report_kind", "mode", "format", "native_exit_code", "coverage_exit_code", "junit_exit_code",
                     "diagnostic_status", "effective_exit_code")
    differences: set[str] = set()
    for provider in order[1:]:
        s, reports = records[provider]
        differences.update(k for k in status_fields if s[k] != first[k])
        if s["baseline_ref"] != first["baseline_ref"]:
            differences.add("baseline_metadata")
        if len(s["errors"]) != len(first["errors"]):
            differences.add("error_count")
        differences.update(n + "_diagnostic" for n in ("coverage", "junit") if reports[n] != first_diagnostics[n])
    matched = not differences
    outcome = ("different" if not matched else
               "equivalent_unavailable_diagnostics" if first["diagnostic_status"] in
               ("invalid_input", "missing_artifact", "coverage_error", "junit_error")
               else "equivalent_observed_diagnostics")
    exit_code = first["effective_exit_code"] if matched else 1
    return {
        "schema": "coverwhy-provider-portability-v1", "status": outcome, "equivalent": matched,
        "caller_confirmed_comparable_scope": True, "provenance_verified": False,
        "hosted_provider_verified": False, "coverwhy_version": VERSION, "pinned_wheel_sha256": WHEEL,
        "providers": [
            {"provider": provider, **{k: records[provider][0][k] for k in status_fields},
             "error_count": len(records[provider][0]["errors"]),
             "artifact_states": {n: records[provider][1][n][0] for n in ("coverage", "junit")}}
            for provider in order
        ],
        "difference_fields": sorted(differences),
        "shared_effective_exit_code": first["effective_exit_code"] if matched else None,
        "exit_code": exit_code,
    }


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--artifact-dir", type=Path, action="append", required=True, help="one explicit local saved output directory per provider (exactly three)")
    p.add_argument("--confirm-comparable", action="store_true", help="caller asserts same run scope, equivalent input reports and producer settings")
    a = p.parse_args()
    try:
        require(a.confirm_comparable, "comparable_scope_required")
        result = compare(a.artifact_dir)
    except Invalid as error:
        result = {"schema": "coverwhy-provider-portability-v1", "status": "invalid_evidence",
                  "equivalent": False, "reason": str(error), "exit_code": 2}
    except (TypeError, ValueError, OSError, RuntimeError, OverflowError):
        result = {"schema": "coverwhy-provider-portability-v1", "status": "invalid_evidence",
                  "equivalent": False, "reason": "invalid_evidence", "exit_code": 2}
    try:
        print(json.dumps(result, sort_keys=True, ensure_ascii=True))
    except (OSError, BrokenPipeError):
        return 2
    return result["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
