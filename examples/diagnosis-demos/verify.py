#!/usr/bin/env python3
"""Check every demo offline: expected.json == independent oracle == CoverWhy's JSON.

Also checks that totals printed by the original tools are in existing-tools.txt and that
each README quotes CoverWhy's current headline. Usage: verify.py [DEMOS_DIR]
"""
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
COVERWHY = HERE.parent.parent / "coverwhy.py"
sys.path.insert(0, str(HERE))
import oracle  # noqa: E402


def coverwhy(*args):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    run = subprocess.run([sys.executable, str(COVERWHY), *map(str, args), "--json"],
                         env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if run.returncode:
        raise RuntimeError(run.stderr.decode("utf-8", "replace"))
    return json.loads(run.stdout.decode("utf-8"))


def check_case(folder, case):
    problems = []

    def same(what, expected, actual):
        if expected != actual:
            problems.append(f"{folder.name}/{case['name']}: {what}: expected {expected}, got {actual}")

    base, head = folder / "reports" / case["base"], folder / "reports" / case["head"]
    before, after = oracle.coverage(base), oracle.coverage(head)
    same("oracle base total", case["before"], oracle.total(before))
    same("oracle head total", case["after"], oracle.total(after))
    changed = {f: [before.get(f, [0, 0]), after.get(f, [0, 0])] for f in {**before, **after}
               if before.get(f) != after.get(f)}
    same("oracle changed files", case["changed_files"], changed)
    same("oracle file list differs", case["file_list_differs"], set(before) != set(after))

    args = [base, head, "--explain"]
    if "tests" in case:
        junit = [folder / "reports" / name for name in case["junit"]]
        same("oracle tests", case["tests"], oracle.tests(*junit))
        args += ["--tests", *junit]
    report = coverwhy(*args)
    diagnosis = report["diagnosis"]
    same("CoverWhy before", case["before"], report["before"])
    same("CoverWhy after", case["after"], report["after"])
    same("CoverWhy changed files", changed,
         {row["file"]: [row["before"], row["after"]] for row in report["files"]})
    same("CoverWhy scope_changed", case["file_list_differs"], report["scope_changed"])
    same("CoverWhy code", case["code"], diagnosis["code"])
    same("CoverWhy severity", case["severity"], diagnosis["severity"])
    if "tests" in case:
        health, want = report["test_health"], case["tests"]
        sides = health["baseline"], health["candidate"]
        same("CoverWhy records", want["records"], [side["records"] for side in sides])
        for outcome in ("passed", "skipped"):
            same(f"CoverWhy {outcome}", want[outcome], [side["outcomes"][outcome] for side in sides])
        for key, category in (("newly_failing", "regression"), ("newly_skipped", "newly_skipped"),
                              ("absent_in_head", "baseline_only")):
            same(f"CoverWhy {key}", want[key], health["change_counts"].get(category, 0))
    if "identical_to_head" in case:
        twin = coverwhy(base, folder / "reports" / case["identical_to_head"], "--explain")
        same("same CoverWhy result without --tests", True, coverwhy(base, head, "--explain") == twin)
    if diagnosis["headline"] not in (folder / "README.md").read_text(encoding="utf-8"):
        problems.append(f"{folder.name}/{case['name']}: README does not quote: {diagnosis['headline']}")
    return problems


def verify(root=HERE):
    problems, cases = [], 0
    folders = sorted(path.parent for path in Path(root).glob("*/expected.json"))
    for folder in folders:
        expected = json.loads((folder / "expected.json").read_text(encoding="utf-8"))
        recorded = (folder / "existing-tools.txt").read_text(encoding="utf-8")
        for text in expected["original_tool_totals"]:
            if text not in recorded:
                problems.append(f"{folder.name}: not in existing-tools.txt: {text}")
        for case in expected["cases"]:
            cases += 1
            problems += check_case(folder, case)
    if len(folders) != 5:
        problems.append(f"expected 5 demos, found {len(folders)}")
    return cases, problems


if __name__ == "__main__":
    count, found = verify(Path(sys.argv[1]) if len(sys.argv) > 1 else HERE)
    print("\n".join(found) or f"All {count} cases match the independent counts.")
    sys.exit(1 if found else 0)
