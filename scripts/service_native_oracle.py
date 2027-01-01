#!/usr/bin/env python3
"""Independent counts for tests/service-native, read from native reports only.

This file must not import CoverWhy: tests compare CoverWhy with it. Each reader is
the shortest reading of one producer's format, and each result is also compared
with the total the producer itself printed (``cross_check``).

Units stay separate: ``lines`` (source lines), ``statements`` (Go statement
blocks weighted by their statement count), ``branches`` (outcomes taken /
reported) and ``functions`` (entered / reported). A unit a producer does not
report is absent, never zero.

    python3 scripts/service_native_oracle.py [--fixtures DIR]    print every count
"""
import argparse
import csv
import hashlib
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

FIXTURES = Path(__file__).resolve().parent.parent / "tests" / "service-native"

# (ecosystem, format) -> report below out/<revision>/ and the producer's own summary
REPORTS = {
    ("python", "coverage-py"): "py/coverage.json", ("python", "lcov"): "py/coverage.lcov",
    ("python", "cobertura"): "py/coverage.xml", ("js", "lcov"): "js/lcov.info", ("go", "go"): "go/cover.out",
    ("c", "lcov"): "c/stock.info", ("c", "gcov-text"): "c/stock.c.gcov", ("c", "gcov-json"): "c/stock.gcov.json",
    ("java", "jacoco"): "java/jacoco.xml", ("dotnet", "cobertura"): "dotnet/coverage.cobertura.xml",
}
JUNIT = {"python": ("py/junit-a.xml", "py/junit-b.xml"), "js": ("js/junit.xml",), "c": ("c/junit.xml",),
         "java": ("java/junit.xml",), "dotnet": ("dotnet/junit.xml",)}


def _file():
    """lines {number: hit}; branches [(line, taken outcomes, outcomes)]; functions [(line, entered)]."""
    return {"lines": {}, "branches": [], "functions": []}


def repository_path(raw):
    """The fixture's own layout, written out by hand rather than taken from a CoverWhy path rule."""
    for prefix in ("/work/repo/", "work/repo/", "example.test/svc/"):
        if raw.startswith(prefix):
            return raw[len(prefix):]
    return "java/src/main/java/" + raw if raw.startswith("com/") else raw


def read_coverage_py(data):
    files = {}
    for name, entry in json.loads(data)["files"].items():
        found = files[name] = _file()
        found["lines"] = {**dict.fromkeys(entry["missing_lines"], False), **dict.fromkeys(entry["executed_lines"], True)}
        found["branches"] = ([(arc[0], 1, 1) for arc in entry["executed_branches"]]
                             + [(arc[0], 0, 1) for arc in entry["missing_branches"]])
    return files, ("lines", "branches")


def read_lcov(data):
    files, starts, entered = {}, {}, {}
    current = None
    for line in data.decode("utf-8").splitlines():
        key, _, value = line.partition(":")
        if key == "SF":
            current = files.setdefault(value, _file())
            starts, entered = {}, {}
        elif key == "DA":
            number, hits = value.split(",")[:2]
            current["lines"][int(number)] = int(hits) > 0
        elif key == "BRDA":
            parts = value.split(",")
            current["branches"].append((int(parts[0]), int(parts[-1] not in ("-", "0")), 1))
        elif key == "FN":
            parts = value.split(",")
            starts[parts[-1]] = int(parts[0])
        elif key == "FNDA":
            hits, name = value.split(",", 1)
            entered[name] = int(hits) > 0
        elif key == "end_of_record":
            current["functions"] = [(starts[name], entered[name]) for name in starts]
    return files, ("lines", "branches", "functions")


def read_cobertura(data):
    files = {}
    for node in ET.fromstring(data).iter("class"):
        found = files.setdefault(node.get("filename"), _file())
        for line in node.findall("lines/line"):
            number = int(line.get("number"))
            found["lines"][number] = int(line.get("hits")) > 0
            counts = re.search(r"\((\d+)/(\d+)\)", line.get("condition-coverage", ""))
            if counts:
                found["branches"].append((number, int(counts[1]), int(counts[2])))
    return files, ("lines", "branches")


def read_jacoco(data):
    files = {}
    for package in ET.fromstring(data).iter("package"):
        for source in package.findall("sourcefile"):
            found = files[package.get("name") + "/" + source.get("name")] = _file()
            for line in source.findall("line"):
                number = int(line.get("nr"))
                found["lines"][number] = int(line.get("ci")) > 0
                taken, missed = int(line.get("cb")), int(line.get("mb"))
                if taken + missed:
                    found["branches"].append((number, taken, taken + missed))
        for node in package.findall("class"):
            for method in node.findall("method"):
                counter = method.find("counter[@type='METHOD']")
                files[package.get("name") + "/" + node.get("sourcefilename")]["functions"].append(
                    (int(method.get("line")), counter.get("covered") == "1"))
    return files, ("lines", "branches", "functions")


def read_gcov_text(data):
    found, name, line = _file(), None, 0
    for text in data.decode("utf-8").splitlines():
        row = re.match(r"\s*(-|#####|=====|\d+\*?):\s*(\d+):(.*)", text)
        if row:
            line = int(row[2])
            if row[3].startswith("Source:") and not line:
                name = row[3][7:]
            elif row[1] != "-":
                found["lines"][line] = row[1][0].isdigit() and row[1].rstrip("*") != "0"
        elif text.startswith("function "):
            found["functions"].append((0, " called 0 " not in text))
        elif text.startswith("branch "):
            taken = re.search(r"taken (\d+)", text)  # GCC may print "never executed"
            found["branches"].append((line, int(bool(taken and int(taken[1]))), 1))
    # gcov prints a branch below its source row, so ``line`` is that row.
    return {name: found}, ("lines", "branches", "functions")


def read_gcov_json(data):
    files = {}
    for entry in json.loads(data)["files"]:
        found = files[entry["file"]] = _file()
        for line in entry["lines"]:
            number = line["line_number"]
            found["lines"][number] = line["count"] > 0 or found["lines"].get(number, False)
            found["branches"] += [(number, int(b["count"] > 0), 1) for b in line["branches"]]
        found["functions"] = [(f["start_line"], f["execution_count"] > 0) for f in entry["functions"]]
    return files, ("lines", "branches", "functions")


def read_go(data):
    """{path: {"blocks": {(l1, c1, l2, c2): [statements, hit]}}}: blocks are not lines."""
    files = {}
    for text in data.decode("utf-8").splitlines()[1:]:
        name, position, statements, hits = re.fullmatch(r"(.+):(\S+) (\d+) (\d+)", text).groups()
        key = tuple(int(n) for n in re.split(r"[.,]", position))
        block = files.setdefault(name, {"blocks": {}})["blocks"].setdefault(key, [int(statements), False])
        block[1] = block[1] or int(hits) > 0
    return files, ("statements",)


READERS = {"coverage-py": read_coverage_py, "lcov": read_lcov, "cobertura": read_cobertura, "jacoco": read_jacoco,
           "gcov-text": read_gcov_text, "gcov-json": read_gcov_json, "go": read_go}


def read_report(path, fmt):
    """({repository path: evidence}, units this producer reports)."""
    files, units = READERS[fmt](Path(path).read_bytes())
    return {repository_path(name): found for name, found in files.items()}, units


def totals(files, units, keep=lambda path: True):
    counts = {unit: [0, 0] for unit in units}
    for path, found in files.items():
        if not keep(path):
            continue
        for unit in units:
            if unit == "statements":
                hit = sum(n for n, ran in found["blocks"].values() if ran)
                total = sum(n for n, _ in found["blocks"].values())
            elif unit == "lines":
                hit, total = sum(found["lines"].values()), len(found["lines"])
            elif unit == "branches":
                hit, total = sum(b[1] for b in found["branches"]), sum(b[2] for b in found["branches"])
            else:
                hit, total = sum(f[1] for f in found["functions"]), len(found["functions"])
            counts[unit][0] += hit
            counts[unit][1] += total
    return {unit: tuple(pair) for unit, pair in counts.items()}


# ------------------------------------------------------------ changed lines

def added_lines(patch):
    """{new path: added line numbers} from a saved ``git diff``."""
    result, path, number = {}, None, 0
    for text in Path(patch).read_text(encoding="utf-8").splitlines():
        hunk = re.match(r"@@ -\d+(?:,\d+)? \+(\d+)", text)
        if text.startswith("+++ "):
            path = text[6:]
        elif hunk:
            number = int(hunk[1])
        elif text.startswith("+") and path:
            result.setdefault(path, set()).add(number)
            number += 1
        elif text.startswith(" "):
            number += 1
        elif text.startswith("diff "):
            path = None
    return result


def go_line_states(blocks, source):
    """A Go line is covered when every block with code on it ran, partial when only some did."""
    hits = {}
    rows = source.decode("utf-8").split("\n")
    for (first, start, last, end), (_, ran) in blocks.items():
        for number in range(first, last + 1):
            row = rows[number - 1]
            code = row[start - 1 if number == first else 0:end - 1 if number == last else len(row)]
            if code.split("//")[0].strip(" \t{}();,"):
                hits.setdefault(number, set()).add(ran)
    return {n: "partial" if len(ran) == 2 else "covered" if ran == {True} else "uncovered" for n, ran in hits.items()}


def changed(files, added, source_root):
    """Changed-line states over the lines the producer measures."""
    counts = {"covered": 0, "partial": 0, "uncovered": 0}
    for path, numbers in added.items():
        if path not in files:
            continue
        found = files[path]
        states = (go_line_states(found["blocks"], (Path(source_root) / path).read_bytes()) if "blocks" in found
                  else {n: "covered" if hit else "uncovered" for n, hit in found["lines"].items()})
        for number in numbers & states.keys():
            counts[states[number]] += 1
    counts["measured"] = sum(counts.values())
    # Outcomes and entries whose reported line was added; a unit without records gives (0, 0).
    for unit in ("branches", "functions"):
        rows = [row for path, numbers in added.items() for row in files.get(path, {}).get(unit, ()) if row[0] in numbers]
        counts[unit] = (sum(row[1] for row in rows),
                        sum(row[2] for row in rows) if unit == "branches" else len(rows))
    return counts


def junit(paths):
    counts = {"records": 0, "passed": 0, "failed": 0, "error": 0, "skipped": 0}
    for path in paths:
        for case in ET.parse(path).getroot().iter("testcase"):
            kinds = {child.tag for child in case}
            counts["records"] += 1
            counts["error" if "error" in kinds else "failed" if "failure" in kinds
                   else "skipped" if "skipped" in kinds else "passed"] += 1
    return counts


# ------------------------------------------------ the producers' own totals

def producer_totals(out, ecosystem, fmt):
    """Totals the producer printed itself; percentages where it prints nothing better."""
    def text(name):
        return (out / name).read_text(encoding="utf-8")

    if ecosystem == "python" and fmt == "coverage-py":
        t = json.loads(text("py/coverage.json"))["totals"]
        return {"lines": (t["covered_lines"], t["num_statements"]), "branches": (t["covered_branches"], t["num_branches"])}
    if fmt == "cobertura":
        root = ET.fromstring(text(REPORTS[ecosystem, fmt]))
        return {"lines": (int(root.get("lines-covered")), int(root.get("lines-valid"))),
                "branches": (int(root.get("branches-covered")), int(root.get("branches-valid")))}
    if ecosystem == "js":
        t = json.loads(text("js/coverage-summary.json"))["total"]
        return {unit: (t[unit]["covered"], t[unit]["total"]) for unit in ("lines", "branches", "functions")}
    if fmt == "lcov":
        sums = {}
        for key, value in re.findall(r"^(LF|LH|BRF|BRH|FNF|FNH):(\d+)$", text(REPORTS[ecosystem, fmt]), re.MULTILINE):
            sums[key] = sums.get(key, 0) + int(value)
        return {"lines": (sums["LH"], sums["LF"]), "branches": (sums["BRH"], sums["BRF"]),
                "functions": (sums["FNH"], sums["FNF"])}
    if fmt == "go":
        return {"statements_percent": re.search(r"\(statements\)\s+([\d.]+)%", text("go/summary.txt"))[1]}
    if fmt.startswith("gcov"):
        summary = text("c/summary.txt")
        return {"lines_percent": re.search(r"Lines executed:([\d.]+)%", summary)[1],
                "branches_percent": re.search(r"Taken at least once:([\d.]+)%", summary)[1]}
    rows = list(csv.DictReader(text("java/summary.csv").splitlines()))
    return {unit: (sum(int(r[key + "_COVERED"]) for r in rows),
                   sum(int(r[key + "_COVERED"]) + int(r[key + "_MISSED"]) for r in rows))
            for unit, key in (("lines", "LINE"), ("branches", "BRANCH"), ("functions", "METHOD"))}


def cross_check(counts, printed):
    """Mismatches between this oracle and the producer's own totals."""
    wrong = []
    for unit, value in printed.items():
        if unit.endswith("_percent"):
            covered, measured = counts[unit[:-8]]
            places = len(value.partition(".")[2])
            same = f"{100 * covered / measured:.{places}f}" == value
        else:
            same = counts[unit] == value
        if not same:
            wrong.append((unit, value))
    return wrong


def go_functions(out):
    """Function entries from ``go tool cover -func``; a coverprofile has no functions."""
    rates = re.findall(r":\d+:\s+\S+\s+([\d.]+)%", (out / "go/summary.txt").read_text(encoding="utf-8"))
    return sum(float(r) > 0 for r in rates), len(rates)


def checksum_problems(fixtures=FIXTURES):
    listed = json.loads((fixtures / "manifest.json").read_text(encoding="utf-8"))["files"]
    present = {p.relative_to(fixtures).as_posix() for d in ("src", "out") for p in (fixtures / d).rglob("*")
               if p.is_file() and "__pycache__" not in p.parts}
    return sorted(present ^ listed.keys()) + sorted(
        name for name in present & listed.keys()
        if hashlib.sha256((fixtures / name).read_bytes()).hexdigest() != listed[name]["sha256"])


def everything(fixtures=FIXTURES):
    result = {}
    for revision in ("base", "head"):
        out = fixtures / "out" / revision
        rows = result[revision] = {}
        for (ecosystem, fmt), name in REPORTS.items():
            files, units = read_report(out / name, fmt)
            counts = totals(files, units)
            row = rows[f"{ecosystem}/{fmt}"] = dict(counts)
            row["disagrees_with_producer"] = cross_check(counts, producer_totals(out, ecosystem, fmt))
            if revision == "head":
                row["changed_lines"] = changed(files, added_lines(out / "change.diff"), fixtures / "src/head")
        rows["go/go"]["functions_from_go_tool_cover"] = go_functions(out)
        rows["junit"] = {name: junit([out / p for p in paths]) for name, paths in JUNIT.items()}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--fixtures", type=Path, default=FIXTURES)
    args = parser.parse_args()
    problems = checksum_problems(args.fixtures)
    print(json.dumps({"checksum_problems": problems, "counts": everything(args.fixtures)}, indent=1, sort_keys=True))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
