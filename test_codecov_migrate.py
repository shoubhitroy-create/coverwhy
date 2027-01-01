"""coverwhy-migrate: strict parsing, translation rules and end-to-end strictness."""
import contextlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

import coverwhy_codecov_migrate as migrate_tool
import coverwhy_policy

FIXTURES = Path(__file__).parent / "tests" / "fixtures" / "codecov-migration"
REPORTS = {"unit": ("lcov", ["lcov.info"])}


def project_status(body, extra="parsers:\n  lcov:\n    partials_as_hits: true\n"):
    """A config with one explicit project status and patch disabled."""
    lines = "".join(f"        {line}\n" for line in body.splitlines())
    return f"coverage:\n  status:\n    project:\n      default:\n{lines}    patch: off\n{extra}"


def run(text, reports=None, **options):
    return migrate_tool.migrate(migrate_tool.parse_yaml(text), REPORTS if reports is None else reports, **options)


def messages(result, path):
    return [d["message"] for d in result["diagnostics"] if d["path"] == path]


def call(main, argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


class Parser(unittest.TestCase):
    def test_accepted_subset(self):
        text = ("---\n# c\na:\n- x # trailing\n- 'it''s # not a comment'\n- k: \"\\\"q\\\"\"\n  j: [1, 'b,c']\n"
                "b:\n    c: yes\n    d: ~\n    e: 80%\n    f: before/::after/\n    g: {}\n")
        self.assertEqual(migrate_tool.parse_yaml(text), {
            "a": ["x", "it's # not a comment", {"k": '"q"', "j": ["1", "b,c"]}],
            "b": {"c": True, "d": None, "e": "80%", "f": "before/::after/", "g": {}}})

    def test_hash_in_plain_text_with_dash_is_still_a_comment(self):
        self.assertEqual(migrate_tool.parse_yaml("k: a - 'b #c'\n"), {"k": "a - 'b"})

    def test_rejected_with_line_numbers(self):
        cases = {
            "a: &x 1": "anchors", "a: *x": "anchors", "a: **/x": "anchors", "a:\n  <<: b": "merge",
            "a: !tag b": "tags", "a: |\n  b": "multiline", "a: >\n  b": "multiline", "a: b\n  c": "indentation",
            "- a\n  b": "indentation", "a: 'b\n  c'": "unterminated", "a: [b,\n  c]": "one line",
            "a: {b: c}": "flow maps", "a: [[b]]": "unsupported", "a: 1\n---\nb: 2": "multiple documents",
            "a:\n\tb: 1": "tab", "a: 1\na: 2": "duplicate", "%YAML 1.1": "directives", "? a\n: b": "",
            "- - a": "nested inline", "a: b: c": "ambiguous", "a:\n    b: 1\n  c: 2": "indentation",
            "yes: 1": "quote it", "a: 1\nplain": "key: value",
        }
        for text, reason in cases.items():
            with self.subTest(text=text), self.assertRaisesRegex(migrate_tool.MigrationError, r"line \d+: .*" + reason):
                migrate_tool.parse_yaml(text)

    def test_json_input_and_duplicate_keys(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "codecov.json"
            path.write_text('{"coverage":{"status":{"patch":"x","project":{"default":{"target":80}}}}}')
            self.assertEqual(migrate_tool.load_source(path)["coverage"]["status"]["project"]["default"],
                             {"target": "80"})
            path.write_text('{"a":1,"a":2}')
            with self.assertRaises(ValueError):
                migrate_tool.load_source(path)


class Translation(unittest.TestCase):
    def test_golden_fixture_is_clean_and_deterministic(self):
        source = migrate_tool.load_source(FIXTURES / "strict.yml")
        first = migrate_tool.migrate(source, REPORTS)
        self.assertEqual(first["exit_code"], 0, first["diagnostics"])
        self.assertEqual(first["config"], json.loads((FIXTURES / "strict.coverwhy.json").read_text()))
        self.assertEqual(json.dumps(first), json.dumps(migrate_tool.migrate(source, REPORTS)))

    def test_api_rejects_repeated_literal_report_paths_across_flags(self):
        source = migrate_tool.load_source(FIXTURES / "strict.yml")
        cases = (
            {"unit": ("lcov", ["coverage.info", "coverage.info"])},
            {"unit": ("lcov", ["coverage.info"]), "integration": ("lcov", ["coverage.info"])},
            {"unit": ("lcov", ["coverage.info"]), "integration": ("cobertura", ["coverage.info"])},
        )
        for reports in cases:
            with self.subTest(reports=reports), self.assertRaisesRegex(
                    migrate_tool.MigrationError, "duplicate report path"):
                migrate_tool.migrate(source, reports)

    def test_common_defaults_are_not_runnable(self):
        result = migrate_tool.migrate(migrate_tool.load_source(FIXTURES / "typical.yml"), REPORTS)
        self.assertIsNone(result["config"])
        self.assertEqual(result["exit_code"], 1)
        self.assertTrue(messages(result, "coverage.status.project.default.removed_code_behavior"))
        self.assertTrue(messages(result, "coverage.status.patch.default.target"))

    def test_empty_source_does_not_emit_a_gateless_policy(self):
        result = run("")
        self.assertIsNone(result["config"])
        self.assertTrue(messages(result, "coverage.status.project.default"))

    def test_disabled_and_informational_statuses_give_a_gateless_policy(self):
        result = run("coverage:\n  status:\n    project: off\n    patch:\n      default:\n"
                     "        informational: true\n")
        self.assertEqual(result["exit_code"], 0, result["diagnostics"])
        self.assertNotIn("patch", result["config"])

    def test_enabled_unsupported_changes_status_cannot_yield_gateless_config(self):
        text = "coverage:\n  status:\n    project: off\n    patch: off\n    changes: true\n"
        result = run(text)
        self.assertIsNone(result["config"])
        self.assertEqual(result["exit_code"], 1)
        self.assertTrue(messages(result, "coverage.status.changes"))
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "codecov.yml"
            output = Path(temporary) / "coverwhy.json"
            source.write_text(text, encoding="utf-8")
            code, out, err = call(migrate_tool.main, [str(source), "--flag-report", "unit=lcov:lcov.info",
                                                       "--write", str(output), "--json"])
            self.assertEqual(code, 1, (out, err))
            self.assertIsNone(json.loads(out)["config"])
            self.assertFalse(output.exists())

    def test_duplicate_individual_flag_cannot_override_stricter_status(self):
        text = """parsers:
  lcov:
    partials_as_hits: true
coverage:
  status:
    project: off
    patch: off
flag_management:
  individual_flags:
    - name: unit
      statuses:
        - type: project
          target: 95
    - name: unit
      statuses:
        - type: project
          target: 10
"""
        with self.assertRaisesRegex(migrate_tool.MigrationError, "repeated individual flag"):
            run(text)
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "codecov.yml"
            output = Path(temporary) / "coverwhy.json"
            source.write_text(text, encoding="utf-8")
            code, out, err = call(migrate_tool.main, [str(source), "--flag-report", "unit=lcov:lcov.info",
                                                       "--write", str(output), "--json"])
            self.assertEqual(code, 2, (out, err))
            self.assertIn("repeated individual flag", err)
            self.assertFalse(output.exists())

    def test_numeric_target_threshold_is_never_a_slack(self):
        result = run(project_status("target: 80\nthreshold: 5%"))
        self.assertEqual(result["config"]["project"], {"min": "80"})
        self.assertEqual(result["exit_code"], 1)
        self.assertIn("stricter", messages(result, "coverage.status.project.default.threshold")[0])

    def test_auto_needs_removed_code_behavior_that_is_not_adjust_base(self):
        for behavior, emitted in ((None, False), ("adjust_base", False), ("off", True), ("removals_only", True)):
            body = "target: auto" + (f"\nremoved_code_behavior: {behavior}" if behavior else "")
            with self.subTest(behavior=behavior):
                config = run(project_status(body))["config"]
                self.assertEqual(config and config["project"], {"max_drop_pp": "0"} if emitted else None)

    def test_partial_lines_block_line_gates(self):
        for fmt in ("lcov", "cobertura", "coverage-py"):
            with self.subTest(fmt=fmt):
                result = run(project_status("target: 80", extra=""), {"unit": (fmt, ["r"])})
                self.assertIsNone(result["config"])
                asserted = run(project_status("target: 80", extra=""), {"unit": (fmt, ["r"])},
                               assert_no_partials=True)
                self.assertEqual(asserted["config"]["project"], {"min": "80"})

    def test_go_gates_are_never_emitted(self):
        extra = "parsers:\n  go:\n    partials_as_hits: true\n"
        result = run(project_status("target: 80", extra), {"unit": ("go", ["c.out"])}, assert_no_partials=True)
        self.assertIsNone(result["config"])

    def test_unsupported_measurement_settings_block_every_numeric_gate(self):
        base = project_status("target: 80")
        for extra in ("ignore:\n  - 'src/.*'\n", "ignore:\n  - '!keep.py'\n", "ignore:\n  - '*.py'\n",
                      "ignore:\n  - 'test_.*.rb'\n", "fixes:\n  - '::src/'\n", "fixes:\n  - 'a/.*/::'\n",
                      "fixes:\n  - 'a/::'\n  - 'a/b/::'\n"):
            with self.subTest(extra=extra):
                result = run(base + extra)
                self.assertIsNone(result["config"], result)
                self.assertTrue(any("NOT emitted" in d["message"] for d in result["diagnostics"]))
        result = run(base.replace("    partials_as_hits: true\n", "    partials_as_hits: true\n  v1:\n"
                                  "    include_full_missed_files: true\n"))
        self.assertIsNone(result["config"])

    def test_path_patterns(self):
        for raw, want in (("a/b", ["a/b", "a/b/**"]), ("a/", ["a/**"]), ("a/**/*", ["a/**"]), (".*", ["**"]),
                          ("**/*.py", ["**/*.py"]), ("folder/*", ["folder/*"])):
            with self.subTest(raw=raw):
                self.assertEqual(run(f"ignore:\n  - '{raw}'\n" + project_status("target: 1"))["config"]["ignore"], want)
        for raw in ("^src/", "a+b", "(a|b)/x", "../x", "a//b", "config.*"):
            with self.subTest(raw=raw):
                self.assertIsNone(run(f"ignore:\n  - '{raw}'\n" + project_status("target: 1"))["config"])

    def test_bare_dot_star_is_not_an_all_files_status_or_flag_scope(self):
        # Status/flag path matching is not consistently documented as regex:
        # a glob .*, unlike **, may select only dot-named files. Do not widen it.
        for body, tail in (
                ("target: 90\npaths: ['.*']", ""),
                ("target: 90\nflags: [unit]", "flags:\n  unit:\n    paths: ['.*']\n"),
                ("target: 90\nflags: [unit]", "flag_management:\n  default_rules:\n    paths: ['.*']\n")):
            with self.subTest(body=body, tail=tail):
                result = run(project_status(body) + tail)
                self.assertEqual(result["exit_code"], 1)
                self.assertIsNone(result["config"])
                self.assertTrue(any(".*" in d["message"] and d["level"] == "unsupported"
                                    for d in result["diagnostics"]))
        # Regex-capable global ignore retains its intentional all-files interpretation.
        result = run(project_status("target: 90") + "ignore:\n  - '.*'\n")
        self.assertEqual(result["config"]["ignore"], ["**"])
        # Explicit recursive selectors preserve the supported all-files scope.
        for scope in ("**", "**/*"):
            self.assertEqual(run(project_status(f"target: 90\npaths: ['{scope}']"))
                             ["config"]["components"]["status-default"]["paths"], ["**"])

    def test_bare_dot_star_component_status_not_emitted(self):
        config = project_status("target: 90") + """
component_management:
  individual_components:
    - component_id: dots
      paths: ['.*']
      statuses:
        - type: project
          target: 90
"""
        result = run(config)
        self.assertEqual(result["exit_code"], 1)
        self.assertEqual(result["config"]["project"], {"min": "90"})
        self.assertNotIn("components", result["config"])
        self.assertTrue(any(".*" in d["message"] and d["level"] == "unsupported"
                            for d in result["diagnostics"]))

    def test_component_regex_path_refuses_only_that_component(self):
        text = project_status("target: 80") + """component_management:
  default_rules:
    statuses:
      - type: project
        target: 70
  individual_components:
    - component_id: good
      paths: [src/**]
    - component_id: bad
      paths:
        - .*/x.py
    - component_id: flagged
      paths: [src/**]
      flag_regexes: ["u.*"]
"""
        result = run(text)
        self.assertEqual(list(result["config"]["components"]), ["good"])
        self.assertEqual(result["config"]["components"]["good"]["project"], {"min": "70"})
        self.assertEqual(result["exit_code"], 1)
        self.assertTrue(messages(result, "component_management.individual_components[1].paths[0]"))
        self.assertTrue(messages(result, "component_management.individual_components[2].flag_regexes"))

    def test_flags(self):
        reports = {"unit": ("lcov", ["u"]), "it": ("lcov", ["i-*"]), "ui": ("lcov", ["w"])}
        head = "parsers:\n  lcov:\n    partials_as_hits: true\ncoverage:\n  status:\n    patch: off\n    project:\n"
        tail = """flag_management:
  default_rules:
    carryforward: true
    statuses:
      - type: patch
        target: 90%
  individual_flags:
    - name: it
      statuses:
        - type: project
          target: 50
    - name: ui
      paths: [web/**]
"""
        text = head + "      default:\n        target: 80\n        flags: [unit, it]\n" + tail
        result = run(text, reports, expected={"it": 2})
        flags = result["config"]["flags"]
        self.assertNotIn("project", result["config"])  # subset of flags
        self.assertEqual(flags["unit"]["patch"], {"min": "90"})
        self.assertEqual(flags["it"]["project"], {"min": "50"})
        self.assertNotIn("patch", flags["it"])  # individual statuses replace the default rules
        self.assertNotIn("patch", flags["ui"])  # path filtered flag
        self.assertTrue(all(f["carryforward"] for f in flags.values()))
        self.assertEqual(flags["it"]["expected_reports"], 2)
        missing = run(text, {"unit": ("lcov", ["u"])})
        self.assertIsNone(missing["config"])
        self.assertTrue(any("--flag-report it=" in d["message"] for d in missing["diagnostics"]))

    def test_conflicting_legacy_and_effective_modern_flag_scope_requires_review(self):
        for key, legacy, modern, body in (
                ("paths", "['.hidden.py']", "['**']", "target: 90\nflags: [unit]"),
                ("joined", "false", "true", "target: 90")):
            with self.subTest(key=key):
                text = project_status(body) + (
                    f"flags:\n  unit:\n    {key}: {legacy}\n"
                    f"flag_management:\n  default_rules:\n    {key}: {modern}\n")
                result = run(text)
                self.assertEqual(result["exit_code"], 1)
                self.assertIsNone(result["config"])
                self.assertTrue(any(d["path"] == f"flags.unit.{key}" and "conflict" in d["message"]
                                    and "flag_management.default_rules" in d["message"]
                                    for d in result["diagnostics"]))

    def test_nonconflicting_legacy_and_effective_modern_flag_settings(self):
        text = project_status("target: 90\nflags: [unit]") + """
flags:
  unit:
    paths: ['**']
    joined: true
flag_management:
  default_rules:
    paths: [src/**]
    carryforward: false
  individual_flags:
    - name: unit
      paths: ['**/*']
"""
        result = run(text)
        self.assertEqual(result["exit_code"], 0)
        self.assertEqual(result["config"]["flags"]["unit"]["project"], {"min": "90"})

    def test_conflicting_flag_scope_does_not_remove_independent_flag_gate(self):
        text = project_status("target: 90") + """
flags:
  unit:
    paths: ['.hidden.py']
flag_management:
  default_rules:
    paths: ['**']
  individual_flags:
    - name: integration
      statuses:
        - type: project
          target: 80
"""
        result = run(text, {"unit": ("lcov", ["unit.info"]), "integration": ("lcov", ["it.info"])})
        self.assertEqual(result["exit_code"], 1)
        self.assertNotIn("project", result["config"])
        self.assertEqual(result["config"]["flags"]["integration"]["project"], {"min": "80"})

    def test_all_flags_is_the_total_and_strictest_wins(self):
        text = ("flags:\n  unit: {}\n" + project_status("target: 80\nflags: [unit]") + "")
        self.assertEqual(run(text)["config"]["flags"]["unit"]["project"], {"min": "80"})
        text = project_status("target: 80").replace("    patch: off", "      other:\n        target: 90\n    patch: off")
        self.assertEqual(run(text)["config"]["project"], {"min": "90"})

    def test_unknown_keys_and_secrets(self):
        result = run(project_status("target: 80\nbranches: [main]\nnonsense: 1")
                     + "codecov:\n  token: s3cret\nmystery:\n  a: 1\n")
        for path in ("mystery", "codecov.token", "coverage.status.project.default.nonsense",
                     "coverage.status.project.default.branches"):
            self.assertTrue(messages(result, path), path)
        self.assertNotIn("s3cret", json.dumps(result))

    def test_precision_and_bad_numbers(self):
        for target in ("80.005", "101", "-1", "1e2", "010", "abc"):
            with self.subTest(target=target):
                self.assertIsNone(run(project_status(f"target: '{target}'"))["config"])


class EndToEnd(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "project"
        shutil.copytree(FIXTURES / "project", self.root)

    def migrate(self, text, *extra):
        source = self.root / "codecov.yml"
        source.write_text(text, encoding="utf-8")
        target = self.root / "coverwhy.json"
        if target.exists():
            target.unlink()
        code, out, err = call(migrate_tool.main, [str(source), "--flag-report", "unit=lcov:lcov.info",
                                                  "--write", str(target), *extra])
        return code, out, err, target

    def check(self, config, *extra):
        code, out, err = call(coverwhy_policy.main, ["--config", str(config), "--json", *extra])
        self.assertIn(code, (0, 1), err)
        return code, json.loads(out)

    def test_golden_config_runs_and_gates_like_the_source(self):
        code, _, _, config = self.migrate((FIXTURES / "strict.yml").read_text())
        self.assertEqual(code, 0)
        _, report = self.check(config)
        got = {(c["scope"], c["kind"], c["rule"]): c["status"] for c in report["checks"]}
        # src has 3 of 4 lines; gen/ is ignored. 75% < 80%.
        self.assertEqual(got["total", "project", "min"], "fail")
        self.assertEqual(report["scopes"]["total"]["measured"], 4)
        # No diff and no baseline: unproven, never a pass.
        self.assertEqual(got["total", "patch", "min"], "inconclusive")
        self.assertEqual(got["component:status-core", "project", "max_drop_pp"], "inconclusive")

    def test_threshold_does_not_let_a_value_below_target_pass(self):
        extra = "parsers:\n  lcov:\n    partials_as_hits: true\nignore: [gen]\n"
        for target, expected in (("75", 0), ("75.01", 1), ("76", 1)):
            with self.subTest(target=target):
                _, _, _, config = self.migrate(project_status(f"target: {target}\nthreshold: 5", extra)
                                               + "fixes:\n  - '/build/agent/::'\n")
                self.assertEqual(self.check(config)[0], expected)

    def test_partial_lines_would_have_been_lenient(self):
        # Line 2 is partial: Codecov scores src/app.py 2/4 = 50%, CoverWhy lines 3/4 = 75%.
        text = project_status("target: 70", "ignore: [gen]\nfixes:\n  - '/build/agent/::'\n")
        code, out, _, config = self.migrate(text)
        self.assertEqual(code, 1)
        self.assertFalse(config.exists())
        self.assertIn("No coverwhy.json is suggested", out)

    def test_missing_report_fails_although_codecov_carries_it_forward(self):
        _, _, _, config = self.migrate((FIXTURES / "strict.yml").read_text() + "flags:\n  unit:\n    carryforward: true\n")
        (self.root / "lcov.info").unlink()
        code, report = self.check(config)
        self.assertEqual(code, 1)
        self.assertNotIn("pass", {c["status"] for c in report["checks"]})

    def test_drop_gate_against_a_baseline(self):
        text = project_status("target: auto\nremoved_code_behavior: off",
                              "parsers:\n  lcov:\n    partials_as_hits: true\nignore: [gen]\n"
                              "fixes:\n  - '/build/agent/::'\n")
        _, _, _, config = self.migrate(text)
        snapshot = self.root / "base.json"
        self.check(config, "--save-snapshot", str(snapshot))
        self.assertEqual(self.check(config, "--baseline", str(snapshot))[0], 0)
        report = self.root / "lcov.info"
        report.write_text(report.read_text().replace("DA:3,1", "DA:3,0"))
        self.assertEqual(self.check(config, "--baseline", str(snapshot))[0], 1)

    def test_duplicate_literal_flag_report_cli_refuses_before_writing(self):
        source = str(FIXTURES / "strict.yml")
        cases = (
            (["unit=lcov:unit.info", "unit=lcov:unit.info"], []),
            (["unit=lcov:unit.info", "integration=lcov:unit.info"], []),
            (["unit=lcov:unit.info", "integration=cobertura:unit.info"], []),
            (["unit=lcov:shard-*.info", "unit=lcov:shard-*.info"], ["--expected-reports", "unit=3"]),
        )
        for index, (specs, extra) in enumerate(cases):
            with self.subTest(specs=specs):
                target = self.root / f"repeated-{index}.json"
                opts = [source, "--json", "--write", str(target)]
                for spec in specs:
                    opts.extend(["--flag-report", spec])
                code, out, err = call(migrate_tool.main, opts + extra)
                self.assertEqual(code, 2)
                self.assertEqual(out, "")
                self.assertIn("duplicate report path", err)
                self.assertFalse(target.exists())

    def test_distinct_report_declarations_preserve_flags_and_shards(self):
        source = str(FIXTURES / "strict.yml")
        opts = [source, "--json"]
        for spec in ("unit=lcov:unit-a.info", "unit=lcov:unit-b.info",
                     "integration=lcov:integration-*.info"):
            opts.extend(["--flag-report", spec])
        opts.extend(["--expected-reports", "integration=2"])
        code, out, err = call(migrate_tool.main, opts)
        self.assertEqual(code, 0, err + out)
        flags = json.loads(out)["config"]["flags"]
        self.assertEqual(flags, {
            "unit": {"format": "lcov", "reports": ["unit-a.info", "unit-b.info"]},
            "integration": {"format": "lcov", "reports": ["integration-*.info"], "expected_reports": 2}})

    def test_translator_does_not_guess_alias_or_glob_intersections(self):
        source = str(FIXTURES / "strict.yml")
        opts = [source, "--json", "--flag-report", "unit=lcov:./coverage.info",
                "--flag-report", "integration=lcov:coverage.info"]
        code, out, err = call(migrate_tool.main, opts)
        self.assertEqual(code, 0, err + out)
        self.assertEqual(json.loads(out)["config"]["flags"]["unit"]["reports"], ["./coverage.info"])
        self.assertEqual(json.loads(out)["config"]["flags"]["integration"]["reports"], ["coverage.info"])

    def test_write_never_overwrites_and_exit_codes(self):
        source = str(FIXTURES / "strict.yml")
        target = self.root / "out.json"
        target.write_text("keep")
        code, _, err = call(migrate_tool.main, [source, "--flag-report", "unit=lcov:a", "--write", str(target)])
        self.assertEqual((code, target.read_text()), (2, "keep"))
        self.assertIn("refusing to overwrite", err)
        for argv in ([str(self.root / "absent.yml")], [source, "--flag-report", "unit=xml:a"],
                     [source, "--flag-report", "unit=lcov:*.info"], [source, "--expected-reports", "unit=2"],
                     [source, "--flag-report", "unit=lcov:a", "--flag-report", "unit=go:b"], []):
            with self.subTest(argv=argv):
                if argv:
                    self.assertEqual(call(migrate_tool.main, argv)[0], 2)
                else:
                    with self.assertRaises(SystemExit) as raised:
                        call(migrate_tool.main, argv)
                    self.assertEqual(raised.exception.code, 2)
        code, out, _ = call(migrate_tool.main, [source, "--json"])
        self.assertEqual(code, 1)
        self.assertIsNone(json.loads(out)["config"])

    def test_untrusted_text_is_escaped(self):
        source = self.root / "codecov.yml"
        source.write_text('"##[error]\\u001b[31m": 1\n', encoding="utf-8")
        _, out, _ = call(migrate_tool.main, [str(source)])
        self.assertNotIn("##[", out)
        self.assertNotIn("\x1b", out)


if __name__ == "__main__":
    unittest.main()
