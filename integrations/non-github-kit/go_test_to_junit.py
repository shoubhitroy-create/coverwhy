#!/usr/bin/env python3
"""Convert authentic `go test -json` event streams into JUnit XML.

Stdlib-only and Python 3.9 compatible. Does not fabricate test results:
it reads actual JSON lines emitted by `go test -json` and writes JUnit XML.
"""
import argparse
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Dict, List, Optional, Tuple


def convert_go_test_json_to_junit(raw_text: str) -> str:
    """Parse `go test -json` lines and return UTF-8 JUnit XML text."""
    cases: Dict[Tuple[str, str], List[Tuple[str, Optional[float], str]]] = {}
    output_lines: Dict[Tuple[str, str], List[str]] = {}
    seen_events = 0

    for line_no, raw_line in enumerate(raw_text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"invalid go test -json line {line_no}: {exc}") from exc
        if not isinstance(event, dict):
            raise ValueError(f"expected JSON object on line {line_no}")
        seen_events += 1
        pkg = str(event.get("Package") or "unknown")
        test = event.get("Test")
        action = str(event.get("Action") or "")
        if not test:
            continue
        key = (pkg, str(test))
        if action == "output":
            output_lines.setdefault(key, []).append(str(event.get("Output") or ""))
        elif action in ("pass", "fail", "skip"):
            elapsed = event.get("Elapsed")
            elapsed_val = float(elapsed) if isinstance(elapsed, (int, float)) else None
            # Go can report the same test repeatedly (e.g. -count or -cpu).
            # Preserve each observed result and only its preceding output.
            detail = "".join(output_lines.pop(key, []))
            cases.setdefault(key, []).append((action, elapsed_val, detail))

    if seen_events == 0:
        raise ValueError("empty go test -json stream")

    by_pkg: Dict[str, List[Tuple[str, str, Optional[float], str]]] = {}
    for (pkg, name), occurrences in sorted(cases.items()):
        for action, elapsed_val, detail in occurrences:
            by_pkg.setdefault(pkg, []).append((name, action, elapsed_val, detail))

    root = ET.Element("testsuites")
    for pkg, items in sorted(by_pkg.items()):
        failures = sum(1 for _, action, _, _ in items if action == "fail")
        skipped = sum(1 for _, action, _, _ in items if action == "skip")
        suite_attrs = {
            "name": pkg,
            "tests": str(len(items)),
            "failures": str(failures),
            "errors": "0",
            "skipped": str(skipped),
        }
        if all(elapsed_val is not None for _, _, elapsed_val, _ in items):
            total_time = sum(elapsed_val for _, _, elapsed_val, _ in items if elapsed_val is not None)
            suite_attrs["time"] = f"{total_time:.6f}"
        suite = ET.SubElement(root, "testsuite", suite_attrs)
        for name, action, elapsed_val, detail in items:
            case_attrs = {"classname": pkg, "name": name}
            # Unreported elapsed time is unknown, unlike an explicit zero.
            if elapsed_val is not None:
                case_attrs["time"] = f"{elapsed_val:.6f}"
            tc = ET.SubElement(suite, "testcase", case_attrs)
            if action == "fail":
                fail_el = ET.SubElement(tc, "failure", {"message": "go test failed"})
                fail_el.text = detail
            elif action == "skip":
                skip_el = ET.SubElement(tc, "skipped", {"message": "go test skipped"})
                if detail:
                    skip_el.text = detail

    return '<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(
        root, encoding="unicode"
    ) + "\n"


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Convert `go test -json` output to JUnit XML (stdlib-only)."
    )
    parser.add_argument(
        "--input",
        default="-",
        help="Path to `go test -json` output file, or '-' for stdin.",
    )
    parser.add_argument("--output", required=True, help="Output JUnit XML path.")
    args = parser.parse_args(argv)

    try:
        if args.input == "-":
            raw = sys.stdin.read()
        else:
            raw = Path(args.input).read_text(encoding="utf-8")
        xml_text = convert_go_test_json_to_junit(raw)
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(xml_text, encoding="utf-8")
        return 0
    except (OSError, ValueError) as exc:
        print(f"go_test_to_junit error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
