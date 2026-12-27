"""Compare selected Clang/GCC compilation database argv evidence; never replay."""

from __future__ import annotations

import posixpath
import re
from typing import Any

from . import common as c

COMPILER = re.compile(r"(?:clang(?:\+\+)?|gcc|g\+\+)(?:-[0-9.]+)?\Z")
FIELDS = (
    "compiler",
    "language_standard",
    "include_search",
    "macros",
    "forced_includes",
    "codegen_profile",
    "sanitizers",
    "target_sdk",
)
CODES = {
    "compiler": "compiler_invocation_spelling_changed",
    "language_standard": "recorded_language_mode_or_standard_changed",
    "include_search": "ordered_include_search_changed",
    "macros": "recorded_macro_operations_changed",
    "forced_includes": "forced_include_or_pch_inputs_changed",
    "codegen_profile": "optimization_debug_profile_flags_changed",
    "sanitizers": "sanitizer_instrumentation_flags_changed",
    "target_sdk": "target_architecture_or_sdk_flags_changed",
}


def string(value: Any) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > 1024
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)
    ):
        raise c.EvidenceError("unsupported compile database string")
    return value


def joined(directory: str, value: str) -> str:
    if (
        "\\" in value
        or "\\" in directory
        or ":" in value
        or ":" in directory
        or not directory.startswith("/")
    ):
        raise c.EvidenceError(
            "only explicit absolute POSIX working directory semantics supported"
        )
    return posixpath.normpath(posixpath.join(directory, value))


def read_db(
    data: Any, report: c.Report, side: int
) -> tuple[
    dict[tuple[str, str | None], list[tuple[int, dict[str, tuple[str, ...]] | None]]],
    set[str],
    bool,
]:
    rows: dict[
        tuple[str, str | None], list[tuple[int, dict[str, tuple[str, ...]] | None]]
    ] = {}
    inputs = set()
    incomplete = False
    outputs: dict[str, tuple[str, int]] = {}
    for i, raw in enumerate(c.array(data, 1500), 1):
        entry = c.obj(raw, {"directory", "file"}, {"arguments", "command", "output"})
        directory = string(entry["directory"])
        file = joined(directory, string(entry["file"]))
        output = (
            joined(directory, string(entry["output"])) if "output" in entry else None
        )
        inputs.add(file)
        if side == 2 and output is not None:
            if output in outputs and outputs[output][0] != file:
                report.add(
                    "distinct_translation_units_claim_same_output",
                    i,
                    outputs[output][1],
                )
            else:
                outputs[output] = (file, i)
        if ("arguments" in entry) == ("command" in entry):
            raise c.EvidenceError("require exactly one command representation")
        signature = None
        if "command" in entry:
            string(entry["command"])
            incomplete = True
            report.add("shell_string_not_interpreted", side, i, unknown=True)
        else:
            args = [string(x) for x in c.array(entry["arguments"], 256)]
            if not args:
                raise c.EvidenceError("missing compile argv")
            signature = fields(args, directory)
            if signature is None:
                incomplete = True
                report.add(
                    "compiler_or_forwarded_arguments_not_interpretable",
                    side,
                    i,
                    unknown=True,
                )
        rows.setdefault((file, output), []).append((i, signature))
    return rows, inputs, incomplete


def fields(args: list[str], directory: str) -> dict[str, tuple[str, ...]] | None:
    if not COMPILER.fullmatch(posixpath.basename(args[0])):
        return None
    groups: dict[str, list[str]] = {name: [] for name in FIELDS}
    groups["compiler"].append(args[0])
    i = 1
    while i < len(args):
        arg = args[i]
        i += 1
        if (
            arg.startswith(
                ("@", "-Wp,", "-Xclang", "-Xpreprocessor", "-Xassembler", "-Xlinker")
            )
            or arg == "--"
            # Clang PCH-specific joined variants are outside the supported
            # separate-argument subset; do not misread them as -include.
            or (arg.startswith("-include-pch") and arg != "-include-pch")
        ):
            return None
        consumed = False
        for flag, group, pathlike in (
            ("-I", "include_search", True),
            ("-isystem", "include_search", True),
            ("-iquote", "include_search", True),
            ("-idirafter", "include_search", True),
            ("-include-pch", "forced_includes", True),
            ("-include", "forced_includes", True),
            ("-imacros", "forced_includes", True),
            ("-D", "macros", False),
            ("-U", "macros", False),
            ("-x", "language_standard", False),
            ("-target", "target_sdk", False),
            ("-isysroot", "target_sdk", True),
            ("--sysroot", "target_sdk", True),
        ):
            # Common joined -I/-D/-U/-x forms plus the GCC 14.2 driver-
            # verified joined include/sysroot operands. Normalize only
            # these exact supported spellings; never execute the argv.
            if arg == flag or (
                flag
                in (
                    "-I",
                    "-D",
                    "-U",
                    "-x",
                    "-isystem",
                    "-iquote",
                    "-idirafter",
                    "-include",
                    "-imacros",
                    "-isysroot",
                )
                and arg.startswith(flag)
                and len(arg) > len(flag)
            ):
                if arg == flag:
                    if i >= len(args) or args[i].startswith("-"):
                        return None
                    val = args[i]
                    i += 1
                else:
                    val = arg[len(flag) :]
                # A leading hyphen may instead be another option (e.g.
                # -isystem-after); sysroot-relative forms are not expanded.
                if pathlike and val.startswith(("-", "=", "$SYSROOT")):
                    return None
                val = joined(directory, val) if pathlike else val
                groups[group].extend((flag, val))
                consumed = True
                break
        if consumed:
            continue
        if arg.startswith("-std="):
            groups["language_standard"].append(arg)
        elif re.fullmatch(
            r"-O(?:[0-3sgz]|fast)?|-g(?:[0-3]|dwarf(?:-[0-9])?|line-tables-only)?", arg
        ):
            groups["codegen_profile"].append(arg)
        elif arg.startswith(("-fsanitize=", "-fno-sanitize=")):
            groups["sanitizers"].append(arg)
        elif arg.startswith(("--target=", "-march=", "-mcpu=", "-mtune=", "-mabi=")):
            groups["target_sdk"].append(arg)
        elif arg.startswith("--sysroot="):
            val = arg.partition("=")[2]
            if not val or val.startswith(("-", "=", "$SYSROOT")):
                return None
            groups["target_sdk"].extend(("--sysroot", joined(directory, val)))
        elif arg in ("-m32", "-m64"):
            groups["target_sdk"].append(arg)
        elif arg in ("-o", "-MF", "-MT", "-MQ"):
            if i >= len(args) or args[i].startswith("-"):
                return None
            i += 1
    return {name: tuple(groups[name]) for name in FIELDS}


def analyze(data: Any) -> dict[str, Any]:
    d = c.obj(
        data,
        {
            "schema",
            "same_context",
            "baseline_complete",
            "candidate_complete",
            "baseline",
            "candidate",
        },
    )
    if d["schema"] != "coverwhy-compilation-evidence-v1":
        raise c.EvidenceError("unsupported compilation comparison wrapper")
    report = c.Report("compile-db")
    same = c.boolean(d["same_context"])
    before_complete = c.boolean(d["baseline_complete"])
    after_complete = c.boolean(d["candidate_complete"])
    before, oldfiles, old_partial = read_db(d["baseline"], report, 1)
    after, newfiles, new_partial = read_db(d["candidate"], report, 2)
    if not same or not (before_complete and after_complete):
        report.add("compilation_database_scope_not_established", unknown=True)
    if same and before_complete and after_complete:
        for file in sorted(oldfiles - newfiles):
            slot = min(v[0][0] for k, v in before.items() if k[0] == file)
            report.add("translation_unit_scope_changed", 1, slot)
        for file in sorted(newfiles - oldfiles):
            slot = min(v[0][0] for k, v in after.items() if k[0] == file)
            report.add("translation_unit_scope_changed", 2, slot)
    if same:
        for key, left in before.items():
            right = after.get(key)
            if right is None:
                continue
            if len(left) != 1 or len(right) != 1:
                report.add(
                    "compile_configuration_pair_ambiguous",
                    left[0][0],
                    right[0][0],
                    unknown=True,
                )
                continue
            li, a = left[0]
            ri, b = right[0]
            if a is None or b is None:
                continue
            for field in FIELDS:
                if a[field] != b[field]:
                    report.add(
                        CODES[field],
                        li,
                        ri,
                        unknown=not (before_complete and after_complete),
                    )
    if old_partial or new_partial:
        report.add("some_command_details_not_observed", unknown=True)
    return report.output()
