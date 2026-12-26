"""Conservative termination, retry and resource evidence from one saved CI log."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from typing import Any, Optional, Sequence

from log_input import LogInputError, MAX_LINES, read_log

MAX_RECORDS = 128
MAX_LINE_CHARS = 4096
MAX_RETRY_GROUPS = 32
MAX_ATTEMPTS = 100
MAX_GROUP_DEPTH = 64
_CODE = r"(-?[0-9]{1,10}|0[xX][0-9a-fA-F]{1,8})"
_STAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|[+-]\d{2}:\d{2})[ \t]+", re.ASCII)
_EXIT = (
    ("github_process", re.compile(r"(?:##\[error\]|Error: )?Process completed with exit code " + _CODE + r"\.?")),
    ("gitlab_job", re.compile(r"ERROR: Job failed: exit (?:code|status) " + _CODE + r"\.?")),
    ("azure_powershell", re.compile(r"(?:##\[error\])?PowerShell exited with code '" + _CODE + r"'\.?")),
    ("azure_bash", re.compile(r"(?:##\[error\])?Bash exited with code '" + _CODE + r"'\.?")),
    ("gnu_time", re.compile(r"Command exited with non-zero status " + _CODE)),
    ("gnu_time", re.compile(r"Exit status: " + _CODE)),
)
_SIGNAL_NUMBERS = {2: "SIGINT", 6: "SIGABRT", 9: "SIGKILL", 11: "SIGSEGV", 13: "SIGPIPE", 15: "SIGTERM"}
_SIGNAL_WORDS = {"Killed": "SIGKILL", "Terminated": "SIGTERM", "Interrupt": "SIGINT",
                 "Segmentation fault": "SIGSEGV", "Aborted": "SIGABRT", "Broken pipe": "SIGPIPE"}
_GNU_SIGNAL = re.compile(r"Command terminated by signal ([0-9]{1,3})")
_SHELL_SIGNAL = re.compile(
    r"(?:/(?:usr/)?bin/)?(?:bash|sh|dash): line [0-9]{1,9}:\s+[0-9]{1,10}\s+"
    r"(Killed|Terminated|Interrupt|Segmentation fault|Aborted|Broken pipe)(?: \(core dumped\))?(?:[ \t]+.*)?"
)
_WIN_CODE = {
    0xC0000005: "STATUS_ACCESS_VIOLATION", 0xC000013A: "STATUS_CONTROL_C_EXIT",
    0xC000001D: "STATUS_ILLEGAL_INSTRUCTION", 0xC0000094: "STATUS_INTEGER_DIVIDE_BY_ZERO",
    0xC00000FD: "STATUS_STACK_OVERFLOW", 0xC000012D: "STATUS_COMMITMENT_LIMIT",
}
_WINDOWS = re.compile(r"(?:Microsoft )?Windows(?: Server)? (?:[0-9]{4}|[0-9]{1,2})(?: .{1,60})?")
_OTHER_OS = re.compile(r"(?:Ubuntu(?: Linux)?|Debian(?: GNU/Linux)?|macOS|Alpine Linux|Linux)(?: .{1,60})?")
_TIMEOUT = (
    re.compile(r"(?:##\[error\]|Error: )?(?:The job has exceeded the maximum execution time of |The job running on runner .{1,200} has exceeded the maximum execution time of )[0-9]{1,7}(?: minutes|h[0-9]{1,2}m[0-9]{1,2}s|m[0-9]{1,2}s|s)\.?"),
    re.compile(r"(?:ERROR: )?Job failed: execution took longer than [0-9]{1,7}(?:[hms][0-9]{1,7}){0,2}[hms]"),
)
_CANCEL = (
    re.compile(r"(?:##\[error\]|Error: )?The operation was cancel(?:l)?ed\.?"),
    re.compile(r"(?:##\[error\]|Error: )?The job was cancel(?:l)?ed\.?"),
    re.compile(r"ERROR: Job cancel(?:l)?ed"),
)
_RESOURCE = (
    ("disk_full", re.compile(r"(?:OSError: \[Errno 28\] |System\.IO\.IOException: )No space left on device(?:\b.*)?")),
    ("disk_full", re.compile(r"(?:npm (?:ERR!|error) code ENOSPC|(?:write|tar|cp): .{1,2000}No space left on device)")),
    ("memory_allocation_failure", re.compile(r"(?:MemoryError|java\.lang\.OutOfMemoryError)(?::.*)?")),
    ("memory_allocation_failure", re.compile(r"FATAL ERROR: .{1,180}heap out of memory(?:\b.*)?")),
    ("memory_allocation_failure", re.compile(r"(?:fatal error: runtime: out of memory|OSError: \[Errno 12\] Cannot allocate memory(?:\b.*)?)")),
    ("oom_kill_marker", re.compile(r"(?:\[[ 0-9.]{1,40}\]\s+)?(?:Out of memory: Killed process|Memory cgroup out of memory: Killed process)\s+[0-9]{1,10}(?:\b.*)?")),
    ("oom_kill_marker", re.compile(r"(?:Reason: +|reason: +)?OOMKilled")),
)
_RETRY_GROUP = re.compile(r"##\[group\]Attempt ([1-9][0-9]{0,2})")
_RETRY_FAILED = re.compile(r"(?:##\[warning\]|Warning: )?Attempt ([1-9][0-9]{0,2}) failed\. Reason: .{1,4000}")
_RETRY_SUCCESS = re.compile(r"Command completed after ([1-9][0-9]{0,2}) attempt\(s\)\.")
_FINAL_FAILED = re.compile(r"(?:##\[error\]|##\[warning\]|Error: |Warning: )?Final attempt failed\. .{1,4000}")
_LIMIT = ("Printed records are evidence, not authenticated job results. A nonzero exit alone does not "
          "prove a signal, timeout, cancellation or OOM. Different commands may emit conflicting "
          "statuses; the last record need not represent the job. A retry may run a different command. "
          "Absence of evidence does not establish success, absence of resource problems, or test flakiness.")
_PRIVACY = "No log text, command lines or paths are reproduced. Review line numbers, numeric codes and observations before sharing."


def _body(line: str) -> str:
    return _STAMP.sub("", line.strip()).strip()


def _parse_code(s: str) -> Optional[int]:
    n = int(s, 16 if s.lower().startswith("0x") else 10)
    # Exit code reports usually use a signed int32 or unsigned DWORD.
    return n if -(1 << 31) <= n <= (1 << 32) - 1 else None


def _termination(body: str, windows: bool) -> Optional[dict[str, Any]]:
    for origin, pattern in _EXIT:
        m = pattern.fullmatch(body)
        if not m:
            continue
        code = _parse_code(m[1])
        if code is None or (not code and origin == "gitlab_job"):
            return None
        if origin == "gnu_time" and "non-zero" in body and not code:
            return None
        status = "nonzero_exit" if code else "zero_exit"
        item: dict[str, Any] = {"kind": status, "source": origin, "code": code}
        if windows and origin in ("github_process", "azure_powershell") and (code & 0xffffffff) in _WIN_CODE:
            item["possible_windows_status"] = _WIN_CODE[code & 0xffffffff]
        # Numeric exit codes are kept as printed, never turned into Unix signals.
        return item
    m = _GNU_SIGNAL.fullmatch(body)
    if m:
        number = int(m[1])
        if 1 <= number <= 127:
            return {"kind": "signal_termination", "source": "gnu_time", "signal_number": number,
                    "common_unix_name": _SIGNAL_NUMBERS.get(number)}
    m = _SHELL_SIGNAL.fullmatch(body)
    if m:
        return {"kind": "signal_termination", "source": "unix_shell", "signal_name": _SIGNAL_WORDS[m[1]]}
    for pattern in _TIMEOUT:
        if pattern.fullmatch(body):
            return {"kind": "timeout", "source": "runner_message"}
    for pattern in _CANCEL:
        if pattern.fullmatch(body):
            return {"kind": "cancellation", "source": "runner_message"}
    if body == "Job succeeded":
        return {"kind": "job_success_marker", "source": "gitlab_job"}
    return None


def analyze_run_failure(lines: list[str], *, partial: bool = False) -> dict[str, Any]:
    """Analyze normalized lines from one job; do not use this result as a CI gate.

    Attempt sequences are recognized from rendered nick-fields/retry groups and
    explicit outcomes, never from ordinary failed/successful commands alone.
    Unknown or truncated lines cannot prove absence of evidence.
    """
    records: list[dict[str, Any]] = []
    resources: list[dict[str, Any]] = []
    retries: list[dict[str, Any]] = []
    outcome_counts: dict[str, int] = {}
    resource_counts: dict[str, int] = {}
    retry_count = 0
    skipped = max(0, len(lines) - MAX_LINES)
    os_scope = False
    os_candidates: set[str] = set()
    os_seen: set[str] = set()
    os_lines: list[int] = []
    os_ambiguous = False
    group_stack: list[Optional[int]] = []
    group_overflow = 0
    active_retry: Optional[dict[str, Any]] = None
    attempt: Optional[dict[str, Any]] = None

    def retain_retry() -> None:
        nonlocal active_retry, attempt, retry_count
        if active_retry is None:
            return
        attempts = active_retry["attempts"]
        first = attempts[0] if attempts and attempts[0]["attempt"] == 1 else None
        active_retry["initial_observed"] = first["outcome"] if first else "unknown"
        final = active_retry.get("explicit_final", "unknown")
        active_retry["final_observed"] = final if not active_retry["ambiguous"] else "unknown"
        active_retry["status"] = "observed_final" if active_retry["final_observed"] != "unknown" else "incomplete_or_ambiguous"
        retry_count += 1
        if len(retries) < MAX_RETRY_GROUPS:
            retries.append(active_retry)
        active_retry, attempt = None, None

    def assign_attempt(outcome: str, line_no: int) -> None:
        if attempt is None or active_retry is None:
            return
        if attempt["outcome"] not in ("unknown", outcome):
            active_retry["ambiguous"] = True
            attempt["outcome"] = "ambiguous"
            return
        attempt["outcome"] = outcome
        attempt["outcome_line"] = line_no

    for line_no, line in enumerate(lines[:MAX_LINES], 1):
        if len(line) > MAX_LINE_CHARS:
            skipped += 1
            if active_retry is not None:
                active_retry["ambiguous"] = True
            continue
        body = _body(line)
        if body == "##[group]Operating System":
            if os_scope:
                os_ambiguous = True
            os_scope = True
            os_candidates.clear()
        elif os_scope:
            if body == "##[endgroup]":
                os_scope = False
                if len(os_candidates) != 1:
                    os_ambiguous = True
                else:
                    os_seen.update(os_candidates)
                    if len(os_lines) < 8:
                        os_lines.append(line_no)
            elif _WINDOWS.fullmatch(body):
                os_candidates.add("windows")
            elif _OTHER_OS.fullmatch(body):
                os_candidates.add("other")
            elif body.startswith("##[group]"):
                os_ambiguous = True

        if body.startswith("##[group]"):
            match = _RETRY_GROUP.fullmatch(body)
            if len(group_stack) >= MAX_GROUP_DEPTH:
                group_overflow += 1
                if active_retry is not None:
                    active_retry["ambiguous"] = True
                continue
            number = int(match[1]) if match else None
            group_stack.append(number)
            if number is None:
                continue
            if number == 1 and attempt is None:
                retain_retry()
            if active_retry is None:
                active_retry = {"start_line": line_no, "attempts": [], "ambiguous": number != 1}
            if attempt is not None:
                active_retry["ambiguous"] = True
                continue
            known = active_retry["attempts"]
            if known and (number != known[-1]["attempt"] + 1 or known[-1]["outcome"] != "failure_marker"):
                active_retry["ambiguous"] = True
            if active_retry.get("explicit_final") or number > MAX_ATTEMPTS or len(known) >= MAX_ATTEMPTS:
                active_retry["ambiguous"] = True
                continue
            attempt = {"attempt": number, "start_line": line_no, "end_line": None, "outcome": "unknown"}
            known.append(attempt)
            continue
        if body == "##[endgroup]":
            if group_overflow:
                group_overflow -= 1
            elif group_stack:
                number = group_stack.pop()
                if number is not None and attempt and attempt["attempt"] == number:
                    attempt["end_line"] = line_no
                    attempt = None
            continue

        # Only exact outcome messages for the currently open matching group.
        fail = _RETRY_FAILED.fullmatch(body)
        success = _RETRY_SUCCESS.fullmatch(body)
        if active_retry is not None and not group_overflow:
            if attempt is not None:
                if fail and int(fail[1]) == attempt["attempt"]:
                    assign_attempt("failure_marker", line_no)
                elif success and int(success[1]) == attempt["attempt"]:
                    assign_attempt("success_marker", line_no)
                    active_retry["explicit_final"] = "success_marker"
                    active_retry["final_line"] = line_no
                elif fail or success:
                    active_retry["ambiguous"] = True
            elif _FINAL_FAILED.fullmatch(body):
                known = active_retry["attempts"]
                if (known and known[-1]["end_line"] == line_no - 1 and
                        known[-1]["outcome"] == "unknown"):
                    known[-1]["outcome"] = "failure_marker"
                    known[-1]["outcome_line"] = line_no
                    active_retry["explicit_final"] = "failure_marker"
                    active_retry["final_line"] = line_no
                else:
                    active_retry["ambiguous"] = True

        win_context = os_seen == {"windows"} and not os_scope and not os_ambiguous
        result = _termination(body, win_context)
        if result:
            kind = result["kind"]
            outcome_counts[kind] = outcome_counts.get(kind, 0) + 1
            if len(records) < MAX_RECORDS:
                result["line"] = line_no
                if "possible_windows_status" in result:
                    result["windows_context_lines"] = os_lines.copy()
                records.append(result)
        for kind, pattern in _RESOURCE:
            if pattern.fullmatch(body):
                resource_counts[kind] = resource_counts.get(kind, 0) + 1
                if len(resources) < MAX_RECORDS:
                    resources.append({"kind": kind, "line": line_no})
                break
    if active_retry is not None and attempt is not None:
        active_retry["ambiguous"] = True
    retain_retry()
    if os_scope or os_ambiguous or len(os_seen) != 1:
        # Multiple contradictory runner OS records or broken context makes any
        # attempted platform interpretation unsafe, even if found earlier.
        for result in records:
            result.pop("possible_windows_status", None)
            result.pop("windows_context_lines", None)
    total = sum(outcome_counts.values())
    resource_total = sum(resource_counts.values())
    distinct = set(outcome_counts)
    evidence = "none" if not distinct else "multiple_outcome_types" if len(distinct) > 1 else "one_outcome_type"
    # For a genuinely partial input, the summaries describe only retained rows.
    return {
        "schema_version": 1, "advisory_only": True, "line_count": len(lines),
        "known_partial": bool(partial or skipped), "uninspected_lines": skipped,
        "outcome_evidence": evidence, "outcome_records": records,
        "outcome_counts": outcome_counts, "omitted_outcome_records": total - len(records),
        "resource_records": resources, "resource_counts": resource_counts,
        "omitted_resource_records": resource_total - len(resources),
        "retry_sequences": retries, "omitted_retry_sequences": retry_count - len(retries),
        "interpretation": _LIMIT, "privacy": _PRIVACY,
    }


def format_run_failure(report: dict[str, Any]) -> str:
    lines = ["Run termination evidence (not a job verdict): " + report["outcome_evidence"].replace("_", " ")]
    for row in report["outcome_records"][:20]:
        detail = ""
        for key in ("code", "signal_number", "signal_name", "common_unix_name", "possible_windows_status"):
            if row.get(key) is not None:
                detail += f"; {key.replace('_', ' ')} {row[key]}"
        lines.append(f"- line {row['line']}: {row['kind'].replace('_', ' ')} ({row['source']}{detail})")
    if report["resource_counts"]:
        lines.append("Explicit resource evidence: " + ", ".join(f"{k}={v}" for k, v in sorted(report["resource_counts"].items())))
        lines.extend(f"- line {row['line']}: {row['kind']}" for row in report["resource_records"][:20])
    elif report["outcome_records"]:
        lines.append("No recognized explicit resource evidence; this does not rule out resource exhaustion.")
    for retry in report["retry_sequences"][:10]:
        lines.append(f"- retry sequence at line {retry['start_line']}: initial={retry['initial_observed']}, final={retry['final_observed']}.")
    if report["known_partial"]:
        lines.append("Only partial input was inspected; records are not a complete account.")
    if (sum(report["outcome_counts"].values()) > 20 or sum(report["resource_counts"].values()) > 20 or
            len(report["retry_sequences"]) > 10 or report["omitted_retry_sequences"]):
        lines.append("Additional bounded evidence available in JSON; omissions are counted.")
    lines.extend((report["interpretation"], report["privacy"]))
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", help="one local text job log, or - for piped stdin")
    parser.add_argument("--json", action="store_true", help="show structured observations")
    args = parser.parse_args(argv)
    if args.log == "-" and sys.stdin.isatty():
        parser.error("pipe or redirect a saved log to standard input")
    try:
        lines = read_log(args.log)
    except LogInputError as exc:
        print("run-failure: " + str(exc), file=sys.stderr)
        return 2
    except (OSError, ValueError):
        print("run-failure: cannot read selected input", file=sys.stderr)
        return 2
    if not lines or not any(line.strip() for line in lines):
        print("run-failure: no nonblank text in selected input", file=sys.stderr)
        return 2
    report = analyze_run_failure(lines)
    try:
        print(json.dumps(report, allow_nan=False, indent=2) if args.json else format_run_failure(report))
        sys.stdout.flush()
    except BrokenPipeError:
        with open(os.devnull, "w") as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
