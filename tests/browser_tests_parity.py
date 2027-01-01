"""The page and the command line must give the same result for test reports.

Run from the repository root: PYTHONPATH=. python tests/browser_tests_parity.py
"""
import base64
import json
import os
from pathlib import Path
import random
import re
import tempfile
from xml.sax.saxutils import quoteattr

from playwright.sync_api import sync_playwright

import coverwhy
import coverwhy_samples as samples
import coverwhy_triage as triage
from testhealth import ReportError

ROOT = Path(__file__).resolve().parents[1]
SHAPES = ROOT / "tests/fixtures/junit"
MESSAGES = ROOT / "tests/fixtures/junit_messages"


def suite(body, attrs=""):
    return f'<testsuite name="s"{attrs}>{body}</testsuite>'


def case(name="t", inner="", attrs='classname="c"'):
    return f"<testcase name={quoteattr(name)} {attrs}>{inner}</testcase>"


def failure(message="", body="", kind="failure", type_attr=""):
    return f"<{kind} type={quoteattr(type_attr)} message={quoteattr(message)}>{body}</{kind}>"


def hand_cases():
    ok = case()
    yield "empty", ""
    yield "blank", "  \n"
    yield "no tests", "<testsuites/>"
    yield "not xml", "hello"
    yield "coverage", "<coverage/>"
    yield "trx", "<TestRun/>"
    yield "other root", "<x><testsuite/></x>"
    yield "namespace", '<j:testsuites xmlns:j="urn:x"><j:testsuite name="s"><j:testcase name="a" classname="c"/></j:testsuite></j:testsuites>'
    yield "default namespace", f'<testsuites xmlns="urn:x">{suite(ok)}</testsuites>'
    yield "doctype", "<!DOCTYPE testsuites>" + suite(ok)
    yield "entity", '<!DOCTYPE x [<!ENTITY a "b">]>' + suite(ok)
    yield "undefined entity", suite(ok + case("u", failure(body="&nope;")))
    yield "pi", '<?xml version="1.0"?><?xml-stylesheet href="a"?>' + suite("<?x y?>" + ok)
    yield "comment", suite("<!-- a > b -->" + ok) + "<!-- end -->"
    yield "bad comment", suite(ok + "<!-- a -- b -->" + ok)
    yield "after root", suite(ok) + "junk"
    yield "second root", suite(ok) + suite(ok)
    yield "duplicate attribute", suite(ok + '<testcase name="a" name="b"/>')
    yield "wrong end", suite(ok) + "</x>"
    yield "mismatch", "<testsuite name='s'>" + ok + "</testsuites>"
    yield "bare ampersand", suite(ok + case("z", failure(body="a & b")))
    yield "less than in attribute", suite(ok + '<testcase name="a<b"/>')
    yield "control character", suite(ok + case("z", "<system-out>\x1b[31m</system-out>"))
    yield "references", suite(case("a&#10;b&#x41;&#x1F600;", failure("a&#9;b", "&lt;&amp;&#13;x")).replace("&amp;#", "&#"))
    yield "newlines in attributes", suite('<testcase name="a\r\nb\tc\rd" classname="c"/>')
    yield "cdata", suite(case("a", "<failure><![CDATA[<b> & ]] >\r\nline 2]]></failure>"))
    yield "cdata end in text", suite(ok + case("a", "<failure>x ]]> y</failure>"))
    yield "mixed outcomes", suite(case("a", failure("x") + failure("y", kind="error")) + case("b", "<skipped/>" + failure("z")) + case("c", failure() + "<skipped/>"))
    yield "explicit conflicting outcomes", suite(case("a", "<skipped/>", attrs='classname="c" status="failed"') + case("b", "<failure/>", attrs='classname="c" result="skipped"'))
    yield "declared skipped missing", suite(ok, ' tests="1" failures="0" errors="0" skipped="1"')
    yield "declared failure vs error", suite(case("a", "<failure/>"), ' tests="1" failures="0" errors="1"')
    yield "nested skipped counts not additive", '<testsuites skipped="1">' + suite(ok, ' skipped="1"') + suite(case("a", "<skipped/>"), ' skipped="0"') + '</testsuites>'
    yield "retries", suite(case("a", "<flakyFailure/>") + case("b", failure("x") + "<rerunFailure/>") + case("c", failure("x") + "<flakyError/>") + case("d", "<rerunError/>"))
    yield "statuses", suite("".join(case(f"t{i}", attrs=f'classname="c" status="{s}"') for i, s in enumerate(
        ["run", "failed", "error", "disabled", "notrun", "PASSED", "Inconclusive", "unknown", "", " Skipped "])) + case("r", attrs='classname="c" status="run" result="suppressed"'))
    yield "outcome attributes", suite(case("a", attrs='classname="c" failure="x"'))
    yield "times", suite("".join(case(f"t{i}", attrs=f'classname="c" time="{t}"') for i, t in enumerate(
        ["1,234.5", "-1", "abc", "", "1e-05", "0.1234567890125", "0.1234567890135", ".5", "1.", " 2 ", "12,34", "99999999999", "0"])))
    yield "names", suite(case("", attrs="") + "<testcase/>" + case("x" * 3000) + case("a\u202eb\u200bc") + case("\U0001f600" * 700))
    yield "nested", suite(case("a", case("inner")) + "<group>" + case("g") + suite(ok) + "</group>")
    yield "suite error", suite("<error type='E' message='boom'>x</error>" + ok + "<failure>only body</failure><system-err>x\npanic: no\ny</system-err>")
    yield "wrong totals", suite(ok, ' tests="5" failures="2" errors="x"')
    yield "summed totals", "<testsuites>" + suite(ok, ' tests="1"') + suite(ok + ok, ' tests="4"') + suite(ok) + "</testsuites>"
    yield "unknown children", suite("".join(case(f"t{i}", f"<{tag} message='x'/>") for i, tag in enumerate(("warning", "ignored", "Failure", "attachments"))) + case("f", failure("x") + "<warning/>"))
    yield "classes like names", suite("".join(case(n, attrs=f'classname="{c}"') for n, c in (("test_login", "tests.test_login"), ("a b", "a b"), ("b", "a b"), ("x y", "y"), ("t", "test"))))
    yield "nested mocha", "<testsuite name='when empty'>" + case("Cart when empty opens", attrs='classname="opens"') + case("when empty closes", attrs='classname="closes"') + "</testsuite>"
    yield "jacoco doctype", '<!DOCTYPE report PUBLIC "a" "b"><report/>'
    yield "html doctype", "<!DOCTYPE html><html/>"
    yield "too deep", "<testsuite>" * 40 + "</testsuite>" * 40
    yield "outer total only", f'<testsuites tests="1">{suite(ok, chr(32) + "tests=" + chr(34) + "3" + chr(34))}</testsuites>'
    messages = [
        ("", ""), ("Failed", ""), ("Failed", "=== RUN TestX\n    x_test.go:9: log\n    x_test.go:10: got 1 want 2\n--- FAIL: TestX"),
        ("Failed", "    x_test.go:7: \n  Error Trace:\t/a/b_test.go:7\n  Error:      \tNot equal: \n  \texpected: 1\n  \tactual  : 2\n  Test: TestX"),
        ("", "panic: runtime error: index out of range\n\ngoroutine 1 [running]:"),
        ("collection failure", "x\nE   ModuleNotFoundError: No module named 'q'\nE   more"), ("Build error", "a.go:3:1: undefined: x"),
        ("failed on setup with \"OSError: a\nb\"", ""), ("failed on teardown with \"X\"", ""),
        ("AssertionError: assert 1 == 2\n + where", ""), ("expected 5000ms got 0x7ffdeadbeef00 at user@1f2e3d4c 2026-01-02T03:04:05.123Z", ""),
        ("C:\\Users\\me\\AppData\\Local\\Temp\\x1\\a.txt missing", ""), ("no /var/folders/ab/cd/T/x.py:12:3 in main.py:44", ""),
        ("id 8f14e45f-ceea-467f-a0e6-1b2c3d4e5f60 deadbeefcafe1234 1234567", ""), ("[31mred[0m list[5m]", ""),
        ("", "Error: expect(received).toBe(expected) // Object.is equality\n\nExpected: 1\nReceived: 2\n    at Object.x (/a.js:1:2)"),
        ("", "Traceback (most recent call last):\n  File \"x\", line 1\nValueError: bad\n"), ("a.spec.ts:3:5 NAME", "  [chromium] \u203a a.spec.ts:3:5 \u203a NAME \u2500\u2500\n\n    Error: boom\n"),
        ("", "java.lang.NullPointerException\n\tat java.base/java.util.X.y(X.java:1)\n\tat org.junit.Assert.fail(Assert.java:1)\n\tat shop.Cart.total(Cart.java:9)"),
        ("Assert.Equal() Failure: Values differ\nExpected: 2\nActual:   1", ""), ("x" * 400, ""), ("\U0001f600" * 299 + "ab", ""), ("\U0001f600" * 301, ""),
        ("worker 'gw0' crashed while running 'x'", ""), ("Timeout of 30ms exceeded", ""), ("deadline exceeded", ""), ("SIGSEGV", ""),
        ("\u2028weird\u0085line", ""), ("E  only", ""), ("connect 10.0.0.1:80 localhost:65535 ::1", ""), ("Failed", "\n\n   \n"), ("\u0130 TIMED OUT", ""),
        ("expected: retry in 30 seconds", ""), ("No space left on device 99887766", ""), ("a:\nleft: 1000000\nTimeout: 5000ms\ntook 3s", ""), ("took 5s got 3s in 9s", ""),
        ("x.y.AssertionFailedError: \nexpected: 5L\n but was: 1L", "\tat a.B.c(B.java:1)"), ("SomeError:\n====\nvalue\nmore", ""), ("SomeError:\n at x", ""),
        ("", "Error: expect(received).toBe(expected)\n\nExpected: 5\nReceived: 1000000 after 5.1s"), ("Failed asserting that 1000000 is identical to 5.", ""),
        ("expected timeout of 5s, got 30s in 4.5s", ""), ("a" * 400 + "x", ""), ("x:\n" + "\n".join(f"line {i}" for i in range(20)), ""),
        ("/s/a.cc:3\nFailed\ndisk exploded", ""), ("X::NAME failed: y", "X::NAME failed: y\nstack backtrace:"), ("X::NAME (1, 2)", "real error"),
        ("t.rs:1:2", "t.rs:1:2:\nassertion `left == right` failed\n  left: 1\n right: 2"), ("Timed out after 4000ms: Expected x", ""),
        ("Failed", "\n".join(f"a_test.go:{i}: step {i}" for i in range(9))), ("v == w", "with expansion:\n  { 1 }\n  ==\n  { 2 }\nat a.cpp:3"),
        ("a:\nstarted in 1.5s\ngot 3s", ""),
        ("a.cc:1\nExpected equality of these values:\n  1\n  2", ""), ("unknown file\nC++ exception with description \"x\"", ""),
        ("  Expected: 1\n  But was:  2\nat x", ""), ("Multiple Failures (2 failures)\n\tE: price\n\tE: b", ""), ("expected 5 seconds got 1000000", ""),
        ("thread 'main' panicked at src/lib.rs:5:9", "noise\nthread 'main' panicked at src/lib.rs:5:9:\ndisk full\nnote: x"), ("src/lib.rs:5:9", ""),
        ("a == b", "FAILED:\n  REQUIRE( a == b )\nwith expansion:\n  1 == 2\nat f.cpp:3"), ("", "M::NAME with data (0, 2)\nFailed asserting that x.\n--- Expected\n+++ Actual\n-'a'\n+'b'\n/p/x.php:12"),
        ("assert [1] == [2]\n  At index 0\n  Use -v to get more diff\n  Full diff:", ""), ("Failed", "    a_test.go:1: x\n    a_test.go:2: x\n    a_test.go:3: y"),
        ("=== RUN T\n    x_test.go:1: why\n--- FAIL: T", ""), ("Lists differ:", "ignored"), ("a:\n- 1\n+ 2\n====\nb\na:\nc", ""),
    ]
    for index, (message, body) in enumerate(messages):
        escaped = body.replace("&", "&amp;").replace("<", "&lt;")
        for type_attr in ("", "Error", "java.lang.AssertionError", "TestTimeoutError"):
            yield f"message {index} {type_attr}", suite("".join(case("NAME" + str(i) if i else "NAME", failure(message, escaped, type_attr=type_attr)) for i in range(2)))
    for index, (message, body) in enumerate([("Skipped", "x_test.go:1: why"), ("=== RUN T\n    x_test.go:1: why\n--- SKIP: T", ""), ("true", ""), ("needs docker", "z"), ("", "line")]):
        for type_attr in ("pytest.xfail", "pytest.skip", ""):
            yield f"skip {index} {type_attr}", suite(case("a", f"<skipped type='{type_attr}' message={quoteattr(message)}>{body}</skipped>"))


def random_report(rng, size=None):
    words = ["alpha", "beta", "a b", "x::y", "caf\u00e9", "\U0001f600z", "test", "", "1", "pytest"]
    errors = ["", "Failed", "ValueError: bad 12", "assert 1 == 2", "TypeError: x at 127.0.0.1:%d", "took %d ms", "x:\nExpected: 1", "timed out", "panic: x"]
    suites = []
    for _ in range(rng.randint(1, 3)):
        cases = []
        for _ in range(rng.randint(0, 6) if size is None else size):
            kind = rng.choice(["", "", "", "failure", "error", "skipped"])
            message = rng.choice(errors)
            message = message % rng.randint(10000, 60000) if "%d" in message else message
            attrs = f"classname={quoteattr(rng.choice(words))}" + rng.choice(["", f' time="{rng.random() * 3:.4f}"', ' file="a/b.py"'])
            cases.append(case(rng.choice(words) + str(rng.randint(0, 9)), failure(message, "", kind) if kind else "", attrs))
        attrs = f' tests="{len(cases) + rng.choice([0, 0, 0, 1])}"' if rng.random() < .5 else ""
        suites.append(f"<testsuite name={quoteattr(rng.choice(words))}{attrs}>{''.join(cases)}</testsuite>")
    return "<testsuites>" + "".join(suites) + "</testsuites>"


def normal(result):
    # Both stop at the same place; expat and the page may count its line differently inside a tag.
    return json.loads(re.sub(r"valid XML at line [0-9]+", "valid XML at line N", json.dumps(result)))


def main():
    executable = os.getenv("COVERWHY_CHROME")
    launch = {"executable_path": executable} if executable else {"channel": "chrome"}
    with sync_playwright() as play, tempfile.TemporaryDirectory() as folder:
        browser = play.chromium.launch(**launch)
        page = browser.new_page()
        failed = []
        page.on("pageerror", lambda error: failed.append(str(error)))
        page.goto((ROOT / "docs/index.html").as_uri())
        page.evaluate("""() => {
          window.fromB64 = t => Uint8Array.from(atob(t), c => c.charCodeAt(0));
          window.safely = f => { try { return {ok: f()}; } catch (e) { return {error: e.message, expected: e instanceof ReportError}; } };
          window.one = t => safely(() => diagnoseRun(readRun([{name: "r.xml", bytes: fromB64(t)}])));
          window.two = (a, b) => safely(() => compareRuns(...[a, b].map(t => readRun([{name: "r.xml", bytes: fromB64(t)}]))));
        }""")
        path = Path(folder, "r.xml")
        checked = {"diagnose": 0, "errors": 0, "compare": 0, "files": 0, "combine": 0}

        differences = []

        def b64(data):
            return base64.b64encode(data).decode()

        def read(data, target=path):
            target.write_bytes(data)
            return triage.read_run(target)

        def same(label, wanted, got):
            if "error" in got and not got["expected"]:
                differences.append((label, got))
                return
            wanted, got = normal(wanted), normal({k: v for k, v in got.items() if k != "expected"})
            if label.startswith("damaged") and "error" in wanted and "error" in got:
                return  # Both refuse it; which fault is named first may differ.
            if label.startswith("damaged"):
                # Two parsers may name damage differently, but must keep the same tests.
                wanted, got = (json.loads(re.sub(r"The file (?:ends early|stops being valid XML at line N)", "Damaged", json.dumps(x)))
                               for x in (wanted, got))
            if wanted != got:
                differences.append((label, difference(wanted, got)))

        def python(call, *paths):
            try:
                return {"ok": json.loads(json.dumps(call()))}
            except ReportError as error:
                text = str(error)
                for item in paths:
                    text = text.replace(f"{item}: ", "")
                return {"error": text}

        def check_one(label, data):
            wanted = python(lambda: triage.diagnose_run(read(data)), path)
            same(label, wanted, page.evaluate("t => one(t)", b64(data)))
            checked["errors" if "error" in wanted else "diagnose"] += 1

        def check_two(label, old, new):
            other = Path(folder, "old.xml")
            wanted = python(lambda: triage.compare_runs(read(old, other), read(new)), path, other)
            same(label, wanted, page.evaluate("([a, b]) => two(a, b)", [b64(old), b64(new)]))
            checked["compare"] += 1
            return wanted

        files = sorted(SHAPES.glob("*.junit")) + sorted(MESSAGES.glob("*.junit"))
        assert len(files) > 60
        for file in files:
            check_one(file.name, file.read_bytes())
        for base in sorted(SHAPES.glob("*.base.junit")):
            check_two(base.name, base.read_bytes(), base.with_name(base.name.replace(".base.", ".head.")).read_bytes())
        for a, b in zip(files, files[1:]):
            check_two(f"{a.name} against {b.name}", a.read_bytes(), b.read_bytes())
        hand = [(label, text.encode("utf-8", "surrogatepass")) for label, text in hand_cases()]
        for label, data in hand:
            check_one(label, data)
        good = suite(case("a"), ' tests="1" skipped="0"').encode()
        for label, other in (("missing skip", suite(case("a"), ' tests="1" skipped="1"')),
                             ("opposed outcomes", suite(case("a", "<skipped/>", attrs='classname="c" status="failed"'))),
                             ("malformed skip", suite(case("a"), ' skipped="bad"'))):
            check_two("outcome integrity: " + label, good, other.encode())
        for previous, current in ((failure("same"), failure("same", kind="error")),
                                  (failure("same", kind="error"), failure("same"))):
            old, new = [suite(case("one", body)).encode() for body in (previous, current)]
            evidence = check_two("failure kind without message change", old, new)["ok"]
            assert evidence["counts"]["still_failing"] == 1 and evidence["status"] == "caution"
            assert "between failure and error" in evidence["headline"]
        old = suite(case("one")).encode()
        for new in (suite(case("other")).encode(), suite("").encode(),
                    suite(case("one", attrs="")).encode()):
            evidence = check_two("no exact test identity", old, new)["ok"]
            assert evidence["matched"] == 0 and evidence["matching_reliable"] is False

        # A lossy suite or test name is a display label, never a matching identity.
        prefix = "X" * 2048
        def named_suite(name, body, package=""):
            return f"<testsuite name={quoteattr(name)} package={quoteattr(package)}>{body}</testsuite>"

        def uncertain_identity(label, old, new, note_code):
            evidence = check_two(label, old.encode(), new.encode())["ok"]
            assert evidence["counts"]["fixed"] == 0 and evidence["counts"]["newly_failing"] == 0
            assert evidence["counts"]["ambiguous"] > 0 and evidence["status"] == "caution"
            assert note_code in [row["code"] for row in evidence["integrity"]]

        for suffix in ("B", ""):
            uncertain_identity("long suite collision", named_suite(prefix+"A", case("a", "<failure/>")),
                               named_suite(prefix+suffix, case("a")), "long_name")
        for wrapper in ("", "<extra>"):
            close = "</extra>" if wrapper else ""
            uncertain_identity("long ancestor package", named_suite("outer", wrapper+suite(case("a", "<failure/>"))+close, prefix+"A"),
                               named_suite("outer", wrapper+suite(case("a"))+close, prefix+"B"), "long_name")
        for field in ("name", "classname", "file", "suite", "package"):
            for physical, literal in (("part\nend", r"part\nend"), ("part\tend", r"part\tend")):
                def with_identity(value, body, field=field):
                    if field == "suite":
                        return named_suite(value, case("t", body))
                    if field == "package":
                        return named_suite("s", case("t", body), value)
                    if field == "name":
                        return suite(case(value, body))
                    attrs = f"classname={quoteattr(value)}" if field == "classname" else f'classname="c" file={quoteattr(value)}'
                    return suite(case("t", body, attrs))
                uncertain_identity("escaped physical control versus literal " + field, with_identity(physical, "<failure/>"),
                                   with_identity(literal, ""), "escaped_name")
        for label, name, test_name in (("exact suite limit", prefix, "a"), ("literal backslash", "s", r"part\nend")):
            same_identity = check_two(label, named_suite(name, case(test_name, "<failure/>" )).encode(),
                                      named_suite(name, case(test_name)).encode())["ok"]
            assert same_identity["status"] == "better" and same_identity["counts"]["fixed"] == 1
        old = suite(case("anchor")+case("old", "<failure/>"))
        new = suite(case("anchor")+case("old")+case("retry", "<flakyFailure/>"))
        retry = check_two("recovery alongside newly listed unknown retry", old.encode(), new.encode())["ok"]
        assert retry["status"] == "caution" and retry["counts"]["fixed"] == 1 and retry["after"]["unknown"] == 1
        assert "unknown outcome" in retry["headline"]

        # Representative PHPUnit/ParaTest reports. The leading anonymous frame
        # stays in the key, while the class suite and case attrs prove identity.
        def php_run(outcome="", *, wrapper="", cls=r"Shop\CartTest", classname="Shop.CartTest",
                    file="/app/tests/CartTest.php", assertions="1", duplicate=False,
                    child=None, inner_wrapper=""):
            attrs = f'class={quoteattr(cls)} classname={quoteattr(classname)} file={quoteattr(file)} assertions={quoteattr(assertions)}'
            body = case("testTotal with data set #0", outcome, attrs)
            if duplicate:
                body += body
            if inner_wrapper:
                body = '<testsuite>' + body + '</testsuite>'
            return (f'<testsuites><testsuite name={quoteattr(wrapper)}><testsuite name={quoteattr(cls if child is None else child)}>'
                    + body + '</testsuite></testsuite></testsuites>').encode()

        base = php_run()
        valid = check_two("PHPUnit anonymous outer: new skip", base, php_run("<skipped/>"))
        assert valid["ok"]["counts"]["newly_skipped"] == 1
        assert valid["ok"]["counts"]["ambiguous"] == 0
        for label, kwargs in (("bad class", {"classname": "Elsewhere.CartTest"}),
                              ("mismatched class suite", {"child": "Different"}),
                              ("non-PHP file", {"file": "/app/tests/CartTest.txt"}),
                              ("missing assertions", {"assertions": ""}),
                              ("newline assertions", {"assertions": "1\n"}),
                              ("control in filename", {"file": "/app/tests/Cart\tTest.php"}),
                              ("duplicate", {"duplicate": True}),
                              ("nested anonymous", {"inner_wrapper": "yes"})):
            old = php_run(**kwargs)
            new = php_run("<skipped/>", **kwargs)
            uncertain = check_two("PHPUnit negative control: " + label, old, new)
            assert uncertain["ok"]["counts"]["newly_skipped"] == 0
            assert uncertain["ok"]["counts"]["ambiguous"] > 0
        for encoding in ("utf-16", "iso-8859-1", "utf-8-sig"):
            text = f'<?xml version="1.0" encoding="{encoding.replace("-sig", "")}"?>' + suite(case("caf\u00e9", failure("na\u00efve")))
            check_one(encoding, text.encode(encoding))
        for encoding in ("latin1", "cp1252", "iso-8859-15", "windows-1251", "koi8-r", "ascii", "shift_jis", "euc-kr", "big5", "gb2312", "nonsense"):
            check_one(f"declared {encoding}", (f'<?xml version="1.0" encoding="{encoding}"?>' + suite(case("a"))).encode())
        for name in ("UTF8", "utf8", "utf_8"):
            check_one(f"declared {name}", (f'<?xml version="1.0" encoding="{name}"?>' + suite(case("caf\u00e9"))).encode())
        check_one("windows-1251 text", ('<?xml version="1.0" encoding="windows-1251"?>' + suite(case("\u0442\u0435\u0441\u0442"))).encode("cp1251"))

        # Several files of one run: a folder for the command line, a selection for the page.
        def check_files(label, parts):
            target = Path(folder, f"many-{checked['files']}")
            target.mkdir()
            for name, data in parts.items():
                (target / name).write_bytes(data)
            wanted = python(lambda: triage.diagnose_run(triage.read_run(target)), target, target / "a.xml")
            got = page.evaluate("p => safely(() => diagnoseRun(readRun(p.map(([name, t]) => ({name, bytes: fromB64(t)})))))",
                                [[name, b64(data)] for name, data in sorted(parts.items())])
            same(label, wanted, got)
            checked["files"] += 1

        good, short = suite(case("a"), ' tests="1"').encode(), suite(case("b"), ' tests="4" failures="1"').encode()
        for label, second in (("fine", suite(case("b"), ' tests="1"').encode()), ("empty", b""), ("prolog", b'<?xml version="1.0"?>\n'), ("cut", suite(case("b") + case("c")).encode()[:-30]),
                              ("other", b"<project/>"), ("short", short), ("long", suite(case("b") + case("c") + case("d"), ' tests="1"').encode()), ("text", b"hello"),
                              ("tagged comment", b"<!-- by <runner> " + b"x" * 5000 + b" -->" + good), ("comment", b"<!-- " + b"x" * 5000 + b" -->" + good), ("no totals", suite(case("z")).encode())):
            check_files(f"two files: {label}", {"a.xml": good, "b.xml": second})
            check_files(f"three files: {label}", {"a.xml": short, "b.xml": second, "c.xml": suite(case("q"), ' tests="0"').encode()})
        check_one("invalid utf-8", suite(case()).encode()[:-12] + b"<testcase name='q' classname='c'><failure>\xff</failure></testcase></testsuite>")

        # Every cut of a real report: the same tests must survive, and the same story must be told.
        whole = (MESSAGES / "vitest.junit").read_bytes()
        for end in range(1, len(whole), 37):
            check_one(f"cut at {end}", whole[:end])

        rng = random.Random(80)
        for seed in range(400):
            old, new = random_report(rng).encode(), random_report(rng).encode()
            check_one(f"random {seed}", old)
            check_two(f"random pair {seed}", old, new)
        alphabet = b"<>&\"'/= ]-!?;ax\n\xc3\x00"
        for seed in range(600):
            data = bytearray(rng.choice(hand)[1][:4000] or b"<")
            for _ in range(rng.randint(1, 3)):
                at = rng.randrange(len(data) + 1)
                data[at:at + rng.randint(0, 2)] = bytes([rng.choice(alphabet)])
            check_one(f"damaged {seed}: {bytes(data)[:300]!r}", bytes(data))

        # The page's examples are the ones behind `coverwhy-tests demo`, and the combined verdict agrees.
        example = page.evaluate("Object.fromEntries(['p-failures', 'p-vanished', 'p-both'].map(id => [id, sampleReports(id)]))")
        assert example["p-failures"]["one"] == samples.failures()
        assert (example["p-vanished"]["old"], example["p-vanished"]["new"]) == samples.vanished()
        assert (example["p-both"]["cold"], example["p-both"]["cnew"]) == samples.coverage()
        pairs = [samples.vanished(), (samples.failures(), samples.vanished()[0]), (samples.vanished()[0], samples.failures()),
                 (suite(case("test_value[1]")), suite(case("test_value[1]") + case("test_value[2]"))),
                 (suite(case("t1") + case("t2")), suite(case("t1")))]
        go = [("mode: set\n" + "".join(f"m/{n}.go:{i}.1,{i}.2 {s} {h}\n" for i, (n, s, h) in enumerate(rows, 1)))
              for rows in ([("a", 8, 1), ("a", 2, 0), ("b", 10, 0)], [("a", 8, 1), ("a", 2, 0)], [("a", 8, 0), ("a", 2, 1), ("b", 10, 1)],
                           [("a", 8, 1), ("c", 3, 0)], [("a", 2, 1), ("a", 8, 0), ("b", 10, 0)])]
        for old_cover in go + [None]:
            for new_cover in go:
                coverage = coverwhy.compare(coverwhy.parse(old_cover.splitlines()), coverwhy.parse(new_cover.splitlines())) if old_cover else None
                for pair in pairs + [None]:
                    if coverage is None and pair is None:
                        continue
                    old = Path(folder, "old.xml")
                    tests = triage.compare_runs(read(pair[0].encode(), old), read(pair[1].encode())) if pair else None
                    got = page.evaluate("""([c, d, a, b]) => combineChanges(
                        c && compareProfiles(parseProfile(c, "go"), parseProfile(d, "go"), {}),
                        a && compareRuns(...[a, b].map(t => readRun([{name: "r", bytes: new TextEncoder().encode(t)}]))))""",
                                        [old_cover, new_cover, *(pair or (None, None))])
                    wanted = json.loads(json.dumps(triage.combine(coverage, tests)))
                    assert got == wanted, difference(wanted, got)
                    checked["combine"] += 1
        browser.close()
        for label, text in differences[:20]:
            print(f"{label}\n    {text}")
        assert not differences, f"{len(differences)} differences"
        assert not failed, failed
        print("Page and command line agree:", ", ".join(f"{count} {name}" for name, count in checked.items()))


def difference(a, b, where=""):
    if type(a) is not type(b):
        return f"{where}: {a!r} != {b!r}"
    if isinstance(a, dict):
        for key in sorted(a.keys() | b.keys()):
            if a.get(key, "absent") != b.get(key, "absent"):
                return difference(a.get(key, "absent"), b.get(key, "absent"), f"{where}.{key}")
    if isinstance(a, list):
        for index, (x, y) in enumerate(zip(a, b)):
            if x != y:
                return difference(x, y, f"{where}[{index}]")
        return f"{where}: lengths {len(a)} and {len(b)}"
    return f"{where}: {a!r} != {b!r}"


if __name__ == "__main__":
    main()
