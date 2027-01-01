"""Standalone workspace planner. Run from the trusted checkout."""

import argparse
import json
import os
import sys

from .plan import metadata, plan, quote, save
from .scan import Limits, MIB, Scan


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse normally echoes arbitrary option strings, including controls.
        super().error("invalid arguments. See --help for supported options.")


def bounded(low, high):
    def parse(text):
        number = int(text)
        if not low <= number <= high:
            raise argparse.ArgumentTypeError("outside allowed limits")
        return number

    return parse


def parser():
    cli = Parser(
        prog="python -m coverwhy_workspace",
        description="Find local reports and plan a comparison. No tests are run.",
    )
    commands = cli.add_subparsers(dest="action", required=True)
    for name, description in (
        ("scan", "Find usable reports in a directory."),
        ("pair", "Plan comparisons between two saved directories."),
        ("manifest", "Write a new inventory outside the scanned tree."),
        ("preflight", "Inspect known CI files or specific project configs."),
    ):
        cmd = commands.add_parser(
            name, help=description, description=description, allow_abbrev=False
        )
        if name == "pair":
            cmd.add_argument("base")
            cmd.add_argument("head")
            for side in ("base", "head"):
                cmd.add_argument("--" + side + "-manifest", metavar="FILE.cw.json")
        else:
            cmd.add_argument("root", nargs="?", default=".")
        if name == "manifest":
            cmd.add_argument("--output", required=True, metavar="NEW.cw.json")
            for field in ("label", "commit", "tool", "config-id"):
                cmd.add_argument("--" + field, help="Optional public metadata.")
        if name == "preflight":
            cmd.add_argument(
                "--config",
                action="append",
                metavar="PATH",
                help="Only inspect these relative configs. Repeatable.",
            )
        else:
            cmd.add_argument(
                "--only",
                action="append",
                metavar="PATH",
                help="Only these relative report paths, even under ignored folders.",
            )
        cmd.add_argument("--json", action="store_true")
        for key, default, low, high in (
            ("depth", 8, 0, 32),
            ("entries", 10000, 1, 100000),
            ("mib", 8, 1, 32),
            ("probes", 64, 1, 256),
            ("seconds", 15, 1, 120),
        ):
            cmd.add_argument(
                "--max-" + key,
                type=bounded(low, high),
                default=default,
                help=f"Per directory tree, {low}–{high} (default {default}).",
            )
    return cli


def run(args):
    limits = Limits(
        args.max_depth,
        args.max_entries,
        args.max_mib * MIB,
        args.max_probes,
        args.max_seconds,
    )
    if args.action == "preflight":
        result = Scan(limits, True).run(args.root, args.config or ())
        result["guidance"] = (
            "Static hints only. Verify outputs and retain a separate baseline."
            if result["configs"]
            else "No CI hints found. Try --config pyproject.toml or --config package.json."
        )
        return result
    if args.action == "pair":
        snapshots = []
        scans = []
        for root in (args.base, args.head):
            scanner = Scan(limits)
            scans.append(scanner.run(root, args.only or (), missing_ok=True))
            snapshots.append((scanner, root))
        result = plan(
            args.base, args.head, scans, [args.base_manifest, args.head_manifest]
        )
        for scanner, root in snapshots:
            scanner.recheck(root)
        return result
    scanner = Scan(limits)
    result = scanner.run(args.root, args.only or ())
    scanner.recheck(args.root)
    if args.action == "manifest":
        result["kind"] = "inventory"
        result["run"] = metadata(args.label, args.commit, args.tool, args.config_id)
        save(args.root, args.output, result)
    result["guidance"] = (
        "Run history unknown. Save these reports separately before the next change. "
        "Then run python -m coverwhy_workspace pair BASE HEAD."
        if result["reports"]
        else "No usable reports found. Try scan ROOT --only RELATIVE_PATH for an unusual name, "
        "or python -m coverwhy_workspace preflight ROOT."
    )
    return result


def human(obj, root=None):
    kind = obj["kind"]
    if kind == "pair":
        yield obj["guidance"]
        for warning in obj["warnings"]:
            yield "Warning: " + warning
        if not obj["matches"]:
            yield "Neither snapshot contains a usable report. Check report exports."
        for item in obj["matches"]:
            yield (
                f"{item['status']}: {item['base'] or '(missing)'} -> "
                f"{item['head'] or '(missing)'} ({item['reason']})"
            )
            if item["argv"]:
                yield "  " + quote(item["argv"])
            elif item["status"] in ("ambiguous", "plausible"):
                yield "  Verify the module and suite, then isolate each pair with matching paths."
    elif kind == "preflight":
        yield obj["guidance"]
        for hint in obj["configs"]:
            yield hint["path"] + " (retention: " + hint["retention"] + ")"
            yield "  Commands: " + (", ".join(hint["commands"]) or "unknown")
            for note in hint["guidance"]:
                yield "  " + note
    else:
        yield f"Found {len(obj['reports'])} usable report(s)."
        for report in obj["reports"]:
            yield f"- {report['path']} ({report['format']}, {report['unit']})"
        if obj["reports"]:
            sample = obj["reports"][0]
            target = (
                os.path.join(root, sample["path"])
                if root and root != "."
                else sample["path"]
            )
            argv = (
                ["coverwhy-tests", "diagnose", "--", target]
                if sample["format"] == "junit"
                else ["coverwhy", "--", target]
            )
            yield f"Single-report inspection: {quote(argv)}"
        if kind == "inventory":
            yield "Inventory saved. Keep the report files too."
        yield obj["guidance"]
    groups = obj["omitted"] if kind == "pair" else [obj["omitted"]]
    for index, group in enumerate(groups):
        if group:
            side = ("base ", "head ")[index] if kind == "pair" else ""
            yield (
                "Skipped "
                + side
                + "entries: "
                + ", ".join(f"{k} ({v})" for k, v in sorted(group.items()))
            )
    if obj["partial"]:
        yield "Partial scan. Select a smaller directory or review --max-* limits."


def render(obj, structured, root=None):
    if structured:
        return (
            json.dumps(obj, ensure_ascii=True, sort_keys=True, indent=2)
            .replace("<", r"\u003c")
            .replace(">", r"\u003e")
            .replace("&", r"\u0026")
            .replace("##[", r"\u0023#[")
            .replace("::", r"\u003a:")
        )
    return "\n".join(human(obj, root=root))


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        result = run(args)
        text = render(result, args.json, root=getattr(args, "root", None))
    except (OSError, ValueError, OverflowError, RecursionError):
        message = (
            "Check local paths, limits and inventory metadata. Use regular files, "
            "distinct snapshots and a new .cw.json output outside the scanned tree."
        )
        print(
            json.dumps({"schema": 1, "error": message}) if args.json else message,
            file=sys.stderr,
        )
        return 2
    try:
        print(text)
    except UnicodeEncodeError:
        print(text.encode("ascii", "backslashreplace").decode("ascii"))
    return 1 if result["partial"] or result.get("warnings") else 0


if __name__ == "__main__":
    sys.exit(main())
