"""One explicit, offline entrypoint for the local CoverWhy platform preview."""
from __future__ import annotations

import contextlib
from dataclasses import dataclass
import importlib
import io
import json
from pathlib import Path
import sys
from typing import Any, Optional

from coverwhy_preview_resources import example_path, workbench_path, workspace_examples


@dataclass(frozen=True)
class Workflow:
    module: str
    task: str
    input_contract: str
    decision: str
    availability: str = "source and local preview wheel"


WORKFLOWS = {
    "coverage": Workflow("coverwhy", "Explain test coverage change", "Saved Go, coverage.py JSON, LCOV or Cobertura reports",
                         "Existing coverage gates retain their meaning and exit status"),
    "tests": Workflow("testhealth", "Inspect JUnit results or compare runs", "Explicit saved compatible JUnit files",
                      "Existing strict comparison gates; diagnose/compare/history/changes are advisory"),
    "baseline": Workflow("baseline", "Create or verify local baseline manifests",
                         "Explicit local manifests, reports and declared config files",
                         "Existing local baseline behavior; network fetch stays outside this launcher"),
    "workspace": Workflow("coverwhy_workspace.__main__", "Find explicit local reports and propose pairings",
                          "Selected local directory or configs and optional saved provenance manifests",
                          "Planner only; never dispatches proposed commands automatically"),
    "doctor": Workflow("coverwhy_doctor", "Start with one report, then review and confirm exact report pairs",
                       "Selected local directory, report or explicit pair with reviewed SHA-256 fingerprints",
                       "Current facts or confirmed byte comparison only; advisory"),
    "ci": Workflow("coverwhy_ci_doctor", "Explain a saved CI failure and missing evidence in one step",
                   "Saved log/archive, explicit local manifest and optional saved paired run metadata",
                   "Advisory evidence, not a root cause or inferred successful job"),
    "pr-health": Workflow("coverwhy_pr_health", "Review selected saved comparison evidence together",
                          "Explicit supported specialist comparison JSON reports and expected evidence families",
                          "Advisory: missing/invalid evidence stays visible; no merge approval"),
    "logs": Workflow("coverwhy_ci_preview", "Analyze saved CI log evidence", "Saved bounded log, selected ZIP member, or job metadata",
                     "Advisory; no live CI download, cause or merge gate"),
    "diagnostics": Workflow("coverwhy_product_preview", "Compare build, code, security and review evidence",
                            "Explicitly saved supported reports and manifests; see route-specific help",
                            "Standalone diagnostics and existing explicitly selected advisory policies"),
    "workbench": Workflow("", "Open a private offline workbench for supported saved evidence",
                          "Selected supported local JSON or bounded plain raw CI log in browser",
                          "Local HTML only; open explicitly, no network or merge gate"),
    "editor": Workflow("", "Try the local VS Code development-host preview",
                       "Trusted source checkout and explicitly selected reports or reviewed JSON",
                       "Source-only extension, no automatic installation", "source checkout only"),
    "runtime": Workflow("coverwhy_expansion_preview", "Compare runtime, deployment and data evidence",
                        "Explicit saved package/profile/telemetry/database/HAR/web/config/CSV/locale inputs",
                        "Advisory observations; no live service or deployment verdict"),
    "command-behavior": Workflow("coverwhy_command_changes", "Compare recorded CLI termination and output behavior",
                         "Explicit matching saved execution receipts and optional behavior contract",
                         "Advisory; never executes recorded commands"),
    "environment": Workflow("coverwhy_environment_changes", "Review recorded environment drift and requirements",
                         "Saved descriptors or an explicitly requested allowlisted current-interpreter snapshot",
                         "Advisory; no arbitrary settings or environment-variable scan"),
    "timeline": Workflow("coverwhy_evidence_timeline", "Find observed departures and eligible prior references",
                         "Explicit chronologically ordered comparable evidence receipts",
                         "Advisory; no causation or inferred Git history"),
    "response-contract": Workflow("coverwhy_response_contract", "Validate saved response observations against declarations",
                         "Explicit saved response examples and narrow declared contract",
                         "Advisory; no live service or general schema validation"),
    "documentation": Workflow("coverwhy_doc_evidence", "Review recorded documentation checks and drift",
                         "Saved link outcomes, declaration inventories and snippet validation receipts",
                         "Advisory; no link fetching or snippet execution"),
    "build-evidence": Workflow("coverwhy_build_changes", "Explain recorded output rebuild and cache changes",
                         "Saved Ninja logs and optional explicit graph/cache metadata",
                         "Advisory; no build execution or guessed cache hits"),
    "architecture": Workflow("coverwhy_architecture_changes", "Review recorded source graph changes and dependency paths",
                         "Explicit saved logical source graph and optional boundary policy",
                         "Advisory; no source scanning or runtime import claim"),
    "eval": Workflow("coverwhy_eval_changes", "Review paired saved evaluation results and accounting",
                         "Explicit local result interchange with dataset/settings scope",
                         "Advisory; no model call, universal accuracy or fairness claim"),
    "context": Workflow("coverwhy_context_changes", "Relate explicitly bound diagnostic findings to recorded patch facts",
                         "Saved Git patch and exact canonical report binding manifest",
                         "Advisory; no fuzzy joins, source reads, or root cause claim"),
    "crash": Workflow("coverwhy_crash_changes", "Compare recorded error families and affected population evidence",
                         "Explicit sanitized event interchange and declared capture/population scope",
                         "Advisory; no native crash collection or cause claim"),
    "compatibility": Workflow("coverwhy_compatibility_matrix", "Audit exact release-candidate native matrix evidence",
                         "Explicit expected platform/check matrix and saved candidate/provider/receipt evidence",
                         "Advisory; unavailable and unverified are not passes"),
    "lineage": Workflow("coverwhy_lineage_changes", "Review recorded pipeline execution and artifact lineage",
                         "Explicit saved pipeline receipt, required stage/output/partition declarations and metadata",
                         "Advisory; no artifact access, transformation replay or stale-output claim"),
}

_PRIVACY = (
    "The platform launcher keeps reports local and never routes the existing network fetch operation; "
    "it does not run project code, follow a discovered command or open a browser. "
    "Scope, filenames, identifiers, raw test details, and numeric evidence may still be sensitive depending "
    "on the selected workflow. Review results before sharing; select only intended local inputs."
)


def catalog() -> dict[str, Any]:
    return {"schema": 1, "status": "local_platform_preview", "published_release_claim": False,
            "workflows": [
                {"command": command, "task": workflow.task, "input": workflow.input_contract,
                 "decision": workflow.decision, "availability": workflow.availability}
                for command, workflow in WORKFLOWS.items()
            ], "privacy": _PRIVACY}


def _write(text: str) -> int:
    # Use the already-tested cross-platform stdout quarantine for the launcher
    # itself. Delegated legacy commands preserve their original semantics.
    from coverwhy_safe_output import (
        broken_stdout_error as _broken_stdout_error,
        discard_failed_stdout as _discard_failed_stdout,
        stdout_is_pipe as _stdout_is_pipe,
    )
    pipe = _stdout_is_pipe()
    try:
        sys.stdout.write(text)
        sys.stdout.flush()
    except OSError as error:
        _discard_failed_stdout()
        if _broken_stdout_error(error, pipe):
            return 0
        print("Could not write platform output.", file=sys.stderr)
        return 2
    return 0


def _help() -> str:
    entries = "\n".join(f"  {name:<13} {wf.task}" for name, wf in WORKFLOWS.items())
    return (
        "CoverWhy local platform preview (not a published release)\n\n"
        "  coverwhy-platform catalog [--json]\n"
        "  coverwhy-platform demo\n"
        "  coverwhy-platform WORKFLOW --help\n\n"
        f"{entries}\n\n"
        "All existing coverwhy, coverwhy-tests and coverwhy-baseline commands are preserved.\n"
        "Select one workflow and explicit inputs. Use route help for supported formats.\n"
        "The launcher does not run discovered shell commands, project tests, applications or deployments.\n"
    )


def _error() -> int:
    # Do not reproduce arbitrary argv in the platform-level error.
    print("Unknown platform command or options. Use --help.", file=sys.stderr)
    return 2


def _demo_result(command: str, args: list[str]) -> dict[str, Any]:
    selected = importlib.import_module(WORKFLOWS[command].module)
    with contextlib.redirect_stdout(io.StringIO()) as output:
        status = selected.main(args + ["--json"])
    if status:
        raise ValueError("bundled example could not be processed")
    data = json.loads(output.getvalue())
    if not isinstance(data, dict):
        raise ValueError("bundled example could not be processed")
    return data


def _demo() -> int:
    # Invoke real analyzers on reviewed static example files; no test runner,
    # project script, live CI or artifact fetching is involved.
    from coverwhy import main as coverage_main
    from coverwhy_expansion_preview import main as runtime_main
    from coverwhy_workspace.__main__ import main as workspace_main

    if _write("Example 1: why coverage changed (saved Go profiles)\n"):
        return 2
    result = coverage_main([str(example_path("base.out")), str(example_path("head.out")), "--explain"])
    if result:
        return int(result)
    if _write("\nExample 2: discover the two reports in a saved Python workspace\n"):
        return 2
    try:
        # Package managers such as uv may hardlink trusted static assets.
        # Only the reviewed demo reports are copied into fresh private local
        # files; ordinary workspace/doctor input validation is unchanged.
        with workspace_examples() as kits:
            result = workspace_main(["scan", str(kits / "python" / "head")])
            if result:
                return int(result)
            current = _demo_result("doctor", [str(kits / "go" / "head")])
        ci = _demo_result("ci", [str(example_path("ci-doctor/before-test.txt"))])
        health = _demo_result("pr-health", ["--expect", "coverage", "--expect", "tests", "--expect", "security",
                                          "--report", "coverage", str(example_path("pr-health/coverage.json")),
                                          "--report", "tests", str(example_path("pr-health/tests.json"))])
        lines = (
            "\nExample 3: first-run doctor, CI explanation and PR evidence overview\n"
            f"Doctor: {current['metrics']['covered']} of {current['metrics']['measured']} recorded statements covered "
            "(current report only).\n"
            f"CI: {len(ci['diagnostic_groups'])} diagnostic group(s); "
            "saved job metadata absent, outcome not established.\n"
            f"PR health: {health['counts']['review_observed']} review observation rows, "
            f"{health['counts']['missing']} expected evidence row missing. No merge verdict.\n"
        )
    except (OSError, ValueError, KeyError, TypeError):
        print("Bundled orchestration example could not be processed.", file=sys.stderr)
        return 2
    if _write(lines + "\nExample 4: nine local runtime/deployment diagnostic workflows\n"):
        return 2
    return int(runtime_main(["demo"]))


def _local_interface(command: str, args: list[str]) -> int:
    if args not in ([], ["--path"], ["-h"], ["--help"]):
        return _error()
    if command == "workbench":
        if args in (["-h"], ["--help"]):
            return _write("Open coverwhy-platform workbench [--path] to locate the bundled local HTML. "
                          "No browser, server or network request is started.\n")
        path = workbench_path()
        if not path.is_file():
            print("The reviewed workbench HTML is unavailable in this preview.", file=sys.stderr)
            return 2
        return _write("Open this local file in a modern browser: " + path.resolve().as_uri() + "\n")
    if args in (["-h"], ["--help"]):
        return _write("The VS Code option is a source-only development-host preview. "
                      "Run coverwhy-platform editor from a trusted source checkout; open the reported "
                      "folder in VS Code yourself and follow its README. No extension is installed.\n")
    directory = Path(__file__).resolve().parent / "editor" / "coverwhy-vscode"
    if not (directory / "package.json").is_file():
        print("The editor preview requires the trusted source checkout; it is not included in the Python wheel.",
              file=sys.stderr)
        return 2
    return _write("Open this trusted source folder in VS Code and follow README.md: " + str(directory) + "\n")


def main(argv: Optional[list[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args in (["--help"], ["-h"]):
        return _write(_help())
    command, rest = args[0], args[1:]
    if command == "catalog":
        if rest == ["--json"]:
            return _write(json.dumps(catalog(), ensure_ascii=True, indent=2, allow_nan=False) + "\n")
        if not rest:
            return _write("\n".join(f"{name}: {wf.task}; {wf.input_contract}"
                                    for name, wf in WORKFLOWS.items()) + "\n")
        return _error()
    if command == "demo":
        return _demo() if not rest else _error()
    if command in ("workbench", "editor"):
        return _local_interface(command, rest)
    workflow = WORKFLOWS.get(command)
    if workflow is None:
        return _error()
    if command == "baseline":
        if not rest or rest in (["--help"], ["-h"]):
            return _write("Platform baseline: config-hash, create, verify (local operations only).\n"
                          "Run coverwhy-platform baseline COMMAND --help. "
                          "The existing coverwhy-baseline command is unchanged.\n")
        if rest[0] not in ("config-hash", "create", "verify"):
            print("The platform baseline route supports local operations only. Existing coverwhy-baseline is unchanged.",
                  file=sys.stderr)
            return 2
    if command == "tests" and rest:
        # The platform's explicitly selected advisory commands must not
        # change meaning when an unrelated file in cwd has the same name.
        # The original coverwhy-tests entrypoint retains its legacy
        # two-file/file-name disambiguation; "--" escapes a literal name here.
        from testhealth import COMMANDS as test_advisory_commands

        if rest[0] in test_advisory_commands:
            from coverwhy_tests_cli import main as advisory_tests_main

            return int(advisory_tests_main(rest))
    # Only fixed reviewed modules can be imported. Each owning CLI interprets
    # its own argv (including --); no shell, dynamic file imports or rewriting.
    selected = importlib.import_module(workflow.module)
    return int(selected.main(rest))


if __name__ == "__main__":
    raise SystemExit(main())
