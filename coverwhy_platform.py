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
    "operations-preview": Workflow("coverwhy_ops_preview.__main__", "Review recorded deployment, recovery and operations contracts",
                         "Explicit saved normalized operation receipts; see family catalog",
                         "Advisory; no deployment, provisioning or live-state claim", "experimental source and local preview wheel"),
    "supply-review": Workflow("coverwhy_supply_diagnostics.__main__", "Review saved supply, build and artifact evidence",
                         "Explicit normalized dependency, build, distribution and provenance receipts",
                         "Advisory; no dependency resolution, install or trust guarantee", "experimental source and local preview wheel"),
    "test-ops": Workflow("coverwhy_test_ops.__main__", "Review saved test operation and assurance observations",
                         "Explicit versioned collection, selection, execution and assurance receipts",
                         "Advisory; no test execution or gate", "experimental source and local preview wheel"),
    "runtime-diagnostics": Workflow("coverwhy_runtime_diagnostics.__main__", "Inspect saved runtime and system diagnostic evidence",
                         "Explicit bounded normalized runtime observations; see family catalog",
                         "Advisory; no active probing or root-cause claim", "experimental source and local preview wheel"),
    "source-review": Workflow("coverwhy_source_review.__main__", "Review selected saved source and Git evidence pairs",
                         "Two explicit selected Python source, patch or Git metadata files",
                         "Advisory; no source execution, scanning or runtime compatibility claim", "experimental source and local preview wheel"),
    "interop-diagnostics": Workflow("coverwhy_interop_diagnostics.__main__", "Review selected saved interoperability contracts",
                         "Explicit versioned saved normalized interoperability records",
                         "Advisory; no network, conversion execution or compatibility guarantee", "experimental source and local preview wheel"),
    "native-supply": Workflow("coverwhy_supply_evidence_next.__main__", "Review saved supply-chain producer evidence",
                         "Explicit saved checksums, Git/LFS, compiler, ELF/linker, pip, Node, OCI, source-map, Java and pkg-config receipts",
                         "Advisory; no package resolution, artifact installation or loader trust guarantee", "experimental source and local preview wheel"),
    "test-quality": Workflow("coverwhy_test_quality_later.__main__", "Review saved visual and test quality evidence",
                         "Explicit static PNG, supported sanitizer records and normalized test-model receipts",
                         "Advisory; no test, application, browser or detector execution", "experimental source and local preview wheel"),
    "native-runtime": Workflow("coverwhy_native_runtime", "Inspect saved native runtime witnesses",
                         "Explicit narrow Linux proc, SQLite and supported strace report shapes",
                         "Advisory; no process attachment, system probe or durability proof", "experimental source and local preview wheel"),
    "native-runtime-contracts": Workflow("coverwhy_native_runtime_contracts", "Review saved native runtime contracts",
                         "Explicit narrow Linux fd/namespace, SQLite and OpenSSL output receipts",
                         "Advisory; no active validation, live state or trust decision", "experimental source and local preview wheel"),
    "native-interop": Workflow("coverwhy_native_interop.__main__", "Review selected saved data and API export evidence",
                         "Explicit supported OpenAPI, synthetic cookie headers, CSV, MIME, XLSX, SQLite, image, PDF and Parquet metadata receipts",
                         "Advisory; no live session, formula execution, mail delivery or database access", "experimental source and local preview wheel"),
    "repository-review": Workflow("coverwhy_repo_review_later.__main__", "Review saved repository history and source evidence",
                         "Explicit selected Git producer outputs and Python sources",
                         "Advisory; no Git invocation, source execution, repository scan or compatibility assurance", "experimental source and local preview wheel"),
    "artifact-quality": Workflow("coverwhy_artifact_quality.__main__", "Review recorded generated media and document evidence",
                         "Explicit saved PCM WAV, supported FFprobe, WebVTT and Poppler output",
                         "Advisory; no media playback, rendering, producer execution or perceptual quality claim", "experimental source and local preview wheel"),
    "native-source": Workflow("coverwhy_native_source_later.__main__", "Review recorded compiler and Git source-management evidence",
                         "Explicit selected saved Git, Python source and bounded native compiler receipts",
                         "Advisory; no Git or compiler invocation, source execution or build guarantee", "experimental source and local preview wheel"),
    "native-runtime-events": Workflow("coverwhy_native_runtime_events", "Inspect recorded native event and process boundaries",
                         "Explicit selected saved Linux inotify, task and argv receipts",
                         "Advisory; no active monitoring, process execution or complete state claim", "experimental source and local preview wheel"),
    "python-qa": Workflow("coverwhy_python_qa_evidence.__main__", "Compare saved Python import timing and warning evidence",
                         "Explicit narrow importtime output and caller-saved normalized WarningMessage records",
                         "Advisory; no import, warning capture, project execution or regression cause claim", "experimental source and local preview wheel"),
    "report-archive": Workflow("coverwhy_report_archive.__main__", "Inspect a saved CI report ZIP or review exact pairs of saved ZIP reports",
                         "One or two bounded ordinary report-only local ZIPs; reviewed private plan and scope confirmation for comparison",
                         "Advisory; no extraction, aggregation, inferred provenance or complete-run claim", "experimental source and local preview wheel"),
    "actions-artifact": Workflow("coverwhy_actions_artifact", "Review saved GitHub Actions artifact identity and independently expected download bytes",
                         "Explicit native saved artifact/list JSON and independent expectation, optional run receipt and confirmed exact-file digest",
                         "Advisory; no fetching/deserializing archive contents, authenticated provenance or release gate", "experimental source and local preview wheel"),
    "run-snapshot": Workflow("coverwhy_run_snapshot", "Preserve selected saved reports before rerunning tests",
                         "Explicit report paths, new destination in trusted owned POSIX parent, reviewed plan digest for create",
                         "Explicit local private copy only on supported POSIX; no overwrite, inferred provenance or automatic cleanup", "experimental source and local preview wheel"),
    "run-pack": Workflow("coverwhy_run_pack", "Inspect saved test/coverage directories or review exact report pairs together",
                         "Selected ordinary directories, optional explicit relative reports and reviewed local plan plus comparable scope confirmation",
                         "Advisory per-report observations only; no aggregation, mutation or merge approval", "experimental source and local preview wheel"),
    "changed-source-pack": Workflow("coverwhy_changed_source_pack", "Review selected changed Python source files together",
                         "Two explicit existing roots, exact relative source path selection, reviewed plan token and scope for run",
                         "Advisory fixed source checks only; no discovery, source execution or compatibility assurance", "experimental source and local preview wheel"),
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



# Direct console commands are distinct from the platform's static route table.
# Keep this reviewed inventory synchronized with the packaging manifest.
# Metadata registration is evidence of a declaration, not proof of execution.
DIRECT_COMMANDS = {
    "coverwhy": ("coverwhy:main", "Compare saved coverage reports", "established_core"),
    "coverwhy-baseline": ("baseline:main", "Create or verify baseline manifests", "established_core"),
    "coverwhy-tests": ("testhealth:main", "Diagnose and compare JUnit reports", "established_core"),
    "coverwhy-platform": ("coverwhy_platform:main", "Explore local workflow routes and guidance", "platform_preview"),
    "coverwhy-history": ("coverwhy_history:main", "Record and query explicit local history", "candidate_preview"),
    "coverwhy-gcov": ("coverwhy_gcov:main", "Compare saved GNU gcov reports", "candidate_preview"),
    "coverwhy-merge-lines": ("coverwhy_multi_report:main", "Merge selected comparable line reports", "candidate_preview"),
    "coverwhy-diff": ("coverwhy_candidate_diff:main", "Evaluate changed-line evidence", "candidate_preview"),
    "coverwhy-quality-union": ("coverwhy_quality_union_cli:main", "Review saved quality reports together", "candidate_preview"),
    "coverwhy-check": ("coverwhy_policy:main", "Evaluate an explicit local coverage policy", "candidate_preview"),
    "coverwhy-ci": ("coverwhy_ci:main", "Review explicitly supplied local CI evidence", "candidate_preview"),
    "coverwhy-migrate": ("coverwhy_codecov_migrate:main", "Review supported local coverage configuration migration", "candidate_preview"),
    "coverwhy-portfolio-coverage": ("coverwhy_portfolio_analytics:main", "Compare selected portfolio coverage endpoints", "candidate_preview"),
    "coverwhy-portfolio-trend": ("coverwhy_portfolio_trend:main", "Review explicit portfolio checkpoints and gaps", "candidate_preview"),
    "coverwhy-portfolio-tests": ("coverwhy_test_portfolio:main", "Review ordered per-project test windows", "candidate_preview"),
    "coverwhy-portfolio-timing": ("coverwhy_test_portfolio_timing:main", "Compare explicit per-project timing windows", "candidate_preview"),
    "coverwhy-portfolio": ("coverwhy_portfolio_review:main", "Combine separate coverage and test observations", "candidate_preview"),
    "coverwhy-portfolio-prepare": ("coverwhy_portfolio_prepare:main", "Prepare explicit portfolio manifests locally", "candidate_preview"),
    "coverwhy-jacoco-groups": ("coverwhy_jacoco_group_aliases:main", "Review native JaCoCo display groups", "candidate_preview"),
    "coverwhy-pr-check-preview": ("coverwhy_pr_check_preview:main", "Render a local preview of evaluated PR evidence", "candidate_preview"),
    "coverwhy-pr-local-summary": ("coverwhy_pr_local_summary:main", "Render local PR review Markdown", "candidate_preview"),
}

_INSTALL_LIMIT = (
    "Only CoverWhy distribution metadata visible to this interpreter was inspected. "
    "Registration does not establish launcher availability on PATH, executable behavior, "
    "matching source identity, native CI/hosted integration, or publication status. "
    "No listed command target was loaded or executed."
)


def installed_inventory() -> dict[str, Any]:
    """Read the selected interpreter's distribution declarations without loading targets."""
    from importlib import metadata

    version = None
    targets: Optional[dict[str, list[str]]] = None
    try:
        distribution = metadata.distribution("coverwhy")
        version = distribution.version
        targets = {}
        for entry in distribution.entry_points:
            if entry.group == "console_scripts" and entry.name in DIRECT_COMMANDS:
                targets.setdefault(entry.name, []).append(entry.value)
    except (metadata.PackageNotFoundError, OSError, ValueError):
        targets = None
        version = None
    commands = []
    for name, (expected, task, maturity) in DIRECT_COMMANDS.items():
        if targets is None:
            state = "metadata_unavailable"
        else:
            observed = targets.get(name, [])
            state = ("registered" if observed == [expected] else
                     "not_registered" if not observed else
                     "different_registration" if len(observed) == 1 else "ambiguous_registration")
        commands.append({"command": name, "task": task, "maturity": maturity, "registration": state,
                         "help": [name, "--help"] if state == "registered" else None})
    return {
        "schema": "coverwhy-installed-command-inventory-v1",
        "status": "metadata_read" if targets is not None else "metadata_unavailable",
        "distribution_version": version,
        "published_release_claim": False,
        "registered": sum(row["registration"] == "registered" for row in commands),
        "reviewed": len(commands),
        "commands": commands,
        "limitations": _INSTALL_LIMIT,
    }


def _installed(rest: list[str]) -> int:
    if rest in (["-h"], ["--help"]):
        return _write("coverwhy-platform installed [--json]\n"
                      "List reviewed direct console commands registered by local CoverWhy package metadata.\n"
                      + _INSTALL_LIMIT + "\n")
    if rest not in ([], ["--json"]):
        return _error()
    result = installed_inventory()
    if rest:
        rendered = json.dumps(result, ensure_ascii=True, indent=2, allow_nan=False) + "\n"
    else:
        rendered = (
            f"Reviewed direct console commands: {result['registered']}/{result['reviewed']} registered. "
            f"Metadata: {result['status']}.\n"
            + "\n".join(f"  {row['command']:<30} {row['registration']:<23} {row['maturity']}: {row['task']}"
                        for row in result["commands"])
            + "\n\n" + _INSTALL_LIMIT + "\n"
            + "Use COMMAND --help when registered, or coverwhy-platform catalog for static workflow routes.\n"
        )
    return _write(rendered) or (2 if result["status"] == "metadata_unavailable" else 0)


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
        "  coverwhy-platform installed [--json]\n"
        "  coverwhy-platform demo\n"
        "  coverwhy-platform guide list | show FAMILY WORKFLOW\n"
        "  coverwhy-platform WORKFLOW --help\n\n"
        f"{entries}\n\n"
        "All existing coverwhy, coverwhy-tests and coverwhy-baseline commands are preserved.\n"
        "Select one workflow and explicit inputs. Use route help for supported formats.\n"
        "The launcher does not run discovered shell commands, project tests, applications or deployments.\n"
        "Run-snapshot create deliberately preserves a new local copy only after a reviewed plan; see its help.\n"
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
    text = "Open this trusted source folder in VS Code and follow README.md: " + str(directory) + "\n"
    # A native path must be exact when displayed. On a narrow console an
    # escaped filename is not a usable filesystem path, and writing the
    # unencodable name would raise UnicodeEncodeError. Use its lossless
    # ASCII local URI only when the native path cannot be represented.
    encoding = getattr(sys.stdout, "encoding", None)
    if encoding:
        try:
            text.encode(encoding, errors="strict")
        except UnicodeEncodeError:
            text = ("The console cannot display this folder's native path. Use a UTF-8 terminal to show it, "
                    "or locate the trusted source folder using this local URI: "
                    + directory.as_uri() + "\n")
    return _write(text)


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
    if command == "installed":
        return _installed(rest)
    if command == "demo":
        return _demo() if not rest else _error()
    if command == "guide":
        # First-use help is an interface, not a new diagnostic selector.
        from coverwhy_first_use_guide import main as guide_main
        return int(guide_main(rest or ["list"]))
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
