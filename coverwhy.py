"""Explain a Go statement-coverage delta without checking out either source tree."""
import argparse
import json
import re
from fractions import Fraction
from pathlib import Path

BLOCK = re.compile(r"(.+):([0-9]+)\.([0-9]+),([0-9]+)\.([0-9]+) ([0-9]+) ([0-9]+)")


def parse(lines):
    lines = iter(lines)
    if next(lines, "").strip() not in {"mode: set", "mode: count", "mode: atomic"}:
        raise ValueError("missing or invalid profile mode")
    blocks = {}
    for number, line in enumerate(lines, 2):
        match = BLOCK.fullmatch(line.rstrip("\r\n"))
        if not match:
            raise ValueError(f"invalid block on line {number}")
        name, *fields = match.groups()
        a, b, c, d, size, hits = map(int, fields)
        if min(a, b, c, d) < 1 or (a, b) > (c, d) or not name.isprintable():
            raise ValueError(f"invalid location on line {number}")
        key = (name, a, b, c, d)
        old_size, seen = blocks.get(key, (size, False))
        if old_size != size:
            raise ValueError(f"conflicting statement counts on line {number}")
        blocks[key] = size, seen or hits > 0
    files = {}
    for (name, *_), (size, seen) in blocks.items():
        covered, total = files.get(name, (0, 0))
        files[name] = covered + size * seen, total + size
    if not any(n for _, n in files.values()):
        raise ValueError("no measurable statements")
    return files


def read(path):
    try:
        with path.open(encoding="utf-8-sig") as stream:
            return parse(stream)
    except ValueError as error:
        raise ValueError(f"{path}: {error}") from error


def totals(files):
    return tuple(map(sum, zip(*files.values())))


def _normalize_paths(files, side):
    normalized = {}
    original_names = {}
    for name, counts in files.items():
        path = name.replace(chr(92), "/")
        if path in normalized:
            raise ValueError(
                f"{side} profile separator normalization collision: "
                f"{original_names[path]!r} and {name!r} both map to {path!r}"
            )
        normalized[path] = counts
        original_names[path] = name
    return normalized


def compare(base, head, *, normalize_separators=False):
    if normalize_separators:
        base = _normalize_paths(base, "base")
        head = _normalize_paths(head, "head")
    x, n = totals(base)
    y, m = totals(head)
    rate = Fraction(x, n)
    rows = []
    for name in sorted(base.keys() | head.keys()):
        a, b = base.get(name, (0, 0))
        c, d = head.get(name, (0, 0))
        status = "head-only" if name not in base else "base-only" if name not in head else "both"
        if status == "both" and (a, b) == (c, d):
            continue
        impact = 100 * ((c - a) - rate * (d - b)) / m
        rows.append(dict(file=name, scope=status, before=[a, b], after=[c, d],
                         impact_pp=float(impact)))
    rows.sort(key=lambda row: -abs(row["impact_pp"]))
    return dict(before=[x, n], after=[y, m], delta_pp=float(100 * (Fraction(y, m) - rate)),
                scope_changed=base.keys() != head.keys(), files=rows)


def render(report):
    def score(pair):
        a, b = pair
        return f"{a}/{b} ({100*a/b:.2f}%)"

    print(f"{score(report['before'])} -> {score(report['after'])}  {report['delta_pp']:+.3f} pp")
    if report["scope_changed"]:
        print("File lists differ. Check build tags, package filters, renames and deletions.")
    for row in report["files"]:
        a, b = row["before"]
        c, d = row["after"]
        print(f"{row['impact_pp']:+9.3f} pp  {row['scope']:9} {a}/{b} -> {c}/{d}  {row['file']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("head", type=Path)
    parser.add_argument("--json", action="store_true", help="emit machine-readable output")
    parser.add_argument("--strict-scope", action="store_true", help="exit 1 when file lists differ")
    parser.add_argument("--normalize-separators", action="store_true",
                        help="compare backslashes and forward slashes as equivalent")
    args = parser.parse_args()
    try:
        report = compare(read(args.base), read(args.head),
                         normalize_separators=args.normalize_separators)
    except (ValueError, OSError) as error:
        parser.error(str(error))
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        render(report)
    return int(args.strict_scope and report["scope_changed"])


if __name__ == "__main__":
    raise SystemExit(main())
