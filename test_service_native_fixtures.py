"""Native producer reports through coverwhy-check and the local evidence service.

Expected numbers come from scripts/service_native_oracle.py, which reads the
native reports without importing CoverWhy. Only checked-in fixtures are used:
no toolchain, no network. See docs/service-native-proof.md.
"""
import ast
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FIXTURES = ROOT / "tests" / "service-native"
ORACLE_PATH = ROOT / "scripts" / "service_native_oracle.py"
_spec = importlib.util.spec_from_file_location("service_native_oracle", ORACLE_PATH)
oracle = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(oracle)

MANIFEST = json.loads((FIXTURES / "manifest.json").read_text(encoding="utf-8"))
COMMITS = MANIFEST["commits"]
PATH_FIXES = [{"from": "/work/repo/", "to": ""}, {"from": "work/repo/", "to": ""}, {"from": "example.test/svc/", "to": ""},
              {"from": "com/", "to": "java/src/main/java/com/"}]
IGNORE = ["py/tests/**", "js/test/**", "c/test/**", "java/src/test/**", "dotnet/Stock.Tests/**"]
# Formats coverwhy-check accepts; gcov text and JSON are oracle-only here.
POLICY_REPORTS = {key: name for key, name in oracle.REPORTS.items() if not key[1].startswith("gcov")}
# CTest's own JUnit is refused; see test_ctest_junit_is_refused.
SERVICE_JUNIT = {name: paths for name, paths in oracle.JUNIT.items() if name != "c"}
METRICS = {"coverage-py": ("branches",), "lcov": ("branches", "functions"), "cobertura": ("branches",),
           "jacoco": ("branches", "functions"), "go": ()}


def floor2(covered, measured):
    value = covered * 10000 // measured
    return f"{value // 100}.{value % 100:02d}"


def above(threshold):
    value = int(threshold.replace(".", "")) + 1
    return f"{value // 100}.{value % 100:02d}"


def python(*args, cwd):
    env = {**os.environ, "PYTHONPATH": str(ROOT), "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}
    return subprocess.run([sys.executable, *map(str, args)], cwd=str(cwd), env=env, capture_output=True,
                          check=False, encoding="utf-8")


class Case(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name).resolve()
        self.count = 0

    def check(self, revision, flags, *, source=None, baseline=None, diff=None, commit=None, advisory=False, **config):
        """Run ``coverwhy-check`` for ``{flag: (format, [report paths below out/])}``.

        Returns (exit code, report, snapshot path, report path).
        """
        self.count += 1
        work = self.dir / f"check-{self.count}"
        shutil.copytree(FIXTURES / "src" / (source or revision), work)
        declared = {}
        for name, (fmt, reports, *extra) in flags.items():
            for index, report in enumerate(reports):
                target = work / "reports" / name / f"{index}-{Path(report).name}"
                target.parent.mkdir(parents=True, exist_ok=True)
                if (FIXTURES / "out" / report).exists():
                    shutil.copy(FIXTURES / "out" / report, target)
            declared[name] = {"format": fmt, "reports": [f"reports/{name}/{i}-{Path(r).name}" for i, r in enumerate(reports)],
                              **(extra[0] if extra else {})}
        (work / "coverwhy.json").write_text(json.dumps(
            {"schema_version": 1, "flags": declared, "path_fixes": PATH_FIXES, "ignore": IGNORE, **config}), encoding="utf-8")
        snapshot, output = self.dir / f"snapshot-{self.count}.json", self.dir / f"policy-{self.count}.json"
        args = ["-m", "coverwhy_policy", "--json", "--save-snapshot", snapshot, "--commit",
                commit or COMMITS[revision], *(["--advisory"] if advisory else [])]
        if baseline:
            args += ["--baseline", baseline, "--expect-baseline-commit", COMMITS["base"]]
        if diff:
            args += ["--diff", FIXTURES / "out" / diff / "change.diff"]
        done = python(*args, cwd=work)
        self.assertIn(done.returncode, (0, 1), done.stderr)
        output.write_text(done.stdout, encoding="utf-8")
        return done.returncode, json.loads(done.stdout), snapshot, output

    def reasons(self, report):
        return [p["reason"] for p in report["problems"]]

    def statuses(self, report):
        return {(c["scope"], c["kind"], c["rule"]): c["status"] for c in report["checks"]}

    # ---------------------------------------------------------------- service

    def service(self, *args, expect=0):
        done = python("-m", "coverwhy_service", *args, cwd=self.dir)
        self.assertEqual(done.returncode, expect, done.stdout + done.stderr)
        return json.loads(done.stdout) if done.stdout else done.stderr.strip()

    def build(self, run_id, commit, policy=None, junit=(), native=("passed", 0), shards=(1, 1), day=1, expect=0,
              project="native"):
        """``coverwhy_service build``; returns the evidence path and the printed summary."""
        target = self.dir / f"evidence-{project}-{run_id}.json"
        args = ["build", "--project", project, "--repository", "fixtures", "--branch", "main", "--commit", commit,
                "--run-id", run_id, "--observed-at", f"2026-01-{day:02d}T00:00:00Z", "--native-status", native[0],
                "--shards-expected", shards[0], "--shards-received", shards[1], "--out", target]
        if native[1] is not None:
            args += ["--native-exit", native[1]]
        if policy:
            args += ["--policy-report", policy[3], "--policy-exit", policy[0], "--policy-mode", "strict"]
        for name in junit:
            args += ["--junit", FIXTURES / "out" / name]
        return target, self.service(*args, expect=expect)

    def store(self, *evidence, expect=0):
        database = self.dir / "evidence.db"
        if not database.exists():
            self.service("init", "--db", database)
        done = python("-m", "coverwhy_service", "ingest", "--db", database, *evidence, cwd=self.dir)
        self.assertEqual(done.returncode, expect, done.stderr)
        return json.loads(done.stdout)

    def query(self, name, project="native", **filters):
        args = ["query", name, "--db", self.dir / "evidence.db", "--project", project]
        for key, value in {"repository": "fixtures", **filters}.items():
            args += ["--" + key.replace("_", "-"), value]
        return self.service(*args)["items"]

class Fixtures(unittest.TestCase):
    def test_checksums_and_scrubs(self):
        self.assertEqual(oracle.checksum_problems(FIXTURES), [])
        for name, entry in MANIFEST["files"].items():
            if name.startswith("out/") and not any(entry[k] for k in entry if k.startswith("scrubbed_")):
                self.assertEqual(entry["sha256"], entry["raw_sha256"], name)

    def test_oracle_does_not_import_coverwhy(self):
        tree = ast.parse(ORACLE_PATH.read_text(encoding="utf-8"))
        names = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        names |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        self.assertEqual(names, {"argparse", "csv", "hashlib", "json", "re", "sys", "xml", "pathlib"})

    def test_oracle_matches_hand_counts_and_the_producers_own_totals(self):
        counts = oracle.everything(FIXTURES)
        for revision in counts:
            for name, row in counts[revision].items():
                if name != "junit":
                    self.assertEqual(row["disagrees_with_producer"], [], (revision, name))
        head = counts["head"]
        # Counted by hand from the reports.
        self.assertEqual((head["python/coverage-py"]["lines"], head["python/coverage-py"]["branches"]), ((24, 27), (11, 14)))
        self.assertEqual((head["js/lcov"]["lines"], head["js/lcov"]["branches"]), ((23, 25), (5, 8)))
        self.assertEqual((head["go/go"]["statements"], head["go/go"]["functions_from_go_tool_cover"]), ((16, 23), (4, 4)))
        self.assertEqual((head["java/jacoco"]["lines"], head["java/jacoco"]["functions"]), ((9, 11), (4, 4)))
        self.assertEqual((head["dotnet/cobertura"]["lines"], head["dotnet/cobertura"]["branches"]), ((13, 17), (4, 8)))
        for name in ("c/lcov", "c/gcov-text", "c/gcov-json"):
            self.assertEqual((head[name]["lines"], head[name]["branches"], head[name]["functions"]), ((11, 13), (5, 8), (3, 3)))


class Producers(Case):
    """Each ecosystem on its own: coverwhy-check, then the service, against the oracle."""

    def expected(self, revision, fmt, name):
        files, units = oracle.read_report(FIXTURES / "out" / revision / name, fmt)
        counts = oracle.totals(files, units)
        added = oracle.added_lines(FIXTURES / "out/head/change.diff")
        return counts, oracle.changed(files, added, FIXTURES / "src/head") if revision == "head" else None

    def run_pair(self, ecosystem, fmt):
        name = POLICY_REPORTS[ecosystem, fmt]
        unit = "statements" if fmt == "go" else "lines"
        before, _ = self.expected("base", fmt, name)
        after, patch = self.expected("head", fmt, name)
        floor, patch_floor = floor2(*after[unit]), floor2(patch["covered"], patch["measured"])
        drop = Fraction(before[unit][0], before[unit][1]) - Fraction(after[unit][0], after[unit][1])
        # Header prototypes and empty Python packages have their own tests below.
        config = {"ignore": [*IGNORE, "**/*.h", "**/__init__.py"], "indirect": {"max_lost_lines": 0}}
        for metric in METRICS[fmt]:
            config[metric] = {"project": {"min": floor2(*after[metric])}, "patch": {"min": floor2(*patch[metric])}}
        if (ecosystem, fmt) == ("c", "lcov"):
            config["functions"]["patch"]["min"] = "0"  # see test_function_patch_attribution
        config["components"] = {"code": {"paths": ["**"], "project": {"min": floor}}}
        flag = {ecosystem: (fmt, ["base/" + name])}
        gates = {"project": {"min": "0", "max_drop_pp": "0"}, "patch": {"min": patch_floor}}
        base = self.check("base", flag, advisory=True, **{**config, **gates})
        head = self.check("head", {ecosystem: (fmt, ["head/" + name])}, baseline=base[2], diff="head",
                          **{**config, **gates, "project": {"min": floor, "max_drop_pp": "0"}})
        report = head[1]
        for scope in ("total", "component:code", f"flag:{ecosystem}"):
            row = report["scopes"][scope]
            self.assertEqual((row["unit"], row["covered"], row["measured"], row["percent"]),
                             (unit, *after[unit], floor), scope)
            got = {k: row["patch"][k] for k in ("covered", "partial", "uncovered", "measured")}
            self.assertEqual(got, {k: patch[k] for k in got}, scope)
        total = report["scopes"]["total"]
        self.assertEqual((base[1]["scopes"]["total"]["covered"], base[1]["scopes"]["total"]["measured"]), before[unit])
        for metric in METRICS[fmt]:
            for kind, pair in (("project", after[metric]), ("patch", patch[metric])):
                got = total["metrics"][metric][kind]
                if (ecosystem, metric, kind) != ("c", "functions", "patch"):
                    self.assertEqual((got["covered"], got["measured"]), pair, (metric, kind))
        statuses = self.statuses(report)
        self.assertEqual(statuses["total", "project", "min"], "pass")
        self.assertEqual(statuses["total", "project", "max_drop_pp"], "pass" if drop <= 0 else "fail")
        # One hundredth above the exact value must fail every gate that has a value.
        strict = {"project": {"min": above(floor)}, "patch": {"min": above(patch_floor)}}
        for metric in METRICS[fmt]:
            strict[metric] = {kind: {"min": above(floor2(*pair))} for kind, pair in
                              (("project", after[metric]), ("patch", patch[metric])) if pair[0] < pair[1]}
            strict[metric] = strict[metric] or {"project": {"min": "100"}}
        tight = self.check("head", {ecosystem: (fmt, ["head/" + name])}, baseline=base[2], diff="head",
                           **{**config, **strict})
        for (scope, kind, _), status in self.statuses(tight[1]).items():
            if scope == "total" and kind != "indirect" and not (fmt == "go" and kind == "patch"):
                metric = {"branch": "branches", "function": "functions"}.get(kind.split("_")[0])
                full = metric and strict[metric].get(kind.split("_")[1], {}).get("min") == "100"
                self.assertEqual(status, "pass" if full else "fail", kind)
        return base, head, before, after

    def through_service(self, ecosystem, fmt, base, head, before, after):
        junit = SERVICE_JUNIT.get(ecosystem, ())
        unit = "statements" if fmt == "go" else "lines"
        files = []
        for day, (revision, policy) in enumerate((("base", base), ("head", head)), 1):
            # The base run was advisory (it has no baseline yet) and is stored as such.
            target = self.dir / f"{revision}.json"
            args = ["build", "--project", "native", "--repository", "fixtures", "--branch", "main", "--commit",
                    COMMITS[revision], "--run-id", revision, "--observed-at", f"2026-01-0{day}T00:00:00Z",
                    "--native-status", "passed", "--native-exit", 0, "--shards-expected", 1, "--shards-received", 1,
                    "--policy-report", policy[3], "--policy-exit", policy[0], "--policy-mode",
                    "advisory" if revision == "base" else "strict", "--out", target]
            for name in junit:
                args += ["--junit", FIXTURES / "out" / revision / name]
            self.service(*args)
            files.append(target)
        self.store(*files)
        for scope in ("total", f"flag:{ecosystem}", "component:code"):
            rows = {row["run_id"]: row for row in self.query("history", branch="main", scope=scope)}
            for revision, counts in (("base", before), ("head", after)):
                row = rows[revision]
                self.assertEqual((row["unit"], row["state"], row["covered"], row["measured"], row["percent"]),
                                 (unit, "observed", *counts[unit], floor2(*counts[unit])), (scope, revision))
        tests = {row["run_id"]: row for row in self.query("tests", branch="main") if row.get("records") is not None}
        for revision in ("base", "head") if junit else ():
            expected = oracle.junit([FIXTURES / "out" / revision / name for name in junit])
            self.assertEqual({k: tests[revision][k] for k in expected}, expected)
            self.assertEqual(tests[revision]["state"], "observed")
        if not junit:
            self.assertEqual(tests, {})
        gates = {row["run_id"]: row["gate"] for row in self.query("runs")}
        verdict = {"pass": "passed", "fail": "policy_failed", "inconclusive": "policy_inconclusive"}[head[1]["verdict"]]
        self.assertEqual(gates, {"base": "advisory_only", "head": verdict})

    def one(self, ecosystem, fmt, verdict):
        base, head, before, after = self.run_pair(ecosystem, fmt)
        self.assertEqual(head[1]["verdict"], verdict, head[1]["problems"])
        self.through_service(ecosystem, fmt, base, head, before, after)

    def test_python_coverage_json(self):
        self.one("python", "coverage-py", "pass")

    def test_python_lcov(self):
        self.one("python", "lcov", "pass")

    def test_python_cobertura(self):
        self.one("python", "cobertura", "pass")

    def test_js_c8_lcov(self):
        self.one("js", "lcov", "pass")

    def test_go_coverprofile(self):
        self.one("go", "go", "fail")  # genuine drop: 11/15 to 16/23 statements

    def test_c_lcov(self):
        self.one("c", "lcov", "pass")

    def test_java_jacoco(self):
        self.one("java", "jacoco", "pass")

    def test_dotnet_coverlet(self):
        self.one("dotnet", "cobertura", "pass")

    def test_all_ecosystems_in_one_policy(self):
        """Lines and Go statements never add up to one number; each flag and component keeps its own."""
        chosen = {"python": "coverage-py", "js": "lcov", "go": "go", "c": "lcov", "java": "jacoco", "dotnet": "cobertura"}
        folder = {"python": "py"}
        counts = {e: self.expected("head", f, POLICY_REPORTS[e, f])[0] for e, f in chosen.items()}
        unit = {e: "statements" if e == "go" else "lines" for e in chosen}
        flags = {e: (f, ["head/" + POLICY_REPORTS[e, f]], {"project": {"min": floor2(*counts[e][unit[e]])}})
                 for e, f in chosen.items()}
        policy = self.check("head", flags, components={
            e: {"paths": [f"{folder.get(e, e)}/**"], "project": {"min": floor2(*counts[e][unit[e]])}} for e in chosen})
        self.assertEqual((policy[0], policy[1]["problems"]), (0, []))
        self.assertEqual((policy[1]["scopes"]["total"]["status"], policy[1]["scopes"]["total"]["covered"]), ("mixed_units", None))
        junit = ["head/" + name for names in SERVICE_JUNIT.values() for name in names]
        evidence, built = self.build("all", COMMITS["head"], policy, junit)
        self.assertEqual(built["gate"], "passed")
        self.store(evidence)
        row = self.query("run", run_id="all")[0]
        scopes = {s["name"]: s for s in row["scopes"]}
        for e in chosen:
            for scope in (f"flag:{e}", f"component:{e}"):
                got = scopes[scope]
                self.assertEqual((got["unit"], got["covered"], got["measured"]), (unit[e], *counts[e][unit[e]]), scope)
        self.assertIsNone(scopes["total"]["covered"])
        self.assertNotEqual(scopes["total"]["state"], "observed")
        expected = oracle.junit([FIXTURES / "out" / name for name in junit])
        self.assertEqual({k: row["tests"][k] for k in expected}, expected)


class MetricDifferences(Case):
    """Places where CoverWhy differs from the native count, or withholds a gate it could have given."""

    def test_function_patch_attribution(self):
        """A blank added line above an untouched function does not make that function changed.

        head adds the never-called ``reorder`` above ``restock``. The producer says
        0 of 1 changed functions was entered, and so does CoverWhy.
        """
        files, _ = oracle.read_report(FIXTURES / "out/head/c/uncalled.info", "lcov")
        added = oracle.added_lines(FIXTURES / "out/head/change.diff")
        self.assertEqual(oracle.changed(files, added, FIXTURES / "src/head")["functions"], (0, 1))
        policy = self.check("head", {"c": ("lcov", ["head/c/uncalled.info"])}, diff="head",
                            ignore=[*IGNORE, "**/*.h"], functions={"patch": {"min": "50"}})
        got = policy[1]["scopes"]["total"]["metrics"]["functions"]["patch"]
        self.assertEqual((got["covered"], got["measured"], policy[1]["verdict"]), (0, 1, "fail"))

    def test_changed_c_prototype_is_inconclusive(self):
        policy = self.check("head", {"c": ("lcov", ["head/c/stock.info"])}, diff="head", patch={"min": "0"})
        self.assertEqual((policy[1]["verdict"], self.reasons(policy[1])),
                         ("inconclusive", ["changed source file is absent from every report"]))

    def test_empty_python_package_withholds_lcov_metrics_only(self):
        for fmt, name, verdict in (("lcov", "coverage.lcov", "inconclusive"), ("coverage-py", "coverage.json", "pass"),
                                   ("cobertura", "coverage.xml", "pass")):
            policy = self.check("head", {"py": (fmt, ["head/py/" + name])}, branches={"project": {"min": "0"}})
            got = policy[1]["scopes"]["total"]["metrics"]["branches"]["project"]
            self.assertEqual((policy[1]["verdict"], got["covered"], got["measured"]), (verdict, 11, 14), fmt)

    def test_go_switch_lines_make_the_patch_gate_inconclusive(self):
        """``switch {`` and ``case`` lines are outside every coverprofile block."""
        policy = self.check("head", {"go": ("go", ["head/go/cover.out"])}, diff="head",
                            components={"step": {"paths": ["go/calc/step.go"], "patch": {"min": "0"}},
                                        "calc": {"paths": ["go/calc/calc.go"], "patch": {"min": "0"}}})
        statuses = self.statuses(policy[1])
        self.assertEqual((statuses["component:step", "patch", "min"], statuses["component:calc", "patch", "min"]),
                         ("pass", "inconclusive"))
        files, _ = oracle.read_report(FIXTURES / "out/head/go/cover.out", "go")
        step = oracle.changed({"go/calc/step.go": files["go/calc/step.go"]},
                              oracle.added_lines(FIXTURES / "out/head/change.diff"), FIXTURES / "src/head")
        got = policy[1]["scopes"]["component:step"]["patch"]
        self.assertEqual((got["covered"], got["measured"]), (step["covered"], step["measured"]))

    def test_gcov_reports_through_the_advisory_reader(self):
        folder = FIXTURES / "out"
        text = python("-m", "coverwhy_gcov", "--base", folder / "base/c/stock.plain.gcov", "--head",
                      folder / "head/c/stock.plain.gcov", cwd=self.dir)
        self.assertEqual(text.returncode, 0, text.stderr)
        got = json.loads(text.stdout)
        self.assertEqual((got["before"], got["after"]), ([4, 9], [11, 13]))
        # Refused, not misread: text with branch rows (gcov -b), and GCC 13's JSON format_version 1.
        for fmt, name in (("text", "stock.c.gcov"), ("json-v2", "stock.gcov.json")):
            native = python("-m", "coverwhy_gcov", "--format", fmt, "--base", folder / "base/c" / name,
                            "--head", folder / "head/c" / name, cwd=self.dir)
            self.assertEqual((native.returncode, native.stdout), (2, ""), name)

    def test_ctest_junit_is_refused(self):
        """KNOWN GAP: genuine ``ctest --output-junit`` writes status="run", which testhealth does not accept."""
        self.assertEqual(oracle.junit([FIXTURES / "out/head/c/junit.xml"])["passed"], 4)
        target, message = self.build("ctest", COMMITS["head"], None, ["head/c/junit.xml"], expect=2)
        self.assertFalse(target.exists())
        self.assertIn("JUnit", message)


class Scenarios(Case):
    PY = staticmethod(lambda *names: {"py": ("coverage-py", list(names))})
    GATES = types.MappingProxyType({"project": {"min": "80", "max_drop_pp": "0"}})

    def base(self):
        return self.check("base", self.PY("base/py/coverage.json"), advisory=True, **self.GATES)

    def gate(self, run_id, commit, policy, **options):
        evidence, built = self.build(run_id, commit, policy, **options)
        self.assertEqual(self.store(evidence)["items"][0]["result"], "stored")
        row = self.query("run", run_id=run_id)[0]
        self.assertEqual(row["gate"], built["gate"])
        return row["gate"], {s["name"]: s for s in row["scopes"]}["total"]

    def test_genuine_gain(self):
        base = self.base()
        head = self.check("head", self.PY("head/py/coverage.json"), baseline=base[2], diff="head",
                          patch={"min": "77.77"}, indirect={"max_lost_lines": 0}, **self.GATES)
        self.assertEqual(self.gate("gain", COMMITS["head"], head)[0], "passed")
        self.assertEqual(head[1]["indirect"], {"gained": {"py/shop/pricing.py": [16, 20]}, "lost": {}})

    def test_denominator_inflation(self):
        """84.21% to 89.02% while six unchanged lines lost coverage."""
        base = self.base()
        def run(**extra):
            return self.check("inflated", self.PY("inflated/py/coverage.json"), baseline=base[2], diff="inflated",
                              patch={"min": "90"}, **self.GATES, **extra)
        percent_only, guarded = run(), run(indirect={"max_lost_lines": 0})
        for policy in (percent_only, guarded):
            row = policy[1]["scopes"]["total"]
            self.assertEqual((row["covered"], row["measured"], row["percent"]), (73, 82, "89.02"))
            self.assertEqual(len(policy[1]["indirect"]["lost"]["py/shop/pricing.py"]), 6)
        # Percentages alone pass; the loss is only listed unless max_lost_lines gates it.
        self.assertEqual(self.gate("percent-only", COMMITS["inflated"], percent_only)[0], "passed")
        self.assertEqual(self.gate("guarded", COMMITS["inflated"], guarded)[0], "policy_failed")

    def test_partial_then_complete_shards(self):
        for flag, fmt, a, b, full, unit in (("py", "coverage-py", "py/shard-a.json", "py/shard-b.json", "py/coverage.json", "lines"),
                                            ("go", "go", "go/shard-a.out", "go/shard-b.out", "go/cover.out", "statements")):
            files, units = oracle.read_report(FIXTURES / "out/head" / full, fmt)
            whole = self.check("head", {flag: (fmt, ["head/" + a, "head/" + b])}, project={"min": "1"})
            row = whole[1]["scopes"]["total"]
            self.assertEqual((row["covered"], row["measured"]), oracle.totals(files, units)[unit])
            self.assertEqual(self.gate(flag + "-whole", COMMITS["head"], whole, shards=(2, 2))[0], "passed")
            part = self.check("head", {flag: (fmt, ["head/" + a, "head/absent"])}, project={"min": "1"})
            self.assertEqual(part[1]["verdict"], "inconclusive")
            # Whether or not the caller admits that a shard is missing, no count is shown.
            for run_id, shards in ((flag + "-part", (2, 1)), (flag + "-overclaimed", (2, 2))):
                gate, total = self.gate(run_id, COMMITS["head"], part, shards=shards)
                self.assertEqual((gate, total["state"], total["covered"]), ("policy_inconclusive", "incomplete", None))
            # One shard configured alone passes the policy; the declared partial set still withholds it.
            alone = self.check("head", {flag: (fmt, ["head/" + a])}, project={"min": "1"})
            self.assertEqual(alone[1]["verdict"], "pass")
            gate, total = self.gate(flag + "-alone", COMMITS["head"], alone, shards=(2, 1))
            self.assertEqual((gate, total["state"], total["covered"]), ("policy_inconclusive", "incomplete", None))

    def test_no_report_at_all_is_missing(self):
        gate, total = self.gate("nothing", COMMITS["head"], None)
        self.assertEqual((gate, total["state"], total["covered"], total["measured"]),
                         ("policy_unavailable", "missing", None, None))

    def test_duplicate_shards_and_runs(self):
        policy = self.check("base", self.PY("base/py/shard-a.json", "base/py/shard-a.json"), project={"min": "1"})
        self.assertEqual(policy[1]["verdict"], "inconclusive")
        self.assertIn("byte-identical", self.reasons(policy[1])[0])
        self.build("junit-twice", COMMITS["base"], policy, ["base/py/junit-a.xml"] * 2, expect=2)
        evidence, _ = self.build("run", COMMITS["base"], policy)
        self.assertEqual(self.store(evidence)["counts"]["stored"], 1)
        self.assertEqual(self.store(evidence)["counts"]["duplicate"], 1)
        evidence.unlink()
        other, _ = self.build("run", COMMITS["base"], None)
        self.assertEqual(self.store(other, expect=3)["counts"]["conflict"], 1)
        self.assertEqual(self.query("run", run_id="run")[0]["gate"], "policy_inconclusive")

    def test_stale_report(self):
        base, stale = self.base(), self.PY("base/py/coverage.json")
        old = {"source": "head", "commit": COMMITS["head"]}
        bound = self.check("base", stale, baseline=base[2], diff="head", patch={"min": "50"}, **old, **self.GATES)
        self.assertEqual(self.gate("bound", COMMITS["head"], bound)[0], "policy_inconclusive")
        # KNOWN LIMIT (false green): coverage.py JSON does not identify its source, so without
        # a baseline and diff an old report whose lines all still exist is accepted.
        for run_id, extra in (("unbound", {"project": {"min": "80"}}), ("no-diff", {"baseline": base[2], **self.GATES})):
            policy = self.check("base", stale, **old, **extra)
            self.assertEqual(policy[1]["scopes"]["total"]["percent"], "84.21")
            self.assertEqual(self.gate(run_id, COMMITS["head"], policy)[0], "passed")
        # Lines past the end of the source, and Go byte columns, are caught without a diff.
        for revision, source, flags in (("head", "base", self.PY("head/py/coverage.json")),
                                        ("base", "head", {"go": ("go", ["base/go/cover.out"])})):
            policy = self.check(revision, flags, source=source, project={"min": "1"})
            self.assertEqual(policy[1]["verdict"], "inconclusive")
            self.assertIn("(stale report)", self.reasons(policy[1])[0])

    def test_report_commit_conflicts_with_identity(self):
        policy = self.check("base", self.PY("base/py/coverage.json"), project={"min": "80"})
        self.assertEqual(policy[1]["verdict"], "pass")
        target, message = self.build("wrong", COMMITS["head"], policy, expect=2)
        self.assertFalse(target.exists())
        self.assertIn("commit", message)

    def test_zero_denominator(self):
        for fmt, name in (("coverage-py", "py/empty.json"), ("go", "go/empty.out")):
            flag = "zero-" + fmt
            policy = self.check("base", {flag: (fmt, ["base/" + name])}, project={"min": "0"})
            row = policy[1]["scopes"]["total"]
            self.assertEqual((policy[1]["verdict"], row["measured"], row["percent"]), ("inconclusive", 0, None))
            gate, total = self.gate(flag, COMMITS["base"], policy)
            self.assertEqual((gate, total["state"], total["percent"]), ("policy_inconclusive", "incomplete", None))

    def test_renamed_path(self):
        base = self.base()
        policy = self.check("renamed", self.PY("renamed/py/coverage.json"), baseline=base[2], diff="renamed",
                            patch={"min": "100"}, indirect={"max_lost_lines": 0}, **self.GATES)
        self.assertEqual((policy[1]["patch_files"]["py/shop/price.py"]["covered"], policy[1]["indirect"]["lost"]), ([22], {}))
        gate, total = self.gate("renamed", COMMITS["renamed"], policy)
        self.assertEqual((gate, total["covered"], total["measured"]), ("passed", 16, 19))

    def test_unrecognised_reports(self):
        for fmt, name in (
                ("cobertura", "java/jacoco.xml"), ("lcov", "py/coverage.xml"), ("lcov", "c/stock.c.gcov"),
                ("go", "js/lcov.info"), ("coverage-py", "c/stock.gcov.json"), ("jacoco", "dotnet/coverage.cobertura.xml"),
                ("cobertura", "py/junit-a.xml"), ("coverage-py", "js/coverage-summary.json")):
            with self.subTest(name=name, fmt=fmt):
                policy = self.check("base", {"x": (fmt, ["base/" + name])}, project={"min": "0"})
                self.assertEqual((policy[1]["verdict"], policy[1]["scopes"]["total"]["percent"]), ("inconclusive", None))
        native = FIXTURES / "out/base/js/coverage-summary.json"
        self.build("not-a-policy", COMMITS["base"], (0, None, None, native), expect=2)
        self.build("not-junit", COMMITS["base"], None, ["base/py/coverage.xml"], expect=2)

    def test_native_failure(self):
        policy = self.check("failing", self.PY("failing/py/coverage.json"), project={"min": "80"})
        self.assertEqual(policy[1]["verdict"], "pass")
        junit = ["failing/py/junit-a.xml", "failing/py/junit-b.xml"]
        self.assertEqual(oracle.junit([FIXTURES / "out" / n for n in junit])["failed"], 1)
        self.assertEqual(self.gate("failed", COMMITS["failing"], policy, junit=junit, native=("failed", 1))[0], "native_failed")
        self.assertEqual(self.gate("unknown", COMMITS["failing"], policy, junit=junit, native=("unknown", None))[0],
                         "native_unverified")
        # A declared pass next to a JUnit failure is not a pass (lead ruling 3).
        self.assertEqual(self.gate("misdeclared", COMMITS["failing"], policy, junit=junit)[0],
                         "tests_contradict_native")
        self.assertEqual(self.query("run", run_id="misdeclared")[0]["tests"]["failed"], 1)


if __name__ == "__main__":
    unittest.main()
