"""Branch evidence against real producer output and adversarial reports.

Expected counts are hand derivations from tests/fixtures/branch-evidence/src,
written as literals; none are copied from the module under test.
"""
import hashlib
import json
import re
import unittest
from pathlib import Path

from cobertura import parse_cobertura_lines
from coverwhy_branch_evidence import branch_totals, merge_branches, parse_branches
from coverwhy_java_line_profiles import parse_java_line_profile
from lcov import parse_lcov_lines
from pydiff import parse_coverage_py_lines

FIXTURES = Path(__file__).parent / "tests" / "fixtures" / "branch-evidence"
C = "/work/gcc1/calc.c"


def load(name, fmt):
    return parse_branches((FIXTURES / name).read_bytes(), fmt)["files"]


def total(ev, lines=None):
    return branch_totals(ev, lines)


def one(data, fmt):
    files = parse_branches(data if isinstance(data, bytes) else data.encode(), fmt)["files"]
    (ev,) = files.values()
    return ev


class RealProducers(unittest.TestCase):
    def test_coverage_py_json_lcov_xml(self):
        # classify(5): `if` takes 1 of 2. both(True), both(False): 2 of 2.
        # compound(True, True): coverage.py counts the line's 2 exits, not the
        # operands: 1. total([1, 2]): loop entered and left: 2. never() is not
        # called: 0 of 2. So 1+2+1+2+0 = 6 of 10.
        for name, fmt in (("coveragepy.json", "coverage-py"), ("coveragepy.info", "lcov"),
                          ("coveragepy.xml", "cobertura")):
            with self.subTest(name):
                ev = load(name, fmt)["calc.py"]
                self.assertEqual(total(ev), (6, 10))
                for line, expected in ((2, (1, 2)), (8, (2, 2)), (16, (1, 2)), (23, (2, 2)), (29, (0, 2))):
                    self.assertEqual(total(ev, {line}), expected, line)

    def test_coverage_py_branchless_file(self):
        self.assertEqual(load("coveragepy.json", "coverage-py")["plain.py"]["status"], "measured")
        self.assertEqual(total(load("coveragepy.xml", "cobertura")["plain.py"]), (0, 0))
        # Its LCOV writer emits neither BRDA nor BRF for a branchless file.
        self.assertEqual(load("coveragepy.info", "lcov")["plain.py"]["status"], "unavailable")

    def test_coverage_py_without_branch_measurement_is_unknown(self):
        for name, fmt in (("coveragepy-nobranch.json", "coverage-py"), ("coveragepy-nobranch.info", "lcov"),
                          ("coveragepy-nobranch.xml", "cobertura")):
            for path, ev in load(name, fmt).items():
                with self.subTest(name=name, path=path):
                    self.assertEqual(ev["status"], "unavailable")
                    self.assertRaises(ValueError, branch_totals, ev)

    def test_coverage_py_pragma_no_branch(self):
        # excl.g and nb.f carry `# pragma: no branch`. coverage.py's summaries
        # count the unrecorded exit as covered, so the arc lists cannot confirm
        # them. nb.f is never called, yet its summary says 2 of 2 covered.
        raw = json.loads((FIXTURES / "coveragepy.json").read_text())["files"]["nb.py"]
        self.assertEqual((raw["summary"]["covered_branches"], raw["executed_branches"]), (2, []))
        for name, fmt in (("coveragepy.json", "coverage-py"), ("coveragepy.info", "lcov")):
            files = load(name, fmt)
            for path in ("excl.py", "nb.py"):
                self.assertEqual(files[path]["status"], "invalid", (name, path))
                self.assertIn("no branch", files[path]["reason"])
        files = load("coveragepy.xml", "cobertura")
        self.assertEqual(files["nb.py"]["status"], "invalid")  # 2/2 on a line with hits=0
        self.assertEqual(files["calc.py"]["status"], "measured")  # not the whole report

    def test_gcc(self):
        # classify(5): 1/2. both(1), both(0): 2/2. compound(1, 1): gcc has a
        # jump per operand, 2 of 4 taken. total(v, 2): 2/2. never(): 0/2.
        for name in ("gcc.info", "gcc-shard2.info"):
            self.assertEqual(set(load(name, "lcov")), {C, "/work/gcc1/main.c", "/work/gcc1/plain.c"})
        ev = load("gcc.info", "lcov")[C]
        self.assertEqual(total(ev), (7, 12))
        self.assertEqual(total(ev, {15}), (2, 4))
        # classify(-5): 1/2. compound(0, 1): 1/4. Nothing else runs.
        self.assertEqual(total(load("gcc-shard2.info", "lcov")[C]), (2, 12))

    def test_gcc_branchless_file_is_unknown(self):
        # geninfo writes no BRF for plain.c, the same as with branches off.
        self.assertEqual(load("gcc.info", "lcov")["/work/gcc1/plain.c"]["status"], "unavailable")
        for ev in load("gcc-nobranch.info", "lcov").values():
            self.assertEqual(ev["status"], "unavailable")

    def test_gcc_merge_matches_lcov_add(self):
        ev, reason = merge_branches(load("gcc.info", "lcov")[C], load("gcc-shard2.info", "lcov")[C])
        self.assertIsNone(reason)
        # classify 2/2, both 2/2, compound 3/4 (b false never happens), total 2/2, never 0/2.
        self.assertEqual(total(ev), (9, 12))
        theirs = load("gcc-lcov-merged.info", "lcov")[C]
        self.assertEqual(ev["outcomes"], theirs["outcomes"])

    def test_coverage_py_shards(self):
        for name, fmt in (("coveragepy{}.json", "coverage-py"), ("coveragepy{}.info", "lcov")):
            ev, reason = merge_branches(load(name.format(""), fmt)["calc.py"],
                                        load(name.format("-shard2"), fmt)["calc.py"])
            self.assertIsNone(reason)
            self.assertEqual(total(ev), (10, 10))  # the two runs take every exit
        _, reason = merge_branches(load("coveragepy.xml", "cobertura")["calc.py"],
                                   load("coveragepy-shard2.xml", "cobertura")["calc.py"])
        self.assertIn("two partial counts", reason)  # line 2: 1/2 + 1/2

    def test_gxx_exception_and_template_branches(self):
        ev = load("gxx.info", "lcov")["/work/cpp/ex.cpp"]
        self.assertEqual(total(ev), (4, 10))
        # length(): a jump and its exception edge, which lcov marks with "e".
        self.assertEqual({k[1]: v for k, v in ev["outcomes"].items() if k[0] == 5},
                         {"0,0": True, "e0,1": False})
        # sign<int>(1) and sign<double>(-1.0) each take one side; geninfo unions
        # instantiations, so the line reads 2/2.
        self.assertEqual(total(ev, {3}), (2, 2))

    def test_jacoco(self):
        # As gcc for the shared methods (1/2, 2/2, 2/4, 2/2, 0/2), plus a switch
        # with two cases and a default taking one (1/3). A catch is no branch.
        files = load("jacoco.jacocoxml", "jacoco")
        ev = files["Calc.java"]
        self.assertEqual(total(ev), (8, 15))
        self.assertEqual(total(ev, {16}), (2, 4))
        self.assertEqual(total(ev, {32}), (1, 3))
        self.assertEqual(total(ev, {40, 41, 42}), (0, 0))
        self.assertEqual((files["Plain.java"]["status"], total(files["Plain.java"])), ("measured", (0, 0)))

    def test_istanbul_counts_operands_not_outcomes(self):
        # if 1/2, both's if 2/2, compound's if 1/2, and for `a && b` whether
        # each operand was evaluated, 2/2.
        for name, fmt in (("nyc.info", "lcov"), ("nyc.xml", "cobertura")):
            self.assertEqual(total(load(name, fmt)["calc.js"]), (6, 8), name)

    def test_c8_counts_v8_blocks(self):
        # V8 blocks are not source branch outcomes: a script with no branch at
        # all still reports 1/1. Block counts cannot be derived from the source
        # by hand; these are c8's own totals (c8.xml root: 6 of 8 covered),
        # pinned to show that producers disagree.
        for name, fmt in (("c8.info", "lcov"), ("c8.xml", "cobertura")):
            self.assertEqual(total(load(name, fmt)["run.js"]), (1, 1), name)
            self.assertEqual(total(load(name, fmt)["calc.js"]), (5, 7), name)

    def test_producer_summaries(self):
        text = (FIXTURES / "producer-summaries.txt").read_text()
        theirs = {name: (int(c), int(n)) for name, c, n in re.findall(
            r"== (\S+)\n.*\n\s*branches\.+: [\d.]+% \((\d+) of (\d+)", text)}
        for name in ("gcc", "gcc-shard2", "gcc-lcov-merged", "gxx", "nyc"):
            pairs = [total(e) for e in load(name + ".info", "lcov").values() if e["status"] == "measured"]
            self.assertEqual(tuple(map(sum, zip(*pairs))), theirs[name], name)

    def test_paths_match_the_line_parsers(self):
        for path in sorted(FIXTURES.iterdir()):
            data = path.read_bytes() if path.is_file() else b""
            if path.name == "jacoco.jacocoxml":
                expected, fmt = parse_java_line_profile(data, "jacoco").lines, "jacoco"
            elif path.suffix == ".info":
                expected, fmt = parse_lcov_lines(data.decode())[1], "lcov"
            elif path.suffix == ".xml":
                expected, fmt = parse_cobertura_lines(data)[1], "cobertura"
            elif path.suffix == ".json":
                expected, fmt = parse_coverage_py_lines(data.decode()).files, "coverage-py"
            else:
                continue
            with self.subTest(path.name):
                self.assertEqual(set(parse_branches(data, fmt)["files"]), set(expected))


def info(*records, path="a.c", lines=("DA:1,1", "DA:2,1")):
    return "\n".join(["SF:" + path, *lines, *records, "end_of_record", ""])


GOOD = ("BRDA:1,0,0,1", "BRDA:1,0,1,0", "BRF:2", "BRH:1")


class AdversarialLcov(unittest.TestCase):
    def status(self, text, expected):
        ev = one(text, "lcov")
        self.assertEqual(ev["status"], expected, ev["reason"])
        return ev

    def test_baseline_and_bom(self):
        self.assertEqual(total(self.status(info(*GOOD), "measured")), (1, 2))
        self.assertEqual(total(one(b"\xef\xbb\xbf" + info(*GOOD).encode(), "lcov")), (1, 2))

    def test_invalid(self):
        for records in (
            ("BRDA:1,0,0,1", "BRDA:1,0,0,0", "BRF:2", "BRH:1"),     # duplicate, contradictory
            ("BRDA:1,0,0,1", "BRDA:1,00,00,1", "BRF:2", "BRH:2"),   # duplicate after canonical form
            ("BRDA:1,0,0,1", "BRF:2", "BRH:1"),                     # a record is missing
            ("BRDA:1,0,0,1", "BRF:1", "BRH:2"),                     # hit more than found
            ("BRF:2", "BRH:0"),                                      # all records missing
            ("BRDA:1,0,0,-1", "BRF:1", "BRH:0"),
            ("BRDA:0,0,0,1", "BRF:1", "BRH:1"),
            ("BRDA:1,x,0,1", "BRF:1", "BRH:1"),
            ("BRDA:1,0,1", "BRF:1", "BRH:1"),
            ("BRDA:1,0,0,1", "BRF:1", "BRF:1", "BRH:1"),
            ("BRDA:1,0,0,1", "BRF:x", "BRH:1"),
        ):
            with self.subTest(records):
                self.status(info(*records), "invalid")

    def test_taken_branch_on_unexecuted_line(self):
        self.status(info(*GOOD, lines=("DA:1,0", "DA:2,1")), "invalid")

    def test_missing_line_records(self):
        self.status(info(*GOOD, "LF:3"), "invalid")

    def test_unknown(self):
        self.status(info(), "unavailable")
        self.status(info("BRF:0", "BRH:0"), "unavailable")      # nothing shows collection was on
        self.status(info("BRDA:1,0,0,1"), "unavailable")        # no summaries to check against

    def test_zero_branches_cannot_borrow_collection_from_another_source(self):
        text = info("BRF:0", "BRH:0", path="b.c") + info(*GOOD)
        files = parse_branches(text.encode(), "lcov")["files"]
        self.assertEqual(files["b.c"]["status"], "unavailable")
        self.assertRaises(ValueError, branch_totals, files["b.c"])
        self.assertEqual(total(files["a.c"]), (1, 2))

    def test_source_versions_refuse_conflicts_but_preserve_compatible_reports(self):
        other = ("BRDA:1,0,0,0", "BRDA:1,0,1,1", "BRF:2", "BRH:1")
        before = info(*GOOD, "VER:one", path="/a.c")
        self.assertEqual(total(self.status(before + info(*other, "VER:one", path="/a.c"), "measured")), (2, 2))
        self.assertEqual(total(self.status(before + info(*other, path="/a.c"), "measured")), (2, 2))
        self.assertEqual(total(self.status(before + "VER:ignored-outside-section\n", "measured")), (1, 2))
        self.status(before + info(*other, "VER:two", path="/a.c"), "invalid")
        slash = info(*GOOD, "VER:one", path="C:/src/a.c")
        backslash = info(*other, "VER:two", path="C:\\src\\a.c")
        both = parse_branches((slash + backslash + info(*GOOD, "VER:other", path="/b.c")).encode(), "lcov")["files"]
        self.assertEqual(both["C:/src/a.c"]["status"], "invalid")
        self.assertEqual(both["C:\\src\\a.c"]["status"], "invalid")
        self.assertEqual(total(both["/b.c"]), (1, 2))

    def test_repeated_sections(self):
        other = ("BRDA:1,0,0,0", "BRDA:1,0,1,1", "BRF:2", "BRH:1")
        ev = self.status(info(*GOOD, path="/a.c") + info(*other, path="/a.c"), "measured")
        self.assertEqual(total(ev), (2, 2))
        self.status(info(*GOOD) + info(*other), "unavailable")  # relative: maybe two files
        self.status(info(*GOOD, path="/a.c") + info("BRDA:2,0,0,1", "BRF:1", "BRH:1", path="/a.c"),
                    "unavailable")
        self.status(info(*GOOD, path="/a.c") + info(path="/a.c"), "unavailable")

    def test_inconsistent_shard_is_not_repaired_by_another_shard(self):
        other = ("BRDA:1,0,0,0", "BRDA:1,0,1,1", "BRF:2", "BRH:1")
        first = info(*GOOD, path="/a.c", lines=("DA:1,0", "DA:2,1"))
        second = info(*other, path="/a.c")
        for report in (first, first + second, second + first):
            with self.subTest(report=report):
                ev = self.status(report, "invalid")
                self.assertIn("not executed", ev["reason"])
                self.assertRaises(ValueError, branch_totals, ev)
        # Complementary, individually consistent evidence can still combine.
        complete = info(*GOOD, path="/a.c") + second
        self.assertEqual(total(self.status(complete, "measured")), (2, 2))

    def test_checksum_conflict(self):
        text = (info(*GOOD, path="/a.c", lines=("DA:1,1,x",))
                + info(*GOOD, path="/a.c", lines=("DA:1,1,y",)))
        self.status(text, "invalid")

    def test_truncated_report(self):
        for data in (b"", b"SF:a\nDA:1,1\nBRDA:1,0,0,1\n", b"BRDA:1,0,0,1\n", b"\xff\xfe\x00"):
            with self.subTest(data):
                self.assertRaises(ValueError, parse_branches, data, "lcov")

    def test_bad_arguments(self):
        self.assertRaises(ValueError, parse_branches, info(*GOOD).encode(), "clover")
        self.assertRaises(ValueError, parse_branches, info(*GOOD), "lcov")


def python_report(entry=None, totals=(2, 1, 1), meta=True, **changes):
    def summary(n, c, m):
        return dict(covered_lines=2, num_statements=3, missing_lines=1, excluded_lines=0,
                    num_branches=n, covered_branches=c, missing_branches=m)

    record = dict(executed_lines=[1, 2], missing_lines=[3], excluded_lines=[], summary=summary(2, 1, 1),
                  executed_branches=[[1, 2]], missing_branches=[[1, 3]])
    record.update(changes)
    record = {k: v for k, v in record.items() if v is not None}
    report = dict(meta=dict(format=3, version="7.18.1", branch_coverage=meta),
                  files={"a.py": record})
    if totals:
        report["totals"] = summary(*totals)
    return json.dumps(report).encode()


class AdversarialCoveragePy(unittest.TestCase):
    def test_raw_branch_percentage_cannot_conceal_missing_arcs(self):
        field = "percent_branches_covered"
        raw = json.loads(python_report())
        raw["files"]["a.py"]["summary"][field] = 50.0
        raw["totals"][field] = 50.0
        # Native raw percentage matches counts, even if blended percent differs.
        raw["files"]["a.py"]["summary"]["percent_covered"] = 60.0
        self.assertEqual(total(one(json.dumps(raw), "coverage-py")), (1, 2))
        raw["files"]["a.py"]["missing_branches"] = []
        for summary in (raw["files"]["a.py"]["summary"], raw["totals"]):
            summary.update(num_branches=1, covered_branches=1, missing_branches=0)
        # Independent file and report-level explicit percent contradictions.
        for fixed_file in (False, True):
            if fixed_file:
                raw["files"]["a.py"]["summary"][field] = 100.0
            ev = one(json.dumps(raw), "coverage-py")
            self.assertEqual(ev["status"], "invalid")
            self.assertIn(field, ev["reason"])
            with self.assertRaises(ValueError):
                total(ev)
        raw["totals"][field] = 100.0
        self.assertEqual(total(one(json.dumps(raw), "coverage-py")), (1, 1))
        # Optional raw percent fields can be absent in older reports.
        for summary in (raw["files"]["a.py"]["summary"], raw["totals"]):
            summary.pop(field)
        self.assertEqual(total(one(json.dumps(raw), "coverage-py")), (1, 1))

    def test_raw_branch_percentage_finite_numeric_precision_and_zero_convention(self):
        field = "percent_branches_covered"
        raw = json.loads(python_report())
        raw["files"]["a.py"]["summary"][field] = 50.0 + 1e-12
        raw["totals"][field] = 50.0
        self.assertEqual(total(one(json.dumps(raw), "coverage-py")), (1, 2))
        for malformed in (None, True, "50", -1, 101, 50.01):
            raw["totals"][field] = malformed
            ev = one(json.dumps(raw), "coverage-py")
            with self.subTest(malformed=malformed):
                self.assertEqual(ev["status"], "invalid")
                self.assertIn(field, ev["reason"])
        raw["totals"][field] = 99.123456
        overflow = json.dumps(raw).replace('"percent_branches_covered": 99.123456',
                                          '"percent_branches_covered": 1e309')
        self.assertEqual(one(overflow, "coverage-py")["status"], "invalid")
        for summary in (raw["files"]["a.py"]["summary"], raw["totals"]):
            summary.update(num_branches=0, covered_branches=0, missing_branches=0, percent_branches_covered=100.0)
        raw["files"]["a.py"]["executed_branches"] = []
        raw["files"]["a.py"]["missing_branches"] = []
        self.assertEqual(total(one(json.dumps(raw), "coverage-py")), (0, 0))
        raw["totals"][field] = 0.0
        self.assertEqual(one(json.dumps(raw), "coverage-py")["status"], "invalid")
        # Branch-disabled reports provide no branch evidence regardless of
        # stale extra metadata, and this is not a line-parser error.
        raw["meta"]["branch_coverage"] = False
        self.assertEqual(one(json.dumps(raw), "coverage-py")["status"], "unavailable")

    def test_statuses(self):
        self.assertEqual(total(one(python_report(), "coverage-py")), (1, 2))
        for expected, changes in (
            ("unavailable", dict(meta=False)),
            ("unavailable", dict(executed_branches=None, missing_branches=None)),
            ("unavailable", dict(totals=None)),
            ("invalid", dict(totals=(4, 2, 2))),                       # a file was dropped
            ("invalid", dict(executed_branches=[[1, 2], [1, 2]])),
            ("invalid", dict(missing_branches=[[1, 2]])),
            ("invalid", dict(missing_branches=[])),
            ("invalid", dict(missing_branches=[[9, 3]])),
            ("invalid", dict(executed_branches=[[1, 3]])),             # target never ran
            ("invalid", dict(executed_branches=[[3, -1]])),            # source never ran
            ("invalid", dict(executed_branches=[[0, 1]])),
            ("invalid", dict(executed_branches="x")),
        ):
            with self.subTest(changes):
                ev = one(python_report(**changes), "coverage-py")
                self.assertEqual(ev["status"], expected, ev["reason"])


def cobertura(lines, valid="2", covered="1", extra="", methods=""):
    root = "" if valid is None else f' branches-valid="{valid}" branches-covered="{covered}"'
    return (f'<coverage{root}{extra}><packages><package><classes><class name="a" filename="a.py">'
            f'<methods>{methods}</methods><lines>{lines}</lines></class></classes></package></packages>'
            '</coverage>').encode()


HALF = '<line number="1" hits="1" branch="true" condition-coverage="50% (1/2)"/>'


class AdversarialCobertura(unittest.TestCase):
    def test_statuses(self):
        self.assertEqual(total(one(cobertura(HALF), "cobertura")), (1, 2))
        for expected, data in (
            ("unavailable", cobertura(HALF, valid=None)),
            ("unavailable", cobertura('<line number="1" hits="1"/>', "0", "0")),
            # Converters write branch="false" for line-only input too.
            ("unavailable", cobertura('<line number="1" hits="1" branch="false"/>', "0", "0")),
            ("unavailable", cobertura('<line number="2" hits="1"/>', methods='<method name="m"><lines>'
                                      '<line number="2" hits="1"/></lines></method>', valid="0", covered="0")),
            ("invalid", cobertura(HALF, valid="4")),
            ("invalid", cobertura(HALF, extra=' branch-rate="0.9"')),
            ("invalid", cobertura(HALF.replace("(1/2)", "(3/2)"))),
            ("invalid", cobertura(HALF.replace("50%", "90%"))),
            ("invalid", cobertura(HALF.replace('hits="1"', 'hits="0"'))),
            ("invalid", cobertura(HALF.replace('branch="true" ', ""))),
            ("invalid", cobertura(HALF + HALF, "4", "2")),
        ):
            with self.subTest(data):
                ev = one(data, "cobertura")
                self.assertEqual(ev["status"], expected, ev["reason"])

    def test_method_mirror_missed_outcomes_and_all_duplicate_bounds_are_retained(self):
        complete = HALF.replace("50% (1/2)", "100% (2/2)")
        larger = HALF.replace("50% (1/2)", "50% (2/4)")
        def method(name, line):
            return f'<method name="{name}"><lines>{line}</lines></method>'
        first, second = method("a", larger), method("b", complete)
        for methods in (method("a", HALF), first + second, second + first):
            data = cobertura(complete, "2", "2", methods=methods)
            ev = one(data, "cobertura")
            self.assertEqual(ev["status"], "invalid")
            self.assertIn("method branch records exceed class records", ev["reason"])
            self.assertRaises(ValueError, branch_totals, ev)
        # Consistent mirrors do not add to the class outcome denominator.
        exact = cobertura(complete, "2", "2", methods=method("a", complete))
        self.assertEqual(total(one(exact, "cobertura")), (2, 2))
        more = HALF.replace("50% (1/2)", "75% (3/4)")
        compatible = cobertura(more, "4", "3", methods=method("a", HALF) + second)
        self.assertEqual(total(one(compatible, "cobertura")), (3, 4))

    def test_duplicate_class_line_with_conflicting_branch_metadata(self):
        complete = HALF.replace("50% (1/2)", "100% (2/2)")
        plain = '<line number="1" hits="1" branch="false"/>'
        for lines in (complete + plain, plain + complete):
            ev = one(cobertura(lines, "2", "2"), "cobertura")
            self.assertEqual(ev["status"], "invalid")
            self.assertIn("duplicate branch records", ev["reason"])
            self.assertRaises(ValueError, branch_totals, ev)

    def test_same_line_in_two_classes(self):
        cls = f'<class name="{{}}" filename="a.py"><lines>{HALF}</lines></class>'
        data = ('<coverage branches-valid="4" branches-covered="2"><packages><package><classes>'
                + cls.format("a") + cls.format("b") + "</classes></package></packages></coverage>")
        self.assertEqual(one(data, "cobertura")["status"], "unavailable")

    def test_unsafe_or_truncated_xml(self):
        entity = b'<!DOCTYPE coverage [<!ENTITY x SYSTEM "file:///etc/passwd">]>' + cobertura(HALF)
        for data in (entity, cobertura(HALF)[:-12]):
            self.assertRaises(ValueError, parse_branches, data, "cobertura")


def jacoco(line='mi="0" ci="3" mb="1" cb="1"', branch=(1, 1), report=None, group=False):
    def counters(found):
        out = '<counter type="INSTRUCTION" missed="0" covered="3"/><counter type="LINE" missed="0" covered="1"/>'
        if found:
            out += f'<counter type="BRANCH" missed="{found[0]}" covered="{found[1]}"/>'
        return out

    body = (f'<package name="p"><sourcefile name="A.java"><line nr="1" {line}/>{counters(branch)}'
            '</sourcefile></package>')
    if group:
        body = f'<group name="g">{body}</group>'
    return f'<report name="r">{body}{counters(report or branch)}</report>'.encode()


class AdversarialJacoco(unittest.TestCase):
    def test_statuses(self):
        self.assertEqual(total(one(jacoco(), "jacoco")), (1, 2))
        for expected, data in (
            ("invalid", jacoco(branch=(2, 2))),
            ("invalid", jacoco(report=(5, 1))),
            ("unavailable", jacoco(branch=None)),
            ("unavailable", jacoco(group=True)),
        ):
            with self.subTest(data):
                ev = one(data, "jacoco")
                self.assertEqual(ev["status"], expected, ev["reason"])

    def test_impossible_branch_and_instruction_counts_reject_whole_report(self):
        # The shared strict Java line parser rejects this structural
        # contradiction before a file profile can safely be returned.
        with self.assertRaisesRegex(ValueError, "covered branch without a covered instruction"):
            parse_branches(jacoco('mi="3" ci="0" mb="1" cb="1"'), "jacoco")

    def test_entity_and_truncation(self):
        entity = b'<!DOCTYPE report [<!ENTITY x SYSTEM "file:///etc/passwd">]>' + jacoco()
        for data in (entity, jacoco()[:-9]):
            self.assertRaises(ValueError, parse_branches, data, "jacoco")


def measured(outcomes=None, aggregates=None):
    return dict(status="measured", reason=None, outcomes=outcomes or {}, aggregates=aggregates or {})


class Merge(unittest.TestCase):
    def test_aggregates_only_when_exact(self):
        for a, b, expected in ((0, 0, 0), (0, 1, 1), (1, 0, 1), (2, 1, 2), (0, 2, 2), (2, 2, 2), (1, 1, None)):
            ev, reason = merge_branches(measured(aggregates={1: (a, 2)}), measured(aggregates={1: (b, 2)}))
            if expected is None:
                self.assertEqual(ev["status"], "unavailable")
                self.assertTrue(reason)
            else:
                self.assertEqual((reason, total(ev)), (None, (expected, 2)))

    def test_merge_branches_retains_explicit_version_comparison_token(self):
        other = ("BRDA:1,0,0,0", "BRDA:1,0,1,1", "BRF:2", "BRH:1")
        version = "SYNTHETIC_PRIVATE_BRANCH_SOURCE_VERSION_ONE"
        conflicting = "SYNTHETIC_PRIVATE_BRANCH_SOURCE_VERSION_TWO"
        first = one(info(*GOOD, "VER:" + version, path="/a.c"), "lcov")
        same = one(info(*other, "VER:" + version, path="/a.c"), "lcov")
        different = one(info(*other, "VER:" + conflicting, path="/a.c"), "lcov")
        unknown = one(info(*other, path="/a.c"), "lcov")
        self.assertEqual(first["source_version_sha256"], hashlib.sha256(version.encode()).hexdigest())
        self.assertNotIn("SYNTHETIC_PRIVATE_BRANCH_SOURCE_VERSION", repr(first))
        self.assertNotIn("source_version_sha256", unknown)
        self.assertEqual(merge_branches(unknown, unknown)[0], unknown)
        for a, b in ((first, same), (first, unknown), (unknown, first)):
            with self.subTest(a=a.get("source_version_sha256"), b=b.get("source_version_sha256")):
                merged, reason = merge_branches(a, b)
                self.assertIsNone(reason)
                self.assertEqual(total(merged), (2, 2))
                self.assertEqual(merged["source_version_sha256"], first["source_version_sha256"])
                refused, why = merge_branches(merged, different)
                self.assertEqual(refused["status"], "invalid")
                self.assertIn("conflicting declared LCOV source versions", why or "")
                self.assertRaises(ValueError, branch_totals, refused)
        refused, why = merge_branches(first, different)
        self.assertEqual(refused["status"], "invalid")
        self.assertIn("conflicting declared LCOV source versions", why or "")
        # Different literal source paths do not borrow or contradict tokens.
        files = parse_branches((info(*GOOD, "VER:" + version, path="C:/src/a.c")
                                + info(*GOOD, path="C:\\src\\a.c")
                                + info(*other, "VER:" + conflicting, path="/b.c")).encode(), "lcov")["files"]
        self.assertEqual(files["C:/src/a.c"]["source_version_sha256"], first["source_version_sha256"])
        self.assertNotIn("source_version_sha256", files["C:\\src\\a.c"])
        self.assertEqual(total(files["/b.c"]), (1, 2))
        self.assertEqual(files["/b.c"]["source_version_sha256"], different["source_version_sha256"])

    def test_explicit_line_checksum_conflict_and_propagation(self):
        other = ("BRDA:1,0,0,0", "BRDA:1,0,1,1", "BRF:2", "BRH:1")
        first = one(info(*GOOD, path="/a.c", lines=("DA:1,1,one", "DA:2,1")), "lcov")
        conflict = one(info(*other, path="/a.c", lines=("DA:1,1,two", "DA:2,1")), "lcov")
        unknown = one(info(*other, path="/a.c"), "lcov")
        same = one(info(*other, path="/a.c", lines=("DA:1,1,one", "DA:2,1")), "lcov")
        disjoint = one(info(*other, path="/a.c", lines=("DA:1,1", "DA:2,1,other")), "lcov")
        self.assertNotIn("line_checksum_sha256", unknown)
        self.assertEqual(first["line_checksum_sha256"], {1: hashlib.sha256(b"one").hexdigest()})
        for a, b in ((first, conflict), (conflict, first)):
            ev, reason = merge_branches(a, b)
            self.assertEqual(ev["status"], "invalid")
            self.assertIn("checksums", reason)
            self.assertRaises(ValueError, branch_totals, ev)
        for b in (same, unknown, disjoint):
            for a, other_report in ((first, b), (b, first)):
                ev, reason = merge_branches(a, other_report)
                self.assertIsNone(reason)
                self.assertEqual(total(ev), (2, 2))
                self.assertEqual(ev["line_checksum_sha256"][1], first["line_checksum_sha256"][1])
                self.assertEqual(merge_branches(ev, conflict)[0]["status"], "invalid")
        # Potential slash aliases stay literal keys, but conflicts cannot be
        # interpreted as valid evidence for either one.
        windows = info(*GOOD, path="C:\\repo\\a.c", lines=("DA:1,1,one",))
        slash = info(*other, path="C:/repo/a.c", lines=("DA:1,1,two",))
        for report in (windows + slash, slash + windows):
            files = parse_branches(report.encode(), "lcov")["files"]
            self.assertEqual(len(files), 2)
            self.assertTrue(all(e["status"] == "invalid" for e in files.values()))
        files = parse_branches((windows + slash.replace(",two", ",one")).encode(), "lcov")["files"]
        self.assertEqual([total(ev) for ev in files.values()], [(1, 2), (1, 2)])

    def test_mismatches(self):
        for a, b in (
            (measured(aggregates={1: (2, 2)}), measured(aggregates={1: (3, 3)})),
            (measured(aggregates={1: (2, 2)}), measured()),
            (measured({(1, "a"): True}), measured({(1, "b"): True})),
            (measured({(1, "a"): True}), measured(aggregates={1: (1, 1)})),
        ):
            ev, reason = merge_branches(a, b)
            self.assertEqual(ev["status"], "unavailable")
            self.assertTrue(reason)

    def test_unknown_is_not_filled_in(self):
        bad = dict(measured(), status="invalid", reason="why")
        unknown = dict(measured(), status="unavailable", reason="no data")
        full = measured({(1, "a"): True})
        for a, b, status in ((full, unknown, "unavailable"), (unknown, unknown, "unavailable"),
                             (unknown, bad, "invalid"), (bad, full, "invalid")):
            ev, reason = merge_branches(a, b)
            self.assertEqual((ev["status"], bool(reason)), (status, True))
            self.assertRaises(ValueError, branch_totals, ev)

    def test_empty_shards_and_line_filter(self):
        ev, reason = merge_branches(measured(), measured())
        self.assertEqual((ev["status"], reason, total(ev)), ("measured", None, (0, 0)))
        ev = measured({(1, "a"): True, (2, "a"): False})
        self.assertEqual((total(ev, {2}), total(ev, set())), ((0, 1), (0, 0)))


if __name__ == "__main__":
    unittest.main()
