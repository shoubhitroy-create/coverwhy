#!/usr/bin/env python3
"""Remove machine paths, host names, times and failure bodies from generated reports.

Usage: sanitise.py cobertura|junit IN OUT      (rewrites one report)
       sanitise.py merge-junit OUT IN [IN...]  (one <testsuites> from several files)
Counts, file names, line numbers, hits, test names and outcomes are not touched.
"""
import re
import sys
import xml.etree.ElementTree as ET


def cobertura(source, target):
    tree = ET.parse(source)
    root = tree.getroot()
    root.set("timestamp", "0")
    for node in root.iter("source"):
        node.text = "."
    tree.write(target, encoding="utf-8", xml_declaration=True)


def clean_suites(source):
    root = ET.parse(source).getroot()
    for suite in root.iter("testsuite"):
        for key in ("hostname", "timestamp", "time"):
            suite.attrib.pop(key, None)
        for case in suite.iter("testcase"):
            case.attrib.pop("time", None)
            for child in list(case):
                if child.tag not in ("failure", "error", "skipped"):
                    case.remove(child)
                    continue
                child.text = None
                # Keep only the first line of the message, without absolute paths.
                message = (child.get("message") or "").splitlines()
                child.set("message", re.sub(r"/[^\s'\"]+/", "", message[0])[:120] if message else "")
    return [root] if root.tag == "testsuite" else list(root)


def junit(target, sources):
    out = ET.Element("testsuites")
    for source in sources:
        out.extend(clean_suites(source))
    ET.indent(out, " ")  # Python 3.9+
    ET.ElementTree(out).write(target, encoding="utf-8", xml_declaration=True)


if __name__ == "__main__":
    kind, *paths = sys.argv[1:]
    if kind == "cobertura":
        cobertura(*paths)
    elif kind == "junit":
        junit(paths[1], paths[:1])
    elif kind == "merge-junit":
        junit(paths[0], paths[1:])
    else:
        sys.exit(__doc__)
