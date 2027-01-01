"""Prepare explicit local portfolio selections once, without discovering or joining runs."""
from __future__ import annotations

import json
from pathlib import Path
import sys

import coverwhy_portfolio_analytics as coverage
import coverwhy_portfolio_review as review
import coverwhy_test_portfolio as tests
from coverwhy_evidence_io import EvidenceArgumentParser

SCHEMA = "coverwhy-local-portfolio-preparation-v1"


def _absolute(path: str) -> str:
    if not path.strip():
        raise ValueError("empty report path")
    return str(Path(path).absolute())


def _save(path: Path, value: object) -> None:
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, ensure_ascii=True)
        stream.write("\n")


def prepare(output: Path, members: list[list[str]], windows: list[list[str]],
            same_scope_per_project: bool) -> dict:
    # Preserve the existing explicit eight-field coverage selection and
    # ordered JUnit report slots. A '-' JUnit slot is explicitly unavailable.
    # Convert paths relative to the caller's cwd, not the new output directory.
    selected = [[*row[:-1], _absolute(row[-1])] for row in members]
    projects = []
    for window in windows:
        if len(window) < 3:
            raise ValueError("each project requires at least two report slots")
        project, *reports = window
        projects.append(tests.ProjectSeries(project, [
            None if name == "-" else _absolute(name) for name in reports]))
    # The actual downstream validator enforces exact cohort labels and the
    # covered/measured and record-scope contracts. No inferred alignment.
    result = review.compose_review(coverage._selected(selected), projects,
                                   same_scope_per_project=same_scope_per_project)
    manifest = {"projects": [{"project": p.project, "reports": list(p.reports)} for p in projects]}
    output = output.absolute()
    test_path = output / "tests-manifest.json"
    args = [arg for row in selected for arg in ("--member", *row)]
    args.extend(("--test-manifest", str(test_path), "--same-scope-per-project"))
    receipt = {"schema": SCHEMA, "status": result["status"],
               "advisory_only": True, "same_scope_per_project_asserted": True,
               "project_labels": result["cohort"]["project_labels"],
               "repository_identity_verified": False, "endpoint_alignment": "not_established",
               "coverage_members": "coverage-members.json", "test_manifest": "tests-manifest.json",
               "review_arguments": "review-arguments.json",
               "limits": ["Coverage members remain explicit caller selections; JUnit slots are separately ordered.",
                          "Validation describes the selected files read now, not a future immutable receipt.",
                          "The command does not discover reports, run tests or establish time/commit alignment."]}
    # Only create new local output after both actual helper validations.
    output.mkdir(mode=0o700)
    _save(output / "coverage-members.json", selected)
    _save(test_path, manifest)
    _save(output / "review-arguments.json", args)
    _save(output / "preparation.json", receipt)
    return receipt


def main(argv=None):
    parser = EvidenceArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path, help="new output directory (must not exist)")
    parser.add_argument("--member", action="append", required=True, nargs=8,
                        metavar=("PROJECT", "BRANCH", "SCOPE", "FLAG", "UNIT", "BASE_RUN", "HEAD_RUN", "FILE"),
                        help="same explicit selection as coverwhy-portfolio-coverage; repeat per project")
    parser.add_argument("--junit", action="append", required=True, nargs="+", metavar="FIELD",
                        help="PROJECT followed by ordered report paths, oldest first; '-' is an explicit unavailable slot")
    parser.add_argument("--same-scope-per-project", required=True, action="store_true",
                        help="assert comparable JUnit settings within each project only")
    args = parser.parse_args(argv)
    try:
        result = prepare(args.output, args.member, args.junit, args.same_scope_per_project)
    except (ValueError, OSError, TypeError, KeyError, OverflowError, RecursionError):
        print("Invalid explicit portfolio selection or output directory; inspect the supplied local paths and labels.",
              file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=True))
    # Prepared incomplete evidence stays incomplete; no guessed replacement.
    return 0 if result["status"] == "observations" else 2


if __name__ == "__main__":
    raise SystemExit(main())
