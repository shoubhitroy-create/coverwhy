#!/usr/bin/env python3
"""Count covered and measured units straight from the reports, without CoverWhy.

Written separately from the parsers it checks: it imports only the standard library.
Usage: oracle.py REPORT   -> prints per-file and total counts (or JUnit outcomes)
"""
import re
import sys
import xml.etree.ElementTree as ET


def lcov(path):
    files, name = {}, None
    with open(path, encoding="utf-8") as handle:
        for row in handle:
            if row.startswith("SF:"):
                name = row[3:].strip()
                files.setdefault(name, {})
            elif row.startswith("DA:"):
                number, hits = row[3:].split(",")[:2]
                files[name][number] = files[name].get(number, 0) + int(hits)
    return {f: [sum(h > 0 for h in d.values()), len(d)] for f, d in files.items()}


def cobertura(path):
    files = {}
    for cls in ET.parse(path).getroot().iter("class"):
        rows = files.setdefault(cls.get("filename"), {})
        for line in cls.iter("line"):
            number = line.get("number")
            rows[number] = rows.get(number, 0) + int(line.get("hits"))
    return {f: [sum(h > 0 for h in d.values()), len(d)] for f, d in files.items()}


def go(path):
    files = {}
    with open(path, encoding="utf-8") as handle:
        next(handle)  # mode: line
        for row in handle:
            name, span, size, hits = re.match(r"(.+):(\S+) (\d+) (\d+)$", row).groups()
            blocks = files.setdefault(name, {})
            blocks[span] = (int(size), blocks.get(span, (0, 0))[1] + int(hits))
    return {f: [sum(n for n, h in b.values() if h), sum(n for n, _ in b.values())]
            for f, b in files.items()}


def coverage(path):
    path = str(path)
    if path.endswith(".info"):
        return lcov(path)
    return cobertura(path) if path.endswith(".xml") else go(path)


def total(files):
    return [sum(pair[0] for pair in files.values()), sum(pair[1] for pair in files.values())]


def junit(path):
    """[(class, name, outcome)] with outcome passed, failing or skipped."""
    rows = []
    for case in ET.parse(path).getroot().iter("testcase"):
        tags = {child.tag for child in case}
        outcome = "failing" if tags & {"failure", "error"} else "skipped" if "skipped" in tags else "passed"
        rows.append((case.get("classname"), case.get("name"), outcome))
    return rows


def tests(base, head):
    before = {row[:2]: row[2] for row in junit(base)}
    after = {row[:2]: row[2] for row in junit(head)}
    both = before.keys() & after.keys()
    return {
        "records": [len(junit(base)), len(junit(head))],
        "passed": [list(before.values()).count("passed"), list(after.values()).count("passed")],
        "skipped": [list(before.values()).count("skipped"), list(after.values()).count("skipped")],
        "newly_failing": sum(before[k] == "passed" and after[k] == "failing" for k in both),
        "newly_skipped": sum(before[k] != "skipped" and after[k] == "skipped" for k in both),
        "absent_in_head": len(before.keys() - after.keys()),
    }


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    if ".junit." in sys.argv[1]:
        for row in junit(sys.argv[1]):
            print(*row)
    else:
        counted = coverage(sys.argv[1])
        for name, pair in sorted(counted.items()):
            print("%d/%d %s" % (*pair, name))
        print("%d/%d TOTAL" % tuple(total(counted)))
