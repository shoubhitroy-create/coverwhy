"""Integrated offline CI diagnostics source preview; existing CLI remains unchanged."""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, NoReturn, Optional, Sequence

import coverwhy_logs as classic
from log_classify import classify
from log_input import LogInputError
from log_input_extended import LogReadResult, list_zip_members, read_log_extended
from log_locations import analyze_locations, _render as render_locations
from log_run_failure import analyze_run_failure, format_run_failure
from log_timing import analyze_timing


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        # argparse may include paths, tokens or malformed argument values.
        super().error("invalid arguments; see --help for the supported syntax")


def _metadata(result: LogReadResult) -> dict[str, Any]:
    return {
        "source_format": result.source_format, "encoding": result.encoding,
        "line_count": len(result.lines), "partial": result.partial,
        "omitted_prefix_bytes": result.omitted_prefix_bytes,
        "line_reference": result.line_reference, "overwritten_lines": result.overwritten_lines,
    }


def _header(mode: str) -> dict[str, Any]:
    return {"schema_version": classic.SCHEMA_VERSION, "mode": mode, "advisory_only": True,
            "privacy": classic._PRIVACY, "interpretation": classic._UNCERTAINTY}


def _read(path: str, role: str, *, member: Optional[str] = None,
          tail_bytes: Optional[int] = None) -> LogReadResult:
    if path == "-" and sys.stdin.isatty():
        raise LogInputError(role + ": redirect or pipe a saved log to standard input")
    try:
        result = read_log_extended(path, member=member, tail_bytes=tail_bytes)
    except LogInputError as exc:
        # The input reader uses fixed diagnostics; no source names are echoed.
        raise LogInputError(role + ": " + str(exc)) from None
    except (OSError, ValueError):
        raise LogInputError(role + ": cannot open or decode selected input") from None
    if not result.lines or not any(line.strip() for line in result.lines):
        raise LogInputError(role + ": no nonblank text in inspected input")
    return result


def _meta_text(role: str, meta: dict[str, Any]) -> str:
    text = f"{role}: {meta['source_format']}/{meta['encoding']}, {meta['line_count']} retained lines."
    if meta["partial"]:
        text += f" Partial tail: omitted {meta['omitted_prefix_bytes']} prefix bytes. Line references are relative to the retained window, NOT original file line numbers."
    if meta["overwritten_lines"]:
        text += f" {meta['overwritten_lines']} line(s) contained overwritten progress frames; only retained frames were analyzed."
    return text


def _diagnose(args: argparse.Namespace) -> str:
    source = _read(args.log, "log", member=args.member, tail_bytes=args.tail_bytes)
    metadata = _metadata(source)
    if source.partial and args.show_paths:
        raise LogInputError("source paths cannot be revealed from a partial window; use the complete log")
    lines = source.lines
    marker = dict(_header("diagnose"), line_count=len(lines), signals=classic._summary(classify(lines)),
                  timing=classic._timing_view(analyze_timing(lines)))
    if args.classic_json:
        if source.partial or source.overwritten_lines:
            raise LogInputError("classic JSON has no input-window metadata; use --json or the complete, unmodified log")
        return json.dumps(marker, indent=2, ensure_ascii=True, allow_nan=False)
    failure = analyze_run_failure(lines, partial=source.partial or bool(source.overwritten_lines))
    locations = analyze_locations(lines, show_paths=args.show_paths)
    if args.json:
        return json.dumps({"preview_schema_version": 1, "mode": "diagnose", "advisory_only": True,
                           "input": metadata, "marker_report": marker,
                           "run_failure": failure, "locations": locations},
                          indent=2, ensure_ascii=True, allow_nan=False)
    return "\n\n".join((_meta_text("Input", metadata), classic._text(marker),
                         format_run_failure(failure), render_locations(locations)))


def _compare(args: argparse.Namespace) -> str:
    if args.base == args.candidate == "-":
        raise LogInputError("compare accepts at most one piped standard input")
    base = _read(args.base, "base log", member=args.base_member)
    before_meta = _metadata(base)
    before = classify(base.lines)
    del base
    candidate = _read(args.candidate, "candidate log", member=args.candidate_member)
    candidate_meta = _metadata(candidate)
    after = classify(candidate.lines)
    marker = dict(_header("compare"), base_line_count=before_meta["line_count"],
                  candidate_line_count=candidate_meta["line_count"],
                  base_uninspected_lines=before["uninspected_lines"],
                  candidate_uninspected_lines=after["uninspected_lines"],
                  comparison=classic._change_view(before, after), comparison_note=classic._CHANGE_NOTE)
    if args.classic_json:
        if before_meta["overwritten_lines"] or candidate_meta["overwritten_lines"]:
            raise LogInputError("classic JSON has no overwritten-progress metadata; use --json")
        return json.dumps(marker, ensure_ascii=True, indent=2, allow_nan=False)
    if args.json:
        return json.dumps({"preview_schema_version": 1, "mode": "compare", "advisory_only": True,
                           "base_input": before_meta, "candidate_input": candidate_meta,
                           "marker_report": marker}, indent=2, ensure_ascii=True, allow_nan=False)
    return "\n\n".join((_meta_text("Base input", before_meta),
                         _meta_text("Candidate input", candidate_meta), classic._text(marker)))


def _parser() -> Parser:
    parser = Parser(description=__doc__, epilog="Other previews: matrix, jobs, format. Run any with --help.")
    subs = parser.add_subparsers(dest="command", required=True)
    diagnose = subs.add_parser("diagnose", help="analyze one saved job log (plain, ZIP member, gzip, or BOM text)")
    diagnose.add_argument("log")
    diagnose.add_argument("--member", help="exact ZIP member name")
    diagnose.add_argument("--tail-bytes", type=int, help="bounded partial UTF-8 tail of a regular file")
    diagnose.add_argument("--show-paths", action="store_true", help="explicitly include code paths printed in the log; private")
    compare = subs.add_parser("compare", help="compare two complete comparable saved logs")
    compare.add_argument("base")
    compare.add_argument("candidate")
    compare.add_argument("--base-member", help="ZIP member on base side")
    compare.add_argument("--candidate-member", help="ZIP member on candidate side")
    for command in (diagnose, compare):
        fmt = command.add_mutually_exclusive_group()
        fmt.add_argument("--json", action="store_true", help="integrated JSON with source metadata")
        fmt.add_argument("--classic-json", action="store_true", help="only classic marker/timing JSON, for format previews")
    members = subs.add_parser("members", help="list ZIP member names explicitly; output is private JSON")
    members.add_argument("archive")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    # Keep each specialist's existing standalone parser/semantics, without
    # spawning commands, installing packages, or shadowing the original CLI.
    if args:
        if args[0] == "matrix":
            from log_matrix import main as matrix_main
            return matrix_main(args[1:])
        if args[0] == "jobs":
            from job_health import main as jobs_main
            return jobs_main(args[1:])
        if args[0] == "format":
            from triage_output import main as format_main
            return format_main(args[1:])
    parsed = _parser().parse_args(args)
    try:
        if parsed.command == "diagnose":
            if parsed.classic_json and parsed.show_paths:
                raise LogInputError("classic JSON does not contain code locations; omit --show-paths")
            output = _diagnose(parsed)
        elif parsed.command == "compare":
            output = _compare(parsed)
        else:
            members = list_zip_members(parsed.archive)
            output = json.dumps({"private": True, "members": [{"name": m.name, "size": m.size} for m in members]},
                                ensure_ascii=True, indent=2)
    except LogInputError as exc:
        print("CI preview: " + str(exc), file=sys.stderr)
        return 2
    except (OSError, ValueError):
        print("CI preview: selected input could not be processed", file=sys.stderr)
        return 2
    try:
        print(output)
        sys.stdout.flush()
    except BrokenPipeError:
        with open(os.devnull, "w") as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
