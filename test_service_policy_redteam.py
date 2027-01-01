"""False-green red team of the policy path, through the real commands and exit codes.

Every case starts ``python -m coverwhy_policy`` or ``python -m coverwhy_pr_check_preview``
in a new process. Attack cases must not exit 0; controls show that legitimate evidence
still passes. Set COVERWHY_REDTEAM_TREE to run the same cases against another checkout.
"""
import difflib
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

TREE = os.environ.get("COVERWHY_REDTEAM_TREE") or str(Path(__file__).resolve().parent)
SOURCE = "a()\nb()\nc()\nd()\n"
FULL = {1: 1, 2: 1, 3: 1, 4: 1}
HEAD = "a" * 40
LCOV = {"flags": {"unit": {"format": "lcov", "reports": ["unit.info"]}}}
TWO_FLAGS = {"flags": {n: {"format": "lcov", "reports": [n + ".info"]} for n in ("one", "two")}}
GO = {"flags": {"unit": {"format": "go", "reports": ["unit.out"]}}}
GO_SOURCE = "package c\n\nfunc A(a int) int {\n\treturn a + 1\n}\n\nfunc B(a int) int {\n\treturn a + 2\n}\n"


def modified(path, before, after):
    body = "".join(difflib.unified_diff(before.splitlines(True), after.splitlines(True), "a/" + path, "b/" + path))
    return "diff --git a/%s b/%s\n%s" % (path, path, body)


def deleted(path, before):
    lines = before.splitlines(True)
    return "diff --git a/%s b/%s\ndeleted file mode 100644\n--- a/%s\n+++ /dev/null\n@@ -1,%d +0,0 @@\n%s" % (
        path, path, path, len(lines), "".join("-" + line for line in lines))


def renamed(old, new):
    return "diff --git a/%s b/%s\nsimilarity index 100%%\nrename from %s\nrename to %s\n" % (old, new, old, new)


def go_profile(*rows):
    return "mode: set\n" + "".join("example.com/d/c/c.go:%d.%d,%d.2 1 %d\n" % row for row in rows)


class Workspace(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def write(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
        return str(path)

    def lcov(self, name, files):
        return self.write(name, "".join(
            "SF:%s\n%send_of_record\n" % (path, "".join("DA:%d,%d\n" % row for row in lines.items()))
            for path, lines in files.items()))

    def python(self, *args):
        return subprocess.run([sys.executable, "-B", *args], capture_output=True, cwd=str(self.root),
                              env=dict(os.environ, PYTHONPATH=TREE), timeout=120, check=False)

    def policy(self, config, *args, code):
        """Run the gate, require its real exit code and return its JSON report (None if unusable)."""
        path = self.write("coverwhy.json", config if isinstance(config, str) else
                          json.dumps(dict(config, schema_version=1)))
        self.run_result = self.python("-m", "coverwhy_policy", "--config", path, "--json", *args)
        self.assertEqual(self.run_result.returncode, code, (self.run_result.stdout + self.run_result.stderr)[-1500:])
        if code == 2:
            self.assertEqual(self.run_result.stdout, b"")
            return None
        return json.loads(self.run_result.stdout)

    def snapshot(self, config, name="base.json", complete=True):
        self.policy(config, "--advisory", "--save-snapshot", str(self.root / name), code=0)
        self.assertIs(json.loads((self.root / name).read_text(encoding="utf-8"))["complete"], complete)
        return str(self.root / name)

    def preview(self, policy_exit, native=0, mutate=None, head=HEAD, digest=None):
        data = self.run_result.stdout
        if mutate is not None:
            report = json.loads(data)
            mutate(report)
            data = json.dumps(report).encode()
        path = self.write("policy.json", data)
        result = self.python("-m", "coverwhy_pr_check_preview", "--head", head, "--native-exit", str(native),
                             "--policy-exit", str(policy_exit), "--report", path,
                             "--report-sha256", digest or hashlib.sha256(data).hexdigest())
        return result.returncode, json.loads(result.stdout)["reason"] if result.stdout else None

    def statuses(self, report):
        return [check["status"] for check in report["checks"]]


class ReportEvidence(Workspace):
    def setUp(self):
        super().setUp()
        self.write("api/a.js", SOURCE)
        self.gate = dict(LCOV, project={"min": "60"})
        self.good = "SF:api/a.js\nDA:1,1\nDA:2,1\nDA:3,0\nLF:3\nLH:2\nend_of_record\n"

    def test_unusable_or_altered_reports_never_pass(self):
        good = self.good
        cases = {
            "empty": "", "blank": "\n\n", "no source": "TN:\n", "no terminator": good.replace("end_of_record\n", ""),
            "dropped miss": good.replace("DA:3,0\n", ""), "LF too large": good.replace("LF:3", "LF:9"),
            "LH too large": good.replace("LH:2", "LH:3"), "repeated section": good + good,
            "aliased section": good + good.replace("SF:api", "SF:./api"),
            "negative hits": good.replace("DA:3,0", "DA:3,-1"), "stale line": good.replace("DA:3,0", "DA:99,0"),
            "foreign file": good.replace("api/a.js", "api/zzz.js"), "parent path": good.replace("api/", "../api/"),
            "utf-16": good.encode("utf-16"),
        }
        for name, data in cases.items():
            with self.subTest(name):
                self.write("unit.info", data)
                self.assertEqual(self.policy(self.gate, code=1)["verdict"], "inconclusive")

    def test_control_equivalent_encodings_pass(self):
        for name, data in {"LF": self.good, "CRLF": self.good.replace("\n", "\r\n"), "BOM": "\ufeff" + self.good,
                           "dot path": self.good.replace("SF:api", "SF:./api"),
                           "absolute path": self.good.replace("SF:", "SF:%s/" % self.root.as_posix())}.items():
            with self.subTest(name):
                self.write("unit.info", data)
                total = self.policy(self.gate, code=0)["scopes"]["total"]
                self.assertEqual((total["covered"], total["measured"]), (2, 3))

    def test_missing_extra_and_duplicate_shards(self):
        config = {"flags": {"unit": {"format": "lcov", "reports": ["it-*.info"], "expected_reports": 2}},
                  "project": {"min": "50"}}
        self.policy(config, code=1)  # none
        self.lcov("it-1.info", {"api/a.js": {1: 1, 2: 1, 3: 0, 4: 0}})
        self.policy(config, code=1)  # partial
        self.lcov("it-2.info", {"api/a.js": {1: 1, 2: 1, 3: 0, 4: 0}})
        self.policy(config, code=1)  # the same shard twice
        self.lcov("it-2.info", {"api/a.js": {1: 0, 2: 0, 3: 1}})
        self.policy(config, code=1)  # another denominator
        self.lcov("it-2.info", {"api/a.js": {1: 0, 2: 0, 3: 1, 4: 0}})
        self.assertEqual(self.policy(config, code=0)["scopes"]["total"]["covered"], 3)
        self.lcov("it-3.info", {"api/a.js": {1: 0, 2: 0, 3: 0, 4: 1}})
        self.policy(config, code=1)  # a leftover shard

    def test_one_report_cannot_serve_two_flags(self):
        self.lcov("one.info", {"api/a.js": FULL})
        os.link(str(self.root / "one.info"), str(self.root / "two.info"))
        self.policy(dict(TWO_FLAGS, project={"min": "50"}), code=1)

    def test_conflicting_source_versions(self):
        text = "SF:api/a.js\nVER:%s\nDA:1,1\nend_of_record\n"
        self.write("one.info", text % "r1")
        self.write("two.info", text % "r2")
        self.policy(dict(TWO_FLAGS, project={"min": "50"}), code=1)
        self.write("two.info", text % "r1" + "\n")
        self.policy(dict(TWO_FLAGS, project={"min": "50"}), code=0)

    def test_contradictory_coverage_py(self):
        self.write("m.py", "a=1\nb=2\n")
        config = {"flags": {"unit": {"format": "coverage-py", "reports": ["c.json"]}}, "project": {"min": "80"}}

        def report(hit, miss, **summary):
            total = dict({"covered_lines": len(hit), "missing_lines": len(miss), "excluded_lines": 0,
                          "num_statements": len(hit) + len(miss)}, **summary)
            return json.dumps({"meta": {"format": 3, "version": "7.0", "branch_coverage": False}, "totals": total,
                               "files": {"m.py": {"executed_lines": hit, "missing_lines": miss,
                                                  "excluded_lines": [], "summary": total}}})
        for name, data in {"both states": report([1, 2], [2]), "summary": report([1, 2], [], covered_lines=1),
                           "none": report([], []), "twice": report([1, 1, 2], []), "stale": report([1, 9], [])}.items():
            with self.subTest(name):
                self.write("c.json", data)
                self.policy(config, code=1)
        self.write("c.json", report([1, 2], []))
        self.policy(config, code=0)

    def test_go_profile_integrity_and_mixed_units(self):
        self.write("go.mod", "module example.com/d\n")
        self.write("c/c.go", GO_SOURCE)
        good = go_profile((3, 19, 5, 0), (7, 19, 9, 1))
        for name, data in {"two profiles joined": good + good, "mode only": "mode: set\n", "cut": good[:-3],
                           "other weight": good + "example.com/d/c/c.go:3.19,5.2 2 1\n",
                           "stale column": good.replace("3.19", "3.99")}.items():
            with self.subTest(name):
                self.write("unit.out", data)
                self.policy(dict(GO, project={"min": "50"}), code=1)
        self.write("unit.out", good.replace("\n", "\r\n"))
        self.policy(dict(GO, project={"min": "50"}), code=0)
        self.lcov("unit.info", {"api/a.js": FULL})
        mixed = {"flags": {"go": GO["flags"]["unit"], "js": LCOV["flags"]["unit"]}, "project": {"min": "0"}}
        self.assertEqual(self.policy(mixed, code=1)["scopes"]["total"]["percent"], None)


class Thresholds(Workspace):
    def test_exact_boundaries_are_not_rounded(self):
        self.write("a.js", "x\n" * 2000)
        for covered, total, minimum, code in (
                (8, 10, "80", 0), (8, 10, "8e1", 0), (8, 10, "80.0000000001", 1), (1599, 2000, "79.95", 0),
                (1599, 2000, "80", 1), (1599, 1999, "79.99", 1), (2, 3, "66.66", 0), (2, 3, "66.67", 1),
                (1999, 2000, "100", 1), (2000, 2000, "100", 0)):
            with self.subTest(covered=covered, total=total, minimum=minimum):
                self.lcov("unit.info", {"a.js": {n: int(n <= covered) for n in range(1, total + 1)}})
                self.policy(dict(LCOV, project={"min": minimum}), code=code)

    def test_unusable_configuration_is_exit_2_even_when_advisory(self):
        self.write("a.js", SOURCE)
        self.lcov("unit.info", {"a.js": FULL})
        for raw in ("80%", "nan", "inf", "-1", "100.1", "", 80):
            with self.subTest(raw=raw):
                self.policy(dict(LCOV, project={"min": raw}), "--advisory", code=2)
        self.policy('{"schema_version":1,"flags":%s,"project":{"min":"90"},"project":{"min":"1"}}'
                    % json.dumps(LCOV["flags"]), code=2)
        self.policy(dict(LCOV, projct={"min": "90"}), code=2)

    def test_maximum_drop_boundary(self):
        self.write("a.js", "x\n" * 1000)
        self.lcov("unit.info", {"a.js": {n: int(n <= 900) for n in range(1, 1001)}})
        config = dict(LCOV, project={"max_drop_pp": "0.5"})
        base = self.snapshot(config)
        for covered, code in ((895, 0), (894, 1)):
            self.lcov("unit.info", {"a.js": {n: int(n <= covered) for n in range(1, 1001)}})
            self.policy(config, "--baseline", base, code=code)


class ScopeAndBaseline(Workspace):
    def setUp(self):
        super().setUp()
        self.files = {"api/a.js": dict(FULL), "api/b.js": {1: 0, 2: 0, 3: 0, 4: 0}}
        for path in self.files:
            self.write(path, SOURCE)
        self.lcov("unit.info", self.files)
        self.gate = dict(LCOV, project={"max_drop_pp": "0"})

    def test_component_that_matches_nothing(self):
        for section in ({"project": {"min": "0"}}, {"branches": {"project": {"min": "0"}}}):
            report = self.policy(dict(LCOV, components={"typo": dict(section, paths=["apii/**"])}), code=1)
            self.assertEqual(self.statuses(report), ["inconclusive"])
        self.policy(dict(LCOV, components={"api": {"paths": ["api/**"], "project": {"min": "50"}}}), code=0)

    def test_shrunken_denominator(self):
        base = self.snapshot(self.gate)
        self.lcov("unit.info", {"api/a.js": FULL})
        self.policy(self.gate, "--baseline", base, code=1)
        self.lcov("unit.info", dict(self.files, **{"api/b.js": {1: 0}}))
        self.policy(self.gate, "--baseline", base, code=1)
        self.lcov("unit.info", self.files)
        self.policy(self.gate, "--baseline", base, code=0)

    def test_other_flag_cannot_hide_a_lost_file(self):
        config = dict(TWO_FLAGS, project={"min": "50"})
        self.lcov("one.info", self.files)
        self.lcov("two.info", {"api/a.js": {1: 0, 2: 0, 3: 0, 4: 1}, "api/b.js": self.files["api/b.js"]})
        base = self.snapshot(config)
        self.lcov("two.info", {"api/a.js": {1: 0, 2: 0, 3: 0, 4: 1}})
        self.policy(config, "--baseline", base, code=1)

    def test_deleted_and_renamed_sources(self):
        base = self.snapshot(self.gate)
        os.remove(str(self.root / "api/b.js"))
        self.lcov("unit.info", {"api/a.js": FULL})
        patch = self.write("c.patch", deleted("api/b.js", SOURCE))
        self.policy(self.gate, "--baseline", base, "--diff", patch, code=0)
        self.write("api/b2.js", SOURCE)
        patch = self.write("c.patch", renamed("api/b.js", "api/b2.js"))
        self.policy(self.gate, "--baseline", base, "--diff", patch, code=1)  # renamed out of the report
        self.lcov("unit.info", {"api/a.js": FULL, "api/b2.js": self.files["api/b.js"]})
        self.policy(self.gate, "--baseline", base, "--diff", patch, code=0)

    def test_diff_that_hides_the_change(self):
        after = SOURCE + "e()\n"
        good = modified("api/a.js", SOURCE, after)
        self.write("api/a.js", after)
        config = dict(LCOV, patch={"min": "100"})
        self.lcov("unit.info", {"api/a.js": {**FULL, 5: 1}})
        for name, data in {"plain": good, "CRLF": good.replace("\n", "\r\n")}.items():
            with self.subTest(name):
                self.assertEqual(self.statuses(self.policy(config, "--diff", self.write("c.patch", data), code=0)), ["pass"])
        for name, data in {"utf-16": good.encode("utf-16"), "color": "\x1b[1m" + good, "error text": "fatal: bad revision\n",
                           "stat": " api/a.js | 1 +\n", "cut hunk": good[:-6],
                           "combined": good.replace("--git a/api/a.js b/api/a.js", "--cc api/a.js")}.items():
            with self.subTest(name):
                self.policy(config, "--diff", self.write("c.patch", data), code=2)
        self.lcov("unit.info", {"api/b.js": {1: 1}})
        self.policy(config, "--diff", self.write("c.patch", good), code=1)

    def test_tampered_snapshot(self):
        original = Path(self.snapshot(self.gate)).read_text(encoding="utf-8")

        def cells(data):
            rows = data["flags"]["unit"]["files"]["api/a.js"]["cells"]
            rows.append(rows[0])
        for name, change in {
                "duplicate cell": cells, "old schema": lambda data: data.update(schema_version=1),
                "identity": lambda data: data["config_identity"].update(normalize_separators=True)}.items():
            data = json.loads(original)
            change(data)
            with self.subTest(name):
                self.policy(self.gate, "--baseline", self.write("t.json", json.dumps(data)), code=2)

    def test_incomplete_or_differently_configured_baseline(self):
        self.write("unit.info", "")
        partial = self.snapshot(self.gate, complete=False)
        self.lcov("unit.info", self.files)
        self.policy(self.gate, "--baseline", partial, code=1)
        base = self.snapshot(self.gate, "full.json")
        self.policy(dict(self.gate, ignore=["api/b.js"]), "--baseline", base, code=1)

    def test_baseline_of_another_commit(self):
        self.policy(self.gate, "--commit", "b" * 40, "--advisory", "--save-snapshot", str(self.root / "s.json"), code=0)
        args = ("--baseline", str(self.root / "s.json"), "--expect-baseline-commit")
        self.policy(self.gate, *args, "c" * 40, code=2)
        self.policy(self.gate, *args, "b" * 40, code=0)

    def test_carried_flag_never_decides_a_gate(self):
        config = json.loads(json.dumps(TWO_FLAGS))
        config["flags"]["two"].update(carryforward=True, project={"min": "50"})
        config["project"] = {"min": "50"}
        for name in ("one", "two"):
            self.lcov(name + ".info", {"api/a.js": {1: 1, 2: 1, 3: 1, 4: int(name == "one")}})
        self.policy(config, "--commit", "b" * 40, "--advisory", "--save-snapshot", str(self.root / "s.json"), code=0)
        os.remove(str(self.root / "two.info"))
        report = self.policy(config, "--baseline", str(self.root / "s.json"), code=1)
        self.assertIsNotNone(report["flags"]["two"]["carried"])
        self.assertNotIn("pass", [c["status"] for c in report["checks"] if c["scope"] == "flag:two"])


class PullRequestPreview(Workspace):
    def setUp(self):
        super().setUp()
        self.write("a.js", SOURCE)
        self.lcov("unit.info", {"a.js": FULL})
        self.gate = dict(LCOV, project={"min": "80"})

    def test_control_pass_and_native_failure_precedence(self):
        self.policy(self.gate, "--commit", HEAD, code=0)
        self.assertEqual(self.preview(0), (0, "passed"))
        self.assertEqual(self.preview(0, native=3), (3, "native_failed"))
        self.assertEqual(self.preview(0, native=3, digest="0" * 64), (3, None))
        self.lcov("unit.info", {"a.js": {1: 1, 2: 0}})
        self.policy(self.gate, "--commit", HEAD, code=1)
        self.assertEqual(self.preview(1), (1, "failed_policy"))
        self.assertEqual(self.preview(1, native=7), (7, "native_failed"))

    def test_advisory_exit_is_not_a_strict_pass(self):
        self.lcov("unit.info", {"a.js": {1: 1, 2: 0}})
        report = self.policy(self.gate, "--commit", HEAD, "--advisory", code=0)
        self.assertEqual((report["verdict"], report["exit_code"]), ("fail", 1))
        self.assertEqual(self.preview(0), (2, None))

    def test_no_threshold_is_not_a_green_check(self):
        self.policy(LCOV, "--commit", HEAD, code=0)
        self.assertEqual(self.preview(0), (1, "no_applicable_gate"))

    def test_other_revision_or_tampered_report(self):
        self.policy(self.gate, "--commit", HEAD, code=0)
        self.assertEqual(self.preview(0, head="b" * 40), (2, None))
        self.assertEqual(self.preview(0, digest="0" * 64), (2, None))
        self.assertEqual(self.preview(1), (2, None))
        for name, change in {
                "counts": lambda r: r["scopes"]["total"].update(covered=1),
                "zero denominator": lambda r: r["scopes"]["total"].update(covered=0, measured=0),
                "float": lambda r: r["scopes"]["total"].update(covered=4.0),
                "threshold": lambda r: r["checks"][0].update(threshold="101"),
                "hidden problem": lambda r: r["problems"].append({"reason": "x"}),
                "boolean exit": lambda r: r.update(exit_code=False),
                "gate count": lambda r: r.update(gates_configured=0),
                "repeated gate": lambda r: (r["checks"].append(r["checks"][0]), r.update(gates_configured=2)),
                "no flags": lambda r: r.update(flags={}),
        }.items():
            with self.subTest(name):
                self.assertEqual(self.preview(0, mutate=change), (2, None))


if __name__ == "__main__":
    unittest.main()
