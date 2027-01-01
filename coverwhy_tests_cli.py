"""Commands behind `coverwhy-tests diagnose|compare|history|changes|demo`. Advisory: exit 0 or 2, never 1."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
import tempfile
from typing import Callable, List, NoReturn, Optional, Sequence

import coverwhy
import coverwhy_triage as triage
from testhealth import ReportError

COMMANDS = ("diagnose", "compare", "history", "changes", "demo")
GROUPS, TESTS = 5, 5       # shown before "and N more"
MD_GROUPS, MD_TESTS = 10, 10
NO_LIMIT = 10 ** 9


def _t(value: object) -> str:
    """Report text for a terminal or a CI log. Callers never put it at the start of a line."""
    return coverwhy._printable(value)


class _Out:
    """Collects lines. Text and Markdown differ only in how report text is escaped and nested."""

    def __init__(self, markdown: bool, show_all: bool):
        self.markdown = markdown
        self.lines: List[str] = []
        self.groups = NO_LIMIT if show_all else MD_GROUPS if markdown else GROUPS
        self.tests = NO_LIMIT if show_all else MD_TESTS if markdown else TESTS
        self.hint = "" if show_all or markdown else " (--all lists every one)"

    def text(self, value: object) -> str:
        if not self.markdown:
            return _t(value)
        # In one pass: the entities themselves contain "&", "#" and ";".
        escaped = re.sub(r"[&<>\"'\\|\[\]`*_~#@$]", lambda m: f"&#{ord(m.group())};", _t(value))
        return escaped.replace("://", "&#58;//").replace("www.", "www&#46;")

    def headline(self, value: str) -> None:
        self.lines += [f"**{self.text(value)}**", ""] if self.markdown else [self.text(value), ""]

    def section(self, title: str) -> None:
        if self.lines and self.lines[-1]:
            self.lines.append("")
        self.lines += [f"#### {title}", ""] if self.markdown else [title]

    def item(self, value: str, level: int = 1, marker: str = "-") -> None:
        self.lines.append(("    " * (level - 1) if self.markdown else "  " + "   " * (level - 1)) + f"{marker} {value}")

    def names(self, names: Sequence[str], level: int = 2) -> None:
        for name in names[:self.tests]:
            self.item(self.text(name), level)
        if len(names) > self.tests:
            self.item(f"and {len(names) - self.tests} more{self.hint}", level)

    def result(self) -> str:
        return "\n".join(self.lines).rstrip("\n")


def _groups(out: _Out, clusters: List[dict]) -> None:
    for number, cluster in enumerate(clusters[:out.groups], 1):
        kind = "" if cluster["kind"] in ("unclassified", "exception") or f"[{cluster['kind']}]" in cluster["signature"] else f" ({cluster['kind']})"
        out.item(f"{triage._n(cluster['count'], 'test')}{kind}: {out.text(cluster['signature'])}", 1, f"{number}.")
        rows = cluster["tests"]
        out.names([row["test"] for row in rows])
        if cluster["masked"]:
            out.item(f"differs between tests: {', '.join(cluster['masked'])}. First message: {out.text(rows[0]['message'])}", 2)
    rest = clusters[out.groups:]
    if rest:
        out.item(f"and {triage._n(sum(c['count'] for c in rest), 'test')} in {triage._n(len(rest), 'smaller group')}{out.hint}")


def _footer(out: _Out, result: dict) -> None:
    if result.get("next_steps"):
        out.section("What to do next")
        for number, step in enumerate(result["next_steps"], 1):
            out.item(out.text(step), 1, f"{number}.")
    out.lines += ["", ("Limits: " if not out.markdown else "_Limits:_ ") + out.text(result["limits"])]


def _diagnose_lines(out: _Out, result: dict) -> None:
    out.headline(result["headline"])
    if result["clusters"]:
        out.section("Failure groups, largest first")
        _groups(out, result["clusters"])
        out.section("Where the failures are")
        for row in result["hot_spots"][:out.groups]:
            out.item(f"{out.text(row['name'])}: {row['failing']} of {triage._n(row['tests'], 'test')}")
        if len(result["hot_spots"]) > out.groups:
            out.item(f"and {len(result['hot_spots']) - out.groups} more{out.hint}")
    if result["skips"]:
        out.section(f"Skipped tests: {result['counts']['skipped']}")
        for row in result["skips"][:out.groups]:
            out.item(f"{row['count']}: {out.text(row['reason'] or 'no reason given in the report')}")
        if len(result["skips"]) > out.groups:
            out.item(f"and {triage._n(len(result['skips']) - out.groups, 'more reason')}{out.hint}")
    if result["unknown"]:
        out.section(f"Unknown outcome: {len(result['unknown'])}")
        out.names([row["test"] for row in result["unknown"]], 1)
    checks = result["completeness"]
    out.section("Is the report complete?")
    for note in checks["notes"]:
        out.item(out.text(note["text"]))
    if checks["status"] == "consistent":
        out.item("Its totals match the tests it lists. That does not prove that every test ran.")
    elif checks["status"] == "not_declared":
        out.item("Unknown: the report does not state how many tests there should be.")
    if result["ignored_files"]:
        out.item(f"{triage._n(result['ignored_files'], 'other file')} in the folder {triage._is(result['ignored_files'])} not a test report and left out.")
    if result["slowest"] and float(result["slowest"][0]["seconds"]) >= 1:
        out.section("Slowest tests (one measurement each)")
        for row in result["slowest"]:
            out.item(f"{float(row['seconds']):.1f} s  {out.text(row['test'])}")
    _footer(out, result)


def _totals(row: dict) -> str:
    return f"{row['tests']} ({row['passed']} passed, {row['failed'] + row['errors']} failed, {row['skipped']} skipped" + (
        f", {row['unknown']} unknown)" if row["unknown"] else ")")


def _integrity(out: _Out, result: dict) -> None:
    if result["integrity"]:
        out.section("Problems in the reports")
        for note in result["integrity"]:
            out.item(f"{note['run']}: {out.text(note['text'])}")


def _compare_lines(out: _Out, result: dict, heading: bool = True) -> None:
    """The full comparison, or only what the combined summary has not said yet."""
    if heading:
        out.headline(result["headline"])
    out.item(f"Older run: {_totals(result['before'])}")
    out.item(f"Newer run: {_totals(result['after'])}")
    if result["new_failure_groups"]:
        out.section("New failures, grouped by error")
        _groups(out, result["new_failure_groups"])
    if not heading:
        _integrity(out, result)
        return
    outcomes, scope = result["outcomes"], result["scope"]
    if outcomes["message_changed"]:
        out.section(f"Still failing, with different error text: {len(outcomes['message_changed'])}")
        for row in outcomes["message_changed"][:out.tests]:
            out.item(out.text(row["test"]))
            out.item("before: " + out.text(row["error_before"]), 2)
            out.item("now: " + out.text(row["error"]), 2)
        if len(outcomes["message_changed"]) > out.tests:
            out.item(f"and {len(outcomes['message_changed']) - out.tests} more{out.hint}")
    for name, title in (("fixed", "Fixed"), ("newly_skipped", "Newly skipped"), ("no_longer_skipped", "No longer skipped"),
                        ("unknown", "Outcome unknown in one run")):
        if outcomes[name]:
            out.section(f"{title}: {len(outcomes[name])}")
            out.names([row["test"] for row in outcomes[name]], 1)
    same = [row for row in outcomes["still_failing"]]
    if same:
        out.section(f"Failing in both runs: {len(same)}")
        out.names([row["test"] for row in same], 1)
    if scope["missing"] or scope["added"] or scope["ambiguous"]:
        out.section("Changes in which tests are listed")
        for row in scope["vanished_groups"][:out.groups]:
            out.item(f"nothing left from {out.text(row['name'])} ({triage._n(row['tests'], 'test')})")
        if scope["missing"]:
            out.item(f"{triage._n(len(scope['missing']), 'test')} only in the older report ({result['missing_that_ran']} listed with non-skipped outcomes)")
            out.names([row["test"] for row in scope["missing"]])
        if scope["added"]:
            out.item(f"{triage._n(len(scope['added']), 'test')} only in the newer report")
            out.names([row["test"] for row in scope["added"]])
        if scope["ambiguous"]:
            out.item(f"{triage._n(len(scope['ambiguous']), 'test name')} used more than once or incomplete, so not matched")
            out.names([row["test"] for row in scope["ambiguous"]])
        for row in scope["possible_renames"][:out.groups]:
            out.item(f"possible move, not proven: {triage._n(row['tests'], 'test name')} from {out.text(row['before'])} also in {out.text(row['after'])}")
    _integrity(out, result)
    timing = result["timing"]
    if timing["requested"]:
        out.section("Time, one measurement per run")
        if not timing["tests_with_times_in_both"]:
            out.item("No passing test has a time in both reports.")
        for name in ("slower", "faster"):
            for row in timing[name][:out.tests]:
                out.item(f"{name}: {out.text(row['test'])} {row['before_seconds']} s -> {row['after_seconds']} s")
            if len(timing[name]) > out.tests:
                out.item(f"and {len(timing[name]) - out.tests} more {name}{out.hint}")
        eligible = timing.get("eligible_tests")
        if eligible is not None and eligible < timing["tests_with_times_in_both"]:
            out.item(f"{triage._n(timing['tests_with_times_in_both'] - eligible, 'test')} below the 0.1 s baseline minimum or with a zero candidate time.")
        if eligible and not timing["slower"] and not timing["faster"]:
            out.item(f"No difference of at least 50% and 0.1 s in {triage._n(eligible, 'eligible test')}.")
    _footer(out, result)


def _history_lines(out: _Out, result: dict) -> None:
    out.headline(result["headline"])
    out.section("Runs, oldest first")
    for number, run in enumerate(result["runs"], 1):
        duplicate = f" (same bytes as run {run['duplicate_of_run']}; excluded from trend evidence)" if "duplicate_of_run" in run else ""
        out.item(f"{out.text(run['label'])}: {_totals(run)}{duplicate}", 1, f"{number}.")
    for name, title in (("mixed", "Passed and failed, changing more than once"), ("started_failing", "Started to fail"),
                        ("always_failing", "Failed in every distinct report with a known result"), ("stopped_failing", "Stopped failing"),
                        ("ambiguous_transitions", "Transition uncertain (later duplicate disagrees)"),
                        ("missing_from_last_run", "Missing from the last run")):
        rows = result.get(name, [])
        if not rows:
            continue
        out.section(f"{title}: {len(rows)}")
        for row in rows[:out.tests]:
            extra = f", since run {row['since']}" if "since" in row else f", last seen in run {row['last_seen']}" if "last_seen" in row else ""
            if name == "ambiguous_transitions":
                extra = (f", last known supplied outcome {row['latest_known_outcome']} in run {row['latest_known_run']}; "
                         f"last distinct known outcome {row['latest_distinct_known_outcome']} in run {row['latest_distinct_known_run']}")
            evidence = row.get("trend_evidence")
            if evidence:
                failed = evidence["distinct_report_failures"] + evidence["distinct_report_errors"]
                observed = evidence["distinct_report_observations"]
                frequency = f"failed {failed} of {observed} distinct report observations"
            else:
                frequency = f"failed {row['failed'] + row['errors']} of {row['observations']} runs"
            out.item(f"{row['outcomes']}  {out.text(row['test'])} ({frequency}{extra})")
            for error in row["signatures"][:2]:
                out.item(out.text(error), 2)
        if len(rows) > out.tests:
            out.item(f"and {len(rows) - out.tests} more{out.hint}")
    out.lines += ["", "P passed, F failed, E error, S skipped, U unknown, . not in that run"]
    frequency = result.get("observed_failure_frequency", [])
    if frequency:
        out.section("Observed failure frequency (distinct report contents, not a prediction)")
        for row in frequency[:out.tests]:
            failed = row["distinct_report_failures"] + row["distinct_report_errors"]
            out.item(f"{out.text(row['test'])}: {row['observed_failure_pct']}% ({failed}/{row['distinct_report_observations']} known outcomes)")
        if len(frequency) > out.tests:
            out.item(f"and {len(frequency) - out.tests} more{out.hint}")
    if result["failed_in_only_observation"] or result["ambiguous_tests"]:
        out.section("Not enough evidence")
        if result["failed_in_only_observation"]:
            out.item(f"{triage._n(result['failed_in_only_observation'], 'test')} failed in only one distinct report observation")
        if result["ambiguous_tests"]:
            out.item(f"{triage._n(result['ambiguous_tests'], 'test name')} used more than once or incomplete, so not followed")
    timing = result["timing"]
    out.section("Time")
    for name in ("slower", "faster"):
        for row in timing[name][:out.tests]:
            out.item(f"{name}: {out.text(row['test'])}, median {row['early_median_seconds']} s ({row['early_samples']} distinct reports) -> "
                     f"{row['late_median_seconds']} s ({row['late_samples']} distinct reports)")
    if not timing["slower"] and not timing["faster"]:
        out.item("No clear change." if timing["tests_with_enough_samples"] else
                 f"Not judged: a test needs {timing['minimum_samples_per_half']} positive passing times in each half of the ordered distinct reports.")
    elif timing["tests_with_too_few_samples"]:
        out.item(f"{triage._n(timing['tests_with_too_few_samples'], 'test')} had too few passing times to judge")
    if timing.get("excluded_zero_duration_samples"):
        out.item(f"Timing not judged for {triage._n(timing['tests_with_zero_duration_samples'], 'test')} with "
                 f"{triage._n(timing['excluded_zero_duration_samples'], 'zero-duration observation')}.")
    if timing.get("tests_with_ambiguous_identity"):
        out.item(f"Timing not judged for {triage._n(timing['tests_with_ambiguous_identity'], 'test')} with ambiguous identities.")
    if result["notes"]:
        out.section("Check before you rely on this")
        for note in result["notes"]:
            out.item(out.text(note["text"]))
    _footer(out, result)


def _changes_lines(out: _Out, result: dict) -> None:
    out.headline(result["headline"])
    if result["priority"]:
        out.section("Look at these first")
        for row in result["priority"][:out.groups]:
            out.item(f"{out.text(row['text'])}: {len(row['items'])}")
            out.names(row["items"])
    if result["coverage"]:
        out.section("Coverage")
        for fact in result["coverage"]["facts"]:
            # The coverage commands say base and head; this summary says older and newer.
            out.item(out.text(re.sub(r"^(Files only in the )(base|head) ", lambda m: m.group(1) + ("older " if m.group(2) == "base" else "newer "), fact)))
        for note in result["coverage_notes"]:
            out.item("note: " + out.text(note))
    if result["tests"]:
        out.section("Tests")
        _compare_lines(out, result["tests"], heading=False)
    if result["related_observations"]:
        out.section("Possibly related (not proven)")
        for text in result["related_observations"]:
            out.item(out.text(text))
    _footer(out, result)


RENDERERS: dict = {"diagnose": _diagnose_lines, "compare": _compare_lines, "history": _history_lines, "changes": _changes_lines}


def render(result: dict, *, markdown: bool = False, show_all: bool = False) -> str:
    """Text or GitHub-flavoured Markdown for any result of coverwhy_triage."""
    out = _Out(markdown, show_all)
    RENDERERS[result["schema"].rsplit(".", 1)[1]](out, result)
    return out.result()


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        super().error(_t(message))


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="coverwhy-tests", description="Explain JUnit test reports on this computer. Nothing is uploaded.")
    commands = parser.add_subparsers(dest="command", required=True, parser_class=_Parser)

    def command(name: str, summary: str, example: str) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=summary, description=summary, epilog=example + "\n\nExit codes: 0 when a result was produced, "
                                  "even if tests failed; 2 when it could not be. For a CI gate use: "
                                  "coverwhy-tests OLD.xml NEW.xml --comparable --fail-on-regression",
                                  formatter_class=argparse.RawDescriptionHelpFormatter)
        form = sub.add_mutually_exclusive_group()
        form.add_argument("--json", action="store_true", help="print the full result as JSON")
        form.add_argument("--markdown", action="store_true", help="print Markdown, for example for a GitHub job summary")
        sub.add_argument("--all", action="store_true", help="list every test instead of the first few")
        return sub

    one = command("diagnose", "Explain one test run: which failures share an error, and whether the report looks complete.",
                  "Example: coverwhy-tests diagnose results.xml\n         coverwhy-tests diagnose target/surefire-reports")
    one.add_argument("report", nargs="+", help="JUnit XML file, or several files or a folder from the same run")
    two = command("compare", "Explain what changed between two test runs.", "Example: coverwhy-tests compare old.xml new.xml")
    two.add_argument("old", help="JUnit XML file or folder of the older run")
    two.add_argument("new", help="JUnit XML file or folder of the newer run")
    two.add_argument("--timing", action="store_true", help="also compare times; only use this when both runs had the same machine and settings")
    two.add_argument("--base-file-root", help="folder prefix to remove from test file paths in the older run, such as /work/base")
    two.add_argument("--head-file-root", help="folder prefix to remove from test file paths in the newer run")
    many = command("history", "Show repeated and changing failures over several runs, oldest first.",
                   "Example: coverwhy-tests history monday.xml tuesday.xml wednesday.xml")
    many.add_argument("runs", nargs="+", metavar="run", help="JUnit XML file or folder of one run; give the oldest first")
    both = command("changes", "One summary of test and coverage changes, for a pull request.",
                   "Example: coverwhy-tests changes --tests old.xml new.xml --coverage old.json new.json")
    both.add_argument("--tests", nargs=2, metavar=("OLD", "NEW"), help="JUnit XML file or folder of each run")
    both.add_argument("--coverage", nargs=2, metavar=("OLD", "NEW"), help="Go, coverage.py JSON, LCOV or Cobertura report of each run")
    both.add_argument("--base-file-root", help="folder prefix to remove from JUnit test file paths in the older run")
    both.add_argument("--head-file-root", help="folder prefix to remove from JUnit test file paths in the newer run")
    demo = command("demo", "Show a result for invented example reports.", "Example: coverwhy-tests demo")
    demo.add_argument("example", nargs="?", default="diagnose", choices=("diagnose", "compare", "history", "changes"))
    return parser


def _coverage(old: str, new: str) -> dict:
    profiles = []
    for which, path in (("older", old), ("newer", new)):
        try:
            if Path(path).is_dir():
                raise ValueError("this is a folder; give one coverage report")
            profiles.append(coverwhy.read_profile(Path(path)))
        except ValueError as error:
            raise ReportError(f"{which} coverage report {path}: {error}") from error
    return coverwhy.compare(*profiles)


def _demo(example: str) -> dict:
    import coverwhy_samples as samples

    with tempfile.TemporaryDirectory(prefix="coverwhy-demo-") as folder:
        def save(name: str, content: str) -> str:
            path = Path(folder, name)
            path.write_text(content, encoding="utf-8")
            return str(path)

        if example == "diagnose":
            return triage.diagnose_run(triage.read_run(save("results.xml", samples.failures())))
        if example == "history":
            paths = [save(f"day-{i}.xml", text) for i, text in enumerate(samples.runs(), 1)]
            return triage.history([triage.read_run(p) for p in paths], [Path(p).name for p in paths])
        tests = triage.compare_runs(*(triage.read_run(save(f"{i}.xml", text)) for i, text in enumerate(samples.vanished())))
        if example == "compare":
            return tests
        return triage.combine(_coverage(*(save(f"{i}.json", text) for i, text in enumerate(samples.coverage()))), tests)


def _result(args: argparse.Namespace) -> dict:
    if args.command == "diagnose":
        return triage.diagnose_run(triage.read_run(args.report))
    if args.command == "compare":
        return triage.compare_runs(triage.read_run(args.old, file_root=args.base_file_root),
                                   triage.read_run(args.new, file_root=args.head_file_root), timing=args.timing)
    if args.command == "history":
        if len(args.runs) < 2:
            raise ReportError("history needs at least two runs, oldest first. For one report use: coverwhy-tests diagnose REPORT.xml")
        return triage.history([triage.read_run(path) for path in args.runs], args.runs)
    if args.command == "demo":
        return _demo(args.example)
    if not args.tests and not args.coverage:
        raise ReportError("give --tests OLD NEW, --coverage OLD NEW, or both")
    if not args.tests and (args.base_file_root is not None or args.head_file_root is not None):
        raise ReportError("--base-file-root and --head-file-root apply only with --tests OLD NEW")
    coverage = _coverage(*args.coverage) if args.coverage else None
    tests = (triage.compare_runs(triage.read_run(args.tests[0], file_root=args.base_file_root),
                                 triage.read_run(args.tests[1], file_root=args.head_file_root))
             if args.tests else None)
    return triage.combine(coverage, tests)


def _run(argv: Optional[Sequence[str]]) -> int:
    args = _parser().parse_args(argv)
    try:
        result = _result(args)
    except ReportError as error:
        print(f"coverwhy-tests: {_t(error)}", file=sys.stderr)
        return 2
    if args.json:
        output = json.dumps(result, ensure_ascii=True, indent=2).replace("##[", "#\\u0023[")
    else:
        output = render(result, markdown=args.markdown, show_all=args.all)
        if args.command == "demo" and not args.markdown:
            commands = {"diagnose": "diagnose results.xml", "compare": "compare old.xml new.xml", "history": "history run1.xml run2.xml run3.xml",
                        "changes": "changes --tests old.xml new.xml --coverage old.json new.json"}
            output = (f"Example with invented data. For your own reports: coverwhy-tests {commands[args.example]}\n\n" + output)
    if sys.stdout is None:
        raise OSError("standard output is closed")
    try:
        print(output, flush=True)
    except BrokenPipeError:
        coverwhy._discard(sys.stdout)
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    coverwhy._escape_unprintable_output()
    run: Callable[[], int] = lambda: _run(argv)
    return coverwhy._exit_code(run, "coverwhy-tests: error")


if __name__ == "__main__":
    raise SystemExit(main())
